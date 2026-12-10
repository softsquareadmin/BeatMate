import logging
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st

from frontend.components.design import apply_theme, hint, masthead, notify, title
from frontend.services.api import APIError
from frontend.views import analytics_dashboard as dashboard
from frontend.views import (
    configurations,
    home,
    knowledge,
    live,
    platform,
    reasoning_test,
    recent,
    upload,
    usage,
)

# Also configure direct `streamlit run` launches and already-running worker
# threads when Streamlit reruns this entry point after a local FFmpeg install.
media_bin = Path(__file__).resolve().parents[1] / ".tools" / "ffmpeg" / "bin"
if media_bin.is_dir() and str(media_bin) not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = str(media_bin) + os.pathsep + os.environ.get("PATH", "")

st.set_page_config(
    page_title="BeatMate · AI-Powered Field Sales Intelligence",
    page_icon="🎙️",
    layout="wide",
    initial_sidebar_state="collapsed",
)


@st.cache_resource
def _start_worker():
    """Start the processing worker in a background thread (runs once per process)."""
    from sqlalchemy.orm import Session

    from backend.app.core.database import engine
    from backend.app.core.settings import get_settings
    from backend.app.repositories.jobs import claim
    from backend.app.services.gateway_files import cleanup
    from backend.app.workers.processing_worker import execute

    log = logging.getLogger("beatmate.worker")

    def _loop():
        db_engine = engine()
        settings = get_settings()
        last_cleanup = 0
        while True:
            try:
                if time.monotonic() - last_cleanup > 60:
                    cleanup(db_engine)
                    last_cleanup = time.monotonic()
                with Session(db_engine, expire_on_commit=False) as db:
                    reservation = claim(db, settings.job_lease_seconds)
                if reservation:
                    execute(db_engine, *reservation)
                else:
                    time.sleep(2)
            except Exception as exc:
                log.error("Worker error (%s)", type(exc).__name__)
                time.sleep(5)

    thread = threading.Thread(target=_loop, daemon=True, name="beatmate-worker")
    thread.start()
    return thread


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
_start_worker()

apply_theme()
page = masthead()
notify()

try:
    if page is None:
        # No role selected yet — show the login screen via home
        home.render()
    elif page == "Home":
        home.render()
    elif page == "Live Session":
        live.render()
    elif page == "Upload Recording":
        upload.render()
    elif page == "Configurations":
        configurations.render()
    elif page == "Business Knowledge":
        knowledge.render()
    elif page == "Platform Administration":
        platform.render()
    elif page == "Model Test":
        reasoning_test.render()
    elif page == "Recent Sessions":
        recent.render()
    elif page in {"Analytics", "Dashboards"}:
        dashboard.render()
    elif page == "Usage":
        usage.render()
    else:
        title(
            "Live session" if page == "Live Session" else "Shelf photo",
            "Capture and analyze store conversations in real time."
            if page == "Live Session"
            else "Review shelf photos for product placement and availability.",
        )
        with st.container(border=True):
            hint("This area is reserved for a future version of BeatMate.")
except APIError as error:
    st.error(str(error))
    st.caption("Check the backend environment configuration, then retry.")
