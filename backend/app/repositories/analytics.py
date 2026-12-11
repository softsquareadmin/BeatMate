"""Parameterized PostgreSQL queries. Expand each JSON array independently.

The selected-run CTE is shared by filters, aggregates and paginated drill-down.
No audio, transcripts or prompts are retrieved by analytics.
"""

import json

from sqlalchemy import text

from backend.app.repositories.common import get_demo_mode, organization_id


def product_key(alias="p"):
    return f"""concat(COALESCE(NULLIF({alias}->>'catalogue_product_id',''),
        lower(regexp_replace(trim(concat_ws(' ',{alias}->>'brand',{alias}->>'product_name')), '\\s+', ' ', 'g'))),
        '|', lower(regexp_replace(trim(COALESCE({alias}->>'pack_size','')), '\\s+', ' ', 'g')))"""


SELECTED = """
WITH ranked AS (
 SELECT r.*, row_number() OVER (PARTITION BY r.session_id
 ORDER BY r.completed_at DESC NULLS LAST, r.created_at DESC, r.id DESC) AS rank
 FROM analysis_runs r JOIN sessions s ON s.id=r.session_id
 WHERE s.organization_id=:org AND s.is_demo=:demo_mode AND NOT s.is_test AND r.status='completed'
 AND s.recording_date >= (CAST(:start AS date)::timestamp AT TIME ZONE 'Asia/Kolkata')
 AND s.recording_date < ((CAST(:end AS date)+1)::timestamp AT TIME ZONE 'Asia/Kolkata')
), selected AS (
 SELECT s.id AS session_id, r.id AS run_id, s.name,
 COALESCE(NULLIF(trim(s.salesperson),''),'Unknown') AS salesperson,
 COALESCE(NULLIF(trim(s.territory),''),'Unknown') AS territory,
 COALESCE(NULLIF(trim(s.store),''),'Unknown') AS store, s.address,
 concat(s.store, ' | ', s.address) AS store_key,
 (s.recording_date AT TIME ZONE 'Asia/Kolkata')::date AS day,
 r.configuration_id::text AS configuration, r.config_snapshot, r.knowledge_snapshot,
 md5(COALESCE(r.config_snapshot->'criteria','[]'::jsonb)::text) AS rubric,
 r.overall_score AS score, r.visit_outcome AS outcome,
 COALESCE(a.duration_seconds,0) AS seconds,
 COALESCE(x.response,'{}'::jsonb) AS response,
 (x.response->>'schema_version'='2.0') IS TRUE AS v2,
 EXISTS(SELECT 1 FROM analysis_runs newer WHERE newer.session_id=s.id
 AND (newer.created_at,newer.id)>(r.created_at,r.id)
 AND newer.status <> 'completed') AS earlier_success
 FROM sessions s JOIN ranked r ON r.session_id=s.id AND r.rank=1
 LEFT JOIN audio_files a ON a.session_id=s.id
 LEFT JOIN analysis_results x ON x.run_id=r.id
 WHERE s.organization_id=:org AND s.is_demo=:demo_mode AND NOT s.is_test
), scoped AS (
 SELECT * FROM selected b WHERE day BETWEEN :start AND :end
 AND (:salesperson='' OR salesperson=:salesperson)
 AND (:territory='' OR territory=:territory)
 AND (NOT :territory_missing OR lower(regexp_replace(trim(territory),'\\s+',' ','g'))
   IN ('unknown','n/a','na','none','null','not specified','not available','unspecified','unassigned','-'))
 AND (:store='' OR store_key=:store)
 AND (:configuration='' OR configuration=:configuration)
 AND (:outcome='' OR outcome=:outcome)
 AND (:rubric='' OR rubric=:rubric)
 AND (:product='' OR (v2 AND EXISTS (
 SELECT 1 FROM jsonb_array_elements(COALESCE(response->'products','[]')) p
    WHERE PRODUCT_KEY=:product)))
 AND (:competitor='' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(response->'competitors','[]')) c
   WHERE c->>'identification_status'='identified' AND lower(regexp_replace(trim(c->>'competitor_name'),'\\s+',' ','g'))
   IN (SELECT jsonb_array_elements_text(CAST(:competitor_names AS jsonb)))
   AND (:product='' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(response->'products','[]')) cp
     WHERE PRODUCT_KEY_COMPETITOR=:product AND cp->>'product_id'=c->>'own_product_id'))))
 AND (:criterion='' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(response->'evaluations','[]')) e
   WHERE e->>'criterion_id'=:criterion))
 AND (:scheme='' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(response->'schemes','[]')) sh
   WHERE COALESCE(NULLIF(sh->>'catalogue_scheme_id',''),'unmatched:'||lower(regexp_replace(trim(sh->>'scheme_name'),'\\s+',' ','g')))=:scheme)
   OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(response->'missed_schemes','[]')) ms WHERE ms->>'catalogue_scheme_id'=:scheme))
 AND (:scheme_gap<>'missed' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(response->'missed_schemes','[]')) ms
   WHERE ms->>'eligibility_status'='eligible' AND NULLIF(ms->>'catalogue_scheme_id','') IS NOT NULL
   AND (:scheme='' OR ms->>'catalogue_scheme_id'=:scheme)))
 AND (:scheme_gap<>'mismatch' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(response->'schemes','[]')) sh
   WHERE sh->>'accuracy'='mismatch' AND sh->>'eligibility_status'='eligible'
   AND (:scheme='' OR COALESCE(NULLIF(sh->>'catalogue_scheme_id',''),'unmatched:'||lower(regexp_replace(trim(sh->>'scheme_name'),'\\s+',' ','g')))=:scheme)))
 AND (:concern='' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(response->'retailer_insights','[]')) ri
   WHERE ri->>'category'=:concern))
)
""".replace("PRODUCT_KEY_COMPETITOR", product_key("cp")).replace("PRODUCT_KEY", product_key())


def params(filters, db):
    from backend.app.services.analytics import policy

    names = {filters.competitor}
    names.update(
        alias
        for alias, canonical in policy()["competitor_aliases"].items()
        if canonical == filters.competitor
    )
    return {
        **filters.model_dump(), "org": organization_id(), "demo_mode": get_demo_mode(db),
        "competitor_names": json.dumps(sorted(names)),
    }


def version(db):
    """A lightweight change fingerprint includes deletion, reanalysis and schedule edits."""
    return str(
        db.execute(
            text("""
    SELECT md5(concat(:demo_mode,
      (SELECT concat(count(*),max(created_at),sum(hashtext(concat(id,status,completed_at))::bigint))
       FROM analysis_runs WHERE session_id IN (SELECT id FROM sessions WHERE organization_id=:org AND is_demo=:demo_mode)),
      (SELECT concat(count(*),sum(hashtext(concat(id,status,session_mode,visit_date,visit_time,store,address,salesperson))::bigint))
       FROM scheduled_visits WHERE organization_id=:org AND is_demo=:demo_mode)))
    """),
            {"org": organization_id(), "demo_mode": get_demo_mode(db)},
        ).scalar_one()
    )


def conversations(db, filters):
    return [
        dict(r)
        for r in db.execute(
            text(
                SELECTED
                + """
    SELECT day,salesperson,territory,store,address,store_key,configuration,rubric,v2,
      count(*) AS n, count(score) AS scored, sum(score) AS score_sum,
      count(*) FILTER(WHERE outcome IN ('verbal_order_commitment','partial_commitment')) AS committed,
      count(*) FILTER(WHERE outcome IN ('verbal_order_commitment','partial_commitment','deferred','rejected','no_order_discussed')) AS known,
      outcome, sum(seconds) AS seconds, count(*) FILTER(WHERE earlier_success) AS earlier_success,
      count(*) FILTER(WHERE response->'coverage'->>'retailer_insights' IN ('assessed','discussed','not_discussed')) AS retailer_assessable,
      count(*) FILTER(WHERE response->'coverage'->>'products' IN ('assessed','discussed','not_discussed')) AS product_assessable,
      count(*) FILTER(WHERE response->'coverage'->>'schemes' IN ('assessed','discussed','not_discussed')) AS scheme_assessable,
      count(*) FILTER(WHERE response->'coverage'->>'competitive_objections' IN ('assessed','discussed','not_discussed')) AS objection_assessable,
      count(*) FILTER(WHERE response->'coverage'->>'competitors' IN ('assessed','discussed','not_discussed')) AS competitor_assessable,
      count(*) FILTER(WHERE response->'coverage'->>'products' IN ('assessed','discussed','not_discussed')
        AND response->'coverage'->>'retailer_insights' IN ('assessed','discussed','not_discussed')) AS commercial_assessable
    FROM scoped GROUP BY day,salesperson,territory,store,address,store_key,configuration,rubric,v2,outcome
    """
            ),
            params(filters, db),
        ).mappings()
    ]


TOPICS = {
    "products": "response->'products'",
    "schemes": "response->'schemes'",
    "missed_schemes": "response->'missed_schemes'",
    "retailer_insights": "response->'retailer_insights'",
    "competitors": "response->'competitors'",
    "competitive_objections": "response->'competitive_objections'",
    "sales_opportunities": "response->'sales_opportunities'",
    "action_items": "response->'action_items'",
    "coaching": "response->'coaching'->'improvements'",
    "strengths": "response->'coaching'->'strengths'",
    "evaluations": "response->'evaluations'",
}


def scheme_conditions(name):
    if name not in {"schemes", "missed_schemes"}:
        return ""
    key = (
        "j->>'catalogue_scheme_id'"
        if name == "missed_schemes"
        else "COALESCE(NULLIF(j->>'catalogue_scheme_id',''),'unmatched:'||lower(regexp_replace(trim(j->>'scheme_name'),'\\s+',' ','g')))"
    )
    gap = (
        "j->>'eligibility_status'='eligible' AND NULLIF(j->>'catalogue_scheme_id','') IS NOT NULL"
        if name == "missed_schemes"
        else "j->>'accuracy'='mismatch' AND j->>'eligibility_status'='eligible'"
    )
    valid_gap = "missed" if name == "missed_schemes" else "mismatch"
    return f" AND (:scheme='' OR {key}=:scheme) AND (:scheme_gap='' OR (:scheme_gap='{valid_gap}' AND {gap}))"


def scheme_enrichment(name):
    if name not in {"schemes", "missed_schemes"}:
        return ""
    return """, (SELECT k->>'name' FROM jsonb_array_elements(COALESCE(knowledge_snapshot->'schemes','[]')) k
      WHERE k->>'id'=j->>'catalogue_scheme_id' LIMIT 1) AS catalogue_scheme_name,
      (SELECT jsonb_agg(concat_ws(' ',p->>'brand',p->>'product_name',p->>'pack_size'))
       FROM jsonb_array_elements(COALESCE(response->'products','[]')) p
       WHERE (j->'product_ids') ? (p->>'product_id')) AS related_products"""


def competitor_conditions(name):
    """Filter the actual competitor/objection, not every record in a matching visit."""
    identity = """c->>'identification_status'='identified' AND
      lower(regexp_replace(trim(c->>'competitor_name'),'\\s+',' ','g'))
      IN (SELECT jsonb_array_elements_text(CAST(:competitor_names AS jsonb)))"""
    if name == "competitors":
        return " AND (:competitor='' OR (" + identity.replace("c->", "j->") + "))"
    if name == "competitive_objections":
        return f""" AND (:competitor='' OR EXISTS(SELECT 1 FROM
          jsonb_array_elements(COALESCE(response->'competitors','[]')) c
          WHERE c->>'competitor_id'=j->>'competitor_id' AND {identity}))"""
    return ""


def competitor_enrichment(name):
    if name not in {"competitors", "competitive_objections"}:
        return ""
    product_id = "own_product_id" if name == "competitors" else "product_id"
    return f""", (SELECT concat_ws(' ',p->>'brand',p->>'product_name',p->>'pack_size')
      FROM jsonb_array_elements(COALESCE(response->'products','[]')) p
      WHERE p->>'product_id'=j->>'{product_id}' LIMIT 1) AS own_product_name,
      (SELECT c->>'competitor_name' FROM jsonb_array_elements(COALESCE(response->'competitors','[]')) c
      WHERE c->>'competitor_id'=j->>'competitor_id' LIMIT 1) AS linked_competitor_name"""


def topic(db, filters, name):
    # Only this allowlist supplies SQL identifiers; user values are bound parameters.
    expression = TOPICS[name]
    relation = {
        "products": "j->>'product_id'=p->>'product_id'",
        "schemes": "(j->'product_ids') ? (p->>'product_id')",
        "missed_schemes": "(j->'product_ids') ? (p->>'product_id')",
        "retailer_insights": "(j->'related_product_ids') ? (p->>'product_id')",
        "competitors": "j->>'own_product_id'=p->>'product_id'",
        "competitive_objections": "j->>'product_id'=p->>'product_id'",
        "sales_opportunities": "(j->'product_ids') ? (p->>'product_id')",
        "action_items": "(j->'related_product_ids') ? (p->>'product_id')",
    }.get(name)
    related = ""
    if relation:
        related = f"""AND (:product='' OR EXISTS(SELECT 1 FROM
          jsonb_array_elements(COALESCE(response->'products','[]')) p
          WHERE {product_key()}=:product AND {relation}))"""
    product_fields = f", {product_key('j')} AS product_key" if name == "products" else ""
    # Deduplicate exact repeats within a session, while retaining distinct local records.
    query = (
        SELECTED
        + f"""
    SELECT session_id::text,run_id::text,day,salesperson,territory,store,address,store_key,rubric,
      j AS item, response->'coverage' AS coverage {product_fields} {scheme_enrichment(name)}
    FROM scoped CROSS JOIN LATERAL jsonb_array_elements(COALESCE({expression},'[]')) j
    WHERE v2 {related} {scheme_conditions(name)} {competitor_conditions(name)}
    """
    )
    if name == "products":
        query += " AND response->'coverage'->>'products' IN ('assessed','discussed','not_discussed')"
    if name == "retailer_insights":
        query += " AND response->'coverage'->>'retailer_insights' IN ('assessed','discussed','not_discussed')"
        query += " AND (:concern='' OR j->>'category'=:concern)"
    rows = [dict(r) for r in db.execute(text(query), params(filters, db)).mappings()]
    if name == "evaluations":
        definitions = {
            str(r["run_id"]): r["config_snapshot"].get("criteria", [])
            for r in db.execute(
                text(SELECTED + "SELECT run_id,config_snapshot FROM scoped"), params(filters, db)
            ).mappings()
        }
        for row in rows:
            row["definition"] = next(
                (c for c in definitions[row["run_id"]] if c["id"] == row["item"]["criterion_id"]), {}
            )
    return rows


def options(db, filters):
    # Independent of active selectors, restricted to selected reporting dates.
    empty = type(filters)(start=filters.start, end=filters.end)
    rows = conversations(db, empty)
    result = {
        k: sorted({r[k] for r in rows})
        for k in ("salesperson", "territory", "store_key", "configuration", "rubric")
    }
    result["store"] = result.pop("store_key")
    product_rows = topic(db, empty, "products")
    result["product"] = sorted(
        {
            (
                r["product_key"],
                " ".join(
                    filter(
                        None,
                        [r["item"].get("brand"), r["item"].get("product_name"), r["item"].get("pack_size")],
                    )
                ),
            )
            for r in product_rows
        }
    )
    result["outcome"] = sorted({r["outcome"] for r in rows if r["outcome"]})
    result["configuration_labels"] = {
        r["configuration"]: r["name"]
        for r in db.execute(
            text(SELECTED + "SELECT configuration,config_snapshot->>'name' AS name FROM scoped"),
            params(empty, db),
        ).mappings()
    }
    result["rubric_labels"] = {
        r[
            "rubric"
        ]: f"{result['configuration_labels'].get(r['configuration'], 'Configuration')} · rubric {r['rubric'][:8]}"
        for r in rows
    }
    return result


def schedule(db, filters):
    # No inferred session linkage, territory or product filters.
    return dict(
        db.execute(
            text("""SELECT count(*) AS scheduled,
      count(*) FILTER(WHERE status='completed') AS completed,
      count(*) FILTER(WHERE status='completed' AND session_mode='live') AS live,
      count(*) FILTER(WHERE status='completed' AND session_mode='recording') AS recording
      FROM scheduled_visits WHERE organization_id=:org AND is_demo=:demo_mode AND visit_date BETWEEN :start AND :end
    """),
            params(filters, db),
        )
        .mappings()
        .one()
    )


def sessions(db, filters, page=1, size=25):
    query = (
        SELECTED
        + """ SELECT session_id::text,run_id::text,name,salesperson,store,address,territory,
      day,score,outcome,v2,earlier_success,count(*) OVER() AS total FROM scoped
      ORDER BY day DESC,session_id LIMIT :size OFFSET :offset"""
    )
    rows = [
        dict(r)
        for r in db.execute(
            text(query), {**params(filters, db), "size": size, "offset": (page - 1) * size}
        ).mappings()
    ]
    total = (
        rows[0]["total"]
        if rows
        else db.execute(text(SELECTED + "SELECT count(*) FROM scoped"), params(filters, db)).scalar_one()
    )
    return {"total": total, "rows": rows, "page": page, "page_size": size}


def details(db, filters, name, page=1, size=25):
    expression = TOPICS[name]
    # Detailed originals are only loaded on explicit drill-down, with bounded pages.
    relation = {
        "products": "j->>'product_id'=p->>'product_id'",
        "schemes": "(j->'product_ids') ? (p->>'product_id')",
        "missed_schemes": "(j->'product_ids') ? (p->>'product_id')",
        "retailer_insights": "(j->'related_product_ids') ? (p->>'product_id')",
        "competitors": "j->>'own_product_id'=p->>'product_id'",
        "competitive_objections": "j->>'product_id'=p->>'product_id'",
        "sales_opportunities": "(j->'product_ids') ? (p->>'product_id')",
        "action_items": "(j->'related_product_ids') ? (p->>'product_id')",
    }.get(name)
    related = (
        f"AND (:product='' OR EXISTS(SELECT 1 FROM jsonb_array_elements(COALESCE(response->'products','[]')) p WHERE {product_key()}=:product AND {relation}))"
        if relation
        else ""
    )
    query = (
        SELECTED
        + f""" SELECT session_id::text,run_id::text,day,salesperson,store,address,territory,j AS item {scheme_enrichment(name)} {competitor_enrichment(name)},
      count(*) OVER() AS total FROM scoped
      CROSS JOIN LATERAL jsonb_array_elements(COALESCE({expression},'[]')) j
      WHERE v2 {related} {scheme_conditions(name)} {competitor_conditions(name)} AND (:concern='' OR :topic<>'retailer_insights' OR j->>'category'=:concern)
      AND (:criterion='' OR :topic NOT IN ('evaluations','coaching') OR j->>'criterion_id'=:criterion)
      ORDER BY day DESC,session_id,j::text LIMIT :size OFFSET :offset"""
    )
    return [
        dict(r)
        for r in db.execute(
            text(query), {**params(filters, db), "size": size, "offset": (page - 1) * size, "topic": name}
        ).mappings()
    ]
