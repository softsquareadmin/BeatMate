import logging
import signal
import threading
import time

from sqlalchemy.orm import Session

from backend.app.ai.orchestration.pipeline import Pipeline
from backend.app.core.database import engine
from backend.app.core.errors import LeaseLost
from backend.app.core.settings import get_settings
from backend.app.repositories.jobs import claim, heartbeat
from backend.app.services.gateway_files import cleanup

log = logging.getLogger("beatmate.worker")


def execute(engine_instance, job_id, token):
    settings = get_settings()
    finished = threading.Event()

    def renew():
        while not finished.wait(settings.job_lease_seconds / 3):
            try:
                if not heartbeat(engine_instance, job_id, token, settings.job_lease_seconds):
                    return
            except Exception:
                log.error("Lease renewal failed for job %s", job_id)
                return

    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    pipeline = Pipeline(engine_instance, job_id, token)
    try:
        pipeline.process()
    except LeaseLost:
        log.warning("Stopped fenced job %s after losing its lease", job_id)
    except Exception as error:
        # Never log exception payloads containing transcript text or provider responses.
        log.error("Job %s failed (%s)", job_id, type(error).__name__)
        try:
            pipeline.fail(error)
        except LeaseLost:
            pass
    finally:
        finished.set()
        thread.join(timeout=2)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    settings = get_settings()
    db_engine = engine()
    log.info("Persistent worker started; polling PostgreSQL")
    last_cleanup = 0
    while not stop.is_set():
        try:
            if time.monotonic() - last_cleanup > 60:
                cleanup(db_engine)
                last_cleanup = time.monotonic()
            with Session(db_engine, expire_on_commit=False) as db:
                reservation = claim(db, settings.job_lease_seconds)
            if reservation:
                execute(db_engine, *reservation)
            else:
                stop.wait(2)
        except Exception as error:
            log.error("Worker unavailable (%s). Check DATABASE_URL and schema setup.", type(error).__name__)
            stop.wait(5)


if __name__ == "__main__":
    main()
