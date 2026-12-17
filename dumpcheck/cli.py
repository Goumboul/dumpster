import signal
import sys
from pathlib import Path
from types import FrameType

from dumpcheck.container.lifecycle import (
    copy_dump,
    make_container_name,
    remove_container,
    start_container,
    wait_for_postgres,
)
from dumpcheck.database.query import count_rows, list_tables
from dumpcheck.database.restore import restore_dump
from dumpcheck.database.verify import verify_restore
from dumpcheck.errors import CheckError


def exit_on_termination(signum: int, frame: FrameType | None) -> None:
    raise SystemExit(1)


def ignore_termination_signals() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)


def parse_args(argv: list[str]) -> Path:
    if len(argv) != 1:
        raise CheckError("usage : python3 main.py <fichier.dump>")
    return Path(argv[0])


def check_dump_exists(dump: Path) -> None:
    if not dump.is_file():
        raise CheckError(f"fichier introuvable : {dump}")


def report_error(error: CheckError) -> int:
    print(f"Erreur : {error}", file=sys.stderr)
    return 1


def main(argv: list[str]) -> int:
    signal.signal(signal.SIGTERM, exit_on_termination)
    try:
        dump = parse_args(argv)
        check_dump_exists(dump)
    except CheckError as error:
        return report_error(error)
    name = make_container_name()
    try:
        start_container(name)
        wait_for_postgres(name)
        copy_dump(name, dump)
        restore_dump(name)
        tables = list_tables(name)
        total_rows = sum(count_rows(name, schema, table) for schema, table in tables)
        verify_restore(tables, total_rows)
        print(f"OK : {len(tables)} table(s), {total_rows} ligne(s)")
        return 0
    except CheckError as error:
        return report_error(error)
    except KeyboardInterrupt:
        print("Erreur : interrompu", file=sys.stderr)
        return 1
    finally:
        ignore_termination_signals()
        remove_container(name)
