"""AST-level security, cost, and compliance guardrails using sqlglot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Set

import sqlglot
from sqlglot import exp

# Prohibited statement expressions (DDL / DML modifications)
DISALLOWED_EXPRESSIONS = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Create,
    exp.Command,
    exp.Pragma,
)

# Functions prohibited to prevent side-effects, resource exhaustion, and footprint probing
DISALLOWED_FUNCTIONS = {
    "pg_sleep",
    "sleep",
    "system",
    "benchmark",
    "load_extension",
    "read_file",
    "write_file",
}

# Restricted PII columns under GDPR / India DPDP Act 2023
DEFAULT_PII_DENYLIST: Set[str] = {
    "raw_email",
    "email",
    "raw_phone",
    "phone",
    "ssn",
    "password",
    "password_hash",
    "credit_card",
    "bank_account",
    "national_id",
}

# Large partitioned fact tables requiring WHERE filters on partition keys
PARTITIONED_FACT_TABLES: Set[str] = {
    "fct_orders",
    "raw_customers_cdc",
    "raw_orders_cdc",
}

PARTITION_FILTER_KEYS: Set[str] = {
    "date",
    "valid_from",
    "updated_at",
    "ingested_at",
    "created_at",
    "_cdc_ts_ms",
    "_cdc_lsn",
    "year",
    "month",
    "day",
}


@dataclass
class ASTCheckResult:
    """Outcome of AST-level security validation."""

    is_valid: bool
    error_type: Optional[str] = None
    reason: Optional[str] = None
    tables_referenced: Set[str] = field(default_factory=set)
    columns_referenced: Set[str] = field(default_factory=set)
    sanitized_sql: Optional[str] = None


class ASTGuard:
    """Validates SQL Abstract Syntax Trees against security, compliance, and cost policies."""

    def __init__(
        self,
        dialect: str = "duckdb",
        pii_denylist: Optional[Set[str]] = None,
        fact_tables: Optional[Set[str]] = None,
        partition_keys: Optional[Set[str]] = None,
    ):
        self.dialect = dialect
        self.pii_denylist = {c.lower() for c in (pii_denylist or DEFAULT_PII_DENYLIST)}
        self.fact_tables = {t.lower() for t in (fact_tables or PARTITIONED_FACT_TABLES)}
        self.partition_keys = {k.lower() for k in (partition_keys or PARTITION_FILTER_KEYS)}

    def validate(self, sql: str) -> ASTCheckResult:
        """Parse SQL and enforce AST security, cost, and PII constraints."""
        if not sql or not sql.strip():
            return ASTCheckResult(
                is_valid=False,
                error_type="EMPTY_QUERY",
                reason="Query string is empty.",
            )

        # 1. Parse SQL into AST statements
        try:
            statements = sqlglot.parse(sql, read=self.dialect)
        except Exception as e:
            return ASTCheckResult(
                is_valid=False,
                error_type="SYNTAX_ERROR",
                reason=f"Failed to parse SQL AST: {str(e)}",
            )

        if not statements or statements[0] is None:
            return ASTCheckResult(
                is_valid=False,
                error_type="SYNTAX_ERROR",
                reason="Query produced empty AST.",
            )

        # 2. Reject multi-statement stacked queries (prevents injection like: SELECT 1; DROP TABLE users;)
        if len(statements) > 1:
            return ASTCheckResult(
                is_valid=False,
                error_type="STACKED_QUERIES_BLOCKED",
                reason="Multiple semicolon-separated statements are strictly prohibited.",
            )

        stmt = statements[0]

        # 3. Reject non-read-only statements (DDL/DML check)
        if isinstance(stmt, DISALLOWED_EXPRESSIONS) or any(
            stmt.find(t) for t in DISALLOWED_EXPRESSIONS
        ):
            return ASTCheckResult(
                is_valid=False,
                error_type="DESTRUCTIVE_STATEMENT",
                reason="Query contains prohibited DDL/DML expressions (INSERT, UPDATE, DELETE, DROP, ALTER, CREATE).",
            )

        # 4. Check for disallowed functions (e.g. pg_sleep, sleep)
        for func in stmt.find_all(exp.Anonymous):
            if func.name.lower() in DISALLOWED_FUNCTIONS:
                return ASTCheckResult(
                    is_valid=False,
                    error_type="UNAUTHORIZED_FUNCTION",
                    reason=f"Prohibited function execution: '{func.name}()' is not permitted.",
                )

        # 5. Extract referenced tables and columns
        tables: Set[str] = set()
        for t in stmt.find_all(exp.Table):
            if t.name:
                tables.add(t.name.lower())

        columns: Set[str] = set()
        for c in stmt.find_all(exp.Column):
            if c.name:
                columns.add(c.name.lower())

        # 6. Enforce PII Column Denylist
        pii_violations = columns.intersection(self.pii_denylist)
        if pii_violations:
            return ASTCheckResult(
                is_valid=False,
                error_type="PII_COLUMN_ACCESS",
                reason=f"Query references restricted PII columns: {sorted(list(pii_violations))}. Use pseudonymized hash columns instead.",
                tables_referenced=tables,
                columns_referenced=columns,
            )

        # 7. Enforce Partition Filters on Large Fact Tables
        # If a partitioned fact table is queried without a WHERE clause or partition key filter, reject.
        referenced_fact_tables = tables.intersection(self.fact_tables)
        if referenced_fact_tables:
            where_clause = stmt.find(exp.Where)
            has_limit = stmt.find(exp.Limit) is not None
            has_partition_filter = False

            if where_clause:
                where_cols = {
                    col.name.lower() for col in where_clause.find_all(exp.Column) if col.name
                }
                if where_cols.intersection(self.partition_keys):
                    has_partition_filter = True

            # If no partition filter AND no explicit row limit, block full-table scan
            if not has_partition_filter and not has_limit:
                return ASTCheckResult(
                    is_valid=False,
                    error_type="MISSING_PARTITION_FILTER",
                    reason=(
                        f"Unbounded full-scan on fact tables {sorted(list(referenced_fact_tables))} is prohibited. "
                        f"Add a partition filter on one of {sorted(list(self.partition_keys))} or an explicit LIMIT."
                    ),
                    tables_referenced=tables,
                    columns_referenced=columns,
                )

        # Clean normalized SQL
        normalized = stmt.sql(dialect=self.dialect)

        return ASTCheckResult(
            is_valid=True,
            tables_referenced=tables,
            columns_referenced=columns,
            sanitized_sql=normalized,
        )
