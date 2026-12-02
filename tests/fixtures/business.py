"""Explicit synthetic TEST MODE records. Never imported by application code."""

from backend.app.schemas.business_analysis import BusinessAnalysisResponse


def business_result(config):
    unknown_price = {"reported_price": None, "price_type": None, "currency": None, "pricing_unit": None}
    products = []
    for i, (name, pack, outcome, driver, reason, order) in enumerate(
        [
            (
                "Rava",
                "500g",
                "accepted",
                "scheme",
                "Offer increased the intended order.",
                "Two boxes verbally agreed; gift is a different product.",
            ),
            ("Maida", "1kg", "rejected", "price", "Retailer reports a cheaper competitor.", None),
            (
                "Wheat Flour",
                "5kg",
                "deferred",
                "customer_demand",
                "Check existing stock before ordering.",
                None,
            ),
            ("Vermicelli", "200g", "discussed_only", "unknown", None, None),
        ],
        1,
    ):
        products.append(
            {
                "product_id": f"P{i}",
                "catalogue_product_id": None,
                "product_name": name,
                "brand": "Test Brand",
                "pack_size": pack,
                "outcome": outcome,
                "order_status": "verbal_commitment" if outcome == "accepted" else "not_committed",
                "purchase_driver": driver,
                "reason": reason,
                "order_details": order,
                "purchase_barriers": [reason] if outcome in {"rejected", "deferred"} else [],
                "commercial_details": {
                    "reported_price": 34,
                    "price_type": "retailer_purchase_price",
                    "currency": "INR",
                    "pricing_unit": "pack",
                }
                if i == 1
                else dict(unknown_price),
            }
        )
    return BusinessAnalysisResponse.model_validate(
        {
            "schema_version": "2.0",
            "visit_summary": {
                "outcome": "partial_commitment",
                "summary": "TEST MODE: Rava verbally agreed; Maida rejected on price and Wheat Flour deferred pending a stock check.",
                "key_wins": ["A cross-product gift influenced the Rava commitment."],
                "concerns": ["A competitor price remains unresolved."],
            },
            "products": products,
            "sales_opportunities": [
                {
                    "opportunity_id": f"OP{i}",
                    "product_ids": ["P1"],
                    "type": "upsell",
                    "status": "successful",
                    "finding_type": "observed",
                    "description": f"TEST MODE observed opportunity {i}.",
                }
                for i in range(1, 5)
            ]
            + [
                {
                    "opportunity_id": "OP5",
                    "product_ids": ["P3"],
                    "type": "missed_cross_sell",
                    "status": "recommended",
                    "finding_type": "recommendation",
                    "description": "Ask about stock before a future flour proposal.",
                }
            ],
            "schemes": [
                {
                    "scheme_id": f"S{i}",
                    "catalogue_scheme_id": None,
                    "product_ids": ["P1"],
                    "scheme_name": name,
                    "scheme_type": kind,
                    "communicated_terms": terms,
                    "approved_terms": None,
                    "promotional_benefit": benefit,
                    "accuracy": "not_assessable",
                    "eligibility_status": "unknown",
                    "purchase_influence": influence,
                    "retailer_response": response,
                }
                for i, name, kind, terms, benefit, influence, response in [
                    (
                        1,
                        "Cross-product gift",
                        "free_product",
                        "Buy two boxes of Rava, receive one Vermicelli pack.",
                        "One Vermicelli pack",
                        "scheme_driven_upsell",
                        "Agreed to two boxes after hearing the gift.",
                    ),
                    (
                        2,
                        "Cashback offer",
                        "cashback",
                        "Cashback subject to qualifying invoice value.",
                        "Cashback; value unspecified",
                        "no_influence_established",
                        "No qualifying decision established.",
                    ),
                ]
            ],
            "missed_schemes": [],
            "retailer_insights": [
                {
                    "insight_id": "RI1",
                    "category": "profitability",
                    "title": "Margin matters",
                    "description": "Retailer considers purchase price when choosing brands.",
                    "related_product_ids": ["P2"],
                    "finding_type": "retailer_statement",
                },
                {
                    "insight_id": "RI2",
                    "category": "switching_condition",
                    "title": "Comparable pricing",
                    "description": "May reconsider Maida if comparable pricing is clarified.",
                    "related_product_ids": ["P2"],
                    "finding_type": "inference",
                },
            ],
            "competitors": [
                {
                    "competitor_id": "C1",
                    "competitor_name": "Test Competitor",
                    "identification_status": "identified",
                    "product_name": "Rava",
                    "pack_size": "0.5kg",
                    "own_product_id": "P1",
                    "commercial_details": {
                        "reported_price": 30,
                        "price_type": "retailer_purchase_price",
                        "currency": "INR",
                        "pricing_unit": "pack",
                        "reported_margin": None,
                        "promotions": "No offer terms established",
                    },
                    "preference_reasons": ["Lower reported purchase price"],
                    "information_source": "retailer_reported",
                }
            ],
            "competitive_objections": [
                {
                    "objection_id": "CO1",
                    "competitor_id": "C1",
                    "product_id": "P1",
                    "objection": "Competitor purchase price is lower.",
                    "salesperson_response": "Explained the cross-product gift.",
                    "resolution": "partially_resolved",
                    "recommended_response": "Compare matching packs and purchase-price terms before quoting value.",
                }
            ],
            "coaching": {
                "strengths": [
                    {
                        "coaching_id": "CS1",
                        "criterion_id": config.criteria[0].id,
                        "title": "Relevant proposal",
                        "description": "Connected the offer to the retailer's purchase.",
                        "recommended_approach": None,
                        "suggested_response": None,
                    }
                ],
                "improvements": [
                    {
                        "coaching_id": "CI1",
                        "criterion_id": config.criteria[1].id,
                        "title": "Clarify price basis",
                        "description": "The price objection was only partially resolved.",
                        "recommended_approach": "Confirm matching product and purchase units.",
                        "suggested_response": "Are both prices for the same pack and purchase terms?",
                    }
                ],
            },
            "action_items": [
                {
                    "action_id": "A1",
                    "type": "commitment",
                    "title": "Confirm agreed quantity",
                    "description": "Representative agreed to confirm the two-box request.",
                    "owner": "Test Rep",
                    "due_date": None,
                    "related_product_ids": ["P1"],
                },
                {
                    "action_id": "A2",
                    "type": "unresolved",
                    "title": "Unresolved price comparison",
                    "description": "Confirm terms before revisiting the price objection.",
                    "owner": None,
                    "due_date": None,
                    "related_product_ids": ["P2"],
                },
                {
                    "action_id": "A3",
                    "type": "next_visit_opportunity",
                    "title": "Review flour stock",
                    "description": "Suggested stock review before the next proposal.",
                    "owner": None,
                    "due_date": None,
                    "related_product_ids": ["P3"],
                },
            ],
            "evaluations": [
                {
                    "criterion_id": criterion.id,
                    "applicability": "applicable" if i < 2 else "not_assessable",
                    "score": [8, 6][i] if i < 2 else None,
                    "justification": "TEST MODE: observed behaviour supports this score."
                    if i < 2
                    else "Insufficient information.",
                }
                for i, criterion in enumerate(config.criteria)
            ],
            "limitations": [
                "TEST MODE synthetic analysis; no model call.",
                "Scheme eligibility and approved terms unavailable.",
            ],
            "coverage": {
                key: "not_assessable" if key == "missed_schemes" else "assessed"
                for key in (
                    "visit_summary",
                    "products",
                    "sales_opportunities",
                    "schemes",
                    "missed_schemes",
                    "retailer_insights",
                    "competitors",
                    "competitive_objections",
                    "coaching",
                    "action_items",
                )
            },
        }
    )
