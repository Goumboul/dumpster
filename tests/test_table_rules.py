import shutil
import tempfile
import unittest
from pathlib import Path

from dumpcheck.errors import CheckError
from dumpcheck.table_rules import TableRule, check_table_rules, load_table_rules


class LoadTableRulesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix=".dumpcheck-rules-"))
        self.addCleanup(shutil.rmtree, self.directory, True)

    def write(self, text: str) -> Path:
        path = self.directory / "tables.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def assertRejected(self, text: str, message: str) -> None:
        with self.assertRaises(CheckError) as context:
            load_table_rules(self.write(text))
        self.assertIn(message, str(context.exception))

    def test_valid_file_gives_rules(self) -> None:
        rules = load_table_rules(
            self.write('[tables]\n"public.users" = { min_rows = 1 }\n'
                       '"public.orders" = { min_rows = 100 }\n')
        )
        self.assertEqual(
            rules,
            (
                TableRule("public", "users", 1),
                TableRule("public", "orders", 100),
            ),
        )

    def test_zero_min_rows_is_accepted(self) -> None:
        rules = load_table_rules(self.write('[tables]\n"public.log" = { min_rows = 0 }\n'))
        self.assertEqual(rules, (TableRule("public", "log", 0),))

    def test_missing_file_is_rejected(self) -> None:
        missing = self.directory / "absent.toml"
        with self.assertRaises(CheckError) as context:
            load_table_rules(missing)
        self.assertIn("config file not found", str(context.exception))

    def test_invalid_toml_is_rejected(self) -> None:
        self.assertRejected("[tables", "invalid config file")

    def test_missing_tables_section_is_rejected(self) -> None:
        self.assertRejected("", "non-empty [tables] section")

    def test_empty_tables_section_is_rejected(self) -> None:
        self.assertRejected("[tables]\n", "non-empty [tables] section")

    def test_name_without_schema_is_rejected(self) -> None:
        self.assertRejected(
            '[tables]\n"users" = { min_rows = 1 }\n', "table name must be schema.table"
        )

    def test_missing_min_rows_is_rejected(self) -> None:
        self.assertRejected('[tables]\n"public.users" = {}\n', "public.users: min_rows is required")

    def test_negative_min_rows_is_rejected(self) -> None:
        self.assertRejected(
            '[tables]\n"public.users" = { min_rows = -1 }\n',
            "public.users: min_rows must be an integer >= 0, got -1",
        )

    def test_non_integer_min_rows_is_rejected(self) -> None:
        for value in ('"1"', "1.5", "true"):
            with self.subTest(value=value):
                self.assertRejected(
                    f'[tables]\n"public.users" = {{ min_rows = {value} }}\n',
                    "public.users: min_rows must be an integer >= 0",
                )

    def test_unknown_key_is_rejected(self) -> None:
        self.assertRejected(
            '[tables]\n"public.users" = { min_row = 1 }\n',
            "public.users: unknown key min_row",
        )


class CheckTableRulesTests(unittest.TestCase):
    def test_all_tables_ok_gives_no_problem(self) -> None:
        counts = {("public", "users"): 1, ("public", "orders"): 100}
        rules = (TableRule("public", "users", 1), TableRule("public", "orders", 100))
        self.assertEqual(check_table_rules(counts, {}, rules), [])

    def test_missing_table_is_reported(self) -> None:
        problems = check_table_rules({}, {}, (TableRule("public", "users", 1),))
        self.assertEqual(
            problems,
            ["table public.users: expected at least 1 row(s), table not found"],
        )

    def test_table_under_minimum_is_reported(self) -> None:
        counts = {("public", "orders"): 3}
        problems = check_table_rules(counts, {}, (TableRule("public", "orders", 100),))
        self.assertEqual(
            problems,
            ["table public.orders: expected at least 100 row(s), found 3"],
        )

    def test_every_problem_is_reported(self) -> None:
        counts = {("public", "orders"): 3}
        rules = (
            TableRule("public", "users", 1),
            TableRule("public", "orders", 100),
        )
        self.assertEqual(len(check_table_rules(counts, {}, rules)), 2)

    def test_zero_min_rows_only_requires_existence(self) -> None:
        counts = {("public", "log"): 0}
        self.assertEqual(check_table_rules(counts, {}, (TableRule("public", "log", 0),)), [])

    def test_unlisted_table_is_not_checked(self) -> None:
        counts = {("public", "users"): 1, ("public", "invoices"): 0}
        self.assertEqual(
            check_table_rules(counts, {}, (TableRule("public", "users", 1),)), []
        )

    def test_partitioned_parent_sums_its_partitions(self) -> None:
        counts = {("public", "events_2026"): 1, ("public", "events_2027"): 1}
        partitions = {
            ("public", "events"): [("public", "events_2026"), ("public", "events_2027")]
        }
        rules = (TableRule("public", "events", 2),)
        self.assertEqual(check_table_rules(counts, partitions, rules), [])

    def test_partitioned_parent_under_minimum_is_reported(self) -> None:
        counts = {("public", "events_2026"): 1, ("public", "events_2027"): 1}
        partitions = {
            ("public", "events"): [("public", "events_2026"), ("public", "events_2027")]
        }
        problems = check_table_rules(counts, partitions, (TableRule("public", "events", 3),))
        self.assertEqual(
            problems,
            ["table public.events: expected at least 3 row(s), found 2"],
        )

    def test_partitioned_parent_without_partitions_has_no_rows(self) -> None:
        partitions = {("public", "logs"): []}
        self.assertEqual(
            check_table_rules({}, partitions, (TableRule("public", "logs", 0),)), []
        )
        self.assertEqual(
            check_table_rules({}, partitions, (TableRule("public", "logs", 1),)),
            ["table public.logs: expected at least 1 row(s), found 0"],
        )


if __name__ == "__main__":
    unittest.main()
