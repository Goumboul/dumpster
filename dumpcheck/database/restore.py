import time

from dumpcheck.config import CONTAINER_DUMP_PATH, DATABASE
from dumpcheck.container.process import run_checked


def restore_dump(name: str) -> float:
    started = time.monotonic()
    run_checked(
        [
            "docker", "exec", name, "pg_restore",
            "--no-owner", "--no-privileges", "--exit-on-error",
            "-U", "postgres", "-d", DATABASE, CONTAINER_DUMP_PATH,
        ],
        "pg_restore failed. Possible cause: unreadable file or not in custom format. "
        "Original error:",
    )
    return time.monotonic() - started
