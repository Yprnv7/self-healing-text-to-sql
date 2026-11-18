"""Tests for the FastAPI API endpoints."""

import pytest
from fastapi.testclient import TestClient

from sql_agent.api import app


@pytest.fixture
def client():
    return TestClient(app)


def test_health_endpoint(client):
    res = client.get("/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "healthy"
    assert data["service"] == "self-healing-text-to-sql"


def test_ui_dashboard_endpoint(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "Self-Healing Text-to-SQL Agent" in res.text


def test_v1_query_with_explicit_clean_sql(client):
    payload = {
        "question": "List merchant commission rates",
        "candidate_sql": "SELECT merchant_id, merchant_name, commission_rate FROM dim_merchants LIMIT 5;",
    }
    res = client.post("/v1/query", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["total_attempts"] == 1
    assert data["row_count"] > 0
    assert "chart" in data


def test_v1_query_with_self_healing_sql(client):
    payload = {
        "question": "What is our total revenue from paid orders?",
        "candidate_sql": "SELECT SUM(amount_eur) AS revenue FROM orders WHERE status = 'PAID';",
    }
    res = client.post("/v1/query", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["total_attempts"] <= 3
    assert "fct_orders" in data["final_sql"]
    assert len(data["diagnosed_issues"]) > 0


def test_v1_query_without_sql_uses_retrieved_exemplar(client):
    payload = {
        "question": "List customers in Enterprise tier",
    }
    res = client.post("/v1/query", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["row_count"] > 0
