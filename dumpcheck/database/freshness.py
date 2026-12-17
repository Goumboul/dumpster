from dataclasses import dataclass

from dumpcheck.database.query import psql, quote_identifier, quote_literal
from dumpcheck.errors import CheckError

DATE_OID: int = 1082
TIMESTAMP_OID: int = 1114
TIMESTAMPTZ_OID: int = 1184
FUTURE_TOLERANCE_HOURS: dict[int, float] = {
    DATE_OID: 14.0,
    TIMESTAMP_OID: 14.0,
    TIMESTAMPTZ_OID: 5 / 60,
}
UTC_NOW_WITHOUT_ZONE: str = "(now() AT TIME ZONE 'UTC')"


@dataclass(frozen=True)
class FreshnessRule:
    schema: str
    table: str
    column: str
    max_age_hours: float

    @property
    def spec(self) -> str:
        return f"{self.schema}.{self.table}.{self.column}"


def parse_freshness_rule(spec: str, max_age_hours: float) -> FreshnessRule:
    parts = spec.split(".")
    if len(parts) != 3 or not all(parts):
        raise CheckError(
            "--fresh expects schema.table.column, for example public.orders.created_at"
        )
    schema, table, column = parts
    return FreshnessRule(schema, table, column, max_age_hours)


def read_column_type(name: str, rule: FreshnessRule) -> tuple[int, str]:
    sql = (
        "SELECT format_type(a.atttypid, a.atttypmod), a.atttypid "
        "FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        "LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid "
        f"AND a.attname = {quote_literal(rule.column)} AND a.attnum > 0 AND NOT a.attisdropped "
        f"WHERE n.nspname = {quote_literal(rule.schema)} "
        f"AND c.relname = {quote_literal(rule.table)}"
    )
    row = psql(name, sql).strip("\n")
    if not row:
        raise CheckError(f"table not found: {rule.schema}.{rule.table}")
    type_name, oid_text = row.split("\t")
    if not oid_text:
        raise CheckError(f"column not found: {rule.spec}")
    oid = int(oid_text)
    if oid not in FUTURE_TOLERANCE_HOURS:
        raise CheckError(f"column {rule.spec} is not a date or timestamp (type: {type_name})")
    return oid, type_name


def read_newest_age_hours(name: str, rule: FreshnessRule, oid: int) -> float | None:
    now = "now()" if oid == TIMESTAMPTZ_OID else UTC_NOW_WITHOUT_ZONE
    column = quote_identifier(rule.column)
    sql = (
        f"SELECT EXTRACT(EPOCH FROM ({now} - max({column}))) / 3600 "
        f"FROM {quote_identifier(rule.schema)}.{quote_identifier(rule.table)}"
    )
    age_text = psql(name, sql).strip("\n")
    return float(age_text) if age_text else None


def check_freshness(name: str, rule: FreshnessRule) -> float:
    oid, _ = read_column_type(name, rule)
    age = read_newest_age_hours(name, rule, oid)
    if age is None:
        raise CheckError(f"invalid restore: no non-NULL value in {rule.spec}")
    if age < -FUTURE_TOLERANCE_HOURS[oid]:
        raise CheckError(f"newest value in {rule.spec} is {-age:.1f} h in the future")
    age = max(age, 0.0)
    if age > rule.max_age_hours:
        raise CheckError(
            f"backup too old: newest value in {rule.spec} is {age:.1f} h old, "
            f"limit is {rule.max_age_hours:g} h"
        )
    return age
