import ast
import hashlib
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from patchpilot.cost import plan_cost
from patchpilot.models import Edit, Proposal, RunInput
from patchpilot.repository import apply, snapshot
from patchpilot.sandbox import failed_cases, protected_paths
from patchpilot.verification import decide

ROOT = Path(__file__).resolve().parents[1]


def proposal(path, before, after):
    return Proposal(diagnosis="offset", rationale="one based", edits=[Edit(path=path, before=before, after=after)])


class PatchPolicyTests(unittest.TestCase):
    def test_exact_edit_yields_diff_and_keeps_source_immutable(self):
        source = {"subject.py": "start = page * size\n", "test_subject.py": "assert True\n"}
        candidate, diff = apply(source, proposal("subject.py", "page * size", "(page - 1) * size"))
        self.assertIn("+start = (page - 1) * size", diff)
        self.assertEqual(source["subject.py"], "start = page * size\n")
        self.assertEqual(source["test_subject.py"], candidate["test_subject.py"])

    def test_protects_tests_and_custom_check_runner(self):
        source = {
            "test_subject.py": "assert True\n", "test/acceptance.py": "assert True\n",
            "src/conftest.py": "enabled = True\n", "quality.py": "enabled = True\n",
            ".patchpilot.json": '{"types":["python","-m","quality"]}',
        }
        for path in list(source)[:-1]:
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "protected"):
                apply(source, proposal(path, source[path], "pass\n"), protected_paths(source, None))

    def test_rejects_noop_ambiguous_invalid_and_check_disabling_edits(self):
        source = {"subject.py": "x = 1\ny = 1\n"}
        for before, after in [("1", "2"), ("x = 1", "x = 1"), ("x = 1", "x = ("),
                              ("x = 1", "import pytest\npytest.skip()"),
                              ("x = 1", "x = 2  # type: ignore")]:
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                apply(source, proposal("subject.py", before, after))

    def test_repository_bounds_and_hidden_file_exclusion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / "local"
            repo.mkdir()
            (repo / "subject.py").write_text("x = 1\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET=example", encoding="utf-8")
            self.assertEqual(snapshot(root, "local"), {"subject.py": "x = 1\n"})
            with self.assertRaises(ValueError):
                snapshot(repo, "..")
            (repo / "big.txt").write_bytes(b"." * 128_001)
            with self.assertRaisesRegex(ValueError, "limit"):
                snapshot(root, "local")

    def test_reproduction_rejects_host_shell(self):
        with self.assertRaises(ValueError):
            RunInput(repository="repo", report="wrong behavior", reproduction=["bash", "-c", "exit"])


class VerdictTests(unittest.TestCase):
    baseline = {
        "tests": {"status": "fail"},
        "hidden": {"status": "fail", "failed_cases": ["test_contract::test_independent_contract"]},
    }

    def test_judge_cannot_override_hidden_failure(self):
        candidate = {"checks": {"tests": {"status": "pass"}, "hidden": {"status": "fail"}}}
        self.assertEqual(decide(candidate, self.baseline, True, "approved")[0], "fail")

    def test_pass_needs_an_independent_observed_failure(self):
        candidate = {"checks": {"tests": {"status": "pass"}, "hidden": {"status": "pass"}}}
        self.assertEqual(decide(candidate, self.baseline, True, "approved")[0], "pass")
        unrelated = {"tests": {"status": "pass"}, "hidden": {"status": "fail", "failed_cases": ["another_test"]}}
        self.assertEqual(decide(candidate, unrelated, True, "approved")[0], "inconclusive")
        self.assertEqual(decide(candidate, self.baseline, False, "unsupported")[0], "inconclusive")

    def test_errors_and_existing_failures_have_distinct_status(self):
        for check, expected in [("error", "inconclusive"), ("timeout", "inconclusive"), ("fail", "fail")]:
            candidate = {"checks": {"tests": {"status": check}}}
            self.assertEqual(decide(candidate, self.baseline, True, "approved")[0], expected)

    def test_junit_reports_contain_executed_tests(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "report.xml"
            report.write_text('<testsuite><testcase classname="a" name="b"><failure/></testcase></testsuite>')
            self.assertEqual(failed_cases(report), ["a::b"])
            report.write_text('<testsuite><testcase classname="a" name="b"><skipped/></testcase></testsuite>')
            self.assertIsNone(failed_cases(report))


class FixtureTests(unittest.TestCase):
    def test_fixtures_have_hashed_independent_tests_and_valid_python(self):
        fixtures = ROOT / "fixtures"
        manifest = json.loads((fixtures / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len({entry["id"] for entry in manifest}), len(manifest))
        self.assertGreaterEqual(len(manifest), 20)
        self.assertGreaterEqual(len({entry["category"] for entry in manifest}), 5)
        for entry in manifest:
            with self.subTest(fixture=entry["id"]):
                self.assertTrue(entry["report"].strip())
                repo = fixtures / "repos" / entry["id"]
                hidden = (fixtures / "hidden" / f"{entry['id']}.py").read_bytes()
                self.assertEqual(hashlib.sha256(hidden).hexdigest(), entry["hidden_sha256"])
                tree = ast.parse(hidden)
                self.assertEqual({node.name for node in tree.body if isinstance(node, ast.FunctionDef)}, {
                    "test_independent_contract", "test_preserves_other_behavior",
                })
                for filename in ("subject.py", "test_visible.py"):
                    ast.parse((repo / filename).read_bytes())


class BenchmarkCostTests(unittest.TestCase):
    def test_bound_uses_all_planned_runs_and_more_expensive_token_class(self):
        self.assertEqual(plan_cost(180, 100_000, Decimal("0.75"), Decimal("2"), Decimal("36")), Decimal("36"))
        with self.assertRaisesRegex(ValueError, "exceeds"):
            plan_cost(180, 100_000, Decimal("2"), Decimal("0.75"), Decimal("35.99999"))

    def test_requires_an_explicit_finite_cap_and_valid_prices(self):
        for prices_and_cap in [
            (Decimal("1"), Decimal("2"), None),
            (Decimal("NaN"), Decimal("2"), Decimal("3")),
            (Decimal("1"), Decimal("2"), Decimal("Infinity")),
            (Decimal("-1"), Decimal("2"), Decimal("3")),
            (Decimal("0"), Decimal("0"), Decimal("3")),
            (Decimal("1"), Decimal("2"), Decimal("0")),
        ]:
            with self.subTest(values=prices_and_cap), self.assertRaises(ValueError):
                plan_cost(1, 100_000, *prices_and_cap)


if __name__ == "__main__":
    unittest.main()
