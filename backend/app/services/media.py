import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import mutagen

from backend.app.core.errors import AppError
from backend.app.core.settings import ROOT

MIMES = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".ogg": "audio/ogg",
}


def media_executable(name):
    executable = shutil.which(name)
    if executable:
        return executable
    local = ROOT / ".tools" / "ffmpeg" / "bin" / (name + (".exe" if os.name == "nt" else ""))
    return str(local) if local.is_file() else None


def probe_media(path):
    ffprobe = media_executable("ffprobe")
    if not ffprobe:
        raise AppError(
            "FFmpeg/ffprobe is required for this media container. Install FFmpeg and restart the backend.",
            503,
        )
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=60,
        check=False,
    )
    try:
        data = json.loads(result.stdout)
        if result.returncode or not any(s["codec_type"] == "audio" for s in data["streams"]):
            raise ValueError()
        duration = float(data["format"]["duration"])
        return duration, any(s["codec_type"] == "video" for s in data["streams"])
    except (ValueError, KeyError) as error:
        raise AppError("File is corrupt, unsupported, or has no audio stream") from error


def probe_file(path):
    return probe_media(path)[0]


def inspect_audio(stream, filename, max_bytes):
    suffix = Path(filename.replace("\\", "/")).suffix.lower()
    if suffix not in MIMES:
        raise AppError("Supported recordings: MP3, WAV, M4A, MP4 with audio, and OGG")
    digest = hashlib.sha256()
    size = 0
    stream.seek(0)
    header = stream.read(32)
    checks = {
        ".wav": header.startswith(b"RIFF") and header[8:12] == b"WAVE",
        ".ogg": header.startswith(b"OggS"),
        ".m4a": b"ftyp" in header,
        ".mp4": b"ftyp" in header,
        ".mp3": header.startswith(b"ID3")
        or (len(header) >= 2 and header[0] == 255 and header[1] & 224 == 224),
    }
    if not checks[suffix]:
        raise AppError("Recording contents do not match the file extension")
    stream.seek(0)
    while chunk := stream.read(1024 * 1024):
        size += len(chunk)
        if size > max_bytes:
            raise AppError("Recording exceeds the application upload limit", 413)
        digest.update(chunk)
    stream.seek(0)
    try:
        media = mutagen.File(stream)
        duration = float(media.info.length) if media is not None and media.info is not None else 0
    except (mutagen.MutagenError, ValueError, OSError, AttributeError):
        duration = 0
    mime = MIMES[suffix]
    if suffix in {".mp4", ".m4a"} or duration <= 0:
        with tempfile.TemporaryDirectory(prefix="beatmate-probe-") as directory:
            path = Path(directory) / ("recording" + suffix)
            with path.open("wb") as target:
                stream.seek(0)
                shutil.copyfileobj(stream, target)
            duration, has_video = probe_media(path)
            if suffix == ".mp4" and not has_video:
                mime = "audio/mp4"
    if not 0 < duration < 24 * 3600:
        raise AppError("Recording duration is invalid or exceeds 24 hours")
    stream.seek(0)
    return {
        "size_bytes": size,
        "duration_seconds": duration,
        "checksum": digest.hexdigest(),
        "mime_type": mime,
        "suffix": suffix,
    }


def prepare_audio(data, suffix, model):
    """Validate native format without modifying the original recording bytes."""
    audio_format = suffix.removeprefix(".").lower()
    if audio_format == "mp4":
        with tempfile.TemporaryDirectory(prefix="beatmate-probe-") as directory:
            path = Path(directory) / "recording.mp4"
            path.write_bytes(data)
            _, has_video = probe_media(path)
        # Audio-only MP4 uses the same container as M4A. Label it as audio so
        # providers do not attempt video processing; preserve the original bytes.
        if not has_video:
            audio_format = "m4a"
    if audio_format not in model["audio_formats"]:
        raise AppError("The selected audio model does not support this recording format. Choose a compatible model.")
    return data, audio_format
