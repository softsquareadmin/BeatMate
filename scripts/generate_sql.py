"""Generate setup SQL from ORM metadata without connecting to a database."""

import json
import sys
from pathlib import Path
from uuid import UUID, uuid5

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from backend.app.models.entities import Base
from backend.app.services.defaults import default_configuration

ROOT = Path(__file__).resolve().parents[1]
ORG = "10000000-0000-0000-0000-000000000001"
CONFIG = "20000000-0000-0000-0000-000000000001"


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def js(value):
    return literal(json.dumps(value, ensure_ascii=False)) + "::jsonb"


def generate():
    dialect = postgresql.dialect()
    schema = [
        "-- Initial setup only. Safe to rerun; never alters or drops existing tables.",
        "-- Existing installations must review schema additions explicitly.",
        "BEGIN;",
        "CREATE EXTENSION IF NOT EXISTS pgcrypto;",
    ]
    for table in Base.metadata.sorted_tables:
        schema.append(str(CreateTable(table, if_not_exists=True).compile(dialect=dialect)) + ";")
        for index in sorted(table.indexes, key=lambda i: i.name):
            schema.append(str(CreateIndex(index, if_not_exists=True).compile(dialect=dialect)) + ";")
        schema.append(f"ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY;")
        schema.append(f"REVOKE ALL ON TABLE {table.name} FROM anon, authenticated;")
    schema += [
        """CREATE OR REPLACE FUNCTION beatmate_immutable_version() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
  RAISE EXCEPTION 'Published configuration versions are immutable; edit the draft instead';
END $$;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'immutable_configuration_version' AND tgrelid = 'configuration_versions'::regclass) THEN
    CREATE TRIGGER immutable_configuration_version BEFORE UPDATE ON configuration_versions
      FOR EACH ROW EXECUTE FUNCTION beatmate_immutable_version();
  END IF;
END $$;""",
        "COMMIT;",
    ]
    (ROOT / "database/schema.sql").write_text("\n\n".join(schema) + "\n", encoding="utf-8")
    config = default_configuration("FMCG Store Visit – Naga Foods").model_dump(mode="json")
    company = {
        "name": "Naga Foods",
        "industry": "FMCG / Consumer Goods",
        "business_type": "Manufacturer & Distributor",
        "aliases": ["Naga", "Naga brand", "Naga Foods product"],
        "report_language": "English",
        "context": "Manufactures and distributes food products through retail outlets. Reps promote products, explain trade schemes and secure orders.",
    }
    settings = {
        "audio_model": "beatmate-audio",
        "reasoning_model": "beatmate-reasoning",
        "max_retries": 2,
        "retention_days": 90,
    }
    seed = [
        "-- Illustrative data. ON CONFLICT DO NOTHING preserves administrator edits.",
        "BEGIN;",
        f"INSERT INTO organizations (id, profile, updated_at) VALUES ('{ORG}', {js(company)}, now()) ON CONFLICT DO NOTHING;",
        f"INSERT INTO platform_settings (organization_id, settings) VALUES ('{ORG}', {js(settings)}) ON CONFLICT DO NOTHING;",
        f"INSERT INTO configurations (id, organization_id, name, definition, revision, published_version, updated_at) VALUES ('{CONFIG}', '{ORG}', {literal(config['name'])}, {js(config)}, 0, 0, now()) ON CONFLICT DO NOTHING;",
    ]
    for name, aliases, packs in [
        ("Rava", ["Ravai", "Sooji"], ["500g", "1kg"]),
        ("Wheat Flour", ["Atta", "Gothumai Maavu"], ["1kg", "5kg"]),
        ("Maida", ["Maida Maavu"], ["500g", "1kg"]),
        ("Vermicelli", ["Semiya"], ["200g", "500g"]),
    ]:
        pid = uuid5(UUID(ORG), name)
        product = {
            "name": name,
            "brand": "Naga",
            "sku": "",
            "aliases": aliases,
            "packs": packs,
            "benefits": "",
        }
        seed.append(
            f"INSERT INTO products (id, organization_id, name, data) VALUES ('{pid}', '{ORG}', {literal(name)}, {js(product)}) ON CONFLICT DO NOTHING;"
        )
    seed += ["-- Initial configuration is a draft. Validate and publish it in the application.", "COMMIT;"]
    (ROOT / "database/seed.sql").write_text("\n\n".join(seed) + "\n", encoding="utf-8")


if __name__ == "__main__":
    (ROOT / "database").mkdir(exist_ok=True)
    generate()
    print("Generated schema.sql and seed.sql without connecting to a database.")
