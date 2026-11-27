"""Interactive chart recommendation engine generating Plotly JSON specifications."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


class ChartRecommender:
    """Inspects query result sets and recommends suitable visualization specs."""

    @staticmethod
    def recommend(
        columns: List[str],
        rows: List[List[Any]],
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Synthesizes Plotly JSON configuration based on schema and value characteristics."""
        if not columns or not rows:
            return {"recommended": False, "reason": "Empty dataset."}

        # Transpose rows to columns
        col_data: Dict[str, List[Any]] = {
            col: [row[i] for row in rows] for i, col in enumerate(columns)
        }

        # Classify column types
        temporal_cols: List[str] = []
        numeric_cols: List[str] = []
        categorical_cols: List[str] = []

        for col, values in col_data.items():
            col_lower = col.lower()
            sample = [v for v in values if v is not None]
            if not sample:
                continue

            # Check if temporal (match date/time tokens or _at suffixes, avoiding substring false positives like 'rate')
            is_temporal = any(
                token in col_lower for token in ["date", "month", "year", "timestamp", "time_"]
            ) or col_lower.endswith(("_at", "_date", "_time", "_day", "_month", "_year"))
            if is_temporal:
                temporal_cols.append(col)
            elif all(isinstance(v, (int, float)) for v in sample):
                numeric_cols.append(col)
            else:
                categorical_cols.append(col)

        # 1. Temporal Line Chart (Date/Time + Metric)
        if temporal_cols and numeric_cols:
            x_col = temporal_cols[0]
            y_col = numeric_cols[0]
            return {
                "recommended": True,
                "chart_type": "line",
                "plotly_spec": {
                    "data": [
                        {
                            "x": col_data[x_col],
                            "y": col_data[y_col],
                            "type": "scatter",
                            "mode": "lines+markers",
                            "name": y_col,
                            "line": {"color": "#3B82F6", "width": 3},
                            "marker": {"size": 6},
                        }
                    ],
                    "layout": {
                        "title": title
                        or f"{y_col.replace('_', ' ').title()} over {x_col.replace('_', ' ').title()}",
                        "xaxis": {"title": x_col.replace("_", " ").title()},
                        "yaxis": {"title": y_col.replace("_", " ").title()},
                        "template": "plotly_white",
                        "autosize": True,
                    },
                },
            }

        # 2. Categorical Bar Chart (Category + Metric)
        if categorical_cols and numeric_cols:
            cat_col = categorical_cols[0]
            num_col = numeric_cols[0]
            unique_count = len(set(col_data[cat_col]))

            # Bar chart for low-to-medium cardinality
            if unique_count <= 25:
                return {
                    "recommended": True,
                    "chart_type": "bar",
                    "plotly_spec": {
                        "data": [
                            {
                                "x": col_data[cat_col],
                                "y": col_data[num_col],
                                "type": "bar",
                                "name": num_col,
                                "marker": {"color": "#10B981"},
                            }
                        ],
                        "layout": {
                            "title": title
                            or f"{num_col.replace('_', ' ').title()} by {cat_col.replace('_', ' ').title()}",
                            "xaxis": {"title": cat_col.replace("_", " ").title()},
                            "yaxis": {"title": num_col.replace("_", " ").title()},
                            "template": "plotly_white",
                            "autosize": True,
                        },
                    },
                }

        # 3. Two Numeric Metrics -> Scatter Plot
        if len(numeric_cols) >= 2:
            x_col = numeric_cols[0]
            y_col = numeric_cols[1]
            return {
                "recommended": True,
                "chart_type": "scatter",
                "plotly_spec": {
                    "data": [
                        {
                            "x": col_data[x_col],
                            "y": col_data[y_col],
                            "type": "scatter",
                            "mode": "markers",
                            "marker": {"size": 8, "color": "#8B5CF6"},
                        }
                    ],
                    "layout": {
                        "title": title
                        or f"{y_col.replace('_', ' ').title()} vs {x_col.replace('_', ' ').title()}",
                        "xaxis": {"title": x_col.replace("_", " ").title()},
                        "yaxis": {"title": y_col.replace("_", " ").title()},
                        "template": "plotly_white",
                        "autosize": True,
                    },
                },
            }

        return {
            "recommended": False,
            "reason": "No optimal 2D chart mapping identified for column types.",
        }
