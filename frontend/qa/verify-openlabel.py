"""Validate the downloaded browser fixture against the ASAM and project schemas."""
import json
import sys
from pathlib import Path
from zipfile import ZipFile

from jsonschema import Draft7Validator

schemas = Path(__file__).resolve().parents[2] / "docs/export"
with ZipFile(sys.argv[1]) as archive:
    document = json.loads(archive.read("openlabel.json"))
for filename in ("openlabel_json_schema-v1.0.0.json", "export-schema.json"):
    schema = json.loads((schemas / filename).read_text())
    Draft7Validator.check_schema(schema)
    Draft7Validator(schema, format_checker=Draft7Validator.FORMAT_CHECKER).validate(document)
action = document["openlabel"]["actions"][sys.argv[2]]
numbers = {item["name"]: item["val"] for item in action["action_data"]["num"]}
assert (numbers["t_start_s"], numbers["t_end_s"]) == (0.137, 1.843)
