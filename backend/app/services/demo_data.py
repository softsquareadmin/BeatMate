"""Load the saved Naga Foods demo snapshot; never generate data at runtime."""

import json
from datetime import date
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "reference/demo/naga_foods.json"
DATASET_PATH = ROOT / "reference/demo/dataset.json"


@lru_cache(maxsize=1)
def dataset():
    """Read the versioned snapshot once per process, without a generator fallback."""
    return json.loads(DATASET_PATH.read_text(encoding="utf-8"))


DEMO_END = date.fromisoformat(dataset()["end_date"])
DEMO_VERSION = dataset()["version"]
DISCLAIMER = dataset()["disclaimer"]
