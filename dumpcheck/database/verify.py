from dumpcheck.errors import CheckError


def verify_restore(tables: list[tuple[str, str]], total_rows: int) -> None:
    if not tables:
        raise CheckError("restauration invalide : aucune table hors schémas système")
    if total_rows == 0:
        raise CheckError("restauration invalide : aucune ligne dans les tables")
