"""Read-only report highlights derived from previously stored business findings."""

import re
from difflib import SequenceMatcher

from backend.app.ai.validation.business import normalized

CONDITION = re.compile(
    r"\b(if|unless|until|once|provided|subject to|depends? on|waiting for|pending|requires?|needs?|"
    r"willing to|may reconsider|will (?:buy|order|consider)|would (?:buy|order|consider)|"
    r"interested in|interest in|before (?:buying|ordering)|after .*?(?:expansion|renovation))\b",
    re.I,
)
FUTURE = re.compile(r"\b(future|later|expansion|expand|renovation|self.service|next season|seasonal)\b", re.I)
NO_INTEREST = re.compile(r"\b(no interest|not interested|never (?:buy|order)|will not (?:buy|order))\b", re.I)
UNCERTAIN_CONDITION = re.compile(
    r"\b(unclear if|unknown whether|not sure|no evidence of|interest is unknown)\b", re.I
)
TOPICS = (
    (
        "pricing",
        r"\b(pric\w*|rate|rates|cheaper|discount\w*)\b",
        "Competitive pricing",
        "Review the recorded price condition against comparable packs and approved commercial terms.",
        "Reported pricing differences may affect retailer confidence and commercial positioning.",
    ),
    (
        "profitability",
        r"\b(margin\w*|profit\w*)\b",
        "Retailer profitability",
        "Review the stated margin requirement against approved retailer terms.",
        "Reported margin concerns may affect the retailer's willingness to stock the range.",
    ),
    (
        "promotion",
        r"\b(offer\w*|scheme\w*|promotion\w*|festiv\w*|bundle\w*)\b",
        "Promotional benefits",
        "Present applicable approved benefits in relation to the recorded purchase condition.",
        "Reported promotional preferences can guide the choice and communication of approved offers.",
    ),
    (
        "supply",
        r"\b(supply|availability|delivery|distribution|interruption\w*)\b",
        "Reliable availability",
        "Review the stated availability or delivery requirement before the next proposal.",
        "Reported availability concerns may need follow-up with supply and distribution teams.",
    ),
    (
        "inventory",
        r"\b(stock\w*|inventory|slow.moving|assortment|varieties|variants)\b",
        "Stock and assortment",
        "Review the recorded stock position and suitable replenishment or trial quantities.",
        "Reported stock and assortment concerns can inform replenishment quantities and range selection.",
    ),
    (
        "credit",
        r"\b(credit|payment\w*)\b",
        "Credit and payment terms",
        "Review the stated payment condition against approved credit terms.",
        "Reported payment concerns may need a review of approved commercial terms.",
    ),
    (
        "demand",
        r"\b(demand|customer\w*|consumer\w*)\b",
        "Customer demand",
        "Use the recorded customer demand condition to guide the next product proposal.",
        "Reported customer preferences can inform product positioning and range planning.",
    ),
    (
        "brand",
        r"\b(brand|loyal\w*|established)\b",
        "Brand preference",
        "Address the recorded brand preference with relevant product differentiation.",
        "Reported brand preferences may indicate where clearer product differentiation is needed.",
    ),
    (
        "quality",
        r"\b(quality|taste|ingredient\w*)\b",
        "Product quality",
        "Review the stated product-quality requirement and relevant product information.",
        "Reported product experience can inform quality and product-management follow-up.",
    ),
)
CATEGORY_TOPICS = {
    "price_sensitivity": "pricing",
    "profitability": "profitability",
    "promotional_influence": "promotion",
    "customer_demand": "demand",
    "inventory": "inventory",
    "supply": "supply",
    "credit_payment": "credit",
    "brand_preference": "brand",
}


def purchase_condition(description):
    if UNCERTAIN_CONDITION.search(description):
        return False
    if re.search(r"\b(no interest|not interested|never (?:buy|order))\b", description, re.I):
        return False
    if NO_INTEREST.search(description) and not re.search(r"\b(until|unless|once|after)\b", description, re.I):
        return False
    return bool(CONDITION.search(description))


def topic_for(description, category=""):
    if FUTURE.search(description):
        return (
            "future",
            "Store or future purchase plans",
            "Follow up on the recorded timing or store-plan condition before reintroducing the products.",
            "Reported store plans may affect the timing and suitability of future product proposals.",
        )
    preferred = CATEGORY_TOPICS.get(category)
    for key, pattern, title, action, implication in TOPICS:
        if key == preferred or (not preferred and re.search(pattern, description, re.I)):
            return key, title, action, implication
    if category == "switching_condition":
        return (
            "switching",
            "Brand switching conditions",
            "Review the stated switching condition against approved offers and product positioning.",
            "Reported switching conditions can guide follow-up; they do not establish a conversion.",
        )
    return (
        "other",
        "Retailer purchase condition",
        "Review the recorded condition before the next product proposal.",
        "Review this retailer feedback with the relevant commercial team.",
    )


def same_finding(left, right):
    a, b = normalized(left), normalized(right)
    if a == b:
        return True
    # Small numerical or negation changes can alter a commercial finding entirely.
    if re.findall(r"\d+(?:\.\d+)?", left) != re.findall(r"\d+(?:\.\d+)?", right):
        return False
    if {w for w in a.split() if w in {"not", "no", "never"}} != {
        w for w in b.split() if w in {"not", "no", "never"}
    }:
        return False
    if topic_for(left)[0] != topic_for(right)[0]:
        return False
    return min(len(a.split()), len(b.split())) >= 6 and SequenceMatcher(None, a, b).ratio() >= 0.9


def _product_key(description, products):
    for product in sorted(products.values(), key=lambda p: len(p.get("product_name", "")), reverse=True):
        for name in (product.get("product_label"), product.get("product_name")):
            if name:
                description = re.sub(r"(?<!\w)" + re.escape(name) + r"(?!\w)", " ", description, flags=re.I)
    return description


def _merge(rows, products):
    grouped = []
    for row in rows:
        description = _product_key(row["description"], products)
        match = next(
            (
                old
                for old in grouped
                if old["classification"] == row["classification"]
                and same_finding(_product_key(old["description"], products), description)
            ),
            None,
        )
        if match:
            match["product_ids"] = list(dict.fromkeys(match["product_ids"] + row["product_ids"]))
            match["quantities"] = list(dict.fromkeys(match["quantities"] + row.get("quantities", [])))
            match["next_action"] = match.get("next_action") or row.get("next_action")
        else:
            grouped.append(
                {**row, "product_ids": list(row["product_ids"]), "quantities": row.get("quantities", [])}
            )
    for row in grouped:
        row["product_label"] = (
            ", ".join(products[pid]["product_label"] for pid in row["product_ids"] if pid in products)
            or "Product group not specified"
        )
    return grouped


def sales_highlights(products, opportunities, actions):
    rows = []
    followups = [a for a in actions if a.get("type") in {"recommended_follow_up", "next_visit_opportunity"}]

    def add(ids, classification, description, tone="amber", next_action=None, source="Stored finding"):
        ids = list(dict.fromkeys(pid for pid in ids if pid in products))
        if not ids or not description:
            return
        quantities = [
            f"{products[pid]['product_label']}: {products[pid]['order_details']}"
            for pid in ids
            if products[pid].get("outcome") == "accepted" and products[pid].get("order_details")
        ]
        rows.append(
            {
                "product_ids": ids,
                "classification": classification,
                "description": description,
                "tone": tone,
                "next_action": next_action,
                "quantities": quantities,
                "source": source,
            }
        )

    for item in opportunities:
        ids, kind, status = item.get("product_ids", []), item.get("type", ""), item.get("status")
        description = item.get("description", "")
        related = [a for a in followups if set(a.get("related_product_ids", [])) & set(ids)]
        next_action = related[0]["description"] if related else None
        observed = item.get("finding_type") == "observed"
        accepted = ids and all(products.get(pid, {}).get("outcome") == "accepted" for pid in ids)
        if status == "successful" and observed and accepted and kind in {"upsell", "cross_sell"}:
            add(
                ids,
                "Successful upsell" if kind == "upsell" else "Successful cross-sell",
                description,
                "green",
                source="Observed sales outcome",
            )
        elif kind.startswith("missed_"):
            add(
                ids,
                "Potential missed opportunity",
                description,
                "red" if observed else "amber",
                next_action or (description if not observed else None),
                "Observed opportunity" if observed else "Suggested opportunity",
            )
        elif status in {"deferred", "recommended"}:
            add(
                ids,
                "Future opportunity" if FUTURE.search(description) else "Follow-up opportunity",
                description,
                next_action=next_action or (description if not observed else None),
                source="Observed opportunity" if observed else "Suggested opportunity",
            )
    for item in followups:
        ids = item.get("related_product_ids", [])
        if not any(products.get(pid, {}).get("outcome") != "accepted" for pid in ids):
            continue
        description = item.get("description", "")
        if any(
            set(ids) & set(row["product_ids"])
            and (
                same_finding(description, row["description"])
                or same_finding(description, row.get("next_action") or "")
            )
            for row in rows
        ):
            continue
        add(
            ids,
            "Future opportunity" if FUTURE.search(description) else "Follow-up opportunity",
            description,
            next_action=description,
            source="Suggested follow-up",
        )
    for product in products.values():
        if product.get("outcome") not in {"deferred", "rejected", "discussed_only"}:
            continue
        if any(product["product_id"] in row["product_ids"] for row in rows):
            continue
        descriptions = [product.get("reason") or "", *product.get("purchase_barriers", [])]
        description = next((d for d in descriptions if purchase_condition(d)), None)
        if description:
            _, _, action, _ = topic_for(description)
            add(
                [product["product_id"]],
                "Future opportunity" if FUTURE.search(description) else "Conditional purchase interest",
                description,
                next_action=action,
            )
    rank = {"green": 0, "amber": 1, "red": 2}
    return sorted(_merge(rows, products), key=lambda row: rank[row["tone"]])


def retailer_highlights(products, insights):
    candidates = [dict(row) for row in insights]
    for product in products.values():
        if product.get("outcome") not in {"rejected", "deferred"}:
            continue
        for description in product.get("purchase_barriers", []):
            match = next(
                (row for row in candidates if same_finding(description, row.get("description", ""))), None
            )
            if match:
                match["related_product_ids"] = list(
                    dict.fromkeys(match.get("related_product_ids", []) + [product["product_id"]])
                )
            else:
                candidates.append(
                    {
                        "title": "Recorded purchase barrier",
                        "description": description,
                        "related_product_ids": [product["product_id"]],
                        "finding_type": "inference",
                        "category": "other",
                    }
                )
    triggers, feedback = [], []
    for item in candidates:
        description = item.get("description", "")
        if not description:
            continue
        category, title, action, implication = topic_for(description, item.get("category", ""))
        condition = purchase_condition(description) or (
            item.get("category") == "switching_condition"
            and not NO_INTEREST.search(description)
            and not UNCERTAIN_CONDITION.search(description)
        )
        source = {
            "retailer_statement": "Retailer-reported feedback · Paraphrased",
            "observation": "Recorded observation · Not a direct quotation",
            "inference": "AI-supported interpretation · Not a direct quotation",
        }.get(item.get("finding_type"), "Stored finding · Paraphrased")
        row = {
            "title": title if condition else item.get("title") or title,
            "category": title,
            "description": description,
            "next_action": action if condition else None,
            "business_implication": None if condition else implication,
            "source": source,
            "finding_type": item.get("finding_type", "unknown"),
            "product_ids": item.get("related_product_ids", []),
            "classification": "trigger" if condition else "feedback",
        }
        destination = triggers if condition else feedback
        match = next(
            (old for old in triggers + feedback if same_finding(old["description"], description)), None
        )
        if match:
            match["product_ids"] = list(dict.fromkeys(match["product_ids"] + row["product_ids"]))
            if item.get("finding_type") == "retailer_statement":
                match["source"] = source
                match["finding_type"] = item["finding_type"]
            if condition and match["classification"] == "feedback":
                feedback.remove(match)
                match.update(
                    classification="trigger",
                    title=title,
                    next_action=action,
                    business_implication=None,
                    source=source,
                    finding_type=item.get("finding_type", "unknown"),
                )
                triggers.append(match)
            continue
        destination.append(row)

    def important(rows):
        sources = {"retailer_statement": 0, "observation": 1, "inference": 2}
        return sorted(
            _merge(rows, products),
            key=lambda row: (
                sources.get(row.get("finding_type"), 3),
                -sum(
                    products.get(pid, {}).get("outcome") in {"rejected", "deferred"}
                    for pid in row["product_ids"]
                ),
                -len(row["product_ids"]),
            ),
        )

    return important(triggers), important(feedback)


def competitive_alerts(products, competitors, objections, comparisons, market_rows):
    groups = {}
    candidates = [
        *competitors,
        *[
            {
                "competitor_id": "unlinked:" + row["objection_id"],
                "_objection_id": row["objection_id"],
                "identification_status": "uncertain",
                "own_product_id": row.get("product_id"),
            }
            for row in objections
            if not row.get("competitor_id") and row.get("resolution") != "resolved"
        ],
    ]
    for competitor in candidates:
        cid = competitor["competitor_id"]
        linked = [
            o
            for o in objections
            if (o.get("competitor_id") == cid or o["objection_id"] == competitor.get("_objection_id"))
            and o.get("resolution") != "resolved"
        ]
        preferences = [
            value
            for value in competitor.get("preference_reasons", [])
            if normalized(value) not in {"unknown", "not specified", "none"}
            and not re.search(
                r"\bno (?:preference|advantage|comparison|offer).*\b(?:established|recorded|stated)\b",
                value,
                re.I,
            )
        ]
        comparable = [p for p in comparisons if p.get("competitor_id") == cid and p.get("difference", 0) > 0]
        if not linked and not preferences and not comparable:
            continue
        identified = competitor.get("identification_status") == "identified" and competitor.get(
            "competitor_name"
        )
        identity = normalized(competitor["competitor_name"]) if identified else cid
        group = groups.setdefault(
            identity,
            {
                "competitor_name": competitor.get("competitor_name")
                if identified
                else "Unidentified competitor (uncertain)",
                "competitor_ids": [],
                "product_ids": [],
                "signals": [],
                "objections": [],
                "figures": [],
                "commercial_observations": [],
                "comparisons": [],
                "sources": [],
                "market_row_ids": [],
            },
        )
        group["competitor_ids"].append(cid)
        local_ids = [
            pid
            for pid in [competitor.get("own_product_id"), *[o.get("product_id") for o in linked]]
            if pid in products
        ]
        group["product_ids"] += local_ids
        group["signals"] += preferences + [o["objection"] for o in linked]
        group["objections"] += linked
        group["comparisons"] += comparable
        group["sources"].append(competitor.get("information_source", "unknown"))
        for field, title in (("reported_margin", "Reported margin"), ("promotions", "Reported promotion")):
            value = competitor.get("commercial_details", {}).get(field)
            if (
                value
                and normalized(value) not in {"unknown", "not specified"}
                and not re.search(r"\bno .*\b(?:established|recorded|stated)\b", value, re.I)
            ):
                observation = {
                    "title": title,
                    "value": value,
                    "product_label": competitor.get("product_label") or "Product not linked",
                }
                if observation not in group["commercial_observations"]:
                    group["commercial_observations"].append(observation)
        for pid in dict.fromkeys(local_ids):
            for owner, details in (
                (products[pid].get("brand") or "Own product", products[pid].get("commercial_details", {})),
                (group["competitor_name"], competitor.get("commercial_details", {})),
            ):
                if details.get("reported_price") is not None:
                    figure = {
                        "owner": owner,
                        "product_label": products[pid]["product_label"]
                        if details is products[pid].get("commercial_details")
                        else competitor.get("product_label") or "Competitor product / pack not recorded",
                        **{
                            key: details.get(key)
                            for key in ("reported_price", "price_type", "currency", "pricing_unit")
                        },
                        "source": "Conversation-reported",
                    }
                    if figure not in group["figures"]:
                        group["figures"].append(figure)
        group["market_row_ids"] = [
            row["row_id"]
            for row in market_rows
            if any(c["competitor_id"] in group["competitor_ids"] for c in row["competitor_records"])
            or any(o in group["objections"] for o in row["competitive_objections"])
        ]
    alerts = []
    for group in groups.values():
        signals = " ".join(group.pop("signals"))
        categories = [key for key, pattern, *_ in TOPICS if re.search(pattern, signals, re.I)]
        if group["comparisons"] and "pricing" not in categories:
            categories.append("pricing")
        categories = list(dict.fromkeys(categories)) or ["other"]
        ids = list(dict.fromkeys(group["product_ids"]))
        unresolved = any(o.get("resolution") == "unresolved" for o in group["objections"])
        blocked = any(products[pid].get("outcome") in {"rejected", "deferred"} for pid in ids)
        labels = {
            "pricing": "pricing",
            "profitability": "profitability",
            "promotion": "promotional",
            "supply": "availability",
            "inventory": "stock",
            "demand": "consumer demand",
            "brand": "brand preference",
            "quality": "product quality",
            "credit": "payment",
            "other": "competitive",
        }
        challenge = " and ".join(labels[key] for key in categories[:2])
        action = "Review the recorded competitive objections and relevant approved commercial options."
        if "pricing" in categories or "profitability" in categories:
            action = "Review commercial competitiveness, price bases and feasible retailer margins."
        elif "brand" in categories or "demand" in categories:
            action = "Review reported consumer preferences and opportunities for product differentiation."
        elif categories[0] != "other":
            action = next(row[3] for row in TOPICS if row[0] == categories[0])
        alerts.append(
            {
                **group,
                "product_ids": ids,
                "product_label": ", ".join(products[pid]["product_label"] for pid in ids)
                or "Product not linked",
                "title": group["competitor_name"] + " — " + challenge.capitalize() + " pressure",
                "description": "Reported "
                + challenge
                + " concerns affect the retailer's product evaluation."
                + (" Recorded objections remain unresolved." if unresolved else ""),
                "next_action": action,
                "tone": "red" if unresolved and blocked else "amber",
            }
        )
    return sorted(alerts, key=lambda row: (row["tone"] != "red", -len(row["product_ids"]), row["title"]))


def next_visit_priorities(products, actions, objections, coaching):
    """Prioritize existing follow-ups; never infer an order or generate new advice."""
    categories = {
        "unresolved": "Resolve an open issue",
        "commitment": "Follow up a commitment",
        "next_visit_opportunity": "Revisit an opportunity",
        "recommended_follow_up": "Recommended follow-up",
        "coaching": "Apply coaching",
    }
    order = {kind: index for index, kind in enumerate(categories)}
    candidates = []

    def add(item, kind, description, ids, source, reference, context=None):
        if not description or not str(description).strip():
            return
        ids = list(dict.fromkeys(pid for pid in ids if pid in products))
        reasons = [products[pid].get("reason") for pid in ids]
        context = context or next((reason for reason in reasons if reason), None)
        if context and same_finding(description, context):
            context = None
        candidates.append({
            "title": item.get("title") or categories[kind], "description": description,
            "kind": kind, "category": categories[kind], "product_ids": ids,
            "context": context, "owner": item.get("owner"), "due_date": item.get("due_date"),
            "source": source, "source_ids": [reference] if reference else [],
        })

    for item in actions:
        kind = item.get("type")
        if kind in categories:
            add(item, kind, item.get("description"), item.get("related_product_ids", []),
                "Recorded commitment" if kind == "commitment" else "Suggested follow-up",
                item.get("action_id"))

    def unique(rows):
        grouped = []
        for row in rows:
            duplicate = next((old for old in grouped if old["owner"] == row["owner"]
                              and old["due_date"] == row["due_date"]
                              and same_finding(old["description"], row["description"])), None)
            if duplicate:
                for field in ("product_ids", "source_ids"):
                    duplicate[field] = list(dict.fromkeys(duplicate[field] + row[field]))
            else:
                grouped.append({**row, "product_ids": list(row["product_ids"]), "source_ids": list(row["source_ids"])})
        return grouped

    rows = unique(sorted(candidates, key=lambda row: order[row["kind"]]))
    if len(rows) < 3:
        # Older analyses may lack action items but still contain explicit advice.
        candidates = list(rows)
        for item in objections:
            if item.get("resolution") in {"unresolved", "partially_resolved"}:
                add(item, "unresolved", item.get("recommended_response"), [item.get("product_id")],
                    "Suggested response to an unresolved objection", item.get("objection_id"), item.get("objection"))
        for item in coaching:
            add(item, "coaching", item.get("recommended_approach"), [],
                "Coaching recommendation", item.get("coaching_id"), item.get("description"))
        rows = sorted(unique(candidates), key=lambda row: order[row["kind"]])

    # Give distinct follow-up types space before filling remaining places.
    selected, kinds = [], set()
    for row in rows:
        if row["kind"] not in kinds:
            selected.append(row)
            kinds.add(row["kind"])
        if len(selected) == 3:
            break
    selected_ids = {id(row) for row in selected}
    selected += [row for row in rows if id(row) not in selected_ids][:3 - len(selected)]
    for row in selected:
        row["product_label"] = ", ".join(products[pid]["product_label"] for pid in row["product_ids"])
    return selected


def enrich_report_sections(presentation, analysis=None):
    """Add deterministic highlights while preserving original analysis records."""
    analysis = analysis or {}
    if presentation.get("schema_version") != "2.0":
        return presentation
    product_section, retailer_section, competitor_section = (
        presentation["products_and_orders"],
        presentation["retailer"],
        presentation["competitors"],
    )
    products = {p["product_id"]: p for p in product_section["product_matrix"]}
    opportunities = analysis.get(
        "sales_opportunities",
        product_section.get("sales_opportunities", []) + product_section.get("next_opportunities", []),
    )
    actions = analysis.get("action_items", presentation.get("overview", {}).get("follow_up_priorities", []))
    insights = analysis.get(
        "retailer_insights",
        retailer_section.get("purchase_drivers", [])
        + retailer_section.get("concerns", [])
        + retailer_section.get("switching_conditions", []),
    )
    triggers, feedback = retailer_highlights(products, insights)
    opportunities = sales_highlights(products, opportunities, actions)
    for row in opportunities:
        if any(same_finding(row["description"], finding["description"]) for finding in triggers + feedback):
            row["supporting_finding"] = row["description"]
            row["description"] = f"{row['classification']} recorded for {row['product_label']}."
            row["related_section"] = "Retailer Insights"
            if row.get("next_action") == row["supporting_finding"]:
                row["next_action"] = (
                    "Review the related purchase condition in Retailer Insights before the next proposal."
                )
    return {
        **presentation,
        "products_and_orders": {
            **product_section,
            "opportunity_highlights": opportunities,
        },
        "retailer": {**retailer_section, "buying_triggers": triggers, "voice_of_retailer": feedback},
        "competitors": {
            **competitor_section,
            "intelligence_alerts": competitive_alerts(
                products,
                competitor_section["competitor_records"],
                competitor_section["competitive_objections"],
                competitor_section["comparable_prices"],
                competitor_section.get("market_rows", []),
            ),
        },
        "performance": {
            **presentation.get("performance", {}),
            "next_visit_priorities": next_visit_priorities(
                products, actions, competitor_section.get("competitive_objections", []),
                presentation.get("performance", {}).get("improvements", []),
            ),
        },
    }
