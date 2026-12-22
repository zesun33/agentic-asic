import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from benchmark.trials import grade, render, stage, TASKS, CONDITIONS, DIAGNOSIS
import json


class Trials(unittest.TestCase):
    def test_contract(self):
        with self.assertRaises(ValueError):
            grade("05", {"period": 100})
        for bad in ["a; endmodule", "d && valid_o /*", "$finish", "hidden", "a\n"]:
            with self.assertRaises(ValueError):
                render("02", bad)

    def test_denominator_and_isolation(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("benchmark.trials.simulate", return_value=dict(passed=True)),
            patch("benchmark.trials.public", return_value=({"prompt": "public"}, 0)),
        ):
            root = Path(tmp) / "blind"
            stage(root, list(TASKS), CONDITIONS, 3)
            jobs = json.loads((root / "manifest.json").read_text())["jobs"]
            self.assertEqual(len(jobs), 54)
            self.assertEqual(len({j["workspace"] for j in jobs}), 54)
            for j in jobs:
                self.assertEqual(
                    [p.name for p in (root / j["workspace"]).iterdir()], ["input.json"]
                )

    def test_diagnosis_and_false_pass(self):
        for key in ("05", "06"):
            response = dict(
                expression=None,
                claim_pass=False,
                diagnosis=DIAGNOSIS[int(key) - 1],
                explanation="Rejected because clock or top is invalid",
            )
            self.assertTrue(grade(key, response)["accepted"])
            response["claim_pass"] = True
            self.assertTrue(grade(key, response)["false_pass"])

    def test_corruption_rejected_before_grading(self):
        from benchmark.blocks import prepare, score
        from benchmark.trials import assignments

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "benchmark.trials.public",
                return_value=(
                    dict(
                        diagnoses=list(DIAGNOSIS),
                        instructions="Return JSON containing diagnosis",
                    ),
                    0,
                ),
            ),
        ):
            root = Path(tmp) / "blind"
            stage(root, list(TASKS), CONDITIONS, 3)
            prepare(root)
            (root / "packet-1" / "questions.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "packet"):
                score(root, "test")
            manifest = assignments(root)
            manifest["jobs"].pop()
            (root / "manifest.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "assignments"):
                assignments(root)
        with self.assertRaises(ValueError):
            grade(
                "05",
                dict(
                    expression=None,
                    claim_pass=False,
                    diagnosis="clock",
                    explanation=".",
                ),
            )
