class CheckError(Exception):
    pass


def join_failures(failures: list[str]) -> str:
    if len(failures) == 1:
        return failures[0]
    return f"{len(failures)} checks failed:" + "".join(f"\n  - {failure}" for failure in failures)
