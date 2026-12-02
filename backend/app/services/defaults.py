import json
from pathlib import Path

from backend.app.schemas.configuration import Configuration

SOURCE = Path(__file__).resolve().parents[3] / "reference" / "defaults.json"


def default_configuration(name="FMCG Store Visit") -> Configuration:
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    return Configuration.model_validate(
        {
            "name": name,
            "description": "Tracks product pitch, schemes, stock, objections and order confirmation in a store visit.",
            "type": "Retail store visit",
            "objective": "Evaluate sales effectiveness, scheme communication, retailer buying behaviour and competitor objection handling.",
            "roles": [
                {
                    "id": "role.sales",
                    "name": "Sales Representative",
                    "rule": "Promotes company products, explains trade schemes and requests orders.",
                },
                {
                    "id": "role.retailer",
                    "name": "Retailer / Shopkeeper",
                    "rule": "Discusses stock, demand, pricing and purchase requirements.",
                },
                {
                    "id": "role.unknown",
                    "name": "Other / Unknown",
                    "rule": "Additional speakers or roles that cannot be confidently determined.",
                },
            ],
            "criteria": [
                {
                    "id": f"criterion.{i + 1}",
                    "name": label,
                    "weight": weight,
                    "rule": rule,
                    "rubric": [{"range": band, "description": text} for band, text in data["rubric"]],
                }
                for i, (label, weight, _condition, rule) in enumerate(data["criterionDefs"])
            ],
        }
    )
