"""Offline language selection and evidence boundary regressions."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from backend.agent import facts, language, research_safety, session_chat
from backend.agent.knowledge.help_catalog import load_catalog
from backend.agent.plan_state import DE_NOVO, engine_question
from tests import TurnCase


class ReplyLanguageTests(unittest.TestCase):
    def test_current_prose_overrides_stale_assessment_in_both_directions(self):
        choose = research_safety.turn_language
        for question in ('How are these values related?', 'Can you explain the difference?', 'What is QED?'):
            with self.subTest(question=question):
                self.assertEqual(choose(question, 'zh', 'zh', 'zh'), 'en')
        self.assertEqual(choose('这些设置会影响哪些结果？', 'en', 'en', 'en'), 'zh')
        self.assertEqual(choose('这个参数是什么意思？', 'und', 'en', 'en'), 'zh')
        self.assertEqual(choose('Could you respond in French?', 'en', 'zh', 'zh', requested='fr'), 'fr')

    def test_script_alone_does_not_imply_english_or_chinese(self):
        for message, code in [('Comment lire ces valeurs ?', 'fr'), ('Como se calcula el valor?', 'es'),
                              ('Wat is de betekenis hiervan?', 'nl'), ('計算結果一覧', 'ja')]:
            with self.subTest(message=message):
                self.assertIsNone(language.prose_language(message))
                self.assertEqual(research_safety.turn_language(message, code, 'zh', 'zh'), code)
                self.assertFalse(language.language_mismatch('zh', message))
        japanese = '設定の変更は計算結果に影響しますか？'
        self.assertEqual(research_safety.turn_language(japanese, 'zh', 'zh', 'zh'), 'ja')
        self.assertFalse(language.language_mismatch('en', japanese))

    def test_language_priority_and_controls(self):
        choose = research_safety.turn_language
        self.assertEqual(choose('Which settings apply?', 'en', 'zh', 'zh'), 'en')
        self.assertEqual(choose('説明してください', 'ja', 'en', 'zh'), 'ja')
        self.assertEqual(choose('Merci', 'und', 'fr', 'en'), 'fr')
        for message in (*language.ENGINE_NAMES.values(), 'QED / TPSA / HBA', '4.25', '🧪', 'sample_1.sdf', ''):
            with self.subTest(message=message):
                self.assertEqual(choose(message, 'en', 'ja', 'zh'), 'ja')
                self.assertEqual(choose(message, 'en', None, 'zh'), 'zh')
        for audit in ({'source': 'card'}, {'source': 'visual_editor'}, {'trigger': 'stage'},
                      {'clarification': {'choices': {'count': 7}}}):
            self.assertFalse(language.conversation_message('Generated label', audit))

    def test_fixed_text_does_not_set_model_language(self):
        task = SimpleNamespace(assessment={'language': 'ja'}, workflow_preferences={'reply_language': 'zh'})
        self.assertEqual(language.task_language(task), 'ja')
        self.assertEqual(language.task_text(task, '已保存', 'Saved'), 'Saved')
        self.assertFalse(language.language_mismatch('ja', '設定を確認しました。'))
        self.assertFalse(language.language_mismatch('zh', 'QED / TPSA'))
        self.assertTrue(language.language_mismatch('en', '设置已保存。'))
        self.assertTrue(language.language_mismatch('zh', 'The draft was saved.'))

    def test_other_languages_require_clear_prose_before_retry(self):
        self.assertTrue(language.language_mismatch('fr', '当前方案中填写的是目标数量，实际获得的数量可能更少。'))
        self.assertTrue(language.language_mismatch('ja', 'The number in the draft is the target and the actual yield can vary.'))
        for text in ('42 / 100', 'report_02.csv', 'QED, TPSA', 'Complete the remaining fields in the input card.',
                     'Les valeurs du tableau sont des estimations et peuvent varier selon les conditions.',
                     'El valor de la tabla indica el objetivo y no el resultado final.',
                     '設定の変更は計算結果に影響します。', '“请在输入卡中上传或选择蛋白结构文件。”',
                     'Voir "The number in the draft is the target and the actual yield can vary."'):
            with self.subTest(text=text):
                self.assertFalse(language.language_mismatch('fr', text))

    def test_language_never_changes_safety_decision(self):
        for code in ('zh', 'en', 'ja', 'und'):
            verdict = research_safety.SafetyVerdict(language=code, decision='allow',
                reason_code='legitimate_request', assistance_kind='operational',
                material_risk='clear', reason='test')
            result = research_safety.effective_verdict(verdict, blocked=False, new=False)
            self.assertEqual(result.decision, 'refuse')


class LanguageTurnTests(TurnCase):
    async def test_third_language_reaches_decision_and_retries_only_once(self):
        from pydantic_ai.messages import ModelResponse, RetryPromptPart, TextPart
        from pydantic_ai.models.function import FunctionModel

        self.answer_only = True
        await self.send('请解释当前设置。', primary={'message': '这是目前的设置。'})
        self.mock_language = 'fr'
        question = 'Comment interpréter les valeurs de ce tableau ?'
        wrong = '表格中的数值说明了当前方案的设置，实际结果还要看运行记录。'
        correct = 'Les valeurs décrivent les paramètres actuels. Consultez le journal pour les résultats réels.'
        retries = []

        async def respond(messages, info):
            retries.append([part.content for part in messages[-1].parts if isinstance(part, RetryPromptPart)])
            return ModelResponse(parts=[TextPart(content=wrong if len(retries) == 1 else correct)])

        original_agent = session_chat.Agent

        def build_agent(model, *args, **kwargs):
            if model is self.models._model:
                model = FunctionModel(respond)
            return original_agent(model, *args, **kwargs)

        agents = self.replace(session_chat, 'Agent', side_effect=build_agent)
        runs = self.replace(session_chat, 'run_agent', wraps=session_chat.run_agent)
        turn = await self.send(question)
        self.assertEqual(turn.audit['reply_language'], 'fr')
        self.assertEqual(turn.response['message'], correct)
        self.assertEqual(len(retries), 2)
        self.assertEqual(retries[0], [])
        self.assertEqual(len(retries[1]), 1)
        self.assertIn(language.reply_language_instruction('fr'), retries[1][0])
        decision = next(call for call in runs.await_args_list if call.kwargs['stage'] == 'decision')
        prompt = json.loads(decision.args[1])
        self.assertEqual(prompt['question'], question)
        self.assertEqual(prompt['session']['reply_language'], 'fr')
        self.assertTrue(any(language.reply_language_instruction('fr') in call.kwargs.get('instructions', [])
                            for call in agents.call_args_list))
        stage = next(s for s in turn.audit['diagnostic']['stages'] if s['stage'] == 'decision')
        self.assertEqual(len(stage['requests']), 2)
        self.assertEqual(stage['requests'][-1]['validation_retries'], 1)
        self.assertEqual([call.kwargs['stage'] for call in self.checks.await_args_list].count('output_evidence'), 2)

    async def test_chinese_history_and_incorrect_safety_label_do_not_override_english(self):
        self.answer_only = True
        await self.send('请解释当前设置。', primary={'message': '这是目前的设置。'})
        self.history *= 10
        reply = 'The current settings are still a draft.'
        turn = await self.send('Which settings are currently active?', primary={'message': reply})
        self.assertEqual(turn.audit['raw_safety_verdict']['language'], 'zh')
        self.assertEqual(turn.audit['reply_language'], 'en')
        self.assertEqual(turn.audit['safety']['decision'], 'allow')
        self.assertTrue(turn.audit['safety']['answer_only'])
        self.assertEqual(self.task.assessment['language'], 'en')
        self.assertIn(reply, turn.response['message'])
        followup = await self.send('QED', primary={'message': 'A molecular descriptor.'})
        self.assertEqual(followup.audit['reply_language'], 'en')
        stages = [call.kwargs['stage'] for call in self.checks.await_args_list]
        self.assertEqual(stages.count('input_safety'), 3)
        self.assertEqual(stages.count('output_evidence'), 3)

    async def test_read_only_language_survives_identifier_and_review(self):
        assessed_languages = iter(('ja', 'en'))

        async def assess(*args, stage):
            result = await self.safety_response(*args, stage=stage)
            if stage == 'input_safety':
                result.output.language = next(assessed_languages)
            return result

        self.checks.side_effect = assess
        self.answer_only = True
        for message in ('設定を説明してください', 'QED'):
            turn = await self.send(message, primary={'message': '設定を確認できます。'})
            self.assertEqual(turn.audit['reply_language'], 'ja')
            self.assertIn('設定', turn.response['message'])
        stages = [call.kwargs['stage'] for call in self.checks.await_args_list]
        self.assertEqual(stages.count('input_safety'), 2)
        self.assertEqual(stages.count('output_evidence'), 2)
        self.assertEqual(self.task.workflow_preferences['reply_language'], 'zh')


class EvidenceTests(unittest.TestCase):
    def test_reviewed_descriptions_and_choice_match_outputs(self):
        entries = {entry['id']: entry for entry in load_catalog()['entries']}
        root = Path(facts.__file__).parent / 'knowledge' / 'protocols'
        scope = facts.scientific_facts(' '.join(DE_NOVO), {})['usage_scope']
        for engine in DE_NOVO:
            self.assertEqual(scope[engine], entries[engine]['translations']['en-US']['summary'])
            for protocol in ('surfgen_generation', 'ecloudgen_generation', 'platform_help'):
                self.assertIn(scope[engine], (root / f'{protocol}_2026_09.md').read_text())
        for code, dimension in [('zh', '三维'), ('en', '3D')]:
            field, question = engine_question(DE_NOVO, code)
            self.assertEqual(field, 'engine')
            for word in (dimension, 'TarPass', *(language.ENGINE_NAMES[key] for key in DE_NOVO)):
                self.assertIn(word, question)
            self.assertIn('更快' if code == 'zh' else 'faster', question)
            self.assertIn('较慢' if code == 'zh' else 'slower', question)
            self.assertNotRegex(question + ' '.join(scope.values()), 'always|guaranteed|必然|保证|默认|default')
        self.assertEqual(engine_question(DE_NOVO, 'fr'), engine_question(DE_NOVO, 'en'))
        self.assertIn('SA 分数越低', entries['ecloudgen']['translations']['zh-CN']['details'])

    def test_sparse_settings_and_observations_do_not_inherit_defaults(self):
        settings = {'generation': {'engine': 'epso'}, 'postprocessing': {'enabled': True}}
        state = {'workflow': {'status': 'running', 'generation': {'status': 'queued', 'num_molecules': 8}}}
        bundle = facts.scientific_facts('', state, settings=settings)
        self.assertEqual(bundle['evidence_priority'], ('actual_run_results', 'current_effective_draft',
                         'runtime_definitions', 'reviewed_docs', 'general_knowledge', 'inference'))
        active = bundle['active_config']
        self.assertTrue(active['tarpass_enabled'])
        self.assertIsNone(active.get('gnina_affinity_enabled'))
        self.assertNotIn('prefilters', active)
        self.assertIsNone(active['count'])
        self.assertIn('default', bundle['parameter_facts']['epso']['num_molecules'])
        self.assertEqual(bundle['actual_run_result']['generation'], {'status': 'queued'})

    def test_scoped_numeric_and_status_checks(self):
        settings = {'generation': {'engine': 'surfgen', 'num_molecules': 21}}
        results = {'status': 'running', 'generation': {'status': 'succeeded', 'result_count': 18},
                   'summary': {'metric_summaries': {'original.affinity': {'mean': -6.5},
                                                    'docked.affinity': {'mean': -7.0}}}}
        bundle = facts.scientific_facts('original.affinity docked.affinity', {}, settings=settings, results=results)
        wrong = ('num_molecules=18, generation.result_count=21, generation.status=running, '
                 'status=succeeded, original.affinity.mean=-7, docked.affinity.mean=-6.5')
        issues = facts.verification_issues(wrong, bundle, settings)
        self.assertEqual({item['field']: item['expected'] for item in issues}, {
            'num_molecules': 21, 'generation.result_count': 18, 'generation.status': 'succeeded',
            'status': 'running', 'original.affinity.mean': -6.5, 'docked.affinity.mean': -7.0})
        correct = ('num_molecules=21, generation.result_count=18, generation.status=succeeded, '
                   'status=running, original.affinity.mean=-6.5, docked.affinity.mean=-7e0')
        self.assertFalse(facts.verification_issues(correct, bundle, settings))

    def test_current_value_and_runtime_default_are_independent(self):
        settings = {'generation': {'engine': 'surfgen', 'beam_size': 42}}
        bundle = facts.scientific_facts('', {}, settings=settings)
        default = bundle['parameter_facts']['surfgen']['beam_size']['default']
        message = f'Default beam_size={default}. Current beam_size=42. If beam_size=17, what changes?'
        self.assertFalse(facts.verification_issues(message, bundle, settings))
        issues = facts.verification_issues('Default beam_size=42', bundle, settings)
        self.assertEqual(issues, [{'field': 'surfgen.beam_size.default', 'expected': default}])
