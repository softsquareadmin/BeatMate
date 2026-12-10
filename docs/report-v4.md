# Structured visit intelligence and V4 reports

The application keeps its Streamlit, FastAPI, PostgreSQL/Storage, LiteLLM SDK and persistent worker architecture. `reference/mockup/report_v4.html` is the supplied visual reference. Its illustrative records are never used as application data. The written brief takes precedence over the mock's aggregate quantity cards: V4 has three KPIs and no quantity totals.

## Deployment

For an existing database, run **`database/updates/20261203_business_analysis_v2.sql` in Supabase SQL Editor before restarting the updated API and worker**. Restart Streamlit as well. This is additive and repeatable; it does not rewrite existing results, configurations, prompts or recordings. No startup migration runs automatically. Initial installations use the regenerated `database/schema.sql`, `seed.sql` and existing storage setup.

The update adds:

- `conversation_evidence.schema_version` identifies the evidence contract. New packages use `4.0`, restoring original-recording speech timestamps; older timed and untimed packages remain readable. Existing timestamp columns are reused. Installations that have not yet applied `database/updates/20261209_untimed_evidence.sql` still need that update for nullable times.
- `analysis_runs.analysis_schema_version`, `analysis_policy_version`, `analysis_policy_snapshot`, `presentation_policy_version`.
- Nullable `analysis_runs.visit_outcome`, `products_discussed_count`, `products_accepted_count`; existing `overall_score` remains the weighted percentage.
- A partial visit-outcome index for completed runs.

New fields on old runs stay null; old data is not backfilled with invented structured facts. Existing `analysis_results.response` JSONB holds the complete validated V2 result; no parallel business-intelligence tables or duplicated raw result are added.

## Processing contract

1. The original audio remains private in Supabase Storage. The configured audio-capable model receives it through the existing inline or provider-file transport. The `audio-v5` prompt and evidence `4.0` schema preserve speaker roles, faithful English speech, uncertain source excerpts, and original-recording `start_seconds`/`end_seconds`. Unknown times remain null. Timing pairs, conversation order, recording bounds, completeness and role/reference checks are validated. Original audio is not included in Pass 2.
2. Pass 2 receives the **stored validated Pass 1 package**, session metadata, configuration objective and roles, the ten backend topics, every evaluation criterion and five-band rubric, backend classifications, company context, product catalogue and date/territory-filtered schemes. Catalogue records now include their persistent IDs for reliable references. Repeated rubric descriptions are sent once with per-criterion references. Empty/irrelevant configuration fields and generic response-type flags are omitted.
3. `business-v13` asks for one typed `BusinessAnalysisResponse` (`schema_version: "2.0"`) in one normal reasoning request. Each competitive objection can link its original speech through `concern_segment_ids`, validated against the supplied Pass 1 package. These links and short objection labels remain optional when reading historical results. Retries remain owned by the persistent worker; no additional section or playback model requests are made.
4. Python validates references, canonicalizes compatible duplicate products and derives metrics. A single completion transaction persists JSONB, evaluation rows, summary columns and completed status. Reanalysis creates a new run and reuses the existing independent Pass 1 package.

### Competitor concern audio

Each combined competitor row has a Play button after Resolution. Playback resolves the row's stored concern segment IDs against that run's evidence, validates timestamps against the original recording, and uses FFmpeg to cut and join the relevant ranges in recording order. Overlapping ranges are merged; intervening unrelated audio is excluded. The resulting WAV is served through `GET /api/sessions/{session_id}/runs/{run_id}/concern-audio?row_id=...`, or the same backend service in Streamlit. Session/run ownership is checked before accessing private recordings. No AI is called on playback, and Streamlit reuses clip bytes within the session.

Missing timestamps or links disable playback. Text-only reanalysis reuses existing evidence and cannot add missing timing: older untimed recordings need fresh processing from audio (a new upload). Previously saved reports and evidence are never rewritten automatically. Model-generated timestamps are not forced alignment and may be approximate; null/invalid boundaries never fall back to guessed clips.

| Module | Consolidated topics |
|---|---|
| Visit Overview | Visit Summary & Outcome |
| Product & Order Intelligence | Product-level Sales Outcomes; Sales Opportunities |
| Scheme & Promotion Intelligence | Scheme Effectiveness; Missed Applicable Schemes |
| Retailer Intelligence | Retailer Buying Behaviour |
| Competitive & Market Intelligence | Competitor Commercial Intelligence; Competitive Objections & Resolution |
| Salesperson Performance & Coaching | Salesperson Coaching |
| Action Items & Next Visit Strategy | Commitments & Next Visit Opportunities |

The eight default scoring criteria remain separate and editable, including custom criteria, instructions, weights and rubrics. Conversation roles remain editable. Topic/category policy stays server controlled. New outcome/category codes in `analysis.yaml` match the typed contract, with required `unknown` system values. This does not change previously saved legacy category labels.

## Response and validation

The V2 root has `visit_summary`, `products`, `sales_opportunities`, `schemes`, `missed_schemes`, `retailer_insights`, `competitors`, `competitive_objections`, `coaching`, `action_items`, `evaluations`, `coverage`, `limitations` and `schema_version`. Explicit Pydantic record models and enums live in `backend/app/schemas/business_analysis.py`. No AI-generated counts, overall score, price differences, HTML, chart specifications or transcript citations are allowed.

IDs are local to a run, globally unique within that response, and checked against the appropriate record collection. Catalogue IDs must exist in the frozen knowledge snapshot. These IDs are not database primary keys. Canonical product identity is catalogue ID (otherwise normalized brand/name) plus normalized pack; matching 500g and 0.5kg records merge only when commercial facts agree, and references are remapped. Contradictory duplicate outcomes fail validation. Competitor/product and promotion duplicates are rejected rather than counted twice.

Natural `order_details` preserves boxes, cartons, bags, usual quantities and unspecified commitments. There are no mandatory paid/free/initial quantities. A gift may be a different product. Accepted does not mean fulfilled: `order_status` distinguishes verbal commitment, placed, fulfilled and invoiced. Missed sales opportunities and suggested responses are labeled recommendations, independently of observed attempts.

Approved promotion terms are resolved from the stored catalogue snapshot, overriding AI reproduction. Without approved terms, accuracy must be `not_assessable`. Influence is classified separately from accuracy and eligibility: merely mentioning an offer does not prove conversion or upsell. Missed schemes require a supplied catalogue ID and established eligibility; a communicated scheme cannot simultaneously be missed. Without a supplied eligible scheme catalogue, an empty missed list cannot produce a clean negative. Unknown territory continues to exclude territory-specific schemes. The displayed scope note qualifies catalogue coverage.

Coverage distinguishes assessed/discussed/not discussed/unknown/not applicable/not assessable. Missing prices and scores remain null. Counts unavailable because the source could not be assessed are not rendered as zero. Empty lists produce compact states, while full coverage and limitations stay in JSONB and JSON exports. Structural validation cannot verify that a model interpreted a conversation correctly; real commercial-quality review is still necessary.

## Deterministic metrics and report data

`business_report.py` derives the complete presentation from the validated response and its frozen configuration/knowledge/policy:

- Product count and outcome distribution reuse canonical own-product/pack records.
- Overall percentage = `10 × sum(score × weight) / sum(assessed applicable weights)`. Nonapplicable/unassessable criteria are excluded, never given zero. A zero denominator yields null. Assessment count and weight coverage are shown separately.
- Scheme counts distinguish communicated offers from offers with demonstrated purchase influence. Compliance counts only eligible schemes with assessable approved terms. No assessable denominator yields null, not 100%. Missed-scheme status remains independent.
- Price differences use `Decimal` and mean **own price minus competitor price**. A reliable competitor identity, matching product/type (or catalogue alias), equivalent pack, same known currency, same pricing unit and same known price type are required. MRP is never compared with purchase price. Ambiguous box/carton/case/bag contents and unknown/other price types are excluded. There is no inferred margin percentage or unit/currency conversion.
- Purchase barriers, retailer product behaviour and overview outcomes reuse products. Commitments and next-visit recommendations reuse typed actions. No quantity total is computed.

`GET /api/sessions/{session}/runs/{run}/report` returns metadata, the selected stored analysis, and all seven prepared sections. It excludes the Pass 1 package, raw prompts, knowledge/settings snapshots and signed URLs. The backend may recompute deterministic presentation on retrieval; it never calls a model. The run records response/policy/presentation versions and frozen snapshots so subsequent policy edits do not change its scope or topic interpretation.

`GET /api/sessions/{session}/conversation` separately returns the stored versioned Pass 1 package. It is fetched only after View Conversation. Original/English transcript switching uses this cached package. Load/Refresh Audio requests the existing playback endpoint for a fresh signed URL. Findings have no audio snippets or transcript links.

## Streamlit behaviour

The upload form stays above the report and retains its 50 MB limit, supported formats and submission flow. The duplicate Analysis Results wrapper is removed for completed uploads. The report renders the Store Visit Intelligence header, store name, metadata, three KPI cards and six tabs:

Overview; Products & Orders; Schemes & Offers; Retailer Insights; Competitor & market intelligence; Performance.

The Next Steps tab and its dedicated presentation data are omitted, including from PDF exports and older cached report navigation.

Schemes & Offers compares the configured scheme and terms with the sales representative's explanation, followed by Explained, Not explained, Not applicable or Not assessable. A catalogue-ID match establishes communication regardless of retailer acceptance. Unmatched schemes are Not explained only when scheme communication was assessed; insufficient evidence stays Not assessable. This uses the dated, territory-filtered Business Knowledge snapshot saved for the analysis. Importing new schemes requires reanalysis to compare against them. The page and PDF omit acceptance, scheme KPI cards, promotion compliance and purchase influence sections.

The renderer is a Streamlit fragment, keeping report interactions from rerunning unrelated page requests. The full payload is cached in session state by immutable run ID. Filters, tabs, Show More/Less and detail modals use cached data. Lists show three records initially and grow naturally. Compact competitor/objection tables use keyboard-accessible native buttons spanning each row, styled over escaped display cells. This avoids canvas-grid selection/focus problems after dismissing a dialog. Dialogs render after parent widgets. Inside the existing configuration-test modal, selected record details use an expanded panel because Streamlit does not support nested dialogs. Test reports continue to hide exports.

PDF/Print prepares a downloadable PDF from the same presentation; the PDF viewer supplies printing. JSON downloads the cached selected-run payload. PDF contains all available report sections regardless of the currently selected UI tab/filter. Neither export invokes AI. PDF uses an available host Unicode font; complex-script shaping remains dependent on the installed ReportLab/font environment and should be checked for non-English reports.

Recent Sessions selects scalar summary columns, not full prompt/knowledge/transcript/result JSON, for list rows. It shows stored visit outcome/score and retains historical run selection. The initial selection is the latest successful run; a newer failed/pending run stays available in history. Explicit Refresh Sessions clears report/transcript/PDF caches. Usage details remain available separately. Future cross-visit SQL must select one relevant successful run per session and exclude `sessions.is_test` to prevent double-counting.

## Historical compatibility

Legacy `AnalysisResponse` remains available. The report service chooses it whenever schema 2.0 is absent. Legacy presentation uses **the original configuration snapshot's modules/topics/categories**, not today's ten-topic policy. A separate legacy Streamlit renderer and original PDF path display available findings. No fabricated product records or silent reanalysis occurs. Explicit reanalysis through Recent Sessions can create a V2 run using the saved Pass 1 response while preserving the legacy run.

## Verification and benchmark

Implementation map:

| Area | Main files |
|---|---|
| Policy and prompt | `config/analysis.yaml`, `backend/app/ai/prompts/business_analysis.py` |
| Contract and validation | `backend/app/schemas/business_analysis.py`, `backend/app/ai/validation/business.py`, snapshot-aware `schemas/configuration.py` |
| Persistence | `models/entities.py`, `ai/orchestration/pipeline.py`, `services/sessions.py`, `services/knowledge.py`, additive update and regenerated initial SQL |
| API, presentation and exports | `api/sessions.py`, `services/business_report.py`, `report_presentation.py`, `reports.py`, `report_export.py` |
| UI | `frontend/views/report.py`, `legacy_report.py`, upload placement, Recent Sessions summaries/default selection, `components/report_design.py`, scoped `styles/theme.css` |
| Verification | `tests/unit/test_business_analysis.py`, legacy report tests, PostgreSQL `test_business_reports.py` and pipeline tests, `scripts/verify_sdk_translation.py`, `scripts/benchmark_pass2.py` |

Unit/AppTest coverage includes schema enums, invalid/duplicate IDs, reference validation, canonical products, multiple promotion types, authoritative terms, missed-scheme eligibility, zero-vs-null handling, partial scoring, price incompatibilities, snapshot policy, seven tabs, filters, Show More/Less, cache reuse, lazy transcript and exports. PostgreSQL integration tests exercise transactional persistence, independent evidence, retries, reanalysis without Pass 1, API retrieval/export, lightweight list queries, validation failures and repeatable additive SQL. Browser checks use explicit synthetic TEST MODE data with no live services; desktop/mobile tabs, competitor and objection detail views and configuration-test modal are checked.

Run:

```powershell
.venv/Scripts/python.exe -m pytest tests/unit -q
$env:BEATMATE_TEST_DATABASE_URL='postgresql+psycopg://USER@127.0.0.1:55432/postgres'
.venv/Scripts/python.exe -m pytest tests/integration -q
.venv/Scripts/python.exe scripts/verify_sdk_translation.py
.venv/Scripts/python.exe scripts/benchmark_pass2.py --offline-demo --output .artifacts/pass2_benchmark.json
```

The offline synthetic comparison uses the exact pre-change 30-topic policy/prompt/schema preserved in `reference/benchmarks` and identical Pass 1/metadata/knowledge. Serialized prompt bytes: **20,347 → 13,502**. Response-schema bytes: **2,030 → 14,649**. These are not provider token measurements: combined prompt/schema bytes actually grow in this small fixture. The typed contract exchanges schema size for reusable, validated commercial records; no cost or latency saving is claimed. Output token/cost/latency differences and commercial accuracy were not measured against live providers.

For representative paired stored runs, explicitly reanalyze a legacy visit in the application (one normal, billable Pass 2 request; no audio reprocessing), then run this read-only comparison:

```powershell
.venv/Scripts/python.exe scripts/benchmark_pass2.py --legacy-run OLD_RUN_UUID --structured-run NEW_RUN_UUID --output .artifacts/measured-pass2.json
```

The utility requires the same stored evidence ID and sums all Pass 2 attempts, preserving null usage/cost values and provider detail (including reasoning tokens when supplied). It never sends prompts or audio. Review each paired result for canonical product/pack accuracy; natural order details; cross-product gifts; approved-term match; eligibility and actual scheme influence; competitor identity/price basis; objection resolution; rubric consistency; real commitments versus recommendations; unknowns and duplicate claims. Compare matching model/reasoning settings and account for retries. Run this across several multilingual, promotion-heavy, competitor-heavy and incomplete-context visits before claiming operational savings or extraction-quality gains.
