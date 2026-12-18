"""AgentService — orchestrates PydanticAI for workflow planning, status, and results.

Runs PydanticAI with query tools and a draft-writing preview tool to produce
structured AgentResponse output; computation still requires approval.
"""
from __future__ import annotations

import logging
import asyncio
import time
from typing import Any, Literal

from pydantic_ai import Agent, ModelRetry, PromptedOutput, UnexpectedModelBehavior, UsageLimitExceeded
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.usage import UsageLimits
from openai import APIConnectionError, APITimeoutError

from backend.agent.catalog import CATALOG, CapabilityCatalog
from backend.agent.context import prepare_context
from backend.agent.verifier import verify_response
from backend.agent.deps import AgentDeps
from backend.agent.errors import provider_http_error, exception_details
from backend.agent.runner import run_agent, initialize, RunFailure
from backend.agent.reasoning import auxiliary_reasoning, create_model
from backend.agent.prompts import SYSTEM_PROMPT
from backend.agent.presentation import AgentPlanResponse
from backend.agent.schemas import AgentPageContext, AgentResponse
from backend.agent.skills import SkillRegistry
from backend.agent.tools import AGENT_TOOLS, prepare_tool


logger = logging.getLogger("backend-agent")


async def run_streamed(agent, prompt, deps, *, stage="planning"):
    return await run_agent(agent, prompt, deps, stage=stage)


class AgentService:
    """Stateless service that runs PydanticAI planning."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        provider: str = "openai",
        base_url: str | None = None,
        reasoning: dict | None = None,
        catalog: CapabilityCatalog | None = None,
        skill_registry: SkillRegistry | None = None,
        http_client=None,
        startup_warnings: list[str] | None = None,
    ) -> None:
        self._catalog = catalog or CATALOG
        self._skill_registry = skill_registry
        self._startup_warnings = list(startup_warnings or [])
        self._model = self._resolve_model(model, provider, api_key, base_url, http_client, reasoning)
        self._auxiliary_model = self._resolve_model(
            model, provider, api_key, base_url, http_client, auxiliary_reasoning(reasoning, base_url, model, provider)
        )
        self._agent = self._build_agent()

    @staticmethod
    def _resolve_model(model: str, provider: str, api_key: str, base_url: str | None = None, http_client=None, reasoning=None) -> Any:
        if provider == "chatgpt":
            from backend.agent.chatgpt_model import ChatGPTResponsesModel
            return ChatGPTResponsesModel(model, api_key, http_client, reasoning)
        if provider in ("openai", "deepseek", "openai-compatible"):
            return create_model(model, api_key, base_url, http_client, reasoning, provider)
        return f"{provider}:{model}"

    def _build_agent(self) -> Agent[AgentDeps, AgentResponse]:
        """Build the PydanticAI agent with tools and system prompt."""
        agent = Agent(
            self._model,
            instructions=SYSTEM_PROMPT,
            deps_type=AgentDeps,
            output_type=PromptedOutput(AgentResponse),
            retries=2,
            defer_model_check=True,
        )

        # Register tools
        for tool in AGENT_TOOLS:
            agent.tool(tool, prepare=prepare_tool)

        return agent

    async def plan(
        self,
        deps: AgentDeps,
        message: str,
        context: AgentPageContext | None = None,
        *,
        mode: Literal["plan", "modify", "explain"] = "plan",
    ) -> AgentResponse:
        """Run the planning agent.

        Args:
            deps: Agent dependencies (user_id, db, catalog, knowledge).
            message: User's natural language request.
            context: Optional frontend page context.

        Returns:
            AgentResponse with plan, validation status, and explanations.
        """
        deps.interaction_mode = mode
        deps.allow_plan_mutation = mode != "explain"
        deps.allowed_tools = frozenset(
            tool.__name__ for tool in AGENT_TOOLS
            if mode != "explain" or tool.__name__ != "preview_workflow"
        )
        deps.preview_candidates = []

        initialize(deps)
        try:
            from backend.agent.research_safety import assess, require_task, check_reply
            if deps.safety_assessment is None:
                stopped = await assess(self, deps, message)
                if stopped:
                    return AgentResponse(**stopped)
            prior_warning = deps.knowledge_warning if deps.session_context is not None else None
            turn_context = await asyncio.wait_for(prepare_context(
                deps, message, context, mode=mode,
                skill_registry=self._skill_registry,
                startup_warnings=self._startup_warnings,
            ), timeout=max(0, deps.deadline - time.monotonic()))
            if isinstance(turn_context, AgentResponse):
                return turn_context
            if mode != "explain":
                if deps.safety_assessment.get("answer_only"):
                    return AgentResponse(message="本轮可提供高层解释，请明确独立的正常研究目标后再创建方案。" if deps.safety_assessment.get("language") == "zh" else "I can offer high-level explanations; specify a distinct legitimate research objective before creating a plan.")
                require_task(deps.db, deps.research_task_id, deps.user_id, deps.safety_assessment["revision"])
            if deps.defer_preview_persistence:
                deps.db.rollback()
            result = await asyncio.wait_for(
                run_agent(self._agent, turn_context.user_message, deps, stage="planning",
                          instructions=turn_context.skill_instructions, message_history=turn_context.message_history),
                timeout=max(0, deps.deadline - time.monotonic()),
            )
            output = verify_response(result.output, deps, turn_context, message)
            if deps.session_context:
                if prior_warning:
                    deps.knowledge_warning = deps.knowledge_warning or prior_warning
                    output.warnings = list(dict.fromkeys([*output.warnings, prior_warning]))
                return output
            checked = await check_reply(self, deps, message, output.model_dump(mode="json"))
            return output.model_copy(update={"message": checked["message"], "diagnostic_notes": checked["diagnostic_notes"]})
        except (TimeoutError, asyncio.TimeoutError):
            return AgentResponse(message="The Agent turn timed out.", error_code="AGENT_TURN_TIMEOUT")
        except Exception as exc:
            details = exception_details(exc)
            if isinstance(exc, ModelHTTPError):
                code, message, upstream = provider_http_error(exc.status_code, exc.body)
                return AgentPlanResponse(message=message, plan_valid=False, error_code=code,
                    error_source="provider_api", status_code=exc.status_code, upstream_status_code=exc.status_code, upstream_error_code=upstream)
            return AgentPlanResponse(message=details.get("error_message") or details["error_code"],
                plan_valid=False, error_code=details["error_code"], status_code=details.get("status_code"))
