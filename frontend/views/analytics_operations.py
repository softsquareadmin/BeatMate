from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

from frontend.components import analytics as ui
from frontend.components.design import section
from frontend.services import api


def render():
    section("Platform Operations", "Processing reliability and usage, separate from commercial outcomes.")
    with st.container(key="analytics_operations"):
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
        dates = st.date_input("Operations reporting dates", value=(today - timedelta(days=29), today))
        if len(dates) != 2:
            st.info("Select both reporting dates.")
            return
        data = api.get("/analytics/operations", params={"start": str(dates[0]), "end": str(dates[1])})
        values = data["latency"]
        metrics = {
            k: {"label": label, "value": values.get(k), "unit": unit}
            for k, label, unit in (
                ("runs", "Processing runs", ""),
                ("completed", "Completed runs", ""),
                ("p50_seconds", "P50 latency", " s"),
                ("p95_seconds", "P95 latency", " s"),
            )
        }
        ui.kpis(metrics, list(metrics))
        st.caption(
            f"Successfully processed recording minutes: {float(data['volume'].get('minutes') or 0):,.1f} · Mean latency: {values.get('mean_seconds') if values.get('mean_seconds') is not None else 'N/A'} seconds"
        )
        section("Cost trends", "Separate series retain currency, stage and reported/estimated status.")
        trend = [{**r, "series": f"{r['stage']} · {r['currency']} · {r['cost_type']}"} for r in data["trend"]]
        ui.line(trend, "date", "cost", "series", "operations_cost_trend")
        allocations = defaultdict(lambda: {"cost": 0, "requests": 0, "priced": 0})
        for row in data["costs"]:
            key = row["currency"], row["cost_type"]
            allocations[key]["cost"] += row["cost"] or 0
            allocations[key]["requests"] += row["requests"]
            allocations[key]["priced"] += row["priced_requests"]
        allocated = []
        for (currency, cost_type), row in allocations.items():
            usable = currency != "unspecified" and row["priced"] == row["requests"]
            minutes, conversations = data["volume"].get("minutes"), data["volume"].get("conversations")
            allocated.append(
                {
                    "currency": currency,
                    "cost_type": cost_type,
                    "known_cost": row["cost"] if row["priced"] else None,
                    "priced_requests": row["priced"],
                    "requests": row["requests"],
                    "allocated_cost_per_minute": float(row["cost"] / float(minutes))
                    if usable and minutes
                    else None,
                    "allocated_cost_per_conversation": row["cost"] / conversations
                    if usable and conversations
                    else None,
                }
            )
        ui.table(allocated, "operations:allocation")
        section(
            "Cost and token availability",
            "Reported and estimated costs stay separate; missing values stay blank.",
        )
        ui.table(data["costs"], "operations:costs")
        section(
            "Reanalysis usage", "Additional runs are identified by creation order, independently of success."
        )
        ui.table(data["reanalysis"], "operations:reanalysis")
        section("Current backlog")
        ui.table(data["backlog"], "operations:backlog")
        section("Recent failures", "Latest 50 failures within the selected period.")
        ui.table(data["failures"], "operations:failures")
        for note in data["notes"]:
            st.caption(note)
