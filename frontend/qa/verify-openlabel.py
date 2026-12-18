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
# argv[3:5] = the expected final seconds; the optional argv[5:7] = expected first / last frame.
expected = (float(sys.argv[3]), float(sys.argv[4]))
assert (numbers["t_start_s"], numbers["t_end_s"]) == expected, (numbers, expected)
if len(sys.argv) > 6:
    assert action["frame_intervals"] == [{"frame_start": int(sys.argv[5]), "frame_end": int(sys.argv[6])}]
    assert item["final"]["start_frame"] == int(sys.argv[5]) and item["final"]["end_frame"] == int(sys.argv[6])
    assert csv_row["start_frame"] == sys.argv[5] and csv_row["end_frame"] == sys.argv[6]
else:
    assert "frame_intervals" not in action

print(json.dumps({
    "archived_clip_sha256": clip_digest,
    "preview": item["preview"],
    "final": item["final"],
    "manifest_note": bool(item["note"]),
    "csv_note": bool(item["note"]) and csv_row.get("note") == item["note"],
    "openlabel_contains_review_note": bool(item["note"]) and item["note"] in json.dumps(action),
}))
