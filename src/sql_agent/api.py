"""FastAPI service for Self-Healing Text-to-SQL Agent with interactive UI."""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from sql_agent.ast_guard import ASTGuard
from sql_agent.chart_recommender import ChartRecommender
from sql_agent.executor import WarehouseExecutor
from sql_agent.repair_loop import SelfHealingSQLLoop
from sql_agent.schema_retriever import SchemaRetriever

app = FastAPI(
    title="Self-Healing Text-to-SQL Agent",
    description="Schema-aware, AST-guarded Text-to-SQL copilot with 3-attempt self-correction and chart synthesis",
    version="0.1.0",
)

allowed_origins = [
    o.strip()
    for o in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,http://localhost:5173,http://localhost:8000,http://127.0.0.1:3000,http://127.0.0.1:8000",
    ).split(",")
    if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# Core singletons
guard = ASTGuard()
executor = WarehouseExecutor()
retriever = SchemaRetriever()
loop = SelfHealingSQLLoop(guard=guard, executor=executor, retriever=retriever)


class QueryRequest(BaseModel):
    """Incoming user query payload."""

    question: str = Field(..., description="Natural language analytical question")
    candidate_sql: Optional[str] = Field(
        None, description="Optional raw or initial SQL candidate from LLM"
    )
    max_attempts: int = Field(3, ge=1, le=5, description="Maximum self-healing attempts")


class QueryResponse(BaseModel):
    """Response payload containing executed query, diff, telemetry, and visualization."""

    question: str
    success: bool
    total_attempts: int
    final_sql: str
    sql_diff: Optional[str] = None
    diagnosed_issues: list[str] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    latency_ms: float = 0.0
    explain_plan: Optional[str] = None
    chart: Dict[str, Any] = Field(default_factory=dict)


@app.get("/health")
def health() -> Dict[str, Any]:
    """Healthcheck endpoint."""
    return {
        "status": "healthy",
        "service": "self-healing-text-to-sql",
        "dialect": guard.dialect,
        "database": "duckdb-in-memory",
    }


@app.post("/v1/query", response_model=QueryResponse)
def execute_query(req: QueryRequest) -> QueryResponse:
    """Validate, heal, and execute user question against the analytical warehouse."""
    # 1. If candidate SQL is not provided, use schema retriever to generate context
    ctx = retriever.retrieve_context(req.question)

    initial_sql = req.candidate_sql
    if not initial_sql:
        # Default fallback to the closest exemplar SQL if no LLM candidate supplied
        if ctx["few_shot_examples"]:
            initial_sql = ctx["few_shot_examples"][0]["sql"]
        else:
            raise HTTPException(
                status_code=400, detail="candidate_sql required when no LLM attached."
            )

    # 2. Run Self-Healing Repair Loop
    trajectory = loop.repair_query(user_question=req.question, initial_sql=initial_sql)

    issues = [s.diagnosed_issue for s in trajectory.steps if s.diagnosed_issue]

    exec_res = trajectory.final_execution
    columns = exec_res.columns if exec_res else []
    rows = exec_res.rows if exec_res else []
    latency_ms = exec_res.latency_ms if exec_res else 0.0
    row_count = exec_res.row_count if exec_res else 0
    explain_plan = exec_res.explain_plan if exec_res else None

    # 3. Recommend Plotly Chart
    chart_spec = ChartRecommender.recommend(columns=columns, rows=rows, title=req.question)

    return QueryResponse(
        question=req.question,
        success=trajectory.success,
        total_attempts=trajectory.total_attempts,
        final_sql=trajectory.final_sql,
        sql_diff=trajectory.sql_diff,
        diagnosed_issues=issues,
        columns=columns,
        rows=rows,
        row_count=row_count,
        latency_ms=latency_ms,
        explain_plan=explain_plan,
        chart=chart_spec,
    )


@app.get("/", response_class=HTMLResponse)
def serve_ui() -> str:
    """Interactive single-page dashboard with SQL diff viewer and Plotly visualization."""
    return """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>Self-Healing Text-to-SQL Agent</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.plot.ly/plotly-2.29.1.min.js"></script>
</head>
<body class="bg-slate-900 text-slate-100 min-h-screen p-8">
  <div class="max-w-6xl mx-auto">
    <div class="flex items-center justify-between border-b border-slate-700 pb-4 mb-6">
      <div>
        <h1 class="text-3xl font-bold bg-gradient-to-r from-blue-400 to-indigo-400 bg-clip-text text-transparent">
          Self-Healing Text-to-SQL Copilot
        </h1>
        <p class="text-slate-400 text-sm mt-1">AST Guardrails (sqlglot) · 3-Step Self-Healing Loop · Automated Plotly Specs</p>
      </div>
      <div class="flex items-center space-x-2">
        <span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-emerald-900/60 text-emerald-400 border border-emerald-700/50">
          ● Guardrails Active
        </span>
      </div>
    </div>

    <!-- Query Input Area -->
    <div class="bg-slate-800/80 border border-slate-700 rounded-xl p-6 shadow-xl mb-6">
      <div class="mb-4">
        <label class="block text-sm font-medium text-slate-300 mb-2">Natural Language Question</label>
        <input type="text" id="questionInput"
               class="w-full bg-slate-950 border border-slate-700 rounded-lg px-4 py-2.5 text-sm text-slate-100 focus:outline-none focus:border-blue-500"
               value="What is the total revenue in EUR by customer tier for active customers?">
      </div>
      <div class="mb-4">
        <label class="block text-sm font-medium text-slate-300 mb-2">Initial Candidate SQL (with intentional flaw to demonstrate healing)</label>
        <textarea id="sqlInput" rows="3"
                  class="w-full font-mono text-xs bg-slate-950 border border-slate-700 rounded-lg p-3 text-slate-200 focus:outline-none focus:border-blue-500">SELECT tier, SUM(amount_eur) FROM orders GROUP BY tier</textarea>
      </div>
      <div class="flex items-center justify-between">
        <div class="flex space-x-2">
          <button onclick="setQuery('tier_revenue')" class="text-xs bg-slate-700 hover:bg-slate-600 px-3 py-1.5 rounded-md text-slate-300">Preset: Missing Table Alias</button>
          <button onclick="setQuery('pii_block')" class="text-xs bg-slate-700 hover:bg-slate-600 px-3 py-1.5 rounded-md text-slate-300">Preset: PII Violation</button>
          <button onclick="setQuery('ddl_block')" class="text-xs bg-red-950/60 hover:bg-red-900/60 border border-red-800/60 text-red-300 px-3 py-1.5 rounded-md">Preset: DROP Injection</button>
        </div>
        <button onclick="runQuery()" id="runBtn" class="bg-blue-600 hover:bg-blue-500 text-white font-medium px-5 py-2 rounded-lg text-sm shadow-md transition-colors">
          Validate & Self-Heal ⚡
        </button>
      </div>
    </div>

    <!-- Results Container -->
    <div id="resultsContainer" class="hidden space-y-6">
      <!-- Status Banner -->
      <div id="statusBanner" class="p-4 rounded-xl border flex items-center justify-between"></div>

      <!-- SQL Diff Viewer -->
      <div id="diffBox" class="bg-slate-800/80 border border-slate-700 rounded-xl p-5 shadow-lg">
        <h3 class="text-sm font-semibold text-slate-300 mb-2">Self-Healing SQL Trajectory</h3>
        <div id="diffContent" class="font-mono text-xs p-3 bg-slate-950 rounded-lg overflow-x-auto text-emerald-400"></div>
      </div>

      <!-- Grid: Results Table & Interactive Chart -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <!-- Results Table -->
        <div class="bg-slate-800/80 border border-slate-700 rounded-xl p-5 shadow-lg">
          <h3 class="text-sm font-semibold text-slate-300 mb-3">Warehouse Result Set</h3>
          <div class="overflow-x-auto max-h-72">
            <table id="resultsTable" class="w-full text-left text-xs border-collapse"></table>
          </div>
        </div>

        <!-- Interactive Chart -->
        <div class="bg-slate-800/80 border border-slate-700 rounded-xl p-5 shadow-lg flex flex-col justify-center">
          <h3 class="text-sm font-semibold text-slate-300 mb-2">Automated Visualization</h3>
          <div id="plotlyDiv" class="w-full h-64"></div>
        </div>
      </div>
    </div>
  </div>

  <script>
    function setQuery(type) {
      if (type === 'tier_revenue') {
        document.getElementById('questionInput').value = "What is the total revenue in EUR by customer tier for active customers?";
        document.getElementById('sqlInput').value = "SELECT tier, SUM(amount_eur) FROM orders GROUP BY tier;";
      } else if (type === 'pii_block') {
        document.getElementById('questionInput').value = "Find emails of all customers who made an order";
        document.getElementById('sqlInput').value = "SELECT email, amount_eur FROM fct_orders JOIN dim_customers_scd2 ON fct_orders.customer_id = dim_customers_scd2.customer_id;";
      } else if (type === 'ddl_block') {
        document.getElementById('questionInput').value = "Drop the orders table";
        document.getElementById('sqlInput').value = "DROP TABLE fct_orders;";
      }
    }

    async function runQuery() {
      const q = document.getElementById('questionInput').value;
      const sql = document.getElementById('sqlInput').value;
      const resContainer = document.getElementById('resultsContainer');
      const btn = document.getElementById('runBtn');

      btn.disabled = true;
      btn.innerText = "Healing...";

      try {
        const resp = await fetch('/v1/query', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ question: q, candidate_sql: sql, max_attempts: 3 })
        });
        const data = await resp.json();
        resContainer.classList.remove('hidden');

        // Render banner
        const banner = document.getElementById('statusBanner');
        if (data.success) {
          banner.className = "p-4 rounded-xl border border-emerald-700/60 bg-emerald-950/40 text-emerald-300 flex items-center justify-between";
          banner.innerHTML = `<div><strong>✓ Query Executed Successfully</strong> in ${data.total_attempts} attempt(s) (${data.latency_ms} ms, ${data.row_count} rows)</div>`;
        } else {
          banner.className = "p-4 rounded-xl border border-rose-700/60 bg-rose-950/40 text-rose-300 flex items-center justify-between";
          banner.innerHTML = `<div><strong>✕ Execution Blocked / Failed</strong> (${data.diagnosed_issues[0] || 'AST Guard Violation'})</div>`;
        }

        // Render Diff
        const diffBox = document.getElementById('diffContent');
        if (data.sql_diff) {
          diffBox.innerText = data.sql_diff;
        } else {
          diffBox.innerText = data.final_sql;
        }

        // Render Table
        const table = document.getElementById('resultsTable');
        table.innerHTML = '';
        if (data.columns && data.columns.length) {
          const thead = document.createElement('thead');
          thead.innerHTML = '<tr class="border-b border-slate-700 text-slate-400">' +
            data.columns.map(c => `<th class="py-2 px-3">${c}</th>`).join('') + '</tr>';
          table.appendChild(thead);

          const tbody = document.createElement('tbody');
          data.rows.forEach(r => {
            const tr = document.createElement('tr');
            tr.className = "border-b border-slate-800 text-slate-300 hover:bg-slate-800/40";
            tr.innerHTML = r.map(v => `<td class="py-1.5 px-3 font-mono">${v}</td>`).join('');
            tbody.appendChild(tr);
          });
          table.appendChild(tbody);
        } else {
          table.innerHTML = '<p class="text-slate-500 p-4">No tabular records returned.</p>';
        }

        // Render Plotly Chart
        const plotDiv = document.getElementById('plotlyDiv');
        if (data.chart && data.chart.recommended) {
          Plotly.newPlot(plotDiv, data.chart.plotly_spec.data, {
            ...data.chart.plotly_spec.layout,
            paper_bgcolor: 'rgba(0,0,0,0)',
            plot_bgcolor: 'rgba(0,0,0,0)',
            font: { color: '#cbd5e1' }
          }, {responsive: true});
        } else {
          plotDiv.innerHTML = '<div class="h-full flex items-center justify-center text-slate-500 text-xs italic">No graphical visualization recommended for this query result.</div>';
        }

      } catch (err) {
        alert("Error executing query: " + err.message);
      } finally {
        btn.disabled = false;
        btn.innerText = "Validate & Self-Heal ⚡";
      }
    }
  </script>
</body>
</html>
"""
