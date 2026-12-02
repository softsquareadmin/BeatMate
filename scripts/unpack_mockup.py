"""Extract the supplied bundle's nested HTML, fonts and exact default configuration data."""

import ast
import base64
import gzip
import json
import re
import sys
from pathlib import Path


def unpack(source: str, destination: Path) -> str:
    template = re.search(r'<script type="__bundler/template">\s*([\s\S]*?)</script>', source)
    if not template:
        return source
    html = json.loads(template[1])
    manifest = re.search(r'<script type="__bundler/manifest">\s*([\s\S]*?)</script>', source)
    if manifest:
        for key, asset in json.loads(manifest[1]).items():
            data = base64.b64decode(asset["data"])
            if asset.get("compressed"):
                data = gzip.decompress(data)
            if "html" in asset["mime"]:
                text = unpack(data.decode(), destination)
                name = "config" if "modDefs=" in text else "upload"
                (destination / f"{name}.html").write_text(text, encoding="utf-8")
            elif asset["mime"].startswith(("font/", "application/font")):
                fonts = destination / "fonts"
                fonts.mkdir(exist_ok=True)
                (fonts / f"{key}.woff2").write_bytes(data)
                html = html.replace(key, f"fonts/{key}.woff2")
    return html


if __name__ == "__main__":
    dest = Path("reference/mockup")
    dest.mkdir(parents=True, exist_ok=True)
    unpack(Path(sys.argv[1]).read_text(encoding="utf-8"), dest)
    text = (dest / "config.html").read_text(encoding="utf-8")
    data = {}
    for name in ("modDefs", "criterionDefs", "catDefs", "rubric"):
        expression = re.search(r"const " + name + r"=([\s\S]*?);\n", text)[1]
        data[name] = ast.literal_eval(expression)
    Path("reference/defaults.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    license_text = re.search(r"<!--([\s\S]*?)-->", Path(sys.argv[1]).read_text(encoding="utf-8"))[1]
    (dest / "FONT-LICENSE.txt").write_text(license_text, encoding="utf-8")
    print("Extracted HTML, fonts and default topic/rubric data into reference/.")
