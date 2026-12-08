"""Launch BeatMate as a single Streamlit application. Ctrl+C stops it."""

import os
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def check_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            if os.name == "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", 8501))
        except OSError:
            raise SystemExit(
                "Port 8501 is already in use. Stop the existing BeatMate instance "
                "with Ctrl+C in its terminal, then run python scripts/start.py again."
            ) from None


def stop(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        process.terminate()


def main():
    check_port()
    env = {**os.environ, **dotenv_values(ROOT / ".env"), "PYTHONUTF8": "1"}
    # Streamlit and its background worker must inherit the bundled tools on PATH,
    # including modules that were imported before the local resolver was added.
    media_bin = ROOT / ".tools" / "ffmpeg" / "bin"
    if media_bin.is_dir():
        env["PATH"] = str(media_bin) + os.pathsep + (env.get("PATH") or "")
    for name in ("ffmpeg", "ffprobe"):
        executable = shutil.which(name, path=env.get("PATH"))
        print(f"{name}: {executable or 'not found; install FFmpeg for audio conversion'}", flush=True)
    command = [
        sys.executable, "-m", "streamlit", "run", "frontend/app.py",
        "--server.address", "127.0.0.1",
        "--server.port", "8501",
        "--server.headless", "true",
    ]
    print("Starting BeatMate: http://127.0.0.1:8501", flush=True)
    process = subprocess.Popen(command, cwd=ROOT, env=env)
    signal.signal(signal.SIGINT, lambda *_: stop(process))
    signal.signal(signal.SIGTERM, lambda *_: stop(process))
    try:
        process.wait()
    except KeyboardInterrupt:
        print("Stopping BeatMate.")
        stop(process)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


if __name__ == "__main__":
    main()
