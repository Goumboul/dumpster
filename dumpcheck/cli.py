import argparse
import json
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
from dumpcheck.errors import CheckError, CheckFailures
from dumpcheck.table_rules import TableRule, check_table_rules, load_table_rules


@dataclass(frozen=True)
class Options:
    dump: Path
    freshness: FreshnessRule | None
    image: str
    table_rules: tuple[TableRule, ...]
    max_restore_seconds: float | None
    json_output: bool


@dataclass
class Outcome:
    tables: int | None = None
    rows: int | None = None
    restore_seconds: float | None = None
    freshness_hours: float | None = None


class Terminated(SystemExit):
    pass


class CheckParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise CheckError(message)


def exit_on_termination(signum: int, frame: FrameType | None) -> None:
    raise Terminated(1)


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
    parser.add_argument("--json", action="store_true", dest="json_output")
    return parser


def parse_args(argv: list[str]) -> Options:
    args = build_parser().parse_args(argv)
    if (args.fresh is None) != (args.max_age_hours is None):
        raise CheckError("--fresh and --max-age-hours must be used together")
    freshness = None
    if args.fresh is not None:
        freshness = parse_freshness_rule(args.fresh, args.max_age_hours)
    table_rules = load_table_rules(args.config) if args.config is not None else ()
    return Options(
        args.dump, freshness, args.image, table_rules, args.max_restore_seconds, args.json_output
    )


def mentions_json(argv: list[str]) -> bool:
    return any(len(arg) > 2 and arg.startswith("--") and "--json".startswith(arg) for arg in argv)


def check_dump_exists(dump: Path) -> None:
    if not dump.is_file():
        raise CheckError(f"file not found: {dump}")


def check_restore_time(seconds: float, limit: float | None) -> str | None:
    if limit is None or seconds <= limit:
        return None
    return f"restore too slow: {seconds:.1f} s (limit {limit:g} s)"


def rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


def report_json(ok: bool, failures: list[str], outcome: Outcome) -> None:
    payload = {
        "ok": ok,
        "tables": outcome.tables,
        "rows": outcome.rows,
        "restore_seconds": rounded(outcome.restore_seconds),
        "freshness_hours": rounded(outcome.freshness_hours),
        "failures": failures,
    }
    print(json.dumps(payload))


def report_error(error: CheckError, outcome: Outcome, json_output: bool) -> int:
    if json_output:
        failures = error.failures if isinstance(error, CheckFailures) else [str(error)]
        report_json(False, failures, outcome)
        return 1
    if outcome.restore_seconds is not None:
        print(f"Restore: {outcome.restore_seconds:.1f} s", file=sys.stderr)
    print(f"Error: {error}", file=sys.stderr)
    return 1


def report_interrupted(outcome: Outcome, json_output: bool) -> int:
    if json_output:
        report_json(False, ["interrupted"], outcome)
    else:
        print("Error: interrupted", file=sys.stderr)
    return 1


def report_terminated(outcome: Outcome, json_output: bool) -> int:
    if json_output:
        report_json(False, ["terminated"], outcome)
    return 1


def report_success(outcome: Outcome, rule: FreshnessRule | None, json_output: bool) -> None:
    if json_output:
        report_json(True, [], outcome)
        return
    print(f"OK: {outcome.tables} table(s), {outcome.rows} row(s)")
    print(f"Restore: {outcome.restore_seconds:.1f} s")
    if rule is not None and outcome.freshness_hours is not None:
        print(
            f"Freshness: newest value is {outcome.freshness_hours:.1f} h old "
            f"(limit {rule.max_age_hours:g} h)"
        )


def collect_failures(
    name: str,
    options: Options,
    counts: dict[tuple[str, str], int],
    restore_seconds: float,
    outcome: Outcome,
) -> list[str]:
    partitions = list_partitions(name) if options.table_rules else {}
    failures = check_table_rules(counts, partitions, options.table_rules)
    slow = check_restore_time(restore_seconds, options.max_restore_seconds)
    if slow is not None:
        failures.insert(0, slow)
    if options.freshness is not None:
        try:
            outcome.freshness_hours = check_freshness(name, options.freshness)
        except CheckError as error:
            failures.append(str(error))
    return failures


def run_container_check(name: str, options: Options, outcome: Outcome) -> None:
    start_container(name, options.image)
    wait_for_postgres(name)
    copy_dump(name, options.dump)
    restore_seconds = restore_dump(name)
    outcome.restore_seconds = restore_seconds
    tables = list_tables(name)
    counts = count_rows(name, tables)
    total_rows = sum(counts.values())
    outcome.tables = len(tables)
    outcome.rows = total_rows
    verify_restore(tables, total_rows)
    failures = collect_failures(name, options, counts, restore_seconds, outcome)
    if failures:
        raise CheckFailures(failures)


def check_container(options: Options, outcome: Outcome) -> int:
    name = make_container_name()
    try:
        run_container_check(name, options, outcome)
        report_success(outcome, options.freshness, options.json_output)
        return 0
    except CheckError as error:
        return report_error(error, outcome, options.json_output)
    except KeyboardInterrupt:
        return report_interrupted(outcome, options.json_output)
    except Terminated:
        return report_terminated(outcome, options.json_output)
    finally:
        ignore_termination_signals()
        remove_container(name)


def main(argv: list[str]) -> int:
    signal.signal(signal.SIGTERM, exit_on_termination)
    outcome = Outcome()
    json_output = mentions_json(argv)
    try:
        options = parse_args(argv)
        json_output = options.json_output
        check_dump_exists(options.dump)
    except CheckError as error:
        return report_error(error, outcome, json_output)
    except KeyboardInterrupt:
        return report_interrupted(outcome, json_output)
    except Terminated:
        return report_terminated(outcome, json_output)
    return check_container(options, outcome)


def run() -> int:
    return main(sys.argv[1:])
