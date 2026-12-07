"""Compact manager dashboard with stored-data drill-down dialogs."""

from datetime import datetime
from html import escape

import plotly.graph_objects as go
import streamlit as st

from backend.app.repositories.common import organization_id
from backend.app.services.analytics import policy
from frontend.components import analytics as ui
from frontend.components.overview import heading, icon, plot


def request_detail(mode="performance", person="", criterion="", rubric=""):
    st.session_state["salesperson:detail"] = dict(
        mode=mode, person=person, criterion=criterion, rubric=rubric
    )


def kpis(data):
    cards = []
    labels = (
        ("active", "Active Salespersons", "people"),
        ("conversations", "Conversations Analyzed", "mic"),
        ("score", "Average Sales Effectiveness", "bars"),
        ("top_score", "Top Performer Score", "trophy"),
    )
    for key, title, symbol in labels:
        metric = data["metrics"][key]
        value = metric["value"]
        display = (
            "N/A"
            if value is None
            else f"{value:,.1f}".removesuffix(".0") + ("%" if key in {"score", "top_score"} else "")
        )
        hint, color = "", "neutral"
        delta = metric.get("delta")
        if delta is not None:
            previous = metric.get("previous")
            hint = (
                f"{delta:+.1f} percentage points"
                if key == "score"
                else f"{100 * delta / previous:+.0f}% vs previous period"
                if previous
                else ""
            )
            color = "up" if delta > 0 else "down" if delta < 0 else "neutral"
        if key == "score" and not hint:
            hint = "No comparable previous period"
        if key == "top_score":
            best = data["datasets"]["leaderboard"][:1]
            hint = best[0]["name"] if best else "Insufficient comparable assessments"
        sample = metric.get("denominator")
        tooltip = f"{sample:g} scored conversations" if sample is not None else title
        cards.append(
            f'<article class="bm-exec-kpi" title="{escape(tooltip)}">{icon(symbol)}<div><small>{title}</small><strong>{display}</strong><p class="{color}">{escape(hint)}</p></div></article>'
        )
    st.markdown('<div class="bm-exec-kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)


def score_color(score):
    return (
        "#269A66"
        if score >= policy()["skill_strong_score"] * 10
        else "#3179DB"
        if score >= policy()["skill_satisfactory_score"] * 10
        else "#D29E37"
    )


def leaderboard(rows, key, limit=5):
    if not rows:
        st.info(
            f"No comparable salesperson has {policy()['minimum_sample']} scored conversations yet. Adjust the filters or scoring version."
        )
        return
    with st.container(key="sales_leaderboard_" + key):
        st.markdown(
            '<div class="bm-sales-table-head"><span>#</span><span>Salesperson</span><span>Conversations</span><span>Effectiveness</span></div>',
            unsafe_allow_html=True,
        )
        for row in rows[:limit]:
            with st.container(key=f"sales_rank_{key}_{row['rank']}"):
                rank, name, count, score = st.columns([0.35, 1.7, 1, 1.45], vertical_alignment="center")
                rank.markdown(
                    f'<span class="bm-sales-rank medal-{min(row["rank"], 4)}">{row["rank"]}</span>',
                    unsafe_allow_html=True,
                )
                name.button(
                    row["name"],
                    key=f"sales_person_{key}_{row['rank']}",
                    type="tertiary",
                    on_click=request_detail,
                    args=("performance", row["name"]),
                )
                count.markdown(
                    f'<div class="bm-sales-count">{row["conversations"]:g}</div>', unsafe_allow_html=True
                )
                score.markdown(
                    f'<div class="bm-sales-score"><b>{row["score"]:.1f}%</b><span><i style="width:{row["score"]}%;background:{score_color(row["score"])}"></i></span></div>',
                    unsafe_allow_html=True,
                )


def trend(rows):
    valid = [r for r in rows if r["score"] is not None]
    if len(valid) < 2:
        st.info(
            "At least two time periods with sufficient comparable assessments are needed to show a trend."
        )
        return
    fig = go.Figure(
        go.Scatter(
            x=[r["date"] for r in rows],
            y=[r["score"] for r in rows],
            mode="lines+markers",
            line=dict(color="#1768EF", width=2.5),
            marker=dict(size=7, color="white", line=dict(color="#1768EF", width=2)),
            fill="tozeroy",
            fillcolor="rgba(35,117,241,.13)",
            connectgaps=False,
            customdata=[[r["assessed"]] for r in rows],
            hovertemplate="%{x}<br>Effectiveness: %{y:.1f}%<br>%{customdata[0]} scored conversations<extra></extra>",
        )
    )
    fig.update_yaxes(range=[0, 100], ticksuffix="%", gridcolor="#E2E8F1", title=None)
    fig.update_xaxes(
        title=None,
        type="category",
        tickvals=[r["date"] for r in rows],
        ticktext=[datetime.fromisoformat(r["date"]).strftime("%d %b") for r in rows],
    )
    plot(fig, "sales_team_trend")


def matrix(cells, people, key, limit=5, interactive=True):
    people = [p["name"] for p in people[:limit]]
    if not people or not cells:
        st.info("No eligible, compatible skill assessments in this period.")
        return
    criteria = list(dict.fromkeys((r["criterion_id"], r["criterion"]) for r in cells))
    criteria = criteria[:6] if limit == 5 else criteria
    by_cell = {(r["salesperson"], r["criterion_id"]): r for r in cells}
    with st.container(key="sales_skill_table_" + key):
        with st.container(key="sales_skill_header_" + key):
            columns = st.columns([1.5] + [1] * len(criteria), gap="small")
            columns[0].markdown("**Salesperson**")
            for column, (_cid, name) in zip(columns[1:], criteria, strict=True):
                column.markdown(f"**{escape(name)}**")
        for index, person in enumerate(people):
            with st.container(key=f"sales_skill_row_{key}_{index}"):
                columns = st.columns([1.5] + [1] * len(criteria), gap="small", vertical_alignment="center")
                columns[0].markdown(escape(person))
                for column, (cid, _name) in zip(columns[1:], criteria, strict=True):
                    row = by_cell.get((person, cid), {})
                    score = row.get("score")
                    sample = row.get("assessments", 0)
                    grade = (
                        "unavailable"
                        if score is None or sample < policy()["minimum_sample"]
                        else "strong"
                        if score >= policy()["skill_strong_score"]
                        else "good"
                        if score >= policy()["skill_satisfactory_score"]
                        else "focus"
                    )
                    with (
                        column,
                        st.container(
                            key=f"sales_skill_{grade}_{key}_{index}_{len(cid)}_{criteria.index((cid, _name))}"
                        ),
                    ):
                        st.button(
                            "N/A" if score is None else f"{score:.1f}",
                            key=f"sales_cell_{key}_{index}_{cid}",
                            help=f"{sample} assessments · {_name}",
                            type="tertiary",
                            use_container_width=True,
                            disabled=score is None or not interactive,
                            on_click=request_detail,
                            args=("skills", person, cid, row.get("rubric", "")),
                        )
    st.caption(
        f"Green ≥ {policy()['skill_strong_score']:g} · Amber ≥ {policy()['skill_satisfactory_score']:g} · Red: needs focus · Grey: unavailable or limited sample"
    )


@st.dialog("Salesperson performance details", width="large")
def details(params, revision, mode="performance", person="", criterion="", rubric=""):
    query = {
        **params,
        **({"salesperson": person} if person else {}),
        **({"rubric": rubric} if rubric else {}),
    }
    data = ui.cached("/analytics/salespersons", query, revision, str(organization_id()))
    if person:
        st.subheader(person)
        ui.kpis(data["metrics"], ["conversations", "score", "commitment", "acceptance"])
    if not person and mode == "performance":
        rows = data["datasets"]["salespersons"]
        # Only presentation labels are exported to the user's view.
        st.dataframe(
            [
                {
                    "Salesperson": r["name"],
                    "Conversations": r["conversations"],
                    "Effectiveness /100": r["score"],
                    "Purchase commitment %": r["commitment"],
                    "Product acceptance %": r["acceptance"],
                }
                for r in rows
            ],
            hide_index=True,
            use_container_width=True,
        )
        options = [r["name"] for r in rows]
        if not options:
            st.info("No analyzed conversations in these filters.")
            return
        person = st.selectbox("Salesperson", options)
        query["salesperson"] = person
    if mode == "skills" and not person:
        all_people = data["datasets"]["skill_people"]
        matrix_page = st.number_input(
            "Skill matrix page", min_value=1, max_value=max(1, (len(all_people) + 19) // 20), step=1
        )
        matrix(
            data["datasets"]["skill_matrix"],
            all_people[(matrix_page - 1) * 20 : matrix_page * 20],
            "sales_full_matrix",
            limit=20,
            interactive=False,
        )
        people = [r["name"] for r in data["datasets"]["skill_people"]]
        if not people:
            return
        person = st.selectbox("Salesperson", people)
        query["salesperson"] = person
        query["rubric"] = data["datasets"]["performance_context"][0]["matrix_rubric"]
    cells = [r for r in data["datasets"]["skill_matrix"] if not person or r["salesperson"] == person]
    criteria = {r["criterion_id"]: r["criterion"] for r in cells}
    if criterion:
        query["criterion"] = criterion
        st.caption(criteria.get(criterion, "Selected evaluation skill"))
    elif mode == "skills" and criteria:
        selected = st.selectbox(
            "Evaluation skill", [""] + list(criteria), format_func=lambda v: criteria.get(v, "All skills")
        )
        if selected:
            query["criterion"] = selected
    kind = st.selectbox(
        "Show stored records",
        ["evaluations", "coaching", "strengths", "conversations"],
        format_func=lambda v: {
            "evaluations": "Assessments and justifications",
            "coaching": "Coaching recommendations",
            "strengths": "Recorded strengths",
            "conversations": "Analyzed conversations",
        }[v],
    )
    page = st.number_input("Record page", min_value=1, step=1)
    path = "/analytics/sessions" if kind == "conversations" else "/analytics/details/" + kind
    response = ui.cached(path, {**query, "page": page}, revision, str(organization_id()))
    rows = response["rows"] if kind == "conversations" else response
    if not rows:
        st.info("No matching stored records on this page.")
    for i, row in enumerate(rows):
        with st.expander(f"{row['day']} · {row['store']} · {row['salesperson']}"):
            item = row.get("item", {})
            if item:
                for field in (
                    "score",
                    "applicability",
                    "justification",
                    "title",
                    "description",
                    "recommended_approach",
                    "suggested_response",
                ):
                    if item.get(field) is not None:
                        st.write(f"**{field.replace('_', ' ').title()}**")
                        st.write(item[field])
            else:
                st.write(f"Effectiveness: {row['score'] if row['score'] is not None else 'N/A'} / 100")
            if st.button("Open stored visit report", key=f"sales_report_{i}"):
                st.session_state["salesperson:report"] = (row["session_id"], row["run_id"])
                st.rerun(scope="app")


def render(data, params, revision):
    kpis(data)
    d = data["datasets"]
    context = d["performance_context"][0]
    if context["mixed_rubrics"]:
        st.caption(
            "Select a compatible assessment rubric to compare overall performance. The skill matrix uses the largest compatible scoring cohort."
        )
    for kinds in (("leaderboard", "trend"), ("matrix", "coaching")):
        columns = st.columns(2, gap="medium")
        for column, kind in zip(columns, kinds, strict=True):
            with column, st.container(border=True, key="sales_card_" + kind):
                if kind == "leaderboard":
                    heading(
                        "Salesperson Performance",
                        "Sales effectiveness based on analyzed conversations",
                        "trophy",
                    )
                    leaderboard(d["leaderboard"], "main")
                    st.button(
                        "View detailed performance →",
                        key="sales_view_leaderboard",
                        type="tertiary",
                        on_click=request_detail,
                    )
                elif kind == "trend":
                    heading("Sales Effectiveness Trend", "Average sales effectiveness over time", "bars")
                    trend(d["team_trend"])
                elif kind == "matrix":
                    heading(
                        "Sales Skill Performance",
                        "Average applicable score across configured sales skills",
                        "box",
                    )
                    matrix(d["skill_matrix"], d["skill_people"], "sales_skill_matrix")
                    st.button(
                        "View skill details →",
                        key="sales_view_matrix",
                        type="tertiary",
                        on_click=request_detail,
                        args=("skills",),
                    )
                else:
                    heading("Coaching Priorities", "Key improvement opportunities for the team", "bulb")
                    if not d["coaching_priorities"]:
                        st.info("No coaching priorities meet the assessment threshold in this period.")
                    for index, row in enumerate(d["coaching_priorities"]):
                        st.markdown(
                            f'<div class="bm-sales-coaching"><span class="bm-sales-priority">{row["priority"]}</span><strong>{escape(row["criterion"])}</strong><p>Average {row["score"]:.1f} / 10 · {row["assessments"]} assessments</p><p>{escape(row["recommendation"][:180])}</p></div>',
                            unsafe_allow_html=True,
                        )
                        st.button(
                            "Review " + row["criterion"] + " →",
                            key=f"sales_coaching_{index}",
                            type="tertiary",
                            on_click=request_detail,
                            args=("coaching", "", row["criterion_id"], row["rubric"]),
                        )
                    st.button(
                        "View coaching recommendations →",
                        key="sales_view_coaching",
                        type="tertiary",
                        on_click=request_detail,
                        args=("coaching",),
                    )
    pending = st.session_state.pop("salesperson:detail", None)
    report = st.session_state.pop("salesperson:report", None)
    if report:
        from frontend.views.analytics_dashboard import report_dialog

        report_dialog(*report)
    elif pending:
        details(params, revision, **pending)
