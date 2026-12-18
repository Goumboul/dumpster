import tomllib
from dataclasses import dataclass
from pathlib import Path

from dumpcheck.errors import CheckError


@dataclass(frozen=True)
class TableRule:
    schema: str
    table: str
    min_rows: int

    @property
    def name(self) -> str:
        return f"{self.schema}.{self.table}"


def load_table_rules(path: Path) -> tuple[TableRule, ...]:
    if not path.is_file():
        raise CheckError(f"config file not found: {path}")
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except tomllib.TOMLDecodeError as error:
        raise CheckError(f"invalid config file {path}: {error}") from None
    tables = data.get("tables")
    if not isinstance(tables, dict) or not tables:
        raise CheckError("config file must have a non-empty [tables] section")
    return tuple(parse_table_rule(name, value) for name, value in tables.items())


def parse_table_rule(name: str, value: object) -> TableRule:
    parts = name.split(".")
    if len(parts) != 2 or not all(parts):
        raise CheckError(f"table name must be schema.table, got {name!r}")
    if not isinstance(value, dict):
        raise CheckError(f"table {name}: expected an entry like {{ min_rows = 1 }}")
    unknown = sorted(set(value) - {"min_rows"})
    if unknown:
        raise CheckError(f"table {name}: unknown key {unknown[0]}")
    if "min_rows" not in value:
        raise CheckError(f"table {name}: min_rows is required")
    min_rows = value["min_rows"]
    if type(min_rows) is not int or min_rows < 0:
        raise CheckError(f"table {name}: min_rows must be an integer >= 0, got {min_rows!r}")
    return TableRule(parts[0], parts[1], min_rows)


def count_rule_rows(
    counts: dict[tuple[str, str], int],
    partitions: dict[tuple[str, str], list[tuple[str, str]]],
    key: tuple[str, str],
) -> int | None:
    if key in partitions:
        return sum(counts.get(leaf, 0) for leaf in partitions[key])
    return counts.get(key)


def check_table_rules(
    counts: dict[tuple[str, str], int],
    partitions: dict[tuple[str, str], list[tuple[str, str]]],
    rules: tuple[TableRule, ...],
) -> list[str]:
    problems: list[str] = []
    for rule in rules:
        found = count_rule_rows(counts, partitions, (rule.schema, rule.table))
        if found is None:
            problems.append(
                f"table {rule.name}: expected at least {rule.min_rows} row(s), table not found"
            )
        elif found < rule.min_rows:
            problems.append(
                f"table {rule.name}: expected at least {rule.min_rows} row(s), found {found}"
            )
    return problems
