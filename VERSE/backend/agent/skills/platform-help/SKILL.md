---
schema_version: "2"
name: platform-help
version: "1.2"
description: Explain platform steps, required inputs, method capabilities and parameter effects.
status: validated
applies_to:
  - help
---

1. Identify the step or decision the researcher is trying to understand. Use the supplied platform_capabilities and session.context_spec first. Look up missing runtime facts before stating available methods, parameter names, defaults or constraints. Check metric directions and formulas with filtered get_metric_spec when available.
2. Use reviewed, version-matching knowledge for platform-specific explanations. When a particular fact is absent, identify the useful lookup or input needed next.
3. Explain what the step does, why it matters for the current research task and how to proceed. Introduce a necessary term with a short everyday explanation.
4. For a parameter question, explain the practical effect of changing it and distinguish its saved value, runtime default and recommended choice. Discuss Agent-editable settings only when the user asks to change them.
