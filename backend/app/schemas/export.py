"""Write backend/schemas/edl.schema.json (consumed by the web editor). Run: python -m app.schemas.export"""
import json
from pathlib import Path

from app.schemas.edl import json_schema

out = Path(__file__).resolve().parents[2] / "schemas" / "edl.schema.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(json_schema(), indent=2) + "\n", encoding="utf-8")
print(f"wrote {out}")
