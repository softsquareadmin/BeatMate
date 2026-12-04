# Home and scheduled visits

Home reads `scheduled_visits` through `frontend.services.api.get("/visits", params={"visit_date": "YYYY-MM-DD"})`, which calls the database directly in the single Streamlit application. No separate FastAPI server is needed. The query is scoped to the active organization and selected date. Visits are ordered by local visit time, with untimed visits last, then creation time and ID for stable ordering. The date picker defaults to today in India. The representative comes from `DISPLAY_NAME` in the frontend environment when opening a visit; the legacy schedule salesperson field does not override it.

The dashboard keeps BeatMate's Inter font and navy, blue, and orange palette. Cards show Total Visits Today, Visits Completed, Completed - Live Sessions, and Completed - Recordings. Counts use the selected date's persisted rows; on other dates the first label becomes Total Visits. Pending badges show only Pending. Completed badges include their live/recording mode. There is no sample-data fallback on Home.

Run the reviewed setup explicitly from the project environment:

```powershell
python scripts/setup_visits.py --date 2026-12-04          # preview without connecting
python scripts/setup_visits.py --date 2026-12-04 --apply  # migrate and save in one transaction
```

Omit `--date` to use today in India. The command applies `database/updates/20261204_scheduled_visit_details.sql` and inserts the six shops from the reference, including their visit times. Initial statuses are two completed visits (one live and one recording) and four pending visits: **6 / 2 / 1 / 1** on an otherwise empty date. These illustrative completed statuses do not create recordings or analysis reports. Stable IDs preserve existing sample rows and your manual edits when rerun for the same organization/date. It uses a published configuration from the active organization when one is available. No migration or seeding runs automatically at startup.

`scheduled_visits` adds these editable fields:

| Field | Values | Purpose |
| --- | --- | --- |
| `visit_date` | Date | Date shown by the Home calendar |
| `visit_time` | Local time, e.g. `09:00:00` | Clock time in India, optional for older rows |
| `status` | `pending` or `completed` | Manually controlled in pgAdmin; defaults to pending |
| `session_mode` | `live` or `recording` | Mode for completed badges and count breakdowns; required for completed visits |

In pgAdmin, edit these fields under **Schemas > public > Tables > scheduled_visits > View/Edit Data** and save your changes. For example, set `session_mode` and `status` together:

```sql
UPDATE scheduled_visits
SET status = 'completed', session_mode = 'recording'
WHERE id = 'REPLACE_WITH_VISIT_UUID';
```

Refresh Home to see saved edits. Starting a session, uploading a recording, and finishing analysis never update visit status. Scheduled visits remain independent of recording/session processing.

Start Live Session and Upload Recording open their existing pages with shop, address, selected date, and `DISPLAY_NAME` prefilled. Live Session remains a placeholder. After applying the migration to an existing installation, restart Streamlit to load any model changes. New installations include these fields in `database/schema.sql`.
