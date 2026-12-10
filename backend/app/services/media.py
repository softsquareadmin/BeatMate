import hashlib
import json
import math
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
    """Validate native format without modifying the original recording bytes."""
    audio_format = suffix.removeprefix(".").lower()
    if audio_format not in model["audio_formats"]:
        raise AppError("The selected audio model does not support this recording format. Choose a compatible model.")
    return data, audio_format


def extract_audio_ranges(data, filename, ranges):
    """Precisely decode/cut stored ranges and join disjoint concerns in time order."""
    ffmpeg = media_executable("ffmpeg")
    if not ffmpeg:
        raise AppError("Install FFmpeg to play concern audio.", 503)
    suffix = Path(filename.replace("\\", "/")).suffix.lower()
    if suffix not in MIMES or not ranges:
        raise AppError("Concern audio is unavailable", 409)
    with tempfile.TemporaryDirectory(prefix="beatmate-concern-") as directory:
        source, target = Path(directory) / ("recording" + suffix), Path(directory) / "concern.wav"
        source.write_bytes(data)
        duration = probe_file(source)
        for start, end in ranges:
            if not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end <= duration:
                raise AppError("Concern timestamps are outside the original recording", 409)
        filters = [
            f"[0:a:0]atrim=start={start:.6f}:end={end:.6f},asetpts=PTS-STARTPTS[c{index}]"
            for index, (start, end) in enumerate(ranges)
        ]
        filters.append("".join(f"[c{i}]" for i in range(len(ranges)))
                       + f"concat=n={len(ranges)}:v=0:a=1[clip]")
        try:
            result = subprocess.run(
                [ffmpeg, "-nostdin", "-v", "error", "-i", str(source), "-filter_complex", ";".join(filters),
                 "-map", "[clip]", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(target)],
                capture_output=True, timeout=120, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise AppError("Concern audio could not be prepared. Please retry.", 503) from error
        if result.returncode or not target.is_file():
            raise AppError("Concern audio could not be extracted from this recording", 503)
        return target.read_bytes()
