"""Backend-owned analysis scope and report presentation."""

from copy import deepcopy
from pathlib import Path

import yaml

POLICY_FILE = Path(__file__).resolve().parents[3] / "config/analysis.yaml"


def analysis_policy():
    return yaml.safe_load(POLICY_FILE.read_text(encoding="utf-8"))


def analysis_modules():
    return deepcopy(analysis_policy()["modules"])


def analysis_categories():
    return deepcopy(analysis_policy()["categories"])
