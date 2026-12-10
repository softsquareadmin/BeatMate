"""Small escaped-HTML primitives around native, editable Streamlit controls."""

from contextlib import contextmanager
from html import escape
from textwrap import shorten

import streamlit as st


def bullet(value):
    point = shorten(" ".join(str(value or "").split()), width=180, placeholder="…")
    st.markdown(
        f'<ul class="bm-report-bullets"><li>{text(point)}</li></ul>',
        unsafe_allow_html=True,
    )


def text(value):
    return escape(str(value)) if value is not None and value != "" else "—"


def pill(value):
    key = str(value or "unknown").lower().replace(" ", "_")
    tone = (
        "green"
        if key in {"accepted", "matched", "resolved", "successful", "assessed", "eligible", "explained"}
        else "red"
        if key in {"rejected", "not_accepted", "mismatch", "unresolved", "not_explained"}
        else "amber"
        if key in {"deferred", "partially_resolved"}
        else "blue"
    )
    return f'<span class="bm-report-pill {tone}">{text(str(value or "Unknown").replace("_", " ").capitalize())}</span>'


@contextmanager
def card(title, key, subtitle=None, header_action=None):
    with st.container(border=True, key="card_report_" + key):
        heading = (
            f'<div class="bm-report-card-head"><h3>{text(title)}</h3>'
            + (f"<p>{text(subtitle)}</p>" if subtitle else "")
            + "</div>"
        )
        selected = None
        if header_action:
            with st.container(key="report_card_header_" + key):
                title_column, action_column = st.columns([4, 1], vertical_alignment="top")
                with title_column:
                    st.markdown(heading, unsafe_allow_html=True)
                with action_column:
                    selected = header_action()
        else:
            st.markdown(heading, unsafe_allow_html=True)
        yield selected


def table(headers, rows, *, highlight_rows=None):
    head = "".join(f"<th>{text(value)}</th>" for value in headers)
    highlighted = set(highlight_rows or [])
    body = "".join(
        ('<tr class="bm-report-row-mismatch">' if index in highlighted else "<tr>")
        + "".join(f"<td>{value}</td>" for value in row) + "</tr>"
        for index, row in enumerate(rows)
    )
    st.markdown(
        f'<div class="bm-report-table"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>',
        unsafe_allow_html=True,
    )


def note(message):
    st.markdown(f'<div class="bm-report-note">{text(message)}</div>', unsafe_allow_html=True)


def empty(message):
    st.markdown(f'<p class="bm-report-empty">{text(message)}</p>', unsafe_allow_html=True)


def insight(title, description, extra=None):
    st.markdown(
        f'<div class="bm-report-insight"><strong>{text(title)}</strong>'
        + (f"<p>{text(description)}</p>" if description else "")
        + (f"<small>{text(extra)}</small>" if extra else "")
        + "</div>",
        unsafe_allow_html=True,
    )


def expandable_list(items, key, render, empty_text):
    if not items:
        empty(empty_text)
        return
    expanded = st.session_state.get("report_more:" + key, False)
    for item in items if expanded else items[:3]:
        render(item)
    if len(items) > 3:
        st.button(
            "Show less" if expanded else f"Show more ({len(items) - 3})",
            key="report_more_button:" + key,
            on_click=_toggle_more,
            args=(key,),
        )


def _toggle_more(key):
    st.session_state["report_more:" + key] = not st.session_state.get("report_more:" + key, False)
