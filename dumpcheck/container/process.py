import subprocess

from dumpcheck.errors import CheckError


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
