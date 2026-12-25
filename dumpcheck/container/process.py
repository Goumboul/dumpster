import subprocess

from dumpcheck.errors import CheckError


def run(
    args: list[str], new_session: bool = False, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args, input=stdin, capture_output=True, text=True, check=False,
            start_new_session=new_session,
        )
    except FileNotFoundError:
        raise CheckError(f"command not found: {args[0]} (Docker must be installed)") from None


def run_checked(args: list[str], failure: str, stdin: str | None = None) -> str:
    result = run(args, stdin=stdin)
    if result.returncode != 0:
        raise CheckError(f"{failure}\n{result.stderr.strip()}")
    return result.stdout
