# Home and scheduled visits

Home is the default landing page. Its date picker uses India time and initially selects today. Visits are read from `scheduled_visits` for the selected date and active organization, independently of recorded sessions.

Set `DISPLAY_NAME=Your name` in `.env`, then restart `python scripts/start.py`. The name and profile icon are display-only and do not implement authentication. An assigned visit salesperson takes precedence over this display name when prefilling a visit.

Existing databases need `database/updates/20261203_scheduled_visits.sql`. It adds the schedule table and optional `sessions.address` column without changing saved recordings. New installations get both through `database/schema.sql`.

Populate scheduled visits directly in the database for now. Required fields are `organization_id`, `visit_date`, and `store`. Optional fields are `address`, `salesperson`, and `configuration_id` (a published analysis configuration). IDs and creation timestamps default automatically. Example SQL, with placeholders to replace:

```sql
INSERT INTO scheduled_visits (organization_id, visit_date, store, address, salesperson)
VALUES ('10000000-0000-0000-0000-000000000001', CURRENT_DATE,
        'Your shop name', 'Your shop address', 'Your rep name');
```

Live and Upload buttons open their respective pages with the selected visit's date, shop, rep, and address. Upload also selects the configured analysis configuration when available. Live recording remains the existing future-version placeholder; its visit details are now prefilled. Upload addresses are optional and saved with the session, then supplied to analysis along with store and salesperson names. The analysis prompt encourages natural use of names without replacing all pronouns or treating metadata as proof of speaker identity.
