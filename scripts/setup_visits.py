"""Apply the visit migration and seed six shops; dry run unless --apply is supplied."""

import argparse
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from uuid import uuid5

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.database import engine
from backend.app.models.entities import ConfigurationRow, Organization, ScheduledVisit
from backend.app.repositories.common import demo_scope, get_demo_mode, organization_id

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "database/updates/20261204_scheduled_visit_details.sql"
IST = timezone(timedelta(hours=5, minutes=30))


def sample_visits(org_id, visit_date, configuration_id=None, is_demo=False):
    shops = [
        ("Sri Murugan Stores", "T. Nagar, Chennai - 600 017", time(9), "completed", "live"),
        ("Lakshmi Traders", "Anna Nagar West, Chennai - 600 040", time(10, 30), "completed", "recording"),
        ("Anbu Agencies", "Vadapalani, Chennai - 600 026", time(12), "pending", "live"),
        ("Raja Provisions", "Velachery, Chennai - 600 042", time(14), "pending", "recording"),
        ("Kumar & Sons", "Adyar, Chennai - 600 020", time(15, 30), "pending", "live"),
        ("Selvam Stores", "Mylapore, Chennai - 600 004", time(17), "pending", "recording"),
    ]
    return [
        {"id": uuid5(org_id, f"beatmate:sample-visit:{visit_date.isoformat()}:{store}" + (":demo" if is_demo else "")),
         "organization_id": org_id, "is_demo": is_demo, "visit_date": visit_date, "store": store, "address": address,
         "configuration_id": configuration_id, "visit_time": visit_time, "status": status, "session_mode": mode}
        for store, address, visit_time, status, mode in shops
    ]


def apply_setup(connection, org_id, visit_date):
    if connection.scalar(select(Organization.id).where(Organization.id == org_id)) is None:
        raise ValueError("The active organization does not exist. Run the initial database setup first.")
    connection.exec_driver_sql(MIGRATION.read_text(encoding="utf-8"))
    config_id = connection.scalar(select(ConfigurationRow.id).where(
        ConfigurationRow.organization_id == org_id, ConfigurationRow.published_version > 0,
    ).order_by(ConfigurationRow.updated_at.desc(), ConfigurationRow.id).limit(1))
    rows = sample_visits(org_id, visit_date, config_id, is_demo=get_demo_mode(connection))
    return list(connection.scalars(insert(ScheduledVisit).values(rows).on_conflict_do_nothing(
        index_elements=[ScheduledVisit.id],
    ).returning(ScheduledVisit.id)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=datetime.now(IST).date(),
                        help="YYYY-MM-DD; defaults to today in India")
    parser.add_argument("--apply", action="store_true", help="Apply migration and save visits to DATABASE_URL")
    args = parser.parse_args()
    org_id = organization_id()
    rows = sample_visits(org_id, args.date)
    print(f"Six illustrative visits for {args.date}; active organization {org_id}:")
    for row in rows:
        print(f"  {row['visit_time']:%H:%M}  {row['store']}  {row['status']}  {row['session_mode']}")
    if not args.apply:
        print("Dry run; no database connection. Use --apply to save in the mode selected in Platform Administration.")
        return
    try:
        with engine().begin() as connection:
            inserted = apply_setup(connection, org_id, args.date)
            saved = list(connection.execute(select(ScheduledVisit.status, ScheduledVisit.session_mode).where(
                ScheduledVisit.organization_id == org_id, ScheduledVisit.visit_date == args.date,
                demo_scope(ScheduledVisit),
            )))
        completed = [row for row in saved if row.status == "completed"]
        print(f"Committed migration and {len(inserted)} new visits; existing rows and edits preserved.")
        print("Verified dashboard counts:", len(saved), len(completed),
              sum(row.session_mode == "live" for row in completed),
              sum(row.session_mode == "recording" for row in completed))
        print("Status changes are manual in pgAdmin; recordings do not update scheduled_visits.")
    except SQLAlchemyError as error:
        # Never print connection exceptions verbatim: they can include credentials.
        original = getattr(error, "orig", error)
        message = str(original).lower()
        reason = ("DNS resolution failed" if "could not translate host" in message or "getaddrinfo" in message
                  else "Connection timed out" if "timeout" in message or "timed out" in message
                  else "Connection refused" if "refused" in message
                  else "Authentication failed" if "password authentication failed" in message
                  else type(original).__name__)
        print(f"Database setup failed: {reason}; SQLSTATE={getattr(original, 'sqlstate', None)}")
        raise SystemExit(1) from None
    except ValueError as error:
        print(str(error))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
