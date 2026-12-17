from dumpcheck.config import CONTAINER_DUMP_PATH, DATABASE
from dumpcheck.container.process import run_checked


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
