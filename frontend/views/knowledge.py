from datetime import date
from html import escape

import streamlit as st

from frontend.components.design import hint, section_description, success, title
from frontend.services import api

SECTIONS = ["Company Profile", "Products & Brands", "Schemes & Promotions"]


def split_list(text):
    return [part.strip() for part in text.split(",") if part.strip()]


def company_profile():
    data = api.get("/knowledge/company")
    section_description("Provide organization context shared across every analysis configuration.")
    with st.form("company_profile"):
        c1, c2 = st.columns(2)
        name = c1.text_input("Company name", data["name"])
        industry = c2.text_input("Industry", data["industry"])
        business_type = c1.text_input("Business type", data["business_type"])
        language = c2.selectbox(
            "Default report language",
            ["English", "Tamil", "Hindi", "Telugu"],
            index=["English", "Tamil", "Hindi", "Telugu"].index(data["report_language"])
            if data["report_language"] in ["English", "Tamil", "Hindi", "Telugu"]
            else 0,
        )
        aliases = st.text_input("Company / brand aliases (comma-separated)", ", ".join(data["aliases"]))
        context = st.text_area("Business context", data["context"], height=140)
        if st.form_submit_button("Save company profile", type="primary"):
            api.put(
                "/knowledge/company",
                json={
                    "name": name,
                    "industry": industry,
                    "business_type": business_type,
                    "report_language": language,
                    "aliases": split_list(aliases),
                    "context": context,
                },
            )
            success("Company profile saved.")


@st.dialog("Product details")
def product_dialog(row=None):
    data = (
        row["data"]
        if row
        else {"name": "", "brand": "", "sku": "", "aliases": [], "packs": [], "benefits": ""}
    )
    with st.form("product_details"):
        name = st.text_input("Product name", data["name"])
        brand = st.text_input("Brand", data["brand"])
        sku = st.text_input("SKU", data["sku"])
        aliases = st.text_input("Regional / spoken aliases (comma-separated)", ", ".join(data["aliases"]))
        packs = st.text_input("Available pack sizes (comma-separated)", ", ".join(data["packs"]))
        benefits = st.text_area("Approved product benefits", data["benefits"])
        if st.form_submit_button("Save product", type="primary"):
            payload = {
                "name": name,
                "brand": brand,
                "sku": sku,
                "aliases": split_list(aliases),
                "packs": split_list(packs),
                "benefits": benefits,
            }
            try:
                if row:
                    api.put(f"/knowledge/products/{row['id']}", json=payload)
                else:
                    api.post("/knowledge/products", json=payload)
                success("Product saved.")
            except api.APIError as error:
                st.error(str(error))


@st.dialog("Scheme details")
def scheme_dialog(row=None):
    data = (
        row["data"]
        if row
        else {
            "name": "",
            "product": "",
            "scheme_type": "",
            "terms": "",
            "start_date": None,
            "end_date": None,
            "territory": "",
            "eligibility": "",
        }
    )
    with st.form("scheme_details"):
        name = st.text_input("Scheme name", data["name"])
        product = st.text_input("Applicable product", data["product"])
        scheme_type = st.text_input("Scheme type", data["scheme_type"])
        terms = st.text_area("Scheme terms", data["terms"])
        c1, c2 = st.columns(2)
        start = c1.date_input(
            "Effective start date", date.fromisoformat(data["start_date"]) if data["start_date"] else None
        )
        end = c2.date_input(
            "Effective end date", date.fromisoformat(data["end_date"]) if data["end_date"] else None
        )
        territory = st.text_input("Territory (blank for all)", data["territory"])
        eligibility = st.text_area("Eligibility conditions", data["eligibility"])
        if st.form_submit_button("Save scheme", type="primary"):
            payload = {
                "name": name,
                "product": product,
                "scheme_type": scheme_type,
                "terms": terms,
                "start_date": start.isoformat() if start else None,
                "end_date": end.isoformat() if end else None,
                "territory": territory,
                "eligibility": eligibility,
            }
            try:
                if row:
                    api.put(f"/knowledge/schemes/{row['id']}", json=payload)
                else:
                    api.post("/knowledge/schemes", json=payload)
                success("Scheme saved.")
            except api.APIError as error:
                st.error(str(error))


@st.dialog("Confirm deletion")
def delete_dialog(kind, row):
    st.write(f"Delete **{row['name']}**? Historical knowledge snapshots remain available.")
    if st.button("Delete permanently", type="primary"):
        api.delete(f"/knowledge/{kind}/{row['id']}")
        success("Record deleted.")


@st.dialog("Import CSV")
def import_csv_dialog(kind):
    st.caption("Use exported column headings. List fields use | separators. Imports append rows atomically.")
    file = st.file_uploader("CSV file", type=["csv"], key="csv:" + kind)
    if st.button("Import records", disabled=not file, key="import:" + kind):
        try:
            result = api.post(
                f"/knowledge/{kind}/csv/import",
                files={"file": (file.name, file.getvalue(), "text/csv")},
            )
            success(f"Imported {result['imported']} records.")
        except api.APIError as error:
            st.error(str(error))


def catalogue_table(rows, kind):
    is_product = kind == "products"
    singular = "product" if is_product else "scheme"
    fields = ["sku", "name", "brand", "packs", "aliases"] if is_product else [
        "name", "product", "scheme_type", "terms", "start_date", "end_date", "territory", "eligibility"
    ]
    widths = [1, 1.4, 1.2, 1.5, 2.2, 0.55, 0.55] if is_product else [
        1.3, 1.1, 1, 2, 1, 1, 1, 1.4, 0.55, 0.55
    ]
    with st.container(key=kind + "_table"):
        with st.container(key=kind + "_header"):
            for cell, label in zip(
                st.columns([*widths[:-2], sum(widths[-2:])]),
                [*fields, "actions"],
                strict=True,
            ):
                cell.markdown(escape(label))
        for row in rows:
            data = row["data"]
            with st.container(key=singular + "_row_" + row["id"]):
                cells = st.columns(widths)
                for cell, field in zip(cells[:-2], fields, strict=True):
                    if is_product and field in ("packs", "aliases"):
                        content = " ".join(
                            '<span class="bm-product-tag">' + escape(value) + "</span>"
                            for value in data.get(field, [])
                        )
                    else:
                        content = escape(str(data.get(field) or ""))
                    cell.markdown('<div class="bm-product-cell">' + content + "</div>", unsafe_allow_html=True)
                if cells[-2].button(
                    "", icon=":material/edit:", key="edit_" + singular + ":" + row["id"], help="Edit " + row["name"]
                ):
                    (product_dialog if is_product else scheme_dialog)(row)
                if cells[-1].button(
                    "",
                    icon=":material/delete:",
                    key="delete_" + singular + ":" + row["id"],
                    help="Delete " + row["name"],
                ):
                    delete_dialog(kind, row)


def catalogue(kind):
    is_product = kind == "products"
    section_description(
        "Maintain your own products and brands."
        if is_product
        else "Maintain approved offers and their effective dates.",
    )
    rows = api.get(f"/knowledge/{kind}")
    with st.container(key="catalogue_actions_" + kind):
        add, import_csv, export_csv = st.columns([1, 1.4, 1.4])
        if add.button("＋ Add product" if is_product else "＋ Add scheme", type="primary"):
            (product_dialog if is_product else scheme_dialog)()
        if import_csv.button(
            "Import CSV", icon=":material/upload:", help="Import CSV", use_container_width=True,
        ):
            import_csv_dialog(kind)
        export_csv.download_button(
            "Export CSV",
            api.get(f"/knowledge/{kind}/csv/export", binary=True),
            file_name=f"{kind}.csv",
            mime="text/csv",
            icon=":material/download:",
            help="Export CSV",
            use_container_width=True,
        )
    if rows:
        catalogue_table(rows, kind)
    else:
        hint("No products yet. Add a product or import a CSV." if is_product else "No records yet. Add a record or import a CSV.")


def render():
    title("Business Knowledge", "Maintain reusable organization-level business knowledge.")
    left, right = st.columns([1, 3.35], gap="medium")
    with left, st.container(key="knowledge_sidebar"), st.container(border=True, key="card_knowledge_sidebar"):
        st.caption("BUSINESS KNOWLEDGE")
        st.session_state.setdefault("knowledge_section", SECTIONS[0])
        for item in SECTIONS:
            if st.button(
                item,
                use_container_width=True,
                type="primary" if item == st.session_state.knowledge_section else "secondary",
            ):
                st.session_state.knowledge_section = item
                st.rerun()
    with right:
        with st.container(border=True, key="card_knowledge_content"):
            if st.session_state.knowledge_section == "Company Profile":
                company_profile()
            else:
                catalogue(
                    "products" if st.session_state.knowledge_section == "Products & Brands" else "schemes"
                )
