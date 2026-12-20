import argparse
import math
import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import NoReturn

from dumpcheck.config import IMAGE
from dumpcheck.container.lifecycle import (
    copy_dump,
    make_container_name,
    remove_container,
    start_container,
    wait_for_postgres,
)
from dumpcheck.database.freshness import FreshnessRule, check_freshness, parse_freshness_rule
from dumpcheck.database.query import count_rows, list_partitions, list_tables
from dumpcheck.database.restore import restore_dump
from dumpcheck.database.verify import verify_restore
from dumpcheck.errors import CheckError, join_failures
from dumpcheck.table_rules import TableRule, check_table_rules, load_table_rules


@dataclass(frozen=True)
class Options:
    dump: Path
    freshness: FreshnessRule | None
    image: str
    table_rules: tuple[TableRule, ...]
    max_restore_seconds: float | None


class CheckParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise CheckError(message)


def exit_on_termination(signum: int, frame: FrameType | None) -> None:
    raise SystemExit(1)


def ignore_termination_signals() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)


def positive_number(text: str) -> float:
    try:
        number = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expects a number, got {text!r}") from None
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError(f"must be a finite number greater than 0, got {text}")
    return number


def build_parser() -> CheckParser:
    parser = CheckParser(description="Check that a PostgreSQL dump restores with data in it.")
    parser.add_argument("dump", type=Path, metavar="file.dump")
    parser.add_argument("--fresh", metavar="schema.table.column")
    parser.add_argument("--max-age-hours", type=positive_number, metavar="N")
    parser.add_argument("--image", default=IMAGE, metavar="IMAGE")
    parser.add_argument("--config", type=Path, metavar="FILE")
    parser.add_argument("--max-restore-seconds", type=positive_number, metavar="N")
    return parser


def parse_args(argv: list[str]) -> Options:
    args = build_parser().parse_args(argv)
    if (args.fresh is None) != (args.max_age_hours is None):
        raise CheckError("--fresh and --max-age-hours must be used together")
    freshness = None
    if args.fresh is not None:
        freshness = parse_freshness_rule(args.fresh, args.max_age_hours)
    table_rules = load_table_rules(args.config) if args.config is not None else ()
    return Options(args.dump, freshness, args.image, table_rules, args.max_restore_seconds)


def check_dump_exists(dump: Path) -> None:
    if not dump.is_file():
        raise CheckError(f"file not found: {dump}")


def check_restore_time(seconds: float, limit: float | None) -> str | None:
    if limit is None or seconds <= limit:
        return None
    return f"restore too slow: {seconds:.1f} s (limit {limit:g} s)"


def report_error(error: CheckError, restore_seconds: float | None = None) -> int:
    if restore_seconds is not None:
        print(f"Restore: {restore_seconds:.1f} s", file=sys.stderr)
    print(f"Error: {error}", file=sys.stderr)
    return 1


def report_success(
    tables: int, rows: int, restore_seconds: float, rule: FreshnessRule | None, age: float | None
) -> None:
    print(f"OK: {tables} table(s), {rows} row(s)")
    print(f"Restore: {restore_seconds:.1f} s")
    if rule is not None and age is not None:
        print(f"Freshness: newest value is {age:.1f} h old (limit {rule.max_age_hours:g} h)")


def main(argv: list[str]) -> int:
    signal.signal(signal.SIGTERM, exit_on_termination)
    try:
        options = parse_args(argv)
        check_dump_exists(options.dump)
    except CheckError as error:
        return report_error(error)
    name = make_container_name()
    restore_seconds: float | None = None
    try:
        start_container(name, options.image)
        wait_for_postgres(name)
        copy_dump(name, options.dump)
        restore_seconds = restore_dump(name)
        tables = list_tables(name)
        counts = {(schema, table): count_rows(name, schema, table) for schema, table in tables}
        total_rows = sum(counts.values())
        verify_restore(tables, total_rows)
        partitions = list_partitions(name) if options.table_rules else {}
        failures = check_table_rules(counts, partitions, options.table_rules)
        slow = check_restore_time(restore_seconds, options.max_restore_seconds)
        if slow is not None:
            failures.insert(0, slow)
        age = None
        if options.freshness is not None:
            try:
                age = check_freshness(name, options.freshness)
            except CheckError as error:
                failures.append(str(error))
        if failures:
            raise CheckError(join_failures(failures))
        report_success(len(tables), total_rows, restore_seconds, options.freshness, age)
        return 0
    except CheckError as error:
        return report_error(error, restore_seconds)
    except KeyboardInterrupt:
        print("Error: interrupted", file=sys.stderr)
        return 1
    finally:
        ignore_termination_signals()
        remove_container(name)
