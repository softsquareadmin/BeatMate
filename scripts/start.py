"""Launch independent local services with per-process credential scopes. Ctrl+C stops them."""

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def check_ports():
    for port in (8000, 8501):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                if os.name == "nt":
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                probe.bind(("127.0.0.1", port))
            except OSError:
                raise SystemExit(
                    f"Port {port} is already in use. Stop the existing BeatMate instance "
                    "with Ctrl+C in its terminal, then run python scripts/start.py again."
                ) from None


def stop_service(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        # Windows venv python.exe can be a shim with a separate Python child.
        # Terminating only the shim leaves the API/UI/worker running.
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        process.terminate()


def process_environment(values, allowed):
    # Do not accidentally inherit backend or provider secrets in Streamlit.
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("SUPABASE_", "LITELLM_", "GEMINI_", "DEFAULT_AUDIO_", "DEFAULT_REASONING_"))
        and key not in {"DATABASE_URL", "API_BASE_URL"}
        and not key.endswith(("_API_KEY", "_SECRET_KEY", "_SERVICE_ROLE_KEY"))
    }
    for key in allowed:
        value = values.get(key) or os.environ.get(key)
        if value:
            environment[key] = value
    environment["PYTHONUTF8"] = "1"
    return environment


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    check_ports()
    values = dotenv_values(ROOT / ".env")
    sys.path.insert(0, str(ROOT))
    from backend.app.core.settings import Settings
    from backend.app.integrations.litellm.client import LLMClient

    backend_fields = {field.upper() for field in Settings.model_fields}
    backend_fields.update(entry["api_key_env"] for entry in LLMClient().declarations().values())
    backend_env = process_environment(values, backend_fields)
    frontend_env = process_environment(values, {"API_BASE_URL", "DISPLAY_NAME"})
    commands = [
        (
            "FastAPI",
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
            ],
            backend_env,
        ),
        ("Processing worker", [sys.executable, "-m", "backend.app.workers.processing_worker"], backend_env),
        (
            "Streamlit",
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                "frontend/app.py",
                "--server.address",
                "127.0.0.1",
                "--server.port",
                "8501",
                "--server.headless",
                "true",
            ],
            frontend_env,
        ),
    ]
    processes = []
    try:
        for name, command, environment in commands:
            print("Starting", name, flush=True)
            processes.append((name, subprocess.Popen(command, cwd=ROOT, env=environment)))
        print("BeatMate: http://127.0.0.1:8501 · API docs: http://127.0.0.1:8000/docs", flush=True)
        while True:
            for name, process in processes:
                if process.poll() is not None:
                    raise RuntimeError(f"{name} exited with code {process.returncode}")
            time.sleep(1)
    except KeyboardInterrupt:
        print("Stopping local services.")
    finally:
        for _, process in reversed(processes):
            stop_service(process)
        for _, process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    main()
