"""Regression coverage for standalone TarPass result actions."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from rdkit import Chem
from rdkit.Chem import rdDepictor

from backend.routers.postprocessing import OptimizationInput
from backend.services import optimization_drafts as drafts
from backend.services import result_exports
from backend.services.workflows import WorkflowError


class TarPassInputTest(unittest.TestCase):
    def setUp(self):
        self.query = OptimizationInput(
            result_id=uuid4(), molecule_id="one", engine="delete",
            pose="docked", source_index=0, version="1:2",
        )
        self.job = SimpleNamespace(id=uuid4())
        self.task = SimpleNamespace(output_payload={"docked_sdf": "poses.sdf"})
        self.expected = Chem.MolFromSmiles("CCO")

    def select(self, value, **changes):
        query = self.query.model_copy(update=changes)
        index = {"names": {"one": [0, 2], "two": [1]}, "version": (1, 2)}
        with (patch.object(drafts, "resolve_job_artifact", return_value="poses.sdf"),
              patch.object(drafts, "structure_index", return_value=index),
              patch.object(drafts, "read_record", return_value="record") as read,
              patch.object(drafts, "molecule", return_value=value)):
            result = drafts._selected_tarpass_pose(self.job, self.task, query, self.expected)
            if query.engine == "delete":
                read.assert_called_once_with("poses.sdf", query.source_index)
            else:
                read.assert_not_called()
            return result

    def test_zero_and_explicit_conformer_indices(self):
        pose = Chem.Mol(self.expected)
        pose.AddConformer(Chem.Conformer(pose.GetNumAtoms()))
        for index in [0, 2]:
            self.assertIs(self.select(pose, source_index=index), pose)

    def test_wrong_name_or_file_version_is_rejected_even_with_identical_smiles(self):
        pose = Chem.Mol(self.expected)
        pose.AddConformer(Chem.Conformer(pose.GetNumAtoms()))
        for fields in [dict(source_index=1), dict(version="1:1"), dict(molecule_id="two")]:
            with self.assertRaisesRegex(WorkflowError, "changed"):
                self.select(pose, **fields)

    def test_delete_needs_verified_3d_and_matching_connectivity(self):
        planar = Chem.Mol(self.expected)
        rdDepictor.Compute2DCoords(planar)
        wrong = Chem.MolFromSmiles("COC")
        wrong.AddConformer(Chem.Conformer(wrong.GetNumAtoms()))
        for value in [None, planar, wrong]:
            with self.assertRaises(WorkflowError):
                self.select(value)
        for fields in [dict(source_index=None), dict(pose=None), dict(version=None)]:
            with self.assertRaises(WorkflowError):
                self.select(None, **fields)

    def test_docking_protonation_does_not_change_record_identity(self):
        neutral = Chem.MolFromSmiles("CN")
        charged = Chem.MolFromSmiles("C[NH3+]")
        self.assertEqual(drafts._element_graph(neutral), drafts._element_graph(charged))
        self.assertEqual(Chem.GetFormalCharge(charged), 1)

    def test_epso_never_reads_or_accepts_a_pose(self):
        self.assertIsNone(self.select(None, engine="epso", pose=None, source_index=None, version=None))
        with self.assertRaises(WorkflowError):
            self.select(None, engine="epso")

    def test_preview_and_export_skip_missing_and_ambiguous_records(self):
        rows = [{"molecule_id": x} for x in ("one", "two", "missing")]
        with (patch.object(result_exports, "resolve_job_artifact", return_value="poses.sdf"),
              patch.object(result_exports, "structure_index", return_value={"names": {"one": [0, 2], "two": [1]}})):
            self.assertEqual(result_exports.sdf_records(self.job, self.task, rows, "docked")[1], [1])
            self.assertEqual(result_exports.sdf_records(self.job, self.task, rows, "original")[1], [])
            response = result_exports.export_rows(self.job, self.task, rows, format="sdf")
            self.assertEqual(response.headers["X-Exported-Count"], "1")
            self.assertEqual(response.headers["X-Skipped-Count"], "2")
