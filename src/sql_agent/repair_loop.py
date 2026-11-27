"""Self-healing repair loop with AST validation, error feedback, and query rewriting."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import List, Optional

from sql_agent.ast_guard import ASTCheckResult, ASTGuard
from sql_agent.executor import ExecutionResult, WarehouseExecutor
from sql_agent.schema_retriever import SchemaRetriever


@dataclass
class RepairStep:
    """Details of a single iteration in the repair loop."""

    attempt_number: int
    candidate_sql: str
    ast_check: ASTCheckResult
    execution_result: Optional[ExecutionResult] = None
    diagnosed_issue: Optional[str] = None


@dataclass
class RepairTrajectory:
    """Complete diagnostic history of the self-healing process."""

    success: bool
    total_attempts: int
    final_sql: str
    steps: List[RepairStep] = field(default_factory=list)
    final_execution: Optional[ExecutionResult] = None
    sql_diff: Optional[str] = None


class SelfHealingSQLLoop:
    """Orchestrates AST guard checking, execution, and bounded self-correction."""

    def __init__(
        self,
        guard: Optional[ASTGuard] = None,
        executor: Optional[WarehouseExecutor] = None,
        retriever: Optional[SchemaRetriever] = None,
        max_attempts: int = 3,
    ):
        self.guard = guard or ASTGuard()
        self.executor = executor or WarehouseExecutor()
        self.retriever = retriever or SchemaRetriever()
        self.max_attempts = max_attempts

    def repair_query(self, user_question: str, initial_sql: str) -> RepairTrajectory:
        """Run bounded repair loop feeding database errors and schema feedback."""
        current_sql = initial_sql.strip()
        steps: List[RepairStep] = []

        for attempt in range(1, self.max_attempts + 1):
            # 1. AST Guard Validation
            ast_res = self.guard.validate(current_sql)
            if not ast_res.is_valid:
                step = RepairStep(
                    attempt_number=attempt,
                    candidate_sql=current_sql,
                    ast_check=ast_res,
                    diagnosed_issue=f"AST Guard Blocked: [{ast_res.error_type}] {ast_res.reason}",
                )
                steps.append(step)

                # Attempt programmatic rewrite based on AST failure
                next_sql = self._heal_ast_violation(current_sql, ast_res)
                if next_sql == current_sql:
                    break
                current_sql = next_sql
                continue

            # 2. Database Execution
            exec_res = self.executor.execute(ast_res.sanitized_sql or current_sql)
            step = RepairStep(
                attempt_number=attempt,
                candidate_sql=current_sql,
                ast_check=ast_res,
                execution_result=exec_res,
            )

            if exec_res.success:
                steps.append(step)
                # Compute diff between initial and healed SQL
                diff = "\n".join(
                    difflib.unified_diff(
                        initial_sql.splitlines(),
                        current_sql.splitlines(),
                        fromfile="initial_sql",
                        tofile="repaired_sql",
                        lineterm="",
                    )
                )
                return RepairTrajectory(
                    success=True,
                    total_attempts=attempt,
                    final_sql=current_sql,
                    steps=steps,
                    final_execution=exec_res,
                    sql_diff=diff if diff else None,
                )

            # 3. Execution Failed: Diagnose Error and Heal
            step.diagnosed_issue = f"Database Error: {exec_res.error_message}"
            steps.append(step)

            next_sql = self._heal_execution_error(
                current_sql, exec_res.error_message or "", user_question
            )
            if next_sql == current_sql:
                break
            current_sql = next_sql

        diff = "\n".join(
            difflib.unified_diff(
                initial_sql.splitlines(),
                current_sql.splitlines(),
                fromfile="initial_sql",
                tofile="failed_sql",
                lineterm="",
            )
        )
        return RepairTrajectory(
            success=False,
            total_attempts=len(steps),
            final_sql=current_sql,
            steps=steps,
            final_execution=steps[-1].execution_result if steps else None,
            sql_diff=diff if diff else None,
        )

    def _heal_ast_violation(self, sql: str, ast_res: ASTCheckResult) -> str:
        """Heals common AST guard violations like missing partition filters or PII references."""
        # 1. Missing partition filter on fact table -> append WHERE filter or limit
        if ast_res.error_type == "MISSING_PARTITION_FILTER":
            # If query has GROUP BY / ORDER BY / LIMIT, insert into WHERE before them
            clause_match = re.search(
                r"(\s+GROUP\s+BY|\s+ORDER\s+BY|\s+LIMIT|;|$)", sql, flags=re.IGNORECASE
            )
            pos = clause_match.start() if clause_match and clause_match.start() > 0 else len(sql)
            before = sql[:pos].rstrip()
            after = sql[pos:]
            if "WHERE" not in before.upper():
                return f"{before} WHERE ingested_at >= '2026-01-01' {after}".strip()
            else:
                return f"{before} AND ingested_at >= '2026-01-01' {after}".strip()

        # 2. PII column reference -> substitute with pseudonymized hash
        if ast_res.error_type == "PII_COLUMN_ACCESS":
            repaired = sql
            repaired = re.sub(r"\bemail\b", "email_hash", repaired, flags=re.IGNORECASE)
            repaired = re.sub(r"\braw_email\b", "email_hash", repaired, flags=re.IGNORECASE)
            repaired = re.sub(r"\bphone\b", "phone_hash", repaired, flags=re.IGNORECASE)
            repaired = re.sub(r"\braw_phone\b", "phone_hash", repaired, flags=re.IGNORECASE)
            return repaired

        return sql

    def _heal_execution_error(self, sql: str, error_msg: str, question: str) -> str:
        """Heals common SQL execution errors using database error feedback and suggestions."""
        repaired = sql

        # Check for DuckDB native fuzzy suggestions: Did you mean "xxx"?
        did_you_mean = re.search(r'Did you mean "([^"]+)"\?', error_msg)

        # Candidate bindings from DuckDB: Candidate bindings: "amount_eur", "amount_cents", ...
        candidate_bindings_match = re.search(r"Candidate bindings:\s*([^\n]+)", error_msg)
        candidate_bindings = (
            re.findall(r'"([^"]+)"', candidate_bindings_match.group(1))
            if candidate_bindings_match
            else []
        )

        # Case 1: Table not found error
        table_not_found = re.search(
            r'Table with name ["\']?(\w+)["\']? does not exist', error_msg, re.IGNORECASE
        )
        if table_not_found:
            wrong_table = table_not_found.group(1)
            replacement_table = did_you_mean.group(1) if did_you_mean else None
            if not replacement_table:
                if wrong_table.lower() == "orders":
                    replacement_table = "fct_orders"
                elif wrong_table.lower() == "customers":
                    replacement_table = "dim_customers_scd2"
                elif wrong_table.lower() == "merchants":
                    replacement_table = "dim_merchants"
            if replacement_table:
                repaired = re.sub(
                    rf"\b{wrong_table}\b", replacement_table, repaired, flags=re.IGNORECASE
                )
                if replacement_table == "dim_customers_scd2" and "is_current" not in repaired:
                    if "WHERE" in repaired.upper():
                        repaired = re.sub(
                            r"\bWHERE\b",
                            "WHERE dim_customers_scd2.is_current = TRUE AND",
                            repaired,
                            count=1,
                            flags=re.IGNORECASE,
                        )
                    else:
                        repaired = (
                            f"{repaired.rstrip(';')} WHERE dim_customers_scd2.is_current = TRUE;"
                        )
                return repaired

        # Case 2: Column not found error
        col_not_found = re.search(
            r'(?:Column with name|Referenced column)\s*["\']?(\w+)["\']?\s*not found',
            error_msg,
            re.IGNORECASE,
        )
        if col_not_found:
            wrong_col = col_not_found.group(1)
            replacement_col = did_you_mean.group(1) if did_you_mean else None
            if not replacement_col and candidate_bindings:
                replacement_col = candidate_bindings[0]
            if not replacement_col:
                if wrong_col.lower() in ("country", "cust_country"):
                    replacement_col = (
                        "customer_country" if "fct_orders" in repaired else "address_country"
                    )
            if replacement_col:
                return re.sub(rf"\b{wrong_col}\b", replacement_col, repaired, flags=re.IGNORECASE)

        # Case 3: Group By mismatch (non-aggregated column must appear in GROUP BY)
        match_group_by = re.search(
            r'column "(.*?)" must appear in the GROUP BY clause', error_msg, re.IGNORECASE
        )
        if match_group_by:
            missing_col = match_group_by.group(1)
            if "GROUP BY" in repaired.upper():
                repaired = re.sub(
                    r"GROUP BY\s+(.*?)(\s+ORDER|\s+LIMIT|;|$)",
                    rf"GROUP BY \1, {missing_col}\2",
                    repaired,
                    flags=re.IGNORECASE,
                )
            else:
                repaired = re.sub(
                    r"(\s+ORDER|\s+LIMIT|;|$)",
                    rf" GROUP BY {missing_col}\1",
                    repaired,
                    count=1,
                    flags=re.IGNORECASE,
                )
            return repaired

        # Case 4: Division by zero or integer division
        if "division by zero" in error_msg.lower():
            repaired = re.sub(r"/(\s*\w+)", r"/ NULLIF(\1, 0)", repaired)
            return repaired

        return repaired
