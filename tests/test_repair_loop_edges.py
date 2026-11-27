"""Edge-case tests for the repair loop, chart recommender, and error healing."""

from sql_agent.ast_guard import ASTGuard
from sql_agent.chart_recommender import ChartRecommender
from sql_agent.executor import WarehouseExecutor
from sql_agent.repair_loop import SelfHealingSQLLoop
from sql_agent.schema_retriever import SchemaRetriever


def test_heals_column_not_found_with_fuzzy_match():
    loop = SelfHealingSQLLoop(
        guard=ASTGuard(), executor=WarehouseExecutor(), retriever=SchemaRetriever()
    )
    bad_sql = "SELECT order_id, amnt_eur FROM fct_orders LIMIT 5;"
    res = loop.repair_query("Get order amounts", bad_sql)
    assert res.success is True
    assert "amount_eur" in res.final_sql


def test_heals_scd2_current_record_filter_injection():
    loop = SelfHealingSQLLoop(
        guard=ASTGuard(), executor=WarehouseExecutor(), retriever=SchemaRetriever()
    )
    bad_sql = "SELECT customer_id, tier FROM customers;"
    res = loop.repair_query("Customer tiers", bad_sql)
    assert res.success is True
    assert "dim_customers_scd2" in res.final_sql
    assert "is_current" in res.final_sql


def test_exhaustion_on_unfixable_syntax_error():
    loop = SelfHealingSQLLoop(
        guard=ASTGuard(), executor=WarehouseExecutor(), retriever=SchemaRetriever(), max_attempts=2
    )
    unfixable_sql = "SELECT * FORM totally_fictitious_table_123456 WHERE @@@;"
    res = loop.repair_query("broken query", unfixable_sql)
    assert res.success is False
    assert res.total_attempts >= 1


def test_chart_recommender_empty_and_scatter():
    # Empty rows -> recommended is False
    res_empty = ChartRecommender.recommend(columns=["a", "b"], rows=[])
    assert res_empty["recommended"] is False

    # Two numeric columns -> Scatter plot
    res_scatter = ChartRecommender.recommend(
        columns=["commission_rate", "amount_eur"],
        rows=[[0.05, 100.0], [0.10, 250.0], [0.15, 300.0]],
        title="Commission vs Amount",
    )
    assert res_scatter["chart_type"] == "scatter"
    assert res_scatter["plotly_spec"]["data"][0]["type"] == "scatter"
