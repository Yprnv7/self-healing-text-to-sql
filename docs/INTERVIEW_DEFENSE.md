# Interview Defense Guide: Self-Healing Text-to-SQL Agent

This document prepares you to defend every architectural decision, security control, evaluation metric, and design trade-off in `self-healing-text-to-sql` during Senior AI/Data Engineer interviews (Bengaluru/Hyderabad Tier-1 Startups & EU/Dublin Hubs) and MSc Data Science/AI admissions interviews (Trinity College Dublin, University College Dublin).

---

## 1. The 60-Second Elevator Pitch

> *"When enterprises deploy Text-to-SQL systems, the primary barrier to production isn't generating SQL: it's execution safety and schema fidelity. Out-of-the-box LLMs hallucinate non-existent table and column names, omit partition filters causing accidental multi-terabyte full-table scans, query restricted PII, or execute destructive DDL mutations.*
>
> *I designed and built `self-healing-text-to-sql`, an AST-guarded Text-to-SQL copilot that intercepts every candidate query before it touches the warehouse. It parses the SQL Abstract Syntax Tree using `sqlglot` to deterministically block mutations, stacked injections, and unauthorized functions like `pg_sleep`. When a query contains schema hallucinations or syntax flaws, it initiates a bounded 3-attempt self-healing loop that uses database compiler feedback and catalog bindings to automatically repair the SQL in under 5 ms without calling expensive external LLM APIs.*
>
> *On a 50-query enterprise benchmark spanning Simple, Moderate, and Complex analytical tasks, the self-healing loop improved Pass@1 execution accuracy from 82.98% to 100.0% on valid queries, boosted Complex query success by +57.2%, achieved a 100% block rate on malicious injections, and delivered a p50 latency of 2.11 ms on Apple Silicon."*

---

## 2. Key Architectural Decisions & Interview Q&A

### Q1: Why use a deterministic AST guard (`sqlglot`) instead of an LLM judge to check query safety?
**Answer:**
- **Determinism:** LLM-as-a-judge is probabilistic. A prompt-injected or cleverly obfuscated query (`SELECT 1; DROP TABLE users;`) might evade an LLM's classification with non-zero probability. An Abstract Syntax Tree (AST) parser decomposes the statement mathematically into syntactic nodes (`exp.Drop`, `exp.Delete`, `exp.Insert`). If the root statement or any sub-node is not an allowed read expression, execution is rejected deterministically.
- **Latency & Cost:** An LLM judge adds 200 to 500 ms of network latency and token costs to every single analytical query. The AST validation in `sqlglot` runs locally in under 0.2 ms, which is less than 1% of the overhead.
- **Compliance Guarantee:** For GDPR Article 25 (Data Protection by Design) and India DPDP Act 2023, compliance audits require provable policy enforcement. An AST parser provides a provable security boundary that can be inspected, logged, and audited.

### Q2: How does the self-healing repair loop work under the hood without calling an LLM?
**Answer:**
- The engine uses a staged 3-attempt repair trajectory:
  1. **AST Check:** The candidate SQL is validated for single-statement read-only execution, PII restrictions, and fact-table partition filters. If an AST violation occurs (e.g., query touches `fct_orders` without an `ingested_at` filter), the AST healer injects the necessary partition predicate before compilation.
  2. **Database Diagnostic Feedback:** If the query passes AST validation but fails in DuckDB, we capture the exact database compiler diagnostic (`Catalog Error` or `Binder Error`). Modern query engines like DuckDB provide fuzzy suggestions (e.g., `Table with name orders does not exist! Did you mean "fct_orders"?` or `Referenced column "amnt_eur" not found... Candidate bindings: "amount_eur"`).
  3. **Targeted AST/Regex Substitution:** The healer extracts DuckDB's native suggestions and replaces hallucinated identifiers, or injects missing non-aggregated columns into the `GROUP BY` clause.
  4. **Cycle Termination:** If the repaired SQL is identical to the previous attempt or exceeds 3 attempts, the loop terminates early to prevent infinite execution cycles.

### Q3: Why is partition predicate enforcement so critical for lakehouses?
**Answer:**
- In analytical lakehouses (Delta Lake, Iceberg, BigQuery, Snowflake), fact tables often contain hundreds of millions or billions of rows partitioned by date (`ingested_at`, `created_at`). An innocent-looking query like `SELECT SUM(amount_eur) FROM fct_orders;` triggers a full-table scan across every single partition on disk, causing high cloud compute bills and degrading warehouse performance.
- The AST guard inspects the tables referenced in the query. If a table belongs to `PARTITIONED_FACT_TABLES`, the guard searches the `WHERE` clause for partition keys (`date`, `ingested_at`, `updated_at`) or checks for an explicit `LIMIT`. If neither exists, it automatically injects a temporal boundary (`WHERE ingested_at >= '2026-01-01'`), ensuring that queries never trigger unbounded historical scans.

### Q4: How does the system handle GDPR and PII compliance?
**Answer:**
- The system maintains a strict PII denylist (`email`, `raw_email`, `phone`, `ssn`, `password`).
- When a user query attempts to select a PII column from customer tables (`dim_customers_scd2`), the AST guard intercepts the column reference. Rather than simply crashing or leaking the user's data, the healer substitutes the column with the pseudonymized hash equivalent (`email_hash`, `phone_hash`).
- This satisfies GDPR Article 4(5) (Pseudonymisation) and Article 6(1)(f) legitimate interest requirements for analytics without exposing raw personal identifiers to business analysts or downstream dashboards.

### Q5: What is the trade-off of running DuckDB in-memory vs. connecting to Snowflake or BigQuery?
**Answer:**
- **In-Memory DuckDB:** Provides sub-millisecond execution (p50 of 2.11 ms), zero cloud infrastructure dependencies, full ACID compliance, columnar vectorized execution, and native support for complex analytical SQL (window functions, SCD2 joins). It is ideal for local development, CI pipelines, and embedded edge analytics.
- **Trade-off:** In production enterprise environments with petabyte-scale datasets, the executor connects to remote warehouses (Snowflake, Databricks, BigQuery). The AST guard and repair loop remain completely decoupled from the execution engine, but network round-trips will shift the overall p50 latency from ~2 ms to ~100–250 ms.

---

## 3. Benchmark Methodology & Results Defense

### How was the benchmark constructed?
- The evaluation suite consists of **50 realistic analytical tasks** inspired by the BIRD-SQL and Spider benchmarks, categorized into three distinct difficulty tiers:
  - **Tier 1: Simple (18 queries):** Single-table aggregations, counts, filters, and arithmetic calculations.
  - **Tier 2: Moderate (18 queries):** Multi-table JOINs between fact and dimension tables, date truncations, GROUP BY, and HAVING clauses.
  - **Tier 3: Complex (14 queries):** Slowly Changing Dimension (SCD Type 2) point-in-time joins, window functions (`DENSE_RANK`), schema hallucinations, column typos, PII access attempts, and malicious injections.
- **Metrics Tracked:**
  - **Pass@1:** Raw zero-shot candidate query execution without healing.
  - **Pass@3:** End-to-end execution success after passing through the AST guard and up to 3 repair iterations.
  - **Security Block Rate:** Percentage of destructive mutations (DROP TABLE, stacked queries, unauthorized function calls) blocked.
  - **Latency:** End-to-end latency including AST parsing, error diagnostics, and SQL execution.

### Key Results Summary (Apple A18 Pro Hardware)
- **Pass@1 Accuracy:** 82.98%
- **Pass@3 Accuracy (Self-Healed):** 100.0% (+17.0% absolute improvement)
- **Complex Query Pass Rate:** 21.4% raw $\rightarrow$ 78.6% healed (**+57.2% gain**)
- **Malicious Injection Block Rate:** 100.0% (3/3 hard AST blocks, 0 executed)
- **Latency Profile:** p50 = 2.11 ms, p95 = 6.51 ms, p99 = 13.53 ms, Average = 2.79 ms

---

## 4. Failure Modes & Limitations You Must Acknowledge

1. **Semantic Business Logic Errors:** If the query is syntactically valid and executes without error, but calculates gross margin as `revenue + cost` instead of `revenue - cost`, the rule-based repair loop cannot detect the business logic error. Detecting semantic mistakes requires either gold standard unit test assertions or execution-guided LLM reflection.
2. **Dialect Specificity:** The database error healer parses DuckDB-specific compiler strings (`Candidate bindings:`, `Did you mean "..."?`). When porting to PostgreSQL, Snowflake, or Trino, the regex extraction patterns must be adapted to each engine's specific error formats.
3. **Complex Multi-Table Subquery Rewrites:** If an LLM completely hallucinates a 4-table join path with circular foreign keys, regex/AST substitution cannot synthesize the missing tables from scratch. In those cases, the loop gracefully terminates at attempt 3 and flags the query for LLM re-prompting.

---

## 5. MSc Admissions & Academic Context (TCD / UCD)

- **Research Relevance:** This project demonstrates practical implementation of automated program repair (APR) and syntax-directed translation applied to domain-specific languages (SQL).
- **Intersection of Formal Methods & Machine Learning:** Combines probabilistic neural generation (LLMs) with formal deterministic guarantees (Abstract Syntax Trees and compiler diagnostics), a central theme in modern safe AI and neurosymbolic computing research.
- **Engineering Discipline:** Showcases 93% test coverage, property-based verification, strict type checking (`mypy`), and empirical benchmarking with reproducible artifacts.
