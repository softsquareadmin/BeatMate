"""Publish a complete, validated demo snapshot with an atomic file replacement."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_snapshot(path, data):
    path = Path(path).resolve()
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if json.loads(temporary.read_text(encoding="utf-8")) != data:
            raise ValueError("Written demo snapshot does not match the authored data")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
