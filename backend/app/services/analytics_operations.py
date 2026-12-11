"""Platform-only operational aggregation, with explicit unavailable cost currency."""

from sqlalchemy import text

from backend.app.repositories.analytics import params


def operations(db, filters):
    values = params(filters, db)
    costs = [
        dict(r)
        for r in db.execute(
            text("""SELECT u.model_alias,u.stage,
      COALESCE(u.details->>'currency','unspecified') AS currency,
      COALESCE(u.details->>'cost_type','unavailable') AS cost_type,
      count(*) AS requests,count(cost) AS priced_requests,sum(cost) AS cost,
      sum(input_tokens) AS input_tokens,count(input_tokens) AS input_token_coverage,
      sum(output_tokens) AS output_tokens,count(output_tokens) AS output_token_coverage,
      count(*) FILTER(WHERE retry_count>0) AS retried,
      count(*) FILTER(WHERE u.status='failed') AS failed
      FROM ai_usage u JOIN sessions s ON s.id=u.session_id
      WHERE s.organization_id=:org AND s.is_demo=:demo_mode AND NOT s.is_test
      AND (u.created_at AT TIME ZONE 'Asia/Kolkata')::date BETWEEN :start AND :end
      GROUP BY u.model_alias,u.stage,currency,cost_type"""),
            values,
        ).mappings()
    ]
    latency = dict(
        db.execute(
            text("""SELECT count(*) AS runs,
      count(*) FILTER(WHERE r.status='completed') AS completed,
      count(*) FILTER(WHERE r.status='failed') AS failed,
      avg(extract(epoch FROM completed_at-r.created_at)) AS mean_seconds,
      percentile_cont(0.5) WITHIN GROUP(ORDER BY extract(epoch FROM completed_at-r.created_at)) AS p50_seconds,
      percentile_cont(0.95) WITHIN GROUP(ORDER BY extract(epoch FROM completed_at-r.created_at)) AS p95_seconds
      FROM analysis_runs r JOIN sessions s ON s.id=r.session_id
      WHERE s.organization_id=:org AND s.is_demo=:demo_mode AND NOT s.is_test
      AND (r.created_at AT TIME ZONE 'Asia/Kolkata')::date BETWEEN :start AND :end"""),
            values,
        )
        .mappings()
        .one()
    )
    backlog = [
        dict(r)
        for r in db.execute(
            text("""SELECT j.status,j.stage,count(*) AS count
      FROM processing_jobs j JOIN sessions s ON s.id=j.session_id
      WHERE s.organization_id=:org AND s.is_demo=:demo_mode AND NOT s.is_test AND j.status NOT IN ('completed','failed')
      GROUP BY j.status,j.stage"""),
            values,
        ).mappings()
    ]
    failures = [
        dict(r)
        for r in db.execute(
            text("""SELECT r.id::text AS run_id,s.id::text AS session_id,
      s.name,r.error,r.created_at FROM analysis_runs r JOIN sessions s ON s.id=r.session_id
      WHERE s.organization_id=:org AND s.is_demo=:demo_mode AND NOT s.is_test AND r.status='failed'
      AND (r.created_at AT TIME ZONE 'Asia/Kolkata')::date BETWEEN :start AND :end
      ORDER BY r.created_at DESC LIMIT 50"""),
            values,
        ).mappings()
    ]
    volume = dict(
        db.execute(
            text("""SELECT count(*) AS conversations,sum(a.duration_seconds)/60 AS minutes
      FROM sessions s JOIN audio_files a ON a.session_id=s.id
      WHERE s.organization_id=:org AND s.is_demo=:demo_mode AND NOT s.is_test AND EXISTS(
      SELECT 1 FROM analysis_runs r WHERE r.session_id=s.id AND r.status='completed'
      AND (r.created_at AT TIME ZONE 'Asia/Kolkata')::date BETWEEN :start AND :end)"""),
            values,
        )
        .mappings()
        .one()
    )
    trend = [
        dict(r)
        for r in db.execute(
            text("""SELECT (u.created_at AT TIME ZONE 'Asia/Kolkata')::date AS date,
      u.stage,COALESCE(u.details->>'currency','unspecified') AS currency,
      COALESCE(u.details->>'cost_type','unavailable') AS cost_type,
      sum(cost) AS cost,count(*) AS requests,count(cost) AS priced_requests
      FROM ai_usage u JOIN sessions s ON s.id=u.session_id WHERE s.organization_id=:org AND s.is_demo=:demo_mode AND NOT s.is_test
      AND (u.created_at AT TIME ZONE 'Asia/Kolkata')::date BETWEEN :start AND :end
      GROUP BY date,u.stage,currency,cost_type ORDER BY date"""),
            values,
        ).mappings()
    ]
    reanalysis = [
        dict(r)
        for r in db.execute(
            text("""SELECT COALESCE(u.details->>'currency','unspecified') AS currency,
      COALESCE(u.details->>'cost_type','unavailable') AS cost_type,
      sum(u.cost) AS cost,count(*) AS requests FROM ai_usage u JOIN analysis_runs r ON r.id=u.run_id
      JOIN sessions s ON s.id=u.session_id WHERE s.organization_id=:org AND s.is_demo=:demo_mode AND NOT s.is_test
      AND (u.created_at AT TIME ZONE 'Asia/Kolkata')::date BETWEEN :start AND :end
      AND EXISTS(SELECT 1 FROM analysis_runs old WHERE old.session_id=r.session_id
      AND (old.created_at,old.id)<(r.created_at,r.id)) GROUP BY currency,cost_type"""),
            values,
        ).mappings()
    ]
    return {
        "costs": costs,
        "latency": latency,
        "backlog": backlog,
        "failures": failures,
        "trend": trend,
        "reanalysis": reanalysis,
        "volume": volume,
        "notes": [
            "Usage is grouped by request date; latency by run creation date. Backlog is current, independent of period.",
            "Older usage rows do not capture currency. Unspecified amounts are not combined with named currencies. Cost types preserve reported/estimated/unavailable labels.",
            "Recording minutes count each conversation with a successful run created in this period once. Reanalysis costs and failed requests remain in cost totals. Cost-per-minute is a period allocation, not a provider billing rate; known-cost coverage is displayed.",
        ],
    }
