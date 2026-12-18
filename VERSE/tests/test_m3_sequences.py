"""Seeded parameter edits against the in-memory planning functions."""
import unittest
from copy import deepcopy
from itertools import permutations
from random import Random

from backend.agent.count_edit import count_field
from backend.agent.facts import default_count
from backend.agent.plan_state import workflow_parameters
from backend.agent.preparation import research_parameters
from backend.agent.schemas import ECloudGenConfig, EPSOConfig, SurfGenConfig, TarPassConfig
from backend.agent.session_schemas import SemanticIntent


class ParameterSequences(unittest.TestCase):
    def test_generic_choices_survive_method_changes(self):
        seed = 29017
        rng = Random(seed)
        configs = (SurfGenConfig(), ECloudGenConfig(), EPSOConfig())
        defaults = TarPassConfig().model_dump(mode='json')
        for source, target in permutations(configs, 2):
            filters = [{'metric': 'qed', 'op': 'gte', 'value': rng.randint(45, 85) / 100}]
            filter_edits = [
                ({}, filters),
                ({'changes': {'prefilters': []}}, []),
                ({'removed': ['prefilters']}, []),
                ({'reset': ['prefilters']}, defaults['prefilters']),
            ]
            rng.shuffle(filter_edits)
            settings = [
                {},
                {'num_molecules': default_count(source.engine), 'postprocessing_enabled': defaults['enabled']},
                {'num_molecules': rng.randint(2, 49), 'postprocessing_enabled': False},
                {'num_molecules': rng.randint(50, 99), 'postprocessing_enabled': True},
            ]
            for choices, (edit, expected_filters) in zip(settings, filter_edits):
                sequence = [{'changes': choices}, {'changes': {'prefilters': filters}}]
                rng.shuffle(sequence)
                sequence.extend([edit, {'changes': {'engine': target.engine}}])
                with self.subTest(seed=seed, source=source.engine, sequence=sequence):
                    workflow = {'generator': source.engine, 'generation': source.model_dump(mode='json'),
                                'postprocessing': deepcopy(defaults)}
                    requirements = {}
                    for step, operation in enumerate(sequence, 1):
                        state = {'task_plan': {'state': 'awaiting_approval', 'definition': {'workflow': workflow}},
                                 'workflow_preferences': {'research_requirements': requirements}}
                        before = deepcopy(state)
                        intent = SemanticIntent(intent='modify_plan', **operation)
                        generation, requirements = research_parameters(state, intent)
                        workflow = workflow_parameters(workflow, generation, requirements)
                        self.assertEqual(state, before, f'step {step} mutated its input')
                        if step == 2:
                            self.assertEqual(workflow['postprocessing']['prefilters'], filters)

                    # Only explicitly chosen values cross methods, even when equal to the source defaults.
                    expected = {'engine': target.engine}
                    if 'num_molecules' not in choices:
                        self.assertNotIn('num_molecules', requirements)
                        self.assertNotIn('postprocessing_enabled', requirements)
                    else:
                        expected[count_field(target.engine)] = choices['num_molecules']
                        self.assertEqual(requirements['num_molecules'], choices['num_molecules'])
                        self.assertIs(requirements['postprocessing_enabled'], choices['postprocessing_enabled'])
                    self.assertEqual(workflow['generator'], target.engine)
                    self.assertEqual(workflow['generation'], expected)
                    self.assertEqual(workflow['postprocessing']['prefilters'], expected_filters)
                    self.assertIs(workflow['postprocessing']['enabled'], choices.get('postprocessing_enabled', False))
