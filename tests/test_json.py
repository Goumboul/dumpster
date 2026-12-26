import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.support import (
    SourceServer,
    assert_no_containers_left,
    orders_sql,
    remove_container,
    run_checker,
)

SOURCE: SourceServer


def setUpModule() -> None:
    global SOURCE
    directory = Path(tempfile.mkdtemp(prefix=".dumpcheck-tests-", dir=Path.home()))
    unittest.addModuleCleanup(shutil.rmtree, directory, True)
    server = SourceServer(directory)
    unittest.addModuleCleanup(assert_no_containers_left)
    unittest.addModuleCleanup(remove_container, server.name)
    server.start()
    SOURCE = server


FRESH: list[str] = ["--fresh", "public.orders.created_at", "--max-age-hours", "24"]

REPORT_KEYS: set[str] = {"ok", "tables", "rows", "restore_seconds", "freshness_hours", "failures"}


class JsonOutputTests(unittest.TestCase):
    def run_json(
        self, *args: str, offline: bool = False
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, object]]:
        result = run_checker(*args, "--json", offline=offline)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertEqual(set(report), REPORT_KEYS)
        return result, report

    def test_valid_dump_reports_success(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        result, report = self.run_json(str(dump))
        self.assertEqual(result.returncode, 0)
        self.assertIs(report["ok"], True)
        self.assertEqual(report["tables"], 1)
        self.assertEqual(report["rows"], 1000)
        self.assertIsInstance(report["restore_seconds"], float)
        self.assertGreater(report["restore_seconds"], 0)
        self.assertIsNone(report["freshness_hours"])
        self.assertEqual(report["failures"], [])

    def test_corrupted_dump_reports_failure(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        content = dump.read_bytes()
        truncated = SOURCE.directory / "json-truncated.dump"
        truncated.write_bytes(content[: len(content) // 2])
        result, report = self.run_json(str(truncated))
        self.assertEqual(result.returncode, 1)
        self.assertIs(report["ok"], False)
        self.assertEqual(len(report["failures"]), 1)
        self.assertIn("pg_restore failed", report["failures"][0])
        self.assertIsNone(report["tables"])
        self.assertIsNone(report["rows"])
        self.assertIsNone(report["restore_seconds"])

    def test_missing_file_reports_failure(self) -> None:
        missing = SOURCE.directory / "json-absent.dump"
        result, report = self.run_json(str(missing), offline=True)
        self.assertEqual(result.returncode, 1)
        self.assertIs(report["ok"], False)
        self.assertEqual(report["failures"], [f"file not found: {missing}"])
        self.assertIsNone(report["tables"])
        self.assertIsNone(report["restore_seconds"])

    def test_invalid_arguments_report_failure(self) -> None:
        dump = str(Path(__file__))
        cases = {
            "fresh without max age": [dump, "--fresh", "public.orders.created_at"],
            "non-positive max age": [
                dump, "--fresh", "public.orders.created_at", "--max-age-hours", "0"
            ],
            "missing dump": [],
        }
        for label, args in cases.items():
            with self.subTest(label=label):
                result, report = self.run_json(*args, offline=True)
                self.assertEqual(result.returncode, 1)
                self.assertIs(report["ok"], False)
                self.assertEqual(len(report["failures"]), 1)
                self.assertIsNone(report["rows"])

    def test_abbreviated_json_flag_is_honored(self) -> None:
        missing = SOURCE.directory / "json-abbreviated.dump"
        result = run_checker(str(missing), "--js", offline=True)
        self.assertEqual(result.returncode, 1)
        report = json.loads(result.stdout)
        self.assertEqual(set(report), REPORT_KEYS)
        self.assertIs(report["ok"], False)

    def test_several_failures_are_listed_separately(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now() - interval '48 hours'"))
        config = SOURCE.directory / "json-tables.toml"
        config.write_text('[tables]\n"public.users" = { min_rows = 1 }\n', encoding="utf-8")
        result, report = self.run_json(
            str(dump), "--config", str(config), *FRESH, "--max-restore-seconds", "0.001"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIs(report["ok"], False)
        self.assertEqual(report["tables"], 1)
        self.assertEqual(report["rows"], 1000)
        self.assertIsInstance(report["restore_seconds"], float)
        failures = report["failures"]
        self.assertEqual(len(failures), 3)
        self.assertTrue(failures[0].startswith("restore too slow:"), failures)
        self.assertEqual(
            failures[1], "table public.users: expected at least 1 row(s), table not found"
        )
        self.assertTrue(failures[2].startswith("backup too old:"), failures)
