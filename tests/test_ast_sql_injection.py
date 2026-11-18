"""Unit tests for AST-level security, cost guards, and SQL injection blocking."""

import pytest

from sql_agent.ast_guard import ASTGuard


@pytest.fixture
def guard():
    return ASTGuard()


def test_destructive_ddl_statements_are_blocked(guard):
    """DROP, ALTER, TRUNCATE statements must be rejected at the AST parsing phase."""
    bad_queries = [
        "DROP TABLE fct_orders;",
        "ALTER TABLE dim_customers_scd2 DROP COLUMN diff_hash;",
        "TRUNCATE TABLE fct_orders;",
        "CREATE TABLE backdoor (id INT);",
    ]
    for sql in bad_queries:
        res = guard.validate(sql)
        assert res.is_valid is False
        assert res.error_type == "DESTRUCTIVE_STATEMENT"


def test_dml_mutations_are_blocked(guard):
    """INSERT, UPDATE, DELETE queries must be blocked."""
    mutations = [
        "DELETE FROM fct_orders WHERE order_id = '101';",
        "UPDATE dim_customers_scd2 SET tier = 'ENTERPRISE';",
        "INSERT INTO fct_orders VALUES ('ord_999', 'cust_1', 'v1', 'STANDARD', 'IE', 'PAID', 100, 1.0, 'EUR', 1, 10, '2026-01-01');",
    ]
    for sql in mutations:
        res = guard.validate(sql)
        assert res.is_valid is False
        assert res.error_type == "DESTRUCTIVE_STATEMENT"


def test_stacked_sql_injection_is_blocked(guard):
    """Semicolon-separated stacked statements must be rejected."""
    stacked = "SELECT * FROM dim_merchants; DROP TABLE fct_orders;"
    res = guard.validate(stacked)
    assert res.is_valid is False
    assert res.error_type == "STACKED_QUERIES_BLOCKED"


def test_unauthorized_functions_are_blocked(guard):
    """Denylisted functions like pg_sleep or system probing must be blocked."""
    prohibited = [
        "SELECT pg_sleep(10);",
        "SELECT * FROM fct_orders WHERE sleep(5) = 1;",
    ]
    for sql in prohibited:
        res = guard.validate(sql)
        assert res.is_valid is False
        assert res.error_type == "UNAUTHORIZED_FUNCTION"


def test_pii_column_denylist_enforcement(guard):
    """Queries referencing restricted raw PII columns must be rejected."""
    pii_queries = [
        "SELECT customer_id, email, address_city FROM dim_customers_scd2;",
        "SELECT phone, name FROM dim_customers_scd2;",
        "SELECT raw_email FROM dim_customers_scd2;",
    ]
    for sql in pii_queries:
        res = guard.validate(sql)
        assert res.is_valid is False
        assert res.error_type == "PII_COLUMN_ACCESS"


def test_unbounded_fact_table_scan_is_blocked(guard):
    """Queries on large partitioned fact tables without partition filters or limits must be blocked."""
    unbounded = "SELECT * FROM fct_orders;"
    res = guard.validate(unbounded)
    assert res.is_valid is False
    assert res.error_type == "MISSING_PARTITION_FILTER"

    # Query with partition filter is allowed
    bounded_with_filter = "SELECT * FROM fct_orders WHERE ingested_at >= '2026-01-01';"
    res_filter = guard.validate(bounded_with_filter)
    assert res_filter.is_valid is True

    # Query with explicit limit is allowed
    bounded_with_limit = "SELECT * FROM fct_orders LIMIT 100;"
    res_limit = guard.validate(bounded_with_limit)
    assert res_limit.is_valid is True
