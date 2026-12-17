import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from dumpcheck.cli import parse_args
from tests.support import (
    SourceServer,
    assert_no_containers_left,
    orders_sql,
    remove_container,
    run_checker,
    tool_containers,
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


PARTITIONED_SQL: str = (
    "CREATE TABLE public.events (id int, created_at timestamptz) PARTITION BY RANGE (created_at); "
    "CREATE TABLE public.events_2026 PARTITION OF public.events "
    "FOR VALUES FROM ('2000-01-01') TO ('2100-01-01'); "
    "INSERT INTO public.events SELECT g, now() FROM generate_series(1, 2) g;"
)


FRESH: list[str] = ["--fresh", "public.orders.created_at", "--max-age-hours", "24"]


class CheckerTests(unittest.TestCase):
    def assertPasses(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("OK:"), result.stdout)

    def assertFails(self, result: subprocess.CompletedProcess[str], message: str) -> None:
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(message, result.stderr)

    def test_good_dump_passes(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        result = run_checker(str(dump))
        self.assertPasses(result)
        self.assertIn("OK: 1 table(s), 1000 row(s)", result.stdout)

    def test_truncated_dump_fails(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        content = dump.read_bytes()
        truncated = SOURCE.directory / "truncated.dump"
        truncated.write_bytes(content[: len(content) // 2])
        self.assertFails(run_checker(str(truncated)), "pg_restore failed")

    def test_dump_without_table_fails(self) -> None:
        dump = SOURCE.make_dump("")
        self.assertFails(run_checker(str(dump)), "no table outside system schemas")

    def test_dump_without_row_fails(self) -> None:
        dump = SOURCE.make_dump("CREATE TABLE public.orders (id int);")
        self.assertFails(run_checker(str(dump)), "no row in the tables")

    def test_missing_file_fails(self) -> None:
        missing = SOURCE.directory / "absent.dump"
        self.assertFails(run_checker(str(missing)), "file not found")

    def test_colon_in_file_name_passes(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        colon = SOURCE.directory / "back:up.dump"
        colon.write_bytes(dump.read_bytes())
        self.assertPasses(run_checker(str(colon)))

    def test_partitioned_table_passes_freshness(self) -> None:
        dump = SOURCE.make_dump(PARTITIONED_SQL)
        result = run_checker(
            str(dump), "--fresh", "public.events.created_at", "--max-age-hours", "24"
        )
        self.assertPasses(result)
        self.assertIn("OK: 1 table(s), 2 row(s)", result.stdout)
        self.assertIn("Freshness:", result.stdout)

    def test_recent_data_passes_freshness(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        result = run_checker(str(dump), *FRESH)
        self.assertPasses(result)
        self.assertIn("Freshness: newest value is 0.0 h old (limit 24 h)", result.stdout)

    def test_old_data_fails_freshness(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now() - interval '48 hours'"))
        result = run_checker(str(dump), *FRESH)
        self.assertFails(result, "backup too old")

    def test_future_data_fails_freshness(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now() + interval '2 hours'"))
        result = run_checker(str(dump), *FRESH)
        self.assertFails(result, "in the future")

    def test_missing_column_fails_freshness(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        result = run_checker(
            str(dump), "--fresh", "public.orders.updated_at", "--max-age-hours", "24"
        )
        self.assertFails(result, "column not found: public.orders.updated_at")

    def test_missing_table_fails_freshness(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        result = run_checker(
            str(dump), "--fresh", "public.invoices.created_at", "--max-age-hours", "24"
        )
        self.assertFails(result, "table not found: public.invoices")

    def test_timestamp_with_precision_passes_freshness(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamp(3)", "(now() AT TIME ZONE 'UTC')"))
        result = run_checker(str(dump), *FRESH)
        self.assertPasses(result)

    def test_text_column_fails_freshness(self) -> None:
        dump = SOURCE.make_dump(orders_sql("text", "'2026-01-01'"))
        result = run_checker(str(dump), *FRESH)
        self.assertFails(result, "is not a date or timestamp (type: text)")

    def test_only_null_column_fails_freshness(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "NULL"))
        result = run_checker(str(dump), *FRESH)
        self.assertFails(result, "no non-NULL value in public.orders.created_at")

    def test_naive_timestamp_one_hour_ahead_passes_freshness(self) -> None:
        dump = SOURCE.make_dump(
            orders_sql("timestamp", "(now() AT TIME ZONE 'UTC') + interval '1 hour'")
        )
        result = run_checker(str(dump), *FRESH)
        self.assertPasses(result)
        self.assertIn("newest value is 0.0 h old", result.stdout)

    def test_default_image_is_postgres_19(self) -> None:
        self.assertEqual(parse_args([str(Path(__file__))]).image, "postgres:19")

    def test_alpine_image_passes(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        self.assertPasses(run_checker(str(dump), "--image", "postgres:19-alpine"))

    def test_missing_image_fails_and_leaves_no_container(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        image = "postgres:does-not-exist-xyz"
        result = run_checker(str(dump), "--image", image)
        self.assertFails(result, "cannot start the PostgreSQL container")
        self.assertIn(image, result.stderr)
        self.assertEqual(tool_containers(), [])

    def test_fresh_without_max_age_fails_before_docker(self) -> None:
        result = run_checker(
            str(Path(__file__)), "--fresh", "public.orders.created_at", offline=True
        )
        self.assertFails(result, "--fresh and --max-age-hours must be used together")

    def test_max_age_without_fresh_fails_before_docker(self) -> None:
        result = run_checker(str(Path(__file__)), "--max-age-hours", "24", offline=True)
        self.assertFails(result, "--fresh and --max-age-hours must be used together")

    def test_column_spec_without_three_parts_fails_before_docker(self) -> None:
        result = run_checker(
            str(Path(__file__)), "--fresh", "public.orders", "--max-age-hours", "24", offline=True,
        )
        self.assertFails(result, "--fresh expects schema.table.column")

    def test_non_positive_max_age_fails_before_docker(self) -> None:
        result = run_checker(
            str(Path(__file__)), "--fresh", "public.orders.created_at", "--max-age-hours", "0",
            offline=True,
        )
        self.assertFails(result, "must be a finite number greater than 0")
