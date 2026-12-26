class CheckError(Exception):
    pass


class CheckFailures(CheckError):
    def __init__(self, failures: list[str]) -> None:
        super().__init__()
        self.failures: list[str] = failures

    def __str__(self) -> str:
        return join_failures(self.failures)


def join_failures(failures: list[str]) -> str:
    if len(failures) == 1:
        return failures[0]
    return f"{len(failures)} checks failed:" + "".join(f"\n  - {failure}" for failure in failures)
