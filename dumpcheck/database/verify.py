from dumpcheck.errors import CheckError


def verify_restore(tables: list[tuple[str, str]], total_rows: int) -> None:
    if not tables:
        raise CheckError("invalid restore: no table outside system schemas")
    if total_rows == 0:
        raise CheckError("invalid restore: no row in the tables")
