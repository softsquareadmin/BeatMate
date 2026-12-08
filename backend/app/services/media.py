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


def probe_file(path):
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
        return float(data["format"]["duration"])
    except (ValueError, KeyError) as error:
        raise AppError("File is corrupt, unsupported, or has no audio stream") from error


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
    if suffix in {".mp4", ".m4a"} or duration <= 0:
        with tempfile.TemporaryDirectory(prefix="beatmate-probe-") as directory:
            path = Path(directory) / ("recording" + suffix)
            with path.open("wb") as target:
                stream.seek(0)
                shutil.copyfileobj(stream, target)
            duration = probe_file(path)
    if not 0 < duration < 24 * 3600:
        raise AppError("Recording duration is invalid or exceeds 24 hours")
    stream.seek(0)
    return {
        "size_bytes": size,
        "duration_seconds": duration,
        "checksum": digest.hexdigest(),
        "mime_type": MIMES[suffix],
        "suffix": suffix,
    }


def prepare_audio(data, suffix, model):
    audio_format = suffix.removeprefix(".")
    limit = (
        model.get("max_file_bytes", model["max_audio_bytes"])
        if model.get("transport") in {"provider_files", "managed_files"}
        else model["max_audio_bytes"]
    )
    if len(data) <= limit and audio_format in model["audio_formats"]:
        return data, audio_format
    ffmpeg = media_executable("ffmpeg")
    if not ffmpeg:
        raise AppError(
            "FFmpeg is missing on the server processing this recording. For Streamlit Community Cloud, "
            "deploy the repository's packages.txt containing ffmpeg and rebuild the app, then retry processing.",
            503,
        )
    with tempfile.TemporaryDirectory(prefix="beatmate-audio-") as directory:
        source = Path(directory) / ("original" + suffix)
        output = Path(directory) / "audio.mp3"
        source.write_bytes(data)
        result = subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-nostdin",
                "-i",
                str(source),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-b:a",
                "48k",
                str(output),
            ],
            capture_output=True,
            timeout=300,
            check=False,
        )
        if result.returncode:
            raise AppError("Media conversion failed. Verify that the recording contains playable audio.")
        converted = output.read_bytes()
    if "mp3" not in model["audio_formats"] or len(converted) > limit:
        raise AppError(
            "Recording still exceeds this deployment's verified native audio limit. Use a shorter recording; this route does not support larger file references."
        )
    return converted, "mp3"


def audio_clip(data, suffix, start, end):
    ffmpeg = media_executable("ffmpeg")
    if not ffmpeg:
        raise AppError("Supplementary audio verification requires FFmpeg on the worker.", 503)
    with tempfile.TemporaryDirectory(prefix="beatmate-verify-") as directory:
        source = Path(directory) / ("original" + suffix)
        target = Path(directory) / "segment.mp3"
        source.write_bytes(data)
        result = subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-nostdin",
                "-i",
                str(source),
                "-ss",
                str(start),
                "-t",
                str(end - start),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-b:a",
                "48k",
                str(target),
            ],
            capture_output=True,
            timeout=120,
            check=False,
        )
        if result.returncode:
            raise AppError("Unable to extract the selected uncertain audio segment")
        return target.read_bytes()
