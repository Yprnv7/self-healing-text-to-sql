"""Schema pruning and few-shot exemplar retriever for Text-to-SQL generation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set


@dataclass
class TableMetadata:
    """Table schema definition and relationship mappings."""

    table_name: str
    description: str
    ddl: str
    columns: List[str]
    foreign_keys: Dict[str, str]  # local_col -> target_table.col


# Production Warehouse Schema Catalog (modeled after PostgreSQL CDC Lakehouse)
DEFAULT_CATALOG: Dict[str, TableMetadata] = {
    "dim_customers_scd2": TableMetadata(
        table_name="dim_customers_scd2",
        description="Slowly Changing Dimension Type 2 capturing historical customer attributes, address, and tier.",
        ddl="""
CREATE TABLE dim_customers_scd2 (
    customer_sk VARCHAR PRIMARY KEY,
    customer_id VARCHAR NOT NULL,
    name VARCHAR,
    email_hash VARCHAR,
    phone_hash VARCHAR,
    tier VARCHAR, -- STANDARD, PREMIUM, ENTERPRISE
    address_street VARCHAR,
    address_city VARCHAR,
    address_country VARCHAR,
    diff_hash VARCHAR,
    valid_from TIMESTAMP NOT NULL,
    valid_to TIMESTAMP,
    is_current BOOLEAN NOT NULL
);
""".strip(),
        columns=[
            "customer_sk",
            "customer_id",
            "name",
            "email_hash",
            "phone_hash",
            "tier",
            "address_street",
            "address_city",
            "address_country",
            "diff_hash",
            "valid_from",
            "valid_to",
            "is_current",
        ],
        foreign_keys={},
    ),
    "fct_orders": TableMetadata(
        table_name="fct_orders",
        description="Fact table recording e-commerce transactions, monetary amounts, and status.",
        ddl="""
CREATE TABLE fct_orders (
    order_id VARCHAR PRIMARY KEY,
    customer_id VARCHAR NOT NULL,
    customer_sk VARCHAR,
    customer_tier VARCHAR,
    customer_country VARCHAR,
    status VARCHAR NOT NULL, -- CREATED, PAID, SHIPPED, DELIVERED, CANCELLED, REFUNDED
    amount_cents BIGINT NOT NULL,
    amount_eur DOUBLE NOT NULL,
    currency VARCHAR DEFAULT 'EUR',
    item_count INTEGER NOT NULL,
    latest_lsn BIGINT,
    ingested_at TIMESTAMP NOT NULL
);
""".strip(),
        columns=[
            "order_id",
            "customer_id",
            "customer_sk",
            "customer_tier",
            "customer_country",
            "status",
            "amount_cents",
            "amount_eur",
            "currency",
            "item_count",
            "latest_lsn",
            "ingested_at",
        ],
        foreign_keys={"customer_id": "dim_customers_scd2.customer_id"},
    ),
    "dim_merchants": TableMetadata(
        table_name="dim_merchants",
        description="Directory of registered merchant partners, business categories, and commission rates.",
        ddl="""
CREATE TABLE dim_merchants (
    merchant_id VARCHAR PRIMARY KEY,
    merchant_name VARCHAR NOT NULL,
    category VARCHAR, -- electronics, fashion, groceries, luxury
    country VARCHAR,
    commission_rate DOUBLE DEFAULT 0.02,
    created_at TIMESTAMP NOT NULL
);
""".strip(),
        columns=[
            "merchant_id",
            "merchant_name",
            "category",
            "country",
            "commission_rate",
            "created_at",
        ],
        foreign_keys={},
    ),
    "fct_order_items": TableMetadata(
        table_name="fct_order_items",
        description="Itemized order line items linking orders with merchant products.",
        ddl="""
CREATE TABLE fct_order_items (
    item_id VARCHAR PRIMARY KEY,
    order_id VARCHAR NOT NULL,
    merchant_id VARCHAR NOT NULL,
    product_sku VARCHAR NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price_cents BIGINT NOT NULL,
    total_cents BIGINT NOT NULL
);
""".strip(),
        columns=[
            "item_id",
            "order_id",
            "merchant_id",
            "product_sku",
            "quantity",
            "unit_price_cents",
            "total_cents",
        ],
        foreign_keys={
            "order_id": "fct_orders.order_id",
            "merchant_id": "dim_merchants.merchant_id",
        },
    ),
}

# Verified Few-Shot Exemplars for In-Context Schema Grounding
VERIFIED_FEW_SHOT_EXAMPLES: List[Dict[str, str]] = [
    {
        "question": "What is the total revenue in EUR by customer tier for current active customers?",
        "sql": """
SELECT
    c.tier AS customer_tier,
    COUNT(o.order_id) AS total_orders,
    ROUND(SUM(o.amount_eur), 2) AS total_revenue_eur
FROM fct_orders o
JOIN dim_customers_scd2 c
  ON o.customer_id = c.customer_id AND c.is_current = TRUE
WHERE o.status = 'PAID' AND o.ingested_at >= '2026-01-01'
GROUP BY c.tier
ORDER BY total_revenue_eur DESC;
""".strip(),
    },
    {
        "question": "Which are the top 5 countries by total order volume?",
        "sql": """
SELECT
    customer_country AS country,
    COUNT(order_id) AS order_count,
    ROUND(SUM(amount_eur), 2) AS total_volume_eur
FROM fct_orders
WHERE status IN ('PAID', 'DELIVERED')
GROUP BY customer_country
ORDER BY total_volume_eur DESC
LIMIT 5;
""".strip(),
    },
    {
        "question": "List monthly order volume and transaction counts for 2026.",
        "sql": """
SELECT
    strftime(ingested_at, '%Y-%m') AS order_month,
    COUNT(order_id) AS order_count,
    ROUND(SUM(amount_eur), 2) AS total_eur
FROM fct_orders
WHERE ingested_at >= '2026-01-01'
GROUP BY 1
ORDER BY 1 ASC;
""".strip(),
    },
]


class SchemaRetriever:
    """Selectively retrieves relevant table DDLs and few-shot examples based on query semantics."""

    def __init__(
        self,
        catalog: Optional[Dict[str, TableMetadata]] = None,
        examples: Optional[List[Dict[str, str]]] = None,
    ):
        self.catalog = catalog or DEFAULT_CATALOG
        self.examples = examples or VERIFIED_FEW_SHOT_EXAMPLES

    def _tokenize(self, text: str) -> Set[str]:
        """Simple alphanumeric tokenizer."""
        return set(re.findall(r"\w+", text.lower()))

    def retrieve_context(self, question: str, max_tables: int = 3) -> Dict[str, Any]:
        """Prune warehouse schema to relevant tables and fetch similar exemplars."""
        q_tokens = self._tokenize(question)

        # Score each table based on keyword matches in table name, column names, and description
        scored_tables = []
        for name, meta in self.catalog.items():
            score = 0
            # Table name match
            if any(tok in name for tok in q_tokens):
                score += 5
            # Description match
            desc_tokens = self._tokenize(meta.description)
            score += len(q_tokens.intersection(desc_tokens)) * 2
            # Column matches
            for col in meta.columns:
                if col in q_tokens or any(tok in col for tok in q_tokens):
                    score += 3
            scored_tables.append((score, name))

        # Sort descending by relevance score
        scored_tables.sort(key=lambda x: x[0], reverse=True)
        top_table_names = [name for _, name in scored_tables[:max_tables]]

        # Expand with foreign key joins if relationships exist
        expanded_names = set(top_table_names)
        for name in top_table_names:
            meta = self.catalog[name]
            for target in meta.foreign_keys.values():
                tgt_table = target.split(".")[0]
                if tgt_table in self.catalog and len(expanded_names) < max_tables + 1:
                    expanded_names.add(tgt_table)

        selected_ddls = [self.catalog[name].ddl for name in expanded_names if name in self.catalog]

        # Select top-2 most relevant few-shot examples
        scored_examples = []
        for ex in self.examples:
            ex_tokens = self._tokenize(ex["question"])
            overlap = len(q_tokens.intersection(ex_tokens))
            scored_examples.append((overlap, ex))
        scored_examples.sort(key=lambda x: x[0], reverse=True)
        selected_examples = [ex for _, ex in scored_examples[:2]]

        return {
            "selected_tables": sorted(list(expanded_names)),
            "schema_ddl": "\n\n".join(selected_ddls),
            "few_shot_examples": selected_examples,
        }
