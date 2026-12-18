"""Scientific truth and bounded output evidence, without a model provider."""
import json
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from backend.agent import facts, research_safety
from backend.agent.catalog import CATALOG
from backend.agent.deps import AgentDeps
from backend.agent.knowledge.help_catalog import load_catalog
from backend.agent.schemas import EPSOConfig
from genova_runtime.epso_objectives import AFFINITY_METRIC, AFFINITY_MODE, DEFAULT_OBJECTIVES
from genova_runtime.generation_settings import COUNT_LIMITS, DEFAULTS, DEFAULT_GENERATION_COUNT
from tarpass.filters import METRIC_INFO
from tests import TurnCase, model_output


def draft(engine, post=True, **params):
    workflow = {'generator': engine, 'generation': {'engine': engine, **params},
                'postprocessing': {'enabled': post, 'prefilters': []}}
    return {'task_plan': {'state': 'awaiting_approval', 'version': 1,
                          'definition': {'stage': 'generation', 'workflow': workflow}}}


class FactTests(unittest.TestCase):
    def test_runtime_defaults_bounds_units_and_all_layers(self):
        state = draft('surfgen', num_molecules=17)
        bundle = facts.scientific_facts('QED', state, results={'result_count': 12})
        self.assertEqual(bundle['evidence_priority'], ('actual_run_results', 'current_effective_draft',
            'runtime_definitions', 'reviewed_docs', 'general_knowledge', 'inference'))
        self.assertEqual(bundle['fact_layers'], ('algorithm_capability', 'platform_implementation',
            'current_task', 'actual_run_result'))
        self.assertEqual(bundle['active_config']['count'], 17)
        self.assertEqual(bundle['actual_run_result']['result_count'], 12)
        count = bundle['parameter_facts']['surfgen']['num_molecules']
        self.assertEqual((count['type'], count['unit'], count['minimum'], count['maximum'], count['default']),
            ('integer', 'molecules', 1, COUNT_LIMITS['surfgen'], DEFAULT_GENERATION_COUNT))
        self.assertTrue(bundle['algorithm_facts']['surfgen']['inputs'])
        self.assertIn('original 3D SDF', bundle['algorithm_facts']['surfgen']['outputs'])
        self.assertIn('TarPass can score the original poses or redock them', bundle['usage_scope']['surfgen'])
        self.assertIn('approval', bundle['authoritative_platform_facts']['draft'])
        self.assertEqual(bundle['metric_facts']['qed']['direction'], METRIC_INFO['qed']['direction'])
        for engine, defaults in DEFAULTS.items():
            for key, value in defaults.items():
                self.assertEqual(facts.parameter_facts(engine)[key]['default'], value)
                self.assertEqual(facts.model_parameter_specs(engine, [key])['defaults'][key], value)
        self.assertEqual(facts.parameter_facts('epso')['num_molecules']['default'], EPSOConfig().num_molecules)

    def test_protocols_help_and_capabilities_agree(self):
        scope = facts.scientific_facts('SurfGen / ECloudGen', {})['usage_scope']
        entries = {entry['id']: entry for entry in load_catalog()['entries']}
        root = Path(facts.__file__).parent / 'knowledge' / 'protocols'
        for engine in ('surfgen', 'ecloudgen'):
            self.assertNotRegex(scope[engine], r'(?i)\b(always|guaranteed|universally|superior|inferior)\b|[0-9]+%')
            if engine == 'surfgen':
                self.assertIn('slower', scope[engine])
                self.assertIn('predicted affinity can be better in some settings', scope[engine])
            else:
                self.assertIn('faster', scope[engine])
                self.assertIn('synthetic accessibility', scope[engine])
                self.assertIn('varies by batch', scope[engine])
            self.assertIn(scope[engine], CATALOG.get_generator(engine).description)
            self.assertEqual(scope[engine], entries[engine]['translations']['en-US']['summary'])
            for protocol in ('surfgen_generation', 'ecloudgen_generation', 'platform_help'):
                text = (root / f'{protocol}_2026_09.md').read_text()
                self.assertIn(scope[engine], text)
        for word in ('3D conformers', 'pocket', 'SDF', 'SMILES CSV', 'TarPass', 'score the original poses', 'redock'):
            self.assertIn(word, scope['surfgen'])
        for word in ('outputs 2D SMILES CSV', 'TarPass can produce 3D conformers', 'docking poses', 'postprocessing'):
            self.assertIn(word, scope['ecloudgen'])

    def test_epsos_optional_objective_vs_enabled_config_and_module_form(self):
        state = draft('epso', post=False, objectives=deepcopy(DEFAULT_OBJECTIVES[:2]))
        state['workflow_preferences'] = {'generation': {'engine': 'surfgen'}}
        bundle = facts.scientific_facts('EPSO', state)
        self.assertIn(AFFINITY_METRIC, bundle['algorithm_facts']['epso']['objective_spec']['metrics'])
        self.assertFalse(bundle['active_config']['gnina_affinity_enabled'])
        self.assertFalse(bundle['active_config']['tarpass_enabled'])
        self.assertNotIn('surfgen', bundle['algorithm_facts'])
        form = state['task_plan']['definition']['workflow']['generation']
        form['objectives'].append({'metric': AFFINITY_METRIC, 'mode': AFFINITY_MODE})
        main = facts.scientific_facts('QED', state)
        module = facts.scientific_facts('QED', {'module_context': {'engine': 'epso', 'form': form}})
        for key in ('metric_facts', 'parameter_facts', 'algorithm_facts'):
            self.assertEqual(module[key], main[key])
        self.assertTrue(module['active_config']['gnina_affinity_enabled'])
        self.assertTrue(main['active_config']['gnina_affinity_enabled'])

    def test_bound_run_settings_and_skipped_step_override_historical_plan(self):
        state = draft('epso', objectives=[{'metric': AFFINITY_METRIC, 'mode': AFFINITY_MODE}])
        state['task_plan']['state'] = 'completed'
        state['workflow'] = {'status': 'succeeded', 'postprocessing': {'status': 'skipped'}}
        state['scientific_state'] = {'workflow': {'status': 'succeeded', 'execution_binding': {
            'effective_generation': {'engine': 'epso', 'objectives': DEFAULT_OBJECTIVES[:2]}}}}
        bundle = facts.scientific_facts('当前设置', state)
        self.assertFalse(bundle['active_config']['tarpass_enabled'])
        self.assertFalse(bundle['active_config']['gnina_affinity_enabled'])
        self.assertEqual(bundle['actual_run_result']['postprocessing']['status'], 'skipped')

    def test_programmatic_validation(self):
        state = draft('epso', post=False, objectives=DEFAULT_OBJECTIVES[:2], num_molecules=0)
        message = 'EPSO 每步会进行对接。TarPass 已启用。QED 越低越好。docked.le_mw = affinity / heavy_atoms'
        bundle = facts.scientific_facts(message, state)
        issues = facts.verification_issues(message, bundle, facts.effective_settings(state))
        fields = {item['field'] for item in issues}
        self.assertTrue({'gnina_affinity_enabled', 'tarpass_enabled', 'num_molecules', 'qed.direction',
                         'docked.le_mw.formula'} <= fields)
        for explanation in ('如果启用亲和力目标，EPSO 每步都会对接。',
                            'If enabled, Gnina evaluates docking at every step.',
                            '当前未开启 Gnina。EPSO 不会在每一步对接。'):
            self.assertFalse(facts.assertion_issues(explanation, bundle['active_config'], {}))
        state = draft('surfgen')
        message = 'beam_size default is -1'
        issues = facts.verification_issues(message, facts.scientific_facts(message, state), facts.effective_settings(state))
        self.assertEqual(issues[0]['expected'], DEFAULTS['surfgen']['beam_size'])
        correct = 'QED 越高越好。docked.le_mw = ' + METRIC_INFO['docked.le_mw']['formula']
        self.assertFalse(facts.verification_issues(correct, facts.scientific_facts(correct, state),
                                                   facts.effective_settings(state)))

    def test_metric_scope_and_active_filters(self):
        self.assertFalse(facts.metric_facts('SurfGen sampling'))
        self.assertEqual(set(facts.metric_facts('docked.le_mw')), {'docked.le_mw'})
        self.assertEqual(set(facts.metric_facts('SA score')), {'sa_score'})
        state = draft('ecloudgen')
        post = state['task_plan']['definition']['workflow']['postprocessing']
        post['prefilters'] = [{'metric': 'qed', 'op': 'gt', 'value': 0.5}]
        selected = facts.scientific_facts('docked.le_heavyatom', state)['metric_facts']
        self.assertEqual(set(selected), {'qed', 'docked.le_heavyatom'})
        for key in ('direction', 'formula', 'unit', 'applicability'):
            self.assertEqual(selected['docked.le_heavyatom'][key], METRIC_INFO['docked.le_heavyatom'][key])
        post['enabled'] = False
        self.assertFalse(facts.scientific_facts('', state)['metric_facts'])


class VerificationTests(TurnCase):
    async def test_llm_answer_always_checked_and_payload_scoped(self):
        self.draft('ecloudgen', postprocessing={'enabled': False, 'prefilters': []})
        await self.send('解释 QED', primary={'message': 'QED 越低越好。'})
        checks = [call for call in self.checks.await_args_list if call.kwargs['stage'] == 'output_evidence']
        self.assertEqual(len(checks), 1)
        payload = json.loads(checks[0].args[1])
        self.assertEqual(set(payload['metric_facts']), {'qed'})
        self.assertEqual(set(payload['algorithm_facts']), {'ecloudgen'})
        self.assertEqual(set(payload['parameter_facts']), {'ecloudgen'})
        self.assertIn('qed.direction', [row['field'] for row in payload['programmatic_checks']])
        self.assertNotIn('scientific_state', payload['session_state'])
        self.assertNotIn('task_plan', payload['session_state'])

    async def test_pending_change_includes_diff_no_duplicates_or_inactive_iteration(self):
        self.draft('surfgen', postprocessing={'enabled': True, 'prefilters': []})
        await self.send('调整数量并说明影响', 'modify_plan', requires_planning=True, changes={'num_molecules': 82},
                        primary={'operation': 'plan', 'command_evidence': '调整数量',
                                 'generation_request': {'engine': 'surfgen'}, 'message': '已调整数量。'})
        payload = json.loads(self.checks.await_args_list[-1].args[1])
        self.assertEqual(payload['active_config']['count'], 82)
        self.assertIn({'field': 'generation.num_molecules', 'before': 37, 'after': 82},
                      payload['pending_commit']['changes'])
        self.assertNotIn('task_plan', payload['candidate_decision'])
        self.assertNotIn('iteration', json.dumps(payload['pending_commit']))
        self.assertNotIn('epso', payload['parameter_facts'])
        self.assertEqual(payload['user_requirements']['num_molecules'], 37)
        self.assertFalse(payload['pending_commit']['execution_started'])

    async def test_disabled_objective_cannot_be_asserted_even_if_reviewer_misses_it(self):
        deps = AgentDeps(user_id=uuid4(), catalog=CATALOG, db=MagicMock(),
                         session_context=draft('epso', objectives=DEFAULT_OBJECTIVES[:2]),
                         safety_assessment={'language': 'zh'})
        service = SimpleNamespace(_auxiliary_model=model_output({}))
        reply = await research_safety.check_reply(service, deps, '优化时会做什么？',
                                                  {'message': 'EPSO 每一步都进行对接。'})
        self.checks.assert_awaited_once()
        self.assertIn('未启用', reply['message'])

    async def test_actual_review_correction_is_returned(self):
        deps = AgentDeps(user_id=uuid4(), catalog=CATALOG, db=MagicMock(), session_context=draft('epso'),
                         safety_assessment={'language': 'zh'})
        deps.response_facts = [{'tool': 'get_metric_spec', 'result': {'irrelevant': 'unrelated'}}]
        corrected = '当前目标没有启用 Gnina。'
        self.checks.side_effect = None
        self.checks.return_value = SimpleNamespace(output=research_safety.EvidenceVerdict(
            consistent=False, corrected_message=corrected))
        service = SimpleNamespace(_auxiliary_model=model_output({}))
        reply = await research_safety.check_reply(service, deps, '当前是否启用？', {'message': 'Gnina 已启用。'})
        self.assertEqual(reply['message'], corrected)
        self.assertNotIn('unrelated', self.checks.await_args.args[1])
