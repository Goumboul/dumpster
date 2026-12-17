import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import FrameType

IMAGE: str = "postgres:19"
DATABASE: str = "restored"
READY_TIMEOUT_SECONDS: int = 60
READY_POLL_SECONDS: float = 1.0
CONTAINER_DUMP_PATH: str = "/tmp/backup.dump"
SYSTEM_SCHEMA_FILTER: str = (
    "n.nspname NOT IN ('pg_catalog', 'information_schema') "
    "AND n.nspname NOT LIKE 'pg_toast%'"
)


class CheckError(Exception):
    pass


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


def make_container_name() -> str:
    return f"dumpcheck-{uuid.uuid4().hex[:12]}"


def run(args: list[str], new_session: bool = False) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args, capture_output=True, text=True, check=False, start_new_session=new_session
        )
    except FileNotFoundError:
        raise CheckError(f"commande introuvable : {args[0]} (Docker doit être installé)") from None


def run_checked(args: list[str], failure: str) -> str:
    result = run(args)
    if result.returncode != 0:
        raise CheckError(f"{failure}\n{result.stderr.strip()}")
    return result.stdout


def start_container(name: str) -> None:
    run_checked(
        [
            "docker", "run", "-d", "--name", name, "--network", "none",
            "-e", f"POSTGRES_DB={DATABASE}",
            "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
            IMAGE,
        ],
        "impossible de démarrer le conteneur PostgreSQL",
    )


def wait_for_postgres(name: str) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1"]).returncode != 0:
        if time.monotonic() >= deadline:
            raise CheckError(f"PostgreSQL ne répond pas après {READY_TIMEOUT_SECONDS} s")
        time.sleep(READY_POLL_SECONDS)


def copy_dump(name: str, dump: Path) -> None:
    run_checked(
        ["docker", "cp", str(dump.resolve()), f"{name}:{CONTAINER_DUMP_PATH}"],
        "copie du fichier dans le conteneur impossible",
    )


def restore_dump(name: str) -> None:
    run_checked(
        [
            "docker", "exec", name, "pg_restore",
            "--no-owner", "--no-privileges", "--exit-on-error",
            "-U", "postgres", "-d", DATABASE, CONTAINER_DUMP_PATH,
        ],
        "pg_restore a échoué. Cause possible : fichier illisible ou pas au format custom. "
        "Erreur d'origine :",
    )


def quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def psql(name: str, sql: str) -> str:
    return run_checked(
        [
            "docker", "exec", name, "psql",
            "-X", "-A", "-t", "-F", "\t", "-v", "ON_ERROR_STOP=1",
            "-U", "postgres", "-d", DATABASE, "-c", sql,
        ],
        "lecture de la base restaurée impossible",
    )


def list_tables(name: str) -> list[tuple[str, str]]:
    sql = (
        "SELECT n.nspname, c.relname FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        f"WHERE c.relkind = 'r' AND {SYSTEM_SCHEMA_FILTER} ORDER BY 1, 2"
    )
    tables: list[tuple[str, str]] = []
    for line in psql(name, sql).splitlines():
        schema, table = line.split("\t", 1)
        tables.append((schema, table))
    return tables


def count_rows(name: str, schema: str, table: str) -> int:
    sql = f"SELECT count(*) FROM ONLY {quote_identifier(schema)}.{quote_identifier(table)}"
    return int(psql(name, sql).strip())


def verify_restore(tables: list[tuple[str, str]], total_rows: int) -> None:
    if not tables:
        raise CheckError("restauration invalide : aucune table hors schémas système")
    if total_rows == 0:
        raise CheckError("restauration invalide : aucune ligne dans les tables")


def remove_container(name: str) -> None:
    result = run(["docker", "rm", "-f", "-v", name], new_session=True)
    if result.returncode != 0 and "No such container" not in result.stderr:
        print(
            f"Attention : le conteneur {name} n'a pas pu être supprimé, "
            "à supprimer à la main (docker rm -f -v). Erreur d'origine :\n"
            f"{result.stderr.strip()}",
            file=sys.stderr,
        )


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


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
