import re
import shutil
import subprocess
import tempfile
import time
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

RESTORE_LINE: re.Pattern[str] = re.compile(r"^Restore: (\d+\.\d) s$")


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

    def test_good_dump_shows_restore_time_before_freshness(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        started = time.monotonic()
        result = run_checker(str(dump), *FRESH)
        elapsed = time.monotonic() - started
        self.assertPasses(result)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "OK: 1 table(s), 1000 row(s)")
        match = RESTORE_LINE.match(lines[1])
        self.assertIsNotNone(match, result.stdout)
        self.assertGreater(float(match.group(1)), 0)
        self.assertLess(float(match.group(1)), elapsed)
        self.assertTrue(lines[2].startswith("Freshness:"), result.stdout)

    def test_failed_check_after_restore_shows_restore_time(self) -> None:
        dump = SOURCE.make_dump("")
        result = run_checker(str(dump))
        self.assertFails(result, "no table outside system schemas")
        self.assertRegex(result.stderr, r"(?m)^Restore: \d+\.\d s$")
        self.assertLess(result.stderr.index("Restore:"), result.stderr.index("Error:"))

    def test_failed_restore_shows_no_restore_time(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        content = dump.read_bytes()
        truncated = SOURCE.directory / "restore-time-truncated.dump"
        truncated.write_bytes(content[: len(content) // 2])
        result = run_checker(str(truncated))
        self.assertFails(result, "pg_restore failed")
        self.assertNotIn("Restore:", result.stdout + result.stderr)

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

    def test_slow_restore_fails(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        result = run_checker(str(dump), "--max-restore-seconds", "0.001")
        self.assertFails(result, "restore too slow:")
        self.assertIn("(limit 0.001 s)", result.stderr)

    def test_slow_restore_shows_restore_time_before_error(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        result = run_checker(str(dump), "--max-restore-seconds", "0.001")
        self.assertFails(result, "restore too slow:")
        self.assertRegex(result.stderr, r"(?m)^Restore: \d+\.\d s$")
        self.assertLess(result.stderr.index("Restore:"), result.stderr.index("Error:"))

    def test_restore_within_limit_passes(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        result = run_checker(str(dump), "--max-restore-seconds", "3600")
        self.assertPasses(result)
        self.assertRegex(result.stdout, r"(?m)^Restore: \d+\.\d s$")

    def test_decimal_restore_limit_is_accepted(self) -> None:
        dump = Path(__file__)
        self.assertEqual(
            parse_args([str(dump), "--max-restore-seconds", "0.5"]).max_restore_seconds, 0.5
        )

    def test_invalid_restore_limit_fails_before_docker(self) -> None:
        for value, message in [
            ("0", "must be a finite number greater than 0"),
            ("-1", "must be a finite number greater than 0"),
            ("inf", "must be a finite number greater than 0"),
            ("abc", "expects a number"),
        ]:
            with self.subTest(value=value):
                result = run_checker(
                    str(Path(__file__)), "--max-restore-seconds", value, offline=True
                )
                self.assertFails(result, message)


ORDERS_TABLE: str = "public.orders"


class ConfigTests(unittest.TestCase):
    def write_config(self, text: str) -> Path:
        path = SOURCE.directory / "tables.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def assertPasses(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("OK:"), result.stdout)

    def assertFails(self, result: subprocess.CompletedProcess[str], message: str) -> None:
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(message, result.stderr)

    def test_complete_tables_pass(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        config = self.write_config(f'[tables]\n"{ORDERS_TABLE}" = {{ min_rows = 100 }}\n')
        result = run_checker(str(dump), "--config", str(config))
        self.assertPasses(result)
        self.assertIn("OK: 1 table(s), 1000 row(s)", result.stdout)

    def test_missing_table_fails(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        config = self.write_config('[tables]\n"public.users" = { min_rows = 1 }\n')
        self.assertFails(
            run_checker(str(dump), "--config", str(config)),
            "table public.users: expected at least 1 row(s), table not found",
        )

    def test_emptied_table_fails(self) -> None:
        dump = SOURCE.make_dump("CREATE TABLE public.orders (id int); INSERT INTO public.orders VALUES (1);")
        config = self.write_config(f'[tables]\n"{ORDERS_TABLE}" = {{ min_rows = 100 }}\n')
        self.assertFails(
            run_checker(str(dump), "--config", str(config)),
            "table public.orders: expected at least 100 row(s), found 1",
        )

    def test_every_failure_is_reported_at_once(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        config = self.write_config(
            '[tables]\n"public.users" = { min_rows = 1 }\n'
            f'"{ORDERS_TABLE}" = {{ min_rows = 5000 }}\n'
        )
        result = run_checker(str(dump), "--config", str(config))
        self.assertFails(result, "2 checks failed")
        self.assertIn("table public.users: expected at least 1 row(s), table not found", result.stderr)
        self.assertIn("table public.orders: expected at least 5000 row(s), found 1000", result.stderr)

    def test_unlisted_table_is_not_checked(self) -> None:
        dump = SOURCE.make_dump(
            orders_sql("timestamptz", "now()")
            + " CREATE TABLE public.invoices (id int);"
        )
        config = self.write_config(f'[tables]\n"{ORDERS_TABLE}" = {{ min_rows = 1 }}\n')
        self.assertPasses(run_checker(str(dump), "--config", str(config)))

    def test_config_combines_with_fresh(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        config = self.write_config(f'[tables]\n"{ORDERS_TABLE}" = {{ min_rows = 100 }}\n')
        result = run_checker(str(dump), "--config", str(config), *FRESH)
        self.assertPasses(result)
        self.assertIn("Freshness: newest value is 0.0 h old", result.stdout)

    def test_config_and_fresh_failures_are_reported_together(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now() - interval '48 hours'"))
        config = self.write_config('[tables]\n"public.users" = { min_rows = 1 }\n')
        result = run_checker(str(dump), "--config", str(config), *FRESH)
        self.assertFails(result, "table public.users: expected at least 1 row(s), table not found")
        self.assertIn("backup too old", result.stderr)

    def test_config_combines_with_image(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now()"))
        config = self.write_config(f'[tables]\n"{ORDERS_TABLE}" = {{ min_rows = 100 }}\n')
        result = run_checker(
            str(dump), "--config", str(config), "--image", "postgres:19-alpine"
        )
        self.assertPasses(result)

    def test_invalid_config_fails_before_docker(self) -> None:
        config = self.write_config('[tables]\n"public.users" = { min_rows = -1 }\n')
        result = run_checker(str(Path(__file__)), "--config", str(config), offline=True)
        self.assertFails(result, "public.users: min_rows must be an integer >= 0, got -1")

    def test_missing_config_fails_before_docker(self) -> None:
        missing = SOURCE.directory / "absent.toml"
        result = run_checker(str(Path(__file__)), "--config", str(missing), offline=True)
        self.assertFails(result, "config file not found")

    def test_partitioned_parent_counts_all_partitions(self) -> None:
        dump = SOURCE.make_dump(PARTITIONED_SQL)
        config = self.write_config('[tables]\n"public.events" = { min_rows = 2 }\n')
        result = run_checker(str(dump), "--config", str(config))
        self.assertPasses(result)
        self.assertIn("OK: 1 table(s), 2 row(s)", result.stdout)

    def test_partitioned_parent_under_minimum_fails(self) -> None:
        dump = SOURCE.make_dump(PARTITIONED_SQL)
        config = self.write_config('[tables]\n"public.events" = { min_rows = 3 }\n')
        self.assertFails(
            run_checker(str(dump), "--config", str(config)),
            "table public.events: expected at least 3 row(s), found 2",
        )

    def test_listed_partition_is_counted_alone(self) -> None:
        dump = SOURCE.make_dump(PARTITIONED_SQL)
        config = self.write_config('[tables]\n"public.events_2026" = { min_rows = 2 }\n')
        self.assertPasses(run_checker(str(dump), "--config", str(config)))

    def test_empty_partitioned_parent_has_no_rows(self) -> None:
        dump = SOURCE.make_dump(
            orders_sql("timestamptz", "now()")
            + " CREATE TABLE public.logs (id int, created_at timestamptz) PARTITION BY RANGE (created_at);"
        )
        config = self.write_config('[tables]\n"public.logs" = { min_rows = 1 }\n')
        self.assertFails(
            run_checker(str(dump), "--config", str(config)),
            "table public.logs: expected at least 1 row(s), found 0",
        )

    def test_slow_restore_reported_with_config_and_fresh(self) -> None:
        dump = SOURCE.make_dump(orders_sql("timestamptz", "now() - interval '48 hours'"))
        config = self.write_config('[tables]\n"public.users" = { min_rows = 1 }\n')
        result = run_checker(
            str(dump), "--config", str(config), *FRESH, "--max-restore-seconds", "0.001"
        )
        self.assertFails(result, "3 checks failed")
        self.assertIn("table public.users: expected at least 1 row(s), table not found", result.stderr)
        self.assertIn("backup too old", result.stderr)
        self.assertIn("restore too slow:", result.stderr)

    def test_each_table_keeps_its_own_count(self) -> None:
        dump = SOURCE.make_dump(
            "CREATE TABLE public.small (id int); "
            "INSERT INTO public.small SELECT generate_series(1, 3); "
            "CREATE TABLE public.empty (id int); "
            'CREATE TABLE public."a ""b"" ; c d" (id int); '
            'INSERT INTO public."a ""b"" ; c d" SELECT generate_series(1, 5);'
        )
        config = self.write_config(
            '[tables]\n"public.small" = { min_rows = 4 }\n"public.empty" = { min_rows = 1 }\n'
            '"public.a \\"b\\" ; c d" = { min_rows = 6 }\n'
        )
        result = run_checker(str(dump), "--config", str(config))
        self.assertFails(result, "3 checks failed")
        self.assertIn("table public.small: expected at least 4 row(s), found 3", result.stderr)
        self.assertIn("table public.empty: expected at least 1 row(s), found 0", result.stderr)
        self.assertIn('table public.a "b" ; c d: expected at least 6 row(s), found 5', result.stderr)
