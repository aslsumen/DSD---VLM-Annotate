"""Validate the downloaded browser fixture against the ASAM and project schemas."""
import csv
import hashlib
import io
import json
import sys
from pathlib import Path
from zipfile import ZipFile

from jsonschema import Draft7Validator

schemas = Path(__file__).resolve().parents[2] / "docs/export"
with ZipFile(sys.argv[1]) as archive:
    document = json.loads(archive.read("openlabel.json"))
    manifest = json.loads(archive.read("manifest.json"))
    item = next(row for row in manifest["items"] if row["candidate_id"] == int(sys.argv[2]))
    clip_digest = hashlib.sha256(archive.read(item["clip"]["file"])).hexdigest()
    csv_row = next(row for row in csv.DictReader(io.StringIO(archive.read("labels.csv").decode())) if row["candidate_id"] == sys.argv[2])
for filename in ("openlabel_json_schema-v1.0.0.json", "export-schema.json"):
    schema = json.loads((schemas / filename).read_text())
    Draft7Validator.check_schema(schema)
    Draft7Validator(schema, format_checker=Draft7Validator.FORMAT_CHECKER).validate(document)
action = document["openlabel"]["actions"][sys.argv[2]]
numbers = {item["name"]: item["val"] for item in action["action_data"]["num"]}
assert (numbers["t_start_s"], numbers["t_end_s"]) == (0.137, 1.843)

print(json.dumps({
    "archived_clip_sha256": clip_digest,
    "preview": item["preview"],
    "final": item["final"],
    "manifest_note": bool(item["note"]),
    "csv_note": bool(item["note"]) and csv_row.get("note") == item["note"],
    "openlabel_contains_review_note": bool(item["note"]) and item["note"] in json.dumps(action),
}))
