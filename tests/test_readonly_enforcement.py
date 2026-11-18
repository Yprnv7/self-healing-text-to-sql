"""Tests for read-only warehouse execution, schema pruning, and chart recommendation."""

import pytest

from sql_agent.chart_recommender import ChartRecommender
from sql_agent.executor import WarehouseExecutor
from sql_agent.schema_retriever import SchemaRetriever


@pytest.fixture
def executor():
    exec_inst = WarehouseExecutor(db_path=":memory:", max_rows=5)
    yield exec_inst
    exec_inst.close()


def test_warehouse_executor_enforces_row_limit(executor):
    """Result set length should never exceed max_rows cap."""
    res = executor.execute("SELECT * FROM fct_orders LIMIT 100")
    assert res.success is True
    assert res.row_count <= 5
    assert res.explain_plan is not None


def test_schema_retriever_pruning():
    """SchemaRetriever returns only tables relevant to the query semantics."""
    retriever = SchemaRetriever()

    # Query about merchants
    ctx_merchants = retriever.retrieve_context("What are the merchant commission rates?")
    assert "dim_merchants" in ctx_merchants["selected_tables"]

    # Query about customers and tiers
    ctx_customers = retriever.retrieve_context("Count customers by tier in Ireland")
    assert "dim_customers_scd2" in ctx_customers["selected_tables"]
    assert len(ctx_customers["few_shot_examples"]) > 0


def test_chart_recommender_line_chart():
    """Temporal and numeric columns recommend a Plotly line chart."""
    cols = ["order_month", "revenue"]
    rows = [["2026-01", 12000.0], ["2026-02", 18500.0], ["2026-03", 21000.0]]

    chart = ChartRecommender.recommend(cols, rows)
    assert chart["recommended"] is True
    assert chart["chart_type"] == "line"
    assert chart["plotly_spec"]["data"][0]["type"] == "scatter"


def test_chart_recommender_bar_chart():
    """Categorical and numeric columns recommend a Plotly bar chart."""
    cols = ["tier", "total_orders"]
    rows = [["STANDARD", 15], ["PREMIUM", 42], ["ENTERPRISE", 8]]

    chart = ChartRecommender.recommend(cols, rows)
    assert chart["recommended"] is True
    assert chart["chart_type"] == "bar"
    assert chart["plotly_spec"]["data"][0]["type"] == "bar"
