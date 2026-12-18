"""Validate the public snapshot independently of guest sessions and job storage."""
import csv
import hashlib
import io
import json
import unittest

from fastapi import HTTPException
from backend.routers.postprocessing import ResultQuery
from rdkit import Chem
from rdkit.Chem.MolStandardize import rdMolStandardize

from backend.routers import examples


class WorkedExamples(unittest.IsolatedAsyncioTestCase):
    def test_frozen_inputs_and_lineage(self):
        data = examples.snapshot()
        self.assertNotRegex(json.dumps(data), r"/app/|/home/|[a-f0-9]{8}-[a-f0-9]{4}-|owner_user_id|session_id")
        self.assertEqual(set(examples.manifest()["files"]), {"pdb", "sdf"})
        self.assertEqual(hashlib.sha256(data["protein"].encode()).hexdigest(), data["manifest"]["receptor_sha256"])
        first, second = data["runs"]["delete-1"], data["runs"]["delete-2"]
        seed = Chem.MolFromMolBlock(first["records"]["original"][0]["sdf"])
        ref = Chem.MolFromMolBlock(second["reference"])
        self.assertEqual(Chem.MolToSmiles(seed), Chem.MolToSmiles(ref))
        self.assertLess(abs(seed.GetConformer().GetPositions() - ref.GetConformer().GetPositions()).max(), 1e-4)

    async def test_pose_and_export_mapping(self):
        uncharger = rdMolStandardize.Uncharger()
        for run, bundle in examples.snapshot()["runs"].items():
            query = ResultQuery(sort_by="qed")
            rows = examples.results(run, query)["rows"]
            self.assertEqual(len(rows), 2)
            response = examples.export(run, query)
            content = b"".join([chunk async for chunk in response.body_iterator])
            exported = list(csv.DictReader(io.StringIO(content.decode())))
            self.assertEqual([r["smiles"] for r in exported], [r["smiles"] for r in rows])
            counts = examples.counts(run, query)
            for pose, records in bundle["records"].items():
                sdf = examples.export(run, ResultQuery(sort_by="qed", format="sdf", pose=pose)).body.decode()
                self.assertEqual(counts[pose], len(records))
                self.assertEqual(sdf.count("$$$$"), len(records))
                coordinates = set()
                for row, block in zip(rows, sdf.split("$$$$\n")[:-1]):
                    mol = Chem.MolFromMolBlock(block)
                    self.assertTrue(mol.GetConformer().Is3D())
                    self.assertEqual(mol.GetProp("_Name"), row["molecule_id"])
                    expected = Chem.MolFromSmiles(row["smiles"])
                    if run == "ecloudgen":
                        self.assertNotEqual(Chem.GetFormalCharge(mol), Chem.GetFormalCharge(expected))
                        expected, mol = uncharger.uncharge(expected), uncharger.uncharge(mol)
                    self.assertEqual(Chem.MolToSmiles(mol), Chem.MolToSmiles(expected))
                    coordinates.add(tuple(sorted(map(tuple, mol.GetConformer().GetPositions()))))
                    self.assertEqual(examples.diagram(run, row["molecule_id"], pose)["status"], "succeeded")
                self.assertEqual(len(coordinates), len(records))

    def test_filtered_cluster_and_read_only_boundary(self):
        before = json.dumps(examples.snapshot(), sort_keys=True)
        query = {"filters": [{"metric": "qed", "op": "gt", "value": 0.61}], "clustering": {"representatives_only": True}}
        result = examples.results("delete-1", ResultQuery(**query))
        self.assertEqual([r["molecule_id"] for r in result["rows"]], ["m00000000"])
        self.assertEqual(examples.counts("delete-1", ResultQuery(**query)), {"csv": 1, "original": 1, "docked": 1})
        for route in examples.router.routes:
            if "interactions-2d" in route.path:
                self.assertEqual(route.methods, {"GET"})
        with self.assertRaises(HTTPException):
            examples.seed("delete-1", "m00000001", "original", 0)
        self.assertEqual(json.dumps(examples.snapshot(), sort_keys=True), before)
