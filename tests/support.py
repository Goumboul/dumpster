import subprocess
import sys
import time
import uuid
from pathlib import Path

IMAGE: str = "postgres:19"
MAIN: Path = Path(__file__).resolve().parent.parent / "main.py"
CONTAINER_PREFIX: str = "dumpcheck-"
READY_TIMEOUT_SECONDS: int = 60


def docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True)


def run_checker(*args: str, offline: bool = False) -> subprocess.CompletedProcess[str]:
    env = {"PATH": ""} if offline else None
    return subprocess.run(
        [sys.executable, str(MAIN), *args],
        capture_output=True, text=True, check=False, env=env,
    )


def remove_container(name: str) -> None:
    subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True, check=False)


def listed_containers() -> list[str]:
    result = docker("ps", "-a", "--filter", f"name={CONTAINER_PREFIX}", "--format", "{{.Names}}")
    return result.stdout.split()


def tool_containers() -> list[str]:
    return [name for name in listed_containers() if not name.startswith(f"{CONTAINER_PREFIX}test-")]


def assert_no_containers_left() -> None:
    leftover = listed_containers()
    if leftover:
        raise AssertionError(f"containers left behind: {', '.join(leftover)}")


class SourceServer:
    def __init__(self, directory: Path) -> None:
        self.name: str = f"{CONTAINER_PREFIX}test-{uuid.uuid4().hex[:12]}"
        self.directory: Path = directory
        self.count: int = 0

    def start(self) -> None:
        docker(
            "run", "-d", "--name", self.name, "--network", "none",
            "-e", "POSTGRES_HOST_AUTH_METHOD=trust", IMAGE,
        )
        deadline = time.monotonic() + READY_TIMEOUT_SECONDS
        while subprocess.run(
            ["docker", "exec", self.name, "pg_isready", "-h", "127.0.0.1"],
            capture_output=True, check=False,
        ).returncode != 0:
            if time.monotonic() >= deadline:
                raise RuntimeError("the source PostgreSQL container does not respond")
            time.sleep(1)

    def make_dump(self, sql: str) -> Path:
        self.count += 1
        database = f"case{self.count}"
        docker("exec", self.name, "createdb", "-U", "postgres", database)
        if sql:
            docker(
                "exec", self.name, "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1",
                "-U", "postgres", "-d", database, "-c", sql,
            )
        content = subprocess.run(
            ["docker", "exec", self.name, "pg_dump", "-Fc", "-U", "postgres", database],
            capture_output=True, check=True,
        ).stdout
        path = self.directory / f"{database}.dump"
        path.write_bytes(content)
        return path


def orders_sql(column_type: str, value: str) -> str:
    return (
        f"CREATE TABLE public.orders (id int, created_at {column_type}); "
        f"INSERT INTO public.orders SELECT g, {value} FROM generate_series(1, 1000) g;"
    )
