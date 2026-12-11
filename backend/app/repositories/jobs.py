from datetime import timedelta
from uuid import uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from backend.app.core.errors import LeaseLost
from backend.app.models.entities import AnalysisRun, Conversation, ProcessingJob, utcnow


def claim(db, lease_seconds):
    now = utcnow()
    # Never replay an attempted job automatically, including jobs saved before
    # automatic retries were removed. Manual Retry resets attempt to zero.
    exhausted = db.scalars(
        select(ProcessingJob)
        .where(
            or_(
                (ProcessingJob.status == "running") & (ProcessingJob.lease_until < now),
                (ProcessingJob.status == "queued") & (ProcessingJob.attempt > 0),
            ),
        )
        .with_for_update(skip_locked=True)
    ).all()
    for job in exhausted:
        job.status, job.error = (
            "failed",
            job.error or "Worker was interrupted. Automatic retries are disabled; retry this analysis run manually.",
        )
        job.lease_token, job.lease_until = None, None
        run = db.get(AnalysisRun, job.run_id)
        run.status, run.error = "failed", job.error
        db.get(Conversation, job.session_id).status = "failed"
    job = db.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.status == "queued",
            ProcessingJob.available_at <= now,
            ProcessingJob.attempt == 0,
        )
        .order_by(ProcessingJob.available_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if not job:
        db.commit()
        return None
    job.status, job.lease_token = "running", uuid4()
    job.lease_until, job.updated_at = now + timedelta(seconds=lease_seconds), now
    job.attempt += 1
    db.commit()
    return job.id, job.lease_token


def fenced(db, job_id, token):
    job = db.scalar(select(ProcessingJob).where(ProcessingJob.id == job_id).with_for_update())
    if not job or job.lease_token != token or job.status != "running" or job.lease_until <= utcnow():
        raise LeaseLost()
    return job


def heartbeat(engine, job_id, token, lease_seconds):
    with Session(engine) as db:
        result = db.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.id == job_id,
                ProcessingJob.lease_token == token,
                ProcessingJob.status == "running",
                ProcessingJob.lease_until > utcnow(),
            )
            .values(lease_until=utcnow() + timedelta(seconds=lease_seconds), updated_at=utcnow())
        )
        db.commit()
        return result.rowcount == 1
