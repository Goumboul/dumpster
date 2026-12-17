import sys
import time
import uuid
from pathlib import Path

from dumpcheck.config import (
    CONTAINER_DUMP_PATH,
    DATABASE,
    IMAGE,
    READY_POLL_SECONDS,
    READY_TIMEOUT_SECONDS,
)
from dumpcheck.container.process import run, run_checked
from dumpcheck.errors import CheckError


def make_container_name() -> str:
    return f"dumpcheck-{uuid.uuid4().hex[:12]}"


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


def remove_container(name: str) -> None:
    result = run(["docker", "rm", "-f", "-v", name], new_session=True)
    if result.returncode != 0 and "No such container" not in result.stderr:
        print(
            f"Attention : le conteneur {name} n'a pas pu être supprimé, "
            "à supprimer à la main (docker rm -f -v). Erreur d'origine :\n"
            f"{result.stderr.strip()}",
            file=sys.stderr,
        )
