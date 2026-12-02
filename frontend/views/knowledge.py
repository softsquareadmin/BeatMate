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
        hint(
            "Use known business context and catalogue records to resolve brands; ownership is never inferred from speaker role alone."
        )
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


@st.dialog("Import products CSV")
def import_products_dialog():
    st.caption("Use exported column headings. List fields use | separators. Imports append rows atomically.")
    file = st.file_uploader("CSV file", type=["csv"], key="csv:products")
    if st.button("Import records", disabled=not file, key="import:products"):
        try:
            result = api.post(
                "/knowledge/products/csv/import",
                files={"file": (file.name, file.getvalue(), "text/csv")},
            )
            success(f"Imported {result['imported']} records.")
        except api.APIError as error:
            st.error(str(error))


def products_table(rows):
    widths = [1, 1.4, 1.2, 1.5, 2.2, 0.55, 0.55]
    with st.container(key="products_table"):
        with st.container(key="products_header"):
            for cell, label in zip(
                st.columns([*widths[:5], sum(widths[5:])]),
                ["sku", "name", "brand", "packs", "aliases", "actions"],
                strict=True,
            ):
                cell.markdown(escape(label))
        for row in rows:
            data = row["data"]
            with st.container(key="product_row_" + row["id"]):
                cells = st.columns(widths)
                for cell, field in zip(cells[:3], ["sku", "name", "brand"], strict=True):
                    cell.markdown(
                        '<div class="bm-product-cell">' + escape(data.get(field, "")) + "</div>",
                        unsafe_allow_html=True,
                    )
                for cell, field in zip(cells[3:5], ["packs", "aliases"], strict=True):
                    tags = " ".join(
                        '<span class="bm-product-tag">' + escape(value) + "</span>"
                        for value in data.get(field, [])
                    )
                    cell.markdown('<div class="bm-product-cell">' + tags + "</div>", unsafe_allow_html=True)
                if cells[5].button(
                    "", icon=":material/edit:", key="edit_product:" + row["id"], help="Edit " + row["name"]
                ):
                    product_dialog(row)
                if cells[6].button(
                    "",
                    icon=":material/delete:",
                    key="delete_product:" + row["id"],
                    help="Delete " + row["name"],
                ):
                    delete_dialog("products", row)


def catalogue(kind):
    is_product = kind == "products"
    section_description(
        "Maintain your own products and brands."
        if is_product
        else "Maintain approved offers and their effective dates.",
    )
    rows = api.get(f"/knowledge/{kind}")
    if is_product:
        add, import_csv, export_csv = st.columns([1, 1.4, 1.4])
        if add.button("+ Add product", type="primary"):
            product_dialog()
        if import_csv.button("Import CSV", use_container_width=True):
            import_products_dialog()
        export_csv.download_button(
            "Export CSV",
            api.get("/knowledge/products/csv/export", binary=True),
            file_name="products.csv",
            mime="text/csv",
            use_container_width=True,
        )
        if rows:
            products_table(rows)
        else:
            hint("No products yet. Add a product or import a CSV.")
        return
    c1, c2 = st.columns([1, 1])
    if c1.button("＋ Add product" if is_product else "＋ Add scheme", type="primary"):
        (product_dialog if is_product else scheme_dialog)()
    c2.download_button(
        "Export CSV",
        api.get(f"/knowledge/{kind}/csv/export", binary=True),
        file_name=f"{kind}.csv",
        mime="text/csv",
        use_container_width=True,
    )
    with st.expander("Import CSV"):
        st.caption(
            "Use exported column headings. List fields use | separators. Imports append rows atomically."
        )
        file = st.file_uploader("CSV file", type=["csv"], key="csv:" + kind)
        if st.button("Import records", disabled=not file, key="import:" + kind):
            result = api.post(
                f"/knowledge/{kind}/csv/import", files={"file": (file.name, file.getvalue(), "text/csv")}
            )
            success(f"Imported {result['imported']} records.")
    if not rows:
        hint("No records yet. Add a record or import a CSV.")
    else:
        st.dataframe([{**row["data"]} for row in rows], use_container_width=True, hide_index=True)
        selected_id = st.selectbox(
            "Select record to edit or remove",
            [r["id"] for r in rows],
            format_func=lambda rid: next(
                r["name"] + (" · " + r["data"].get("sku", "") if r["data"].get("sku") else "")
                for r in rows
                if r["id"] == rid
            ),
        )
        row = next(r for r in rows if r["id"] == selected_id)
        c1, c2 = st.columns(2)
        if c1.button("Edit selected record", use_container_width=True):
            (product_dialog if is_product else scheme_dialog)(row)
        if c2.button("Remove selected record", use_container_width=True):
            delete_dialog(kind, row)


def render():
    title("Business Knowledge", "Maintain reusable organization-level business knowledge.")
    left, right = st.columns([1, 3.35], gap="medium")
    with left, st.container(key="knowledge_sidebar"), st.container(border=True, key="card_knowledge_sidebar"):
        st.caption("BUSINESS KNOWLEDGE")
        st.caption("Shared across configurations")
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
