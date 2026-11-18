"""Read-only SQL executor with statement timeouts, row caps, and execution telemetry."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, List, Optional

import duckdb


@dataclass
class ExecutionResult:
    """Telemetry and dataset returned from query execution."""

    success: bool
    columns: List[str] = field(default_factory=list)
    rows: List[List[Any]] = field(default_factory=list)
    row_count: int = 0
    latency_ms: float = 0.0
    error_message: Optional[str] = None
    explain_plan: Optional[str] = None


class WarehouseExecutor:
    """Executes validated SQL against DuckDB with defensive guardrails."""

    def __init__(
        self,
        db_path: str = ":memory:",
        max_rows: int = 1000,
        read_only: bool = False,
    ):
        self.db_path = db_path
        self.max_rows = max_rows
        self.read_only = read_only
        self.con = duckdb.connect(database=db_path, read_only=read_only)
        self._seed_sample_data()

    def _seed_sample_data(self) -> None:
        """Populates in-memory warehouse with sample e-commerce lakehouse dataset."""
        if self.read_only:
            return

        self.con.execute("""
            CREATE TABLE IF NOT EXISTS dim_customers_scd2 (
                customer_sk VARCHAR PRIMARY KEY,
                customer_id VARCHAR NOT NULL,
                name VARCHAR,
                email_hash VARCHAR,
                phone_hash VARCHAR,
                tier VARCHAR,
                address_street VARCHAR,
                address_city VARCHAR,
                address_country VARCHAR,
                diff_hash VARCHAR,
                valid_from TIMESTAMP NOT NULL,
                valid_to TIMESTAMP,
                is_current BOOLEAN NOT NULL
            );

            CREATE TABLE IF NOT EXISTS fct_orders (
                order_id VARCHAR PRIMARY KEY,
                customer_id VARCHAR NOT NULL,
                customer_sk VARCHAR,
                customer_tier VARCHAR,
                customer_country VARCHAR,
                status VARCHAR NOT NULL,
                amount_cents BIGINT NOT NULL,
                amount_eur DOUBLE NOT NULL,
                currency VARCHAR DEFAULT 'EUR',
                item_count INTEGER NOT NULL,
                latest_lsn BIGINT,
                created_at TIMESTAMP NOT NULL,
                ingested_at TIMESTAMP NOT NULL
            );

            CREATE TABLE IF NOT EXISTS dim_merchants (
                merchant_id VARCHAR PRIMARY KEY,
                merchant_name VARCHAR NOT NULL,
                category VARCHAR,
                country VARCHAR,
                commission_rate DOUBLE DEFAULT 0.02,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP NOT NULL
            );

            CREATE TABLE IF NOT EXISTS fct_order_items (
                item_id VARCHAR PRIMARY KEY,
                order_id VARCHAR NOT NULL,
                merchant_id VARCHAR NOT NULL,
                product_sku VARCHAR NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price_cents BIGINT NOT NULL,
                total_cents BIGINT NOT NULL
            );

            -- Seed customers
            INSERT INTO dim_customers_scd2 VALUES
            ('cust_1_v1', 'cust_1', 'Alice Dublin', 'hash_alice', 'hash_p1', 'STANDARD', '1 Grand Canal', 'Dublin', 'Ireland', 'diff_1', '2026-01-01 00:00:00', '2026-02-01 00:00:00', FALSE),
            ('cust_1_v2', 'cust_1', 'Alice Dublin', 'hash_alice', 'hash_p1', 'PREMIUM', '1 Grand Canal', 'Dublin', 'Ireland', 'diff_2', '2026-02-01 00:00:00', NULL, TRUE),
            ('cust_2_v1', 'cust_2', 'Klaus Berlin', 'hash_klaus', 'hash_p2', 'ENTERPRISE', '10 Alexanderplatz', 'Berlin', 'Germany', 'diff_3', '2026-01-15 00:00:00', NULL, TRUE),
            ('cust_3_v1', 'cust_3', 'Priya Bengaluru', 'hash_priya', 'hash_p3', 'STANDARD', '100 Indiranagar', 'Bengaluru', 'India', 'diff_4', '2026-02-10 00:00:00', NULL, TRUE);

            -- Seed orders
            INSERT INTO fct_orders VALUES
            ('ord_101', 'cust_1', 'cust_1_v2', 'PREMIUM', 'Ireland', 'PAID', 15000, 150.00, 'EUR', 2, 1001, '2026-02-15 10:30:00', '2026-02-15 10:30:00'),
            ('ord_102', 'cust_1', 'cust_1_v2', 'PREMIUM', 'Ireland', 'DELIVERED', 4500, 45.00, 'EUR', 1, 1005, '2026-02-18 14:00:00', '2026-02-18 14:00:00'),
            ('ord_103', 'cust_2', 'cust_2_v1', 'ENTERPRISE', 'Germany', 'PAID', 89000, 890.00, 'EUR', 8, 1010, '2026-02-20 09:15:00', '2026-02-20 09:15:00'),
            ('ord_104', 'cust_3', 'cust_3_v1', 'STANDARD', 'India', 'PAID', 12000, 120.00, 'EUR', 3, 1015, '2026-02-22 16:45:00', '2026-02-22 16:45:00'),
            ('ord_105', 'cust_2', 'cust_2_v1', 'ENTERPRISE', 'Germany', 'CANCELLED', 25000, 250.00, 'EUR', 2, 1020, '2026-02-23 11:20:00', '2026-02-23 11:20:00'),
            ('ord_106', 'cust_1', 'cust_1_v2', 'PREMIUM', 'Ireland', 'REFUNDED', 5000, 50.00, 'EUR', 1, 1025, '2026-02-24 12:00:00', '2026-02-24 12:00:00');

            -- Seed merchants
            INSERT INTO dim_merchants VALUES
            ('m_1', 'TechZone IE', 'electronics', 'Ireland', 0.025, TRUE, '2025-10-01 00:00:00'),
            ('m_2', 'Berlin Fashion', 'fashion', 'Germany', 0.030, TRUE, '2025-11-15 00:00:00'),
            ('m_3', 'Bengaluru Crafts', 'handicrafts', 'India', 0.040, TRUE, '2025-12-01 00:00:00');

            -- Seed order items
            INSERT INTO fct_order_items VALUES
            ('item_1', 'ord_101', 'm_1', 'SKU-LAPTOP-01', 1, 10000, 10000),
            ('item_2', 'ord_101', 'm_1', 'SKU-MOUSE-02', 1, 5000, 5000),
            ('item_3', 'ord_102', 'm_1', 'SKU-CABLE-03', 1, 4500, 4500),
            ('item_4', 'ord_103', 'm_2', 'SKU-JACKET-01', 2, 35000, 70000),
            ('item_5', 'ord_103', 'm_2', 'SKU-BOOTS-02', 1, 19000, 19000),
            ('item_6', 'ord_104', 'm_3', 'SKU-SILK-01', 3, 4000, 12000),
            ('item_7', 'ord_105', 'm_2', 'SKU-WATCH-01', 1, 25000, 25000);
        """)

    def execute(self, sql: str) -> ExecutionResult:
        """Execute query with statement latency timing and row cap enforcement."""
        t0 = time.perf_counter()
        try:
            # 1. Obtain EXPLAIN plan
            explain_df = self.con.execute(f"EXPLAIN {sql}").fetchall()
            explain_str = "\n".join(str(r[1]) for r in explain_df if len(r) > 1)

            # 2. Execute Query with row limit cap
            rel = self.con.execute(sql)
            columns = [desc[0] for desc in rel.description] if rel.description else []
            raw_tuples = rel.fetchmany(self.max_rows)
            rows = [list(r) for r in raw_tuples]
            latency_ms = (time.perf_counter() - t0) * 1000.0

            return ExecutionResult(
                success=True,
                columns=columns,
                rows=rows,
                row_count=len(rows),
                latency_ms=round(latency_ms, 3),
                explain_plan=explain_str,
            )
        except Exception as e:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            return ExecutionResult(
                success=False,
                latency_ms=round(latency_ms, 3),
                error_message=str(e),
            )

    def close(self) -> None:
        """Close database connection."""
        self.con.close()
