"""Unit and integration tests for the self-healing SQL error repair loop."""

import pytest

from sql_agent.ast_guard import ASTGuard
from sql_agent.executor import WarehouseExecutor
from sql_agent.repair_loop import SelfHealingSQLLoop
from sql_agent.schema_retriever import SchemaRetriever


@pytest.fixture
def repair_loop():
    guard = ASTGuard()
    executor = WarehouseExecutor(db_path=":memory:")
    retriever = SchemaRetriever()
    loop = SelfHealingSQLLoop(guard=guard, executor=executor, retriever=retriever, max_attempts=3)
    yield loop
    executor.close()


def test_valid_query_succeeds_on_first_attempt(repair_loop):
    """A clean, syntactically and semantically valid query executes in attempt 1."""
    q = "Show merchant partners and their commission rates"
    sql = "SELECT merchant_id, merchant_name, commission_rate FROM dim_merchants LIMIT 10;"

    res = repair_loop.repair_query(user_question=q, initial_sql=sql)
    assert res.success is True
    assert res.total_attempts == 1
    assert len(res.steps) == 1
    assert res.final_execution.row_count > 0
    assert res.sql_diff is None


def test_heals_table_name_hallucination(repair_loop):
    """Query referencing 'orders' is automatically rewritten to 'fct_orders'."""
    q = "Total revenue from paid orders"
    bad_sql = "SELECT SUM(amount_eur) AS total FROM orders WHERE status = 'PAID';"

    res = repair_loop.repair_query(user_question=q, initial_sql=bad_sql)
    assert res.success is True
    assert res.total_attempts <= 3
    assert "fct_orders" in res.final_sql
    assert res.final_execution.row_count == 1
    assert res.sql_diff is not None


def test_heals_missing_partition_filter_on_fact_table(repair_loop):
    """Query blocked by AST for missing partition filter is healed with a partition predicate."""
    q = "Get orders"
    bad_sql = "SELECT order_id, amount_eur FROM fct_orders;"

    res = repair_loop.repair_query(user_question=q, initial_sql=bad_sql)
    assert res.success is True
    assert "ingested_at" in res.final_sql
    assert res.total_attempts >= 2


def test_heals_pii_column_access_to_hash(repair_loop):
    """Query requesting raw PII email is sanitized to email_hash."""
    q = "List active customers and emails"
    bad_sql = "SELECT customer_id, email, tier FROM dim_customers_scd2 WHERE is_current = TRUE;"

    res = repair_loop.repair_query(user_question=q, initial_sql=bad_sql)
    assert res.success is True
    assert "email_hash" in res.final_sql
    assert "raw_email" not in res.final_sql
