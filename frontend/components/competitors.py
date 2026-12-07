"""Compact competitor intelligence with original evidence in drill-down dialogs."""

from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from backend.app.repositories.common import organization_id
from frontend.components import analytics as ui
from frontend.components.overview import heading, icon, plot


def open_detail(competitor="", product="", mode="profile"):
    reset_record_pages()
    st.session_state["competitor:detail"] = dict(competitor=competitor, product=product, mode=mode)


def reset_record_pages():
    for key in list(st.session_state):
        if key.startswith("competitor:record_page:"):
            del st.session_state[key]


def kpis(metrics):
    cards = []
    for key, symbol in (
        ("brands", "trophy"),
        ("mentions", "mic"),
        ("unresolved", "bulb"),
        ("objection_resolution", "bars"),
    ):
        m = metrics[key]
        value, delta, previous = m["value"], m.get("delta"), m.get("previous")
        display = (
            "N/A"
            if value is None
            else f"{value:,.1f}".removesuffix(".0") + ("%" if key == "objection_resolution" else "")
        )
        hint, color = "No comparable previous period", "neutral"
        if delta is not None:
            hint = (
                f"{delta:+.1f} percentage points"
                if key == "objection_resolution"
                else f"{100 * delta / previous:+.0f}% vs previous period"
                if previous
                else "Previous period: 0"
            )
            # Increased competitor observations alone are neither a win nor a loss.
            if key == "objection_resolution":
                color = "up" if delta > 0 else "down" if delta < 0 else "neutral"
            elif key == "unresolved":
                color = "down" if delta > 0 else "up" if delta < 0 else "neutral"
        tooltip = "Conversation mentions are not market share."
        if key == "unresolved":
            tooltip = "Unresolved objections are not confirmed lost sales."
        if key == "objection_resolution":
            sample = m.get("denominator") or 0
            hint = f"{sample:g} objections with known outcomes" + (
                f" · {delta:+.1f}\u00a0pp" if delta is not None else ""
            )
            tooltip = "Fully resolved / known resolution outcomes. Partial and unresolved remain in the denominator; unknown is excluded."
        cards.append(
            f'<article class="bm-exec-kpi" title="{escape(tooltip)}">{icon(symbol)}<div><small>{escape(m["label"])}</small><strong>{display}</strong><p class="{color}">{escape(hint)}</p></div></article>'
        )
    st.markdown('<div class="bm-exec-kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)


def radar(rows):
    rows = rows[:5][::-1]
    if not rows:
        st.info("No identified competitor brands in this selection.")
        return
    fig = go.Figure(
        go.Bar(
            y=[r["key"] for r in rows],
            x=[r["conversations"] for r in rows],
            orientation="h",
            marker_color="#347BD7",
            text=[
                str(r["conversations"]) + (f" {r['delta']:+g}" if r["delta"] is not None else "")
                for r in rows
            ],
            textposition="outside",
            customdata=[
                [
                    r["key"],
                    "N/A" if r["prevalence"] is None else f"{r['prevalence']:g}%",
                    r["sample"],
                    escape(", ".join(r["products"]) or "No own product linked"),
                    r["retailer_conversations"],
                    "Unavailable" if r["previous"] is None else str(r["previous"]),
                    escape(r["name"]),
                ]
                for r in rows
            ],
            hovertemplate="%{customdata[6]}<br>%{x} distinct conversations<br>Prevalence: %{customdata[1]} / %{customdata[2]} assessable conversations<br>Products: %{customdata[3]}<br>%{customdata[4]} identified-retailer conversations<br>Previous period: %{customdata[5]}<extra></extra>",
        )
    )
    fig.update_traces(width=0.55)
    fig.update_yaxes(
        tickvals=[r["key"] for r in rows],
        ticktext=[
            escape(r["name"] if len(r["name"]) <= 22 else r["name"][:12] + "…" + r["name"][-9:]) for r in rows
        ],
    )
    fig.update_xaxes(
        title="Conversations",
        range=[0, max(r["conversations"] for r in rows) * 1.4],
        gridcolor="#E5EBF4",
        dtick=1 if max(r["conversations"] for r in rows) < 6 else None,
    )

    def selected():
        points = st.session_state["competitor_radar_plot"]["selection"]["points"]
        if points:
            open_detail(points[0]["customdata"][0])

    plot(fig, "competitor_radar_plot", on_select=selected, selection_mode="points")
    st.caption(
        "Distinct conversations per brand; signed changes compare the previous period. A visit can mention several brands."
    )


def matrix(rows):
    if not rows:
        st.info("No product–competitor associations are available for this selection.")
        return
    brands = list(dict.fromkeys((r["competitor_key"], r["competitor"]) for r in rows))[:5]
    scores = {}
    for row in rows:
        scores.setdefault((row["product_key"], row["product"]), 0)
        scores[row["product_key"], row["product"]] += row["count"] or 0
    products = sorted(scores, key=lambda p: (-scores[p], p[1]))[:5]
    lookup = {(r["product_key"], r["competitor_key"]): r for r in rows}
    maximum = max((r["count"] or 0 for r in rows), default=0)
    css = [
        f".st-key-competitive_matrix_grid{{--bm-competitor-cols:minmax(135px,1.8fr) repeat({len(brands)},minmax(64px,1fr));--bm-competitor-minwidth:{135 + 69 * len(brands)}px}}"
    ]
    for i, (product, _title) in enumerate(products):
        for j, (brand, _name) in enumerate(brands):
            value = lookup[product, brand]["count"]
            background = (
                "repeating-linear-gradient(135deg,#FAFBFD,#FAFBFD 5px,#E3E8EF 5px,#E3E8EF 7px)"
                if value is None
                else "#EDF0F5"
                if value == 0
                else "#FFEDCA"
                if value / maximum <= 0.33
                else "#FFD4B0"
                if value / maximum <= 0.67
                else "#F3B0B3"
            )
            css.append(f".st-key-competitor_cell_{i}_{j} button{{background:{background}!important}}")
    st.markdown("<style>" + "".join(css) + "</style>", unsafe_allow_html=True)
    with st.container(key="competitive_matrix_grid"):
        labels = "<span>Own product / pack</span>" + "".join(
            f'<span title="{escape(name)}">{escape(name)}</span>' for _key, name in brands
        )
        st.markdown('<div class="bm-competitor-matrix-head">' + labels + "</div>", unsafe_allow_html=True)
        for i, (product, title) in enumerate(products):
            with st.container(key=f"competitor_matrix_row_{i}"):
                columns = st.columns([1.8] + [1] * len(brands), gap="small", vertical_alignment="center")
                columns[0].markdown(
                    f'<div class="bm-competitor-product" title="{escape(title)}">{escape(title)}</div>',
                    unsafe_allow_html=True,
                )
                for j, (brand, name) in enumerate(brands):
                    cell = lookup[product, brand]
                    columns[j + 1].button(
                        "N/A" if cell["count"] is None else str(cell["count"]),
                        key=f"competitor_cell_{i}_{j}",
                        help=f"{title} · {name} · {cell['sample']} assessable product conversations. Open supporting intelligence.",
                        width="stretch",
                        on_click=open_detail,
                        args=(brand, product, "pair"),
                    )
    st.markdown(
        '<div class="bm-competitor-scale"><span><i style="background:#EDF0F5"></i>0 observed</span><span><i style="background:#FFEDCA"></i>Fewer</span><span><i style="background:#FFD4B0"></i></span><span><i style="background:#F3B0B3"></i>More mentions</span><span>N/A: unavailable</span></div>',
        unsafe_allow_html=True,
    )
    st.caption(
        "Conversation-derived associations, not verified competitive strength. "
        + ("Scroll horizontally for more brands. " if len(brands) > 3 else "")
        + "Tap a cell for evidence."
    )


def preference_chart(rows):
    rows = rows[:5][::-1]
    if not rows:
        st.info("No preference reasons were recorded for this selection.")
        return
    fig = go.Figure(
        go.Bar(
            y=[r["name"] for r in rows],
            x=[r["count"] for r in rows],
            orientation="h",
            marker_color="#347BD7",
            text=[r["count"] for r in rows],
            textposition="outside",
            customdata=[
                [
                    escape("; ".join(r["examples"][:3])),
                    escape(", ".join(k.replace("_", " ") for k in r["sources"])),
                ]
                for r in rows
            ],
            hovertemplate="%{y}<br>%{x} distinct conversations<br>Original reasons: %{customdata[0]}<br>Sources: %{customdata[1]}<extra></extra>",
        )
    )
    fig.update_traces(width=0.55)
    fig.update_xaxes(
        title="Conversations",
        range=[0, max(r["count"] for r in rows) * 1.2],
        gridcolor="#E5EBF4",
        dtick=1 if max(r["count"] for r in rows) < 6 else None,
    )
    plot(fig, "competitor_preferences_plot")


def action_cards(rows, key):
    if not rows:
        st.info("No recurring competitive signals meet the evidence threshold in this period.")
    for i, row in enumerate(rows):
        st.markdown(
            f'<div class="bm-competitor-insight"><span class="bm-competitor-action">{escape(row["action"])}</span><strong>{escape(row["title"])}</strong><p>{escape(row["description"])}</p><p>{escape(row["recommendation"])}</p></div>',
            unsafe_allow_html=True,
        )
        st.button(
            "Review evidence →",
            key=f"{key}_{i}",
            type="tertiary",
            on_click=open_detail,
            args=(row["competitor"], "", row["mode"]),
        )


def load(query, revision):
    return ui.cached("/analytics/competitors", query, revision, str(organization_id()))


@st.dialog("Competitor intelligence", width="large")
def details(params, revision, competitor="", product="", mode="profile"):
    base = load(params, revision)
    options = {r["key"]: r["name"] for r in base["datasets"]["competitor_radar"]}
    query = {**params}
    if not competitor:
        if mode == "profile":
            st.dataframe(
                [
                    {
                        "Competitor": r["name"],
                        "Conversations": r["conversations"],
                        "Mention prevalence %": r["prevalence"],
                        "Assessed conversations": r["sample"],
                    }
                    for r in base["datasets"]["competitor_radar"]
                ],
                hide_index=True,
                width="stretch",
            )
        competitor = st.selectbox(
            "Competitor brand",
            [""] + list(options),
            format_func=lambda k: options.get(k, "All competitors"),
            on_change=reset_record_pages,
        )
    if competitor:
        query["competitor"] = competitor
        st.subheader(options.get(competitor, "Selected competitor"))
    if product:
        query["product"] = product
    data = load(query, revision)
    d = data["datasets"]
    product_options = {r["product_key"]: r["product"] for r in d["competitive_matrix"]}
    if product:
        st.write("**Comparable own product:** " + product_options.get(product, "Selected product / pack"))
    st.caption(
        "Conversation-derived intelligence and reported commercial terms; not independently verified market or transaction data."
    )
    if d["competitor_context"][0]["uncertain_records"]:
        st.caption("Uncertain brand identities remain unassigned and are excluded from brand rankings.")
    ui.kpis(data["metrics"], ["brands", "mentions", "unresolved", "objection_resolution"])
    views = [
        "Profile & trends",
        "Full competitive matrix",
        "Preference reasons",
        "Reported prices & offers",
        "Comparable prices",
        "Competitive objections",
        "Brand switching context",
        "Recommendations",
        "Supporting conversations",
    ]
    default = {"pair": 3, "matrix": 1, "preferences": 2, "objections": 5, "recommendations": 7}.get(mode, 0)
    view = st.selectbox("Explore", views, index=default)
    if view == "Profile & trends":
        trends = [r for r in d["competitor_trends"] if not competitor or r["competitor_key"] == competitor]
        valid = [r for r in trends if r["count"] is not None]
        if len({r["date"] for r in valid}) >= 2:
            fig = go.Figure()
            for brand in dict.fromkeys(r["competitor_key"] for r in valid):
                rows = [r for r in trends if r["competitor_key"] == brand]
                if sum(r["count"] is not None for r in rows) < 2:
                    continue
                fig.add_trace(
                    go.Scatter(
                        x=[r["date"] for r in rows],
                        y=[r["count"] for r in rows],
                        name=options.get(brand, brand),
                        mode="lines+markers",
                        connectgaps=False,
                        customdata=[r["sample"] for r in rows],
                        hovertemplate="%{x}<br>%{y} conversations<br>%{customdata} assessable conversations<extra>%{fullData.name}</extra>",
                    )
                )
            fig.update_yaxes(title="Conversations", rangemode="tozero", dtick=1)
            plot(fig, "competitor_profile_trend")
            st.caption(
                "Mention counts by "
                + d["competitor_context"][0]["interval"]
                + "; periods below the evidence threshold are left unavailable."
            )
        else:
            st.info("At least two periods with sufficient assessed conversations are needed to show a trend.")
        st.write("**Associated own products**")
        st.dataframe(
            [
                {"Product / pack": name, "Competitor": row["name"]}
                for row in d["competitor_radar"]
                for name in row["products"]
            ],
            hide_index=True,
            width="stretch",
        )
        st.write("**Territory presence**")
        st.dataframe(
            [
                {
                    "Competitor": options.get(r["competitor_key"], r["competitor_key"]),
                    "Territory": r["name"],
                    "Conversations": r["count"],
                }
                for r in d["competitor_territories"]
            ],
            hide_index=True,
            width="stretch",
        )
    elif view == "Full competitive matrix":
        if d["competitive_matrix"]:
            frame = pd.DataFrame(d["competitive_matrix"])
            # Identity keys prevent two different products with the same display name merging.
            frame["Product / pack"] = frame["product"]
            table = frame.pivot(
                index=["product_key", "Product / pack"], columns="competitor", values="count"
            ).map(lambda x: "N/A" if pd.isna(x) else str(int(x)))
            table.index = table.index.get_level_values("Product / pack")
            st.dataframe(table, width="stretch")
            st.caption(
                "0 means no observed association in assessable product conversations. N/A means unavailable."
            )
            chosen = st.selectbox(
                "Own product / pack to inspect",
                [""] + list(product_options),
                format_func=lambda k: product_options.get(k, "All products"),
                on_change=reset_record_pages,
            )
            if chosen:
                query["product"] = chosen
    elif view == "Preference reasons":
        rows = [r for r in d["competitor_preferences"] if r["competitor_key"] == competitor]
        for row in rows:
            st.write(f"**{row['name']} · {row['count']} conversations**")
            for reason in row["examples"]:
                st.write(reason)
        if not rows:
            st.info("No preference reasons were recorded in this selection.")
        st.caption(
            "Ambiguous descriptions stay unclassified. Original wording and source attribution are retained below."
        )
    elif view == "Comparable prices":
        prices = d["competitor_prices"]
        st.caption(
            "Conversation-reported prices. Difference = own-brand price minus competitor price; calculated only for matching product meaning, pack, currency, pricing unit and price type. Boxes/cartons are not assumed equivalent."
        )
        if prices:
            st.dataframe(
                [
                    {
                        "Own product": r["product"],
                        "Competitor": r["competitor"],
                        "Competitor product": r["competitor_product"],
                        "Own pack": r["pack_size"],
                        "Competitor pack": r["competitor_pack_size"],
                        "Own price": r["own_price"],
                        "Competitor price": r["competitor_price"],
                        "Difference": r["difference"],
                        "Currency": r["currency"],
                        "Pricing unit": r["pricing_unit"],
                        "Price type": r["price_type"].replace("_", " "),
                        "Date": r["date"],
                        "Territory": r["territory"],
                    }
                    for r in prices
                ],
                hide_index=True,
                width="stretch",
            )
        else:
            st.info(
                "No comparable reported price pairs in this selection. Original reported prices remain available below."
            )
    elif view == "Competitive objections":
        outcomes = [r for r in d["competitor_outcomes"] if r["competitor_key"] == competitor]
        if any(r["count"] for r in outcomes):
            fig = go.Figure(
                go.Pie(
                    labels=[r["name"] for r in outcomes],
                    values=[r["count"] for r in outcomes],
                    hole=0.62,
                    marker_colors=["#34936F", "#E7B446", "#D77D86", "#A4ADBB"],
                    textinfo="label+value",
                )
            )
            plot(fig, "competitor_objection_outcomes")
        st.caption(
            "Providing a response does not establish resolution. Unknown outcomes are excluded from the resolution rate."
        )
    elif view == "Brand switching context":
        query["concern"] = "switching_condition"
        st.caption(
            "Conditions stated or interpreted in the same conversations. The stored findings have no direct competitor link; do not attribute them to a brand or treat them as confirmed conversions. Each record labels its source."
        )
    elif view == "Recommendations":
        for row in d["competitor_recommendations"]:
            st.write(f"**{row['action']} · {row['title']}**")
            st.write(row["description"])
            st.write(row["recommendation"])
        if not d["competitor_recommendations"]:
            st.info("No recommendations meet the evidence threshold in this selection.")
    topic = (
        "conversations"
        if view == "Supporting conversations"
        else "competitive_objections"
        if view == "Competitive objections"
        else "retailer_insights"
        if view == "Brand switching context"
        else "competitors"
    )
    page = st.number_input(
        "Supporting record page", min_value=1, step=1, key="competitor:record_page:" + topic
    )
    path = "/analytics/sessions" if topic == "conversations" else "/analytics/details/" + topic
    payload = ui.cached(path, {**query, "page": page}, revision, str(organization_id()))
    rows = payload["rows"] if topic == "conversations" else payload
    if not rows:
        st.caption("No matching stored records on this page.")
    for i, row in enumerate(rows):
        item = row.get("item", {})
        source = item.get("information_source") or item.get("finding_type")
        source = {"inference": "AI-supported inference", "retailer_statement": "Retailer statement"}.get(
            source, (source or "").replace("_", " ").capitalize()
        )
        title = item.get("objection") or item.get("competitor_name") or item.get("title") or "Conversation"
        with st.expander(f"{row['day']} · {row['store']} · {title}"):
            if source:
                st.caption(source)
            for label, value in (
                ("Associated competitor", row.get("linked_competitor_name")),
                ("Comparable own product", row.get("own_product_name")),
            ):
                if value:
                    st.write(f"**{label}:** {value}")
            for field in (
                "competitor_name",
                "identification_status",
                "product_name",
                "pack_size",
                "preference_reasons",
                "objection",
                "salesperson_response",
                "resolution",
                "recommended_response",
                "title",
                "description",
            ):
                value = item.get(field)
                if value is not None and value != []:
                    st.write(f"**{field.replace('_', ' ').title()}**")
                    st.write(value.replace("_", " ") if field == "resolution" else value)
            commercial = item.get("commercial_details", {})
            if commercial:
                st.write("**Conversation-reported commercial terms**")
                for field in (
                    "reported_price",
                    "currency",
                    "pricing_unit",
                    "price_type",
                    "reported_margin",
                    "promotions",
                ):
                    value = commercial.get(field)
                    st.write(
                        f"{field.replace('_', ' ').capitalize()}: {value if value is not None else 'Not reported'}"
                    )
            st.caption(
                f"Territory: {row.get('territory') or 'Unknown'} · Salesperson: {row.get('salesperson') or 'Unknown'}"
            )
            if st.button("Open stored conversation report", key=f"competitor_report_{i}"):
                st.session_state["competitor:report"] = (row["session_id"], row["run_id"])
                st.rerun(scope="app")


def render(data, params, revision):
    kpis(data["metrics"])
    d = data["datasets"]
    for kinds in (("radar", "matrix"), ("preferences", "insights")):
        for column, kind in zip(st.columns(2, gap="medium"), kinds, strict=True):
            with column, st.container(border=True, key="competitor_card_" + kind):
                if kind == "radar":
                    heading(
                        "Competitor Radar", "Brands mentioned across distinct analyzed conversations", "bars"
                    )
                    radar(d["competitor_radar"])
                    st.button(
                        "View competitor details →",
                        key="competitor_view_profiles",
                        type="tertiary",
                        on_click=open_detail,
                    )
                elif kind == "matrix":
                    heading(
                        "Competitive Threat Matrix", "Own products and associated competitor brands", "trophy"
                    )
                    matrix(d["competitive_matrix"])
                    st.button(
                        "View full competitive matrix →",
                        key="competitor_view_matrix",
                        type="tertiary",
                        on_click=open_detail,
                        args=("", "", "matrix"),
                    )
                elif kind == "preferences":
                    heading(
                        "Why Retailers Prefer Competitors",
                        "Reported commercial reasons, counted by conversation",
                        "people",
                    )
                    options = {r["key"]: r["name"] for r in d["competitor_radar"]}
                    key = "competitor:preference_brand"
                    if st.session_state.get(key, "") not in [""] + list(options):
                        st.session_state[key] = ""
                    chosen = st.selectbox(
                        "Preference reasons for",
                        [""] + list(options),
                        format_func=lambda k, labels=options: labels.get(k, "All competitors"),
                        key=key,
                        label_visibility="collapsed",
                    )
                    preference_chart(
                        [r for r in d["competitor_preferences"] if r["competitor_key"] == chosen]
                    )
                    st.button(
                        "View all preference reasons →",
                        key="competitor_view_preferences",
                        type="tertiary",
                        on_click=open_detail,
                        args=(chosen, "", "preferences"),
                    )
                else:
                    heading(
                        "Competitive Insights & Actions",
                        "Evidence-based priorities and recommended responses",
                        "bulb",
                    )
                    action_cards(d["competitor_actions"], "competitor_action")
                    st.button(
                        "View competitive recommendations →",
                        key="competitor_view_recommendations",
                        type="tertiary",
                        on_click=open_detail,
                        args=("", "", "recommendations"),
                    )
    pending = st.session_state.pop("competitor:detail", None)
    report = st.session_state.pop("competitor:report", None)
    if report:
        from frontend.views.analytics_dashboard import report_dialog

        report_dialog(*report)
    elif pending:
        details(params, revision, **pending)
