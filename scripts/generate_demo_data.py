"""Export the saved demo snapshot; never connects to a database or calls an AI model."""

import argparse
import csv
import io
import json
import sys
from collections import Counter
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.services.demo_analytics import request
from backend.app.services.demo_data import SOURCE, dataset


def export(destination):
    data = dataset()
    destination.mkdir(parents=True, exist_ok=True)
    files = {"dataset.json": json.dumps(data, ensure_ascii=False, indent=2),
             "master-data.json": SOURCE.read_text(encoding="utf-8")}
    rows = {name: [] for name in ["visits", "products", "schemes", "competitors", "evaluations"]}
    for v in data["visits"]:
        context = {"source": "SYNTHETIC DEMO", **{k: v[k] for k in
                   ["session_id", "day", "salesperson", "territory", "store", "address", "store_type"]}}
        rows["visits"].append({**context, "outcome": v["analysis"]["visit_summary"]["outcome"],
                               "score": v["metrics"]["overall_score"], "summary": v["analysis"]["visit_summary"]["summary"]})
        for name in rows.keys() - {"visits"}:
            rows[name].extend({**context, **item} for item in v["analysis"][name])
    for name, records in rows.items():
        fields = list(dict.fromkeys(k for r in records for k in r))
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                         for k, v in row.items()} for row in records)
        files[name + ".csv"] = stream.getvalue()
    period = {"start": "2026-11-11", "end": data["end_date"]}
    summary = {"source": "SYNTHETIC DEMO", "visit_count": len(data["visits"]), "period": period,
               "catalogue": {"products": len(data["products"]), "schemes": len(data["schemes"]),
                             "stores": len(data["stores"]), "representatives": len(data["representatives"])},
               "visits_per_territory": dict(Counter(v["territory"] for v in data["visits"])),
               "territory_comparisons": {}}
    for territory in sorted({store["territory"] for store in data["stores"]}):
        metrics = request("/analytics/overview", {**period, "territory": territory})["metrics"]
        summary["territory_comparisons"][territory] = {
            key: {field: metrics[key][field] for field in ["value", "previous", "delta", "denominator"]}
            for key in ["score", "commitment", "acceptance"]
        }
    files["summary.json"] = json.dumps(summary, indent=2)
    files["README.txt"] = (
        "Naga Foods synthetic analytics demo\n\n" + data["disclaimer"] + "\n"
        + f"{len(data['visits'])} scripted visits, {data['start_date']} through {data['end_date']}.\n"
        + "No database, live records, audio files, verified orders, AI calls or usage charges were created.\n"
        + "Scripts are English demo evidence, not translations of real recordings.\n"
        + "Catalogue and competitor mappings came from the supplied illustrative master lists.\n"
        + "All quoted prices and commercial outcomes were authored for this demo.\n"
        + "Scheme validity is 1 November to 31 December 2026; earlier visits have no active schemes.\n"
        + "Pasta's free-piece size stays ambiguous; sets/sacks/strips have no assumed contents.\n\n"
        + "Designed stories:\n" + "\n".join("- " + s for s in data["stories"])
        + "\n\nUse Analytics > Data source > Demo data. Filters and drill-downs use the real metric formulas.\n"
        + "Date presets are anchored to 10 December 2026 so the demonstration stays reproducible.\n"
        + "Export the saved snapshot with: .venv/Scripts/python.exe scripts/generate_demo_data.py\n"
    )
    for name, content in files.items():
        (destination / name).write_text(content, encoding="utf-8")
    archive = destination / "naga-foods-demo.zip"
    with ZipFile(archive, "w", ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(name, content.encode("utf-8"))
    return summary, archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".artifacts/demo/naga-foods"))
    args = parser.parse_args()
    summary, archive = export(args.output)
    print(json.dumps({"visits": summary["visit_count"], "archive": str(archive), "catalogue": summary["catalogue"]}))
