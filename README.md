# BeatMate

The management **Analytics** page provides eight commercial intelligence sections,
shared filters, stored-report drill-down and CSV exports. Phone layouts use compact
navigation selectors and stacked charts. Per-session AI usage is available through
the **AI usage** button in **Recent Sessions**. Platform Administration manages AI
processing defaults. See
[analytics implementation and validation](docs/analytics-implementation.txt).

Field sales conversation intelligence, rebuilt from the supplied v8 mockup using Streamlit, FastAPI, Supabase PostgreSQL/Storage and the **LiteLLM Python SDK**.

```text
Streamlit → FastAPI / persistent worker → LiteLLM Python SDK → AI provider
                       ↕
            Supabase PostgreSQL + private Storage
```

There is no separate LiteLLM server, proxy URL, master key, application gateway key or gateway database. The SDK runs inside the backend/worker environment. Only AI-provider credentials, such as `GEMINI_API_KEY`, are needed for inference.

Implemented: Upload Recording, configuration editing, Business Knowledge, Platform Administration, Recent Sessions, backend-defined reports, PDF/JSON exports, reanalysis and persistent job recovery. Live Session and Shelf Photo remain reserved for future versions. There is no login, user administration or organization switching.

## Install and configure

Use Python 3.12. Run commands from this repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

On macOS/Linux activate with `source .venv/bin/activate` and copy with `cp .env.example .env`. Existing installations should update dependencies with `python -m pip install -r requirements.txt` in the application environment. The old separate gateway environment is no longer used.

Fill in these four values in your untracked `.env`:

```dotenv
SUPABASE_URL=https://YOUR_PROJECT.supabase.co
SUPABASE_SERVICE_ROLE_KEY=YOUR_BACKEND_ONLY_SERVICE_ROLE_KEY
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST:5432/postgres?sslmode=require
GEMINI_API_KEY=YOUR_GOOGLE_API_KEY
```

Use the direct PostgreSQL connection or Supabase session pooler on port 5432. URL-encode special characters in the database password. `ACTIVE_ORGANIZATION_ID` defaults to the seeded single organization. Frontend configuration only needs `API_BASE_URL` (default `http://127.0.0.1:8000`). It never loads provider or Supabase credentials.

Install `ffprobe` (included with FFmpeg) on the backend/worker PATH for M4A/MP4 validation. MP4 must contain audio. Audio-only MP4 recordings are sent as `audio/mp4` (M4A) so providers do not attempt video processing; MP4 recordings containing video retain `video/mp4`. Valid MP3/WAV/OGG can be inspected without FFmpeg. Temporary inspection files are deleted after use. Recordings are never compressed, resampled or converted before analysis.

Alternatively, place the FFmpeg executables in `.tools/ffmpeg/bin` inside the project; the worker detects them automatically without a system PATH change. On Windows this directory should contain `ffprobe.exe`. The UI and backend enforce the configured upload limit (50 MB by default). There is no additional 12 MiB cutoff or one-hour application processing limit. Native format/content checks still apply, and providers may reject recordings that exceed their own context limits.

For Streamlit Community Cloud, the root `packages.txt` installs FFmpeg (including ffprobe) on the hosting server. Commit this file and the current application code to the deployed repository and let the app rebuild before retrying failed processing. Local `.tools` binaries are ignored by Git and do not install tools on the deployed server. Every app or worker sharing the same database can claim queued jobs, so update or stop older instances as well.

## Supabase initialization

Run these files in the project's SQL Editor, in order:

1. `database/schema.sql`
2. `database/seed.sql`
3. `database/storage_setup.sql`

Setup is repeatable; seeds use stable IDs and `ON CONFLICT DO NOTHING` to preserve administrator edits. Nothing automatically changes the schema on startup. Initial setup is not a migration mechanism: review future schema changes explicitly.

**Outlet type for audio analysis:** existing installations need [`database/updates/20261217_outlet_type.sql`](database/updates/20261217_outlet_type.sql). Existing visits default to Retailer. Upload recording includes an **Outlet type** dropdown with Retailer (default) and Wholesaler. The selected value is saved with the visit and frozen into analysis inputs. Scheme eligibility also respects recording date and territory: **Prorated (whole slabs)** is for wholesalers, **Cascade slab** is for retailers, and **Slab** applies to both. These scheme-type rules take precedence over outlet labels on those three types. Other scheme types retain explicit Retailer/Wholesaler restrictions, or apply to both when unrestricted. Restart the application and worker after applying the update. Historical completed reports retain their saved analysis.

**Existing installations adopting V4 reports:** run [`database/updates/20261203_business_analysis_v2.sql`](database/updates/20261203_business_analysis_v2.sql) in Supabase SQL Editor, then restart the API, worker and UI. This additive update preserves all historical results. See [report architecture, compatibility and verification](docs/report-v4.md).

**Home visit schedule:** run `python scripts/setup_visits.py --apply` to add visit time, status, and mode fields and populate six illustrative visits for today in India. Omit `--apply` to preview, or pass `--date YYYY-MM-DD` for a different date. Existing sample rows and manual edits are preserved. Status is controlled manually in pgAdmin and is independent of recordings. See [Home visits and editing instructions](docs/home-visits.md).

Recording uploads are limited to 50 MB in the UI and backend by default (`MAX_UPLOAD_SIZE_MB=50`). The private buckets are `recordings` and `report-exports`. The setup sets 200 MiB bucket limits; your project's global Storage limit may be lower and must also permit the upload. Files over 6 MiB use TUS with bounded offset recovery. Original paths are `organization_id/session_id/original/recording.ext`. PostgreSQL stores metadata/checksums, not recording binaries/base64. Playback uses short-lived signed URLs. Public database API roles receive no application-table grants.

The illustrative Naga Foods seed is editable. The application is business-neutral. The initial configuration is a draft; publish it before uploading a normal business recording.

Existing application tables and saved model aliases remain compatible with the SDK change. The historical `gateway_files` table name is retained solely for provider-file cleanup records; it does not require a gateway. Old pending proxy-managed file references, if any, must be cleaned up through their original proxy before retiring it.

## Analytics demo data

Analytics has a **Data source → Demo data** option for a separate, reproducible Naga Foods demonstration. It loads the committed snapshot of 300 scripted visits across 25 stores, eight representatives and five territories, using the 16 supplied products and nine approved offer definitions. Live remains the default. Demo filters, drill-downs and report previews run in memory using the same analytics and business validators; they never query or write live records, run inference, claim audio exists, or record AI charges. Switching sources resets filters and isolates cached responses.

The demo covers 12 September–10 December 2026; its date presets use that fixed end date. Designed patterns include Chennai product growth, Madurai price pressure, Trichy improvement after mid-November coaching, Salem inventory-related declines, and a November campaign lift. The source catalogue is [`reference/demo/naga_foods.json`](reference/demo/naga_foods.json). Prices, scripts, outcomes and competitor mappings are explicitly illustrative. Offers apply only from 1 November through 31 December 2026; pasta's ambiguous 200g/quarter-kilo gift remains unassessable, with no invented sack/set/strip contents or combined coin-gift entitlement.

Run `.venv/Scripts/python.exe scripts/generate_demo_data.py` to export copies of the saved dataset, master lists, visit/product/scheme/competitor/evaluation CSVs, period-comparison summaries and a ZIP into `.artifacts/demo/naga-foods`. This command never opens a database. The complete saved snapshot is [`reference/demo/dataset.json`](reference/demo/dataset.json), included in Git. Analytics reads this file once per process; it does not regenerate visits from the master list. The original scenario-authoring utility is retained in `scripts/demo_scenarios.py` for optional future changes and is never imported by the application.

The retailer concern chart includes Offers & Promotions and Brand Preference. The saved demo stories, dialogue and purchase barriers use these categories in place of switching conditions and supply concerns; counts reflect distinct matching conversations. Category labels come from `config/analysis.yaml` and are shared by the Overview and Retailers dashboards.

For the default final 30 days, Product Opportunities covers 38 product packs: 4 Strong performers, 6 Expand reach, 5 Needs attention and 23 Address purchase barriers. These labels are calculated from the scripted product discussions and outcomes; changing dates or other filters changes the mix. `python -m scripts.demo_product_opportunities` authors this balance into the saved demo snapshot and updates its dialogue, visit summaries and metrics. The optional scenario generator applies the same stories when generating a fresh dataset.

Scheme influence in the default final 30 days ranges from 3.6% to 22.2% across the nine offers, with assessable trend points from 4.2% to 20%. The previous equivalent period has 20 influenced proposals across 90 assessed scheme discussions, so the final period's 25 influenced proposals show a 25% increase. `python -m scripts.demo_scheme_stories` authors explicit promotional follow-ups in the saved demo and recomputes visit metrics. These records describe verbal proposals; eligibility, accuracy and fulfilment remain separate. The scenario generator applies these stories after balancing product opportunities.

Every demo salesperson has ten eligible scheme discussions with supporting dialogue in the default final 30 days; communication accuracy ranges from 60% to 90%. Ambiguous offer terms remain unassessable. Demo authoring commands write and validate a temporary snapshot before atomically replacing the saved file, so an interrupted write preserves the last valid snapshot.

## Models and provider credentials

`config/models.yaml` is the server-side model registry. The two stable aliases `beatmate-audio` and `beatmate-reasoning` initially map to `gemini/gemini-4-hydrogen`. They can point to different models. Each entry has a provider-prefixed SDK model ID and an `api_key_env` credential name. No provider keys are stored in YAML or the application database.

Platform Administration has separate **Provider** and **Model** selectors for Audio Understanding and Reasoning. It reads `OPENAI_API_KEY`, `GEMINI_API_KEY` and `ANTHROPIC_API_KEY` from the server environment or `.env`, then loads the selected provider's model list using that key. Keys are never returned to the page or stored in platform settings. Restart the application after changing environment credentials.

Each step also has a **Reasoning Effort** dropdown. Supported reasoning models offer Low, Medium and High, with additional levels when declared by installed model metadata; explicit capability restrictions are respected. Gemini choices are limited to Low, Medium and High supported by the installed SDK adapter. Models without declared reasoning support show a disabled control. **Model default** preserves the registry's `reasoning_effort`, if configured, or leaves effort to the provider. Saved explicit efforts are snapshotted with new runs, forwarded to inference (including correction requests), and recorded in usage and prompt snapshots. The Model Test page also supports selecting effort independently for each test. Higher effort can increase latency and token consumption.

OpenAI requests with `max` effort use the SDK's Responses API bridge, because Chat Completions rejects that level. The bridge preserves structured schema validation and usage metrics. Failed inference records retain the request model, effort and HTTP status without storing credentials or raw provider error bodies.

Provider lists load only when selected and are cached for ten minutes; **Refresh Models** reloads the currently selected providers. The page reads installed capability metadata without initializing the inference SDK. It shows only models compatible with each processing step. Unknown models stay excluded until the installed LiteLLM metadata supports them or a verified registry `capabilities` override is supplied. Native audio input, structured text output and context requirements still apply; a provider can have reasoning models without any compatible audio models. Failed refreshes retain previously loaded or registered models and show a warning.

Click **Save settings** to persist both defaults in the existing organization platform settings. New recordings, configuration tests and reanalysis automatically snapshot these defaults; existing runs retain their original choices. Provider-listed models do not need individual YAML entries: their provider-prefixed IDs resolve directly in the worker, including after restart. The YAML registry remains available for stable aliases and custom limits or verified capability overrides.

Add another model by adding a registry entry, for example:

```yaml
another-reasoning-model:
  model: openai/YOUR_ACTUAL_MODEL_ID
  display_name: My reasoning model
  api_key_env: OPENAI_API_KEY
```

Set the corresponding provider key in the backend/worker environment or `.env`, restart the application, then select an eligible model. `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` are optional examples in `.env.example`; leave them blank when only using Gemini.

The SDK receives `num_retries=0`, and the PostgreSQL worker makes no automatic retries. Required audio and JSON-schema parameters are never intentionally dropped, and no model fallback occurs silently. Provider errors, missing credentials, blocked/truncated responses and invalid output stop processing with an explicit failure. Retry is a manual action in Recent sessions. Interrupted jobs and previously queued automatic retries also require manual Retry after restarting the updated worker.

If typed business analysis fails business validation (such as conflicting product records, invalid catalogue references or inconsistent outcomes), normal processing and Model Test stop after the first response. No automatic correction requests are made. Model Test retains the failed output and usage for inspection. Historical previews with multiple attempts can still be viewed and saved with their original usage records. The Maximum Retries control and environment setting have been removed; historical `max_retries` settings are read as zero and cannot enable automatic requests. A successful recording still uses its normal audio-understanding and business-analysis requests.

Gemini audio models default to `transport: provider_files` for all recording sizes. The original bytes are uploaded through LiteLLM SDK `create_file`, the worker waits for file readiness, and the analysis request includes a file reference with its MIME type. The temporary provider file is deleted after inference, with persistent cleanup records for interrupted or failed deletion. Supabase remains the permanent original source. Other providers can use inline audio when supported. No compression is performed for either transport. Automatic chunking/speaker reconciliation and long-decode continuation are outside V1; provider context limits and incomplete responses still produce explicit failures.

Local metadata does not verify provider entitlement. Run a real, billable native-audio check after configuring credentials:

```powershell
python scripts/check_models.py
python scripts/check_models.py --audio C:\path\short-spoken-recording.wav
# Optional provider-file transport check:
python scripts/check_models.py --audio C:\path\short-spoken-recording.wav --provider-file
```

The last flag explicitly tests SDK provider-file upload/reference/deletion. The check validates native audio plus the structured evidence schema and reports the actual provider model.

## Start the application

In the application environment, either run:

```powershell
python scripts/start.py
```

Or use three terminals:

```powershell
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
python -m backend.app.workers.processing_worker
python -m streamlit run frontend/app.py --server.address 127.0.0.1
```

Open http://127.0.0.1:8501. API docs are at http://127.0.0.1:8000/docs. `/health` checks the API process; `/health/ready` checks the database and active organization. Keep these unauthenticated development services on loopback or trusted internal interfaces. The launcher passes provider credentials only to the backend/worker and stops its services on Ctrl+C.

## Demo mode and Analytics source

Use the controls at the top of **Platform Administration ? AI processing settings**. Both preferences save automatically in the existing `platform_settings.settings` JSON, apply immediately across the app, and require no environment changes or restart.

- **Demo mode** is enabled by default. New sessions are tagged `is_demo=true`; Recent Sessions, reports, usage and scheduled visits show only demo activity. Turn it off to see and create normal sessions. Switching never deletes data, and returning to demo mode restores previous demo sessions.
- **Analytics data source** defaults to **Demo data**, the synthetic demonstration dataset. Choose **Live data** to analyze saved sessions in the active demo/normal mode. The source selector is managed here instead of on the Analytics page.

Company settings, configurations, products and schemes remain shared. `is_test` is independent of `is_demo`, and saved Model Test results inherit their source session's mode. Session audio, reports, exports, retries, reanalysis and deletion are restricted to the active mode. Workers continue processing queued sessions in either mode. Retention operations and `scripts/setup_visits.py --apply` use the saved active mode as well.

Existing installations still need [`database/updates/20261211_demo_mode.sql`](database/updates/20261211_demo_mode.sql) once for the `sessions.is_demo` and `scheduled_visits.is_demo` columns. It preserves existing rows as non-demo; new installations already include these columns. No additional schema migration is required for the Platform Administration controls. The former `DEMO_MODE` environment variable is no longer used.

## Processing and usage

Admin **Model Test** compares second-pass models using an existing session ID. Click **Load conversation** to read the saved `conversation_evidence.package`, choose a provider and reasoning model, then click **Test**. Each click makes one reasoning request using the saved source run's configuration and knowledge with the current business prompt. Loading, selecting models, and page reruns do not start inference. Sessions without saved evidence are rejected. Testing never downloads audio, runs pass 1, creates processing jobs, changes model defaults, or replaces reports. Valid results appear in the usual formatted report layout; raw JSON, validation errors, token usage, provider cost when available, and elapsed time remain available.

Results stay in the current browser session until you explicitly click **Save session** on a valid result. Saving creates a new completed entry in Recent Sessions with the frozen configuration, knowledge, request, reused evidence, selected model, and second-pass usage. It also copies the original audio to a separate storage object so either session can be deleted independently. Saving makes no model calls and repeated saves of the same test return the same entry. The source session and its reports are preserved. Unsaved results disappear on sign-out or server restart; download them to retain them without saving. No schema migration is needed.

1. Configure Company Profile, own Products & Brands and dated Schemes & Promotions. **Import CSV / Excel** accepts `.csv` and `.xlsx` files and validates all rows before an atomic append; exported headings provide the expected format. Excel imports read the first worksheet, skip blank rows and accept Excel dates or `YYYY-MM-DD` dates. Scheme imports support `name`, `product`, `scheme_type`, `terms`, `start_date`, `end_date` and `outlet_type`. Imports are limited to 5 MB and 10,000 rows. List fields use `|` separators. Record IDs are used for edits.
2. Edit general settings, conversation roles and scoring criteria/rubrics. Analysis modules, topics, categories, response types, section order and visibility are backend-owned in `config/analysis.yaml`; incoming configuration edits cannot override them. The footer Test button saves pending edits and opens an audio-only report modal using Test Rep and Test Shop. Draft tests use the real pipeline and are excluded from ordinary session listings unless requested. Published versions remain immutable; the publishing API requires weights totaling 100% and the required system outcome IDs.
3. Upload a recording. FastAPI validates contents, size and duration, reserves an idempotent session, snapshots the configuration/dated business knowledge, stores the original and queues a persistent job. The upload UI does not request a consent confirmation; new uploads do not record an affirmative consent declaration.
4. Pass 1 understands original audio directly through the SDK, separating speaker diarization from participant-role identification. The `audio-v5` / evidence `4.0` contract returns faithful English turns, short original-language excerpts for uncertain wording, and original-recording `start_seconds`/`end_seconds` (null when timing is uncertain). Long turns split at distinct topic/concern boundaries. Pair, order and recording-duration checks validate timestamps, which are stored in the existing transcript columns and evidence JSON. Pass 2 receives the stored evidence, and competitive objections reference its segment IDs through `concern_segment_ids`. The backend cuts those ranges from the private original recording with FFmpeg; clicking Play adds no AI calls. Untimed historical packages remain readable with playback disabled. Existing untimed recordings need fresh audio processing (a new upload); text-only reanalysis continues to reuse evidence. No new database migration is needed beyond the existing [`20261209_untimed_evidence.sql`](database/updates/20261209_untimed_evidence.sql) update. See [concern playback details](docs/report-v4.md#competitor-concern-audio).
5. Pass 2 receives the stored conversation, ten backend-owned topics, categories, deduplicated rubrics and approved knowledge in one reasoning request. It returns versioned typed products, opportunities, schemes, retailer insights, competitors, objections, coaching, actions and evaluations. Python validates relationships and calculates summaries; no transcript citations or audio snippets are required.
6. The backend rejects incomplete topic coverage, unknown categories, unsupported values and invalid scores. Applicable scores require a numeric score and a plain-language justification. It computes `10 × Σ(score × weight) / Σ(applicable weight)`, excluding not-applicable/not-assessable criteria. No assessable weight produces an unavailable score.
7. Recent Sessions supports search/status filters, original recording playback, retries, historical runs, reanalysis, exports and confirmed deletion. Reanalysis preserves earlier reports. Usage/cost values remain unavailable when not supplied or calculable; SDK cost-map calculations are explicitly labeled estimates in stored metrics.

The worker claims jobs with PostgreSQL `FOR UPDATE SKIP LOCKED`, renews leases, fences stale workers and persists stage completion. Pass 2 retries reuse completed evidence. Restarting the API or UI does not discard completed stages.

`config/analysis.yaml` determines analysis scope, classifications and section order. Each new run freezes this policy, configuration and knowledge. The backend prepares seven report sections and deterministic metrics, and the UI/PDF use the same presentation. Streamlit caches reports by run ID; tabs, filters and modals run within a fragment without model calls or report refetches. View Conversation lazily retrieves the independent transcript and requests a fresh signed URL for playback. Older reports use their original snapshot and a legacy renderer; explicit reanalysis can create V2 data without reprocessing audio. There are no report preferences, module editors or finding citations. See [V4 technical details and benchmark limitations](docs/report-v4.md).

Scheme dates use the recording's business date in Asia/Kolkata. Territory-specific offers are excluded when territory is unknown. Spoken offers are not declared accurate/inaccurate without approved terms. Verbal order commitments are distinguished from fulfilled orders. Unknown brand ownership stays ambiguous; there is no competitor catalogue.

## Retention

Set retention in Platform Administration, then run cleanup periodically using your OS scheduler:

```powershell
python scripts/retention.py          # dry run
python scripts/retention.py --apply  # permanently delete expired sessions and files
```

External files are deleted before cascading database rows; failures retain paths for retry. Active jobs cannot be deleted. Abandoned uploads can be deleted after one hour. Logs avoid full transcripts, recordings and credentials.

## Validation

The SDK migration passed 59 automated checks, including committed PostgreSQL integration tests and Streamlit interaction tests. A local intercepted-provider check also verified native WAV/MP3 and both structured response schemas through LiteLLM 1.111.1 in the application environment.

```powershell
python -m pytest
python scripts/verify_sdk_translation.py
python -m pip check
```

The translation check intercepts provider HTTP locally and verifies native WAV/MP3 plus both response schemas; it does not prove account access or analysis quality. Unit/Streamlit fixtures are explicit TEST MODE and are never production fallbacks.

For committed PostgreSQL integration tests, configure a disposable database:

```powershell
$env:BEATMATE_TEST_DATABASE_URL = 'postgresql+psycopg://USER:PASSWORD@127.0.0.1:5432/TEST_DATABASE'
python -m pytest tests/integration -v
```

Tests create and remove only their uniquely named schemas; SQLite is never used. Without this test database, integration checks are explicitly skipped. Optional lint/browser dependencies are in `requirements-dev.txt`. `scripts/generate_sql.py` regenerates initial SQL without connecting to a database. The supplied design, exact default topics/rubrics and font license remain in `reference/`.

Live Supabase operations, provider entitlement, real-audio quality and optional provider-file account access still require verification with your credentials.

References: [LiteLLM Python SDK](https://docs.litellm.ai/docs/), [Gemini integration](https://docs.litellm.ai/docs/providers/gemini), [Supabase PostgreSQL connections](https://supabase.com/docs/guides/database/connecting-to-postgres), [Supabase resumable uploads](https://supabase.com/docs/guides/storage/uploads/resumable-uploads).
