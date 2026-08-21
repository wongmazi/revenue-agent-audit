#!/usr/bin/python3
"""Canonical fail-closed producer for Revenue Agent ACTION_REQUIRED events."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Dict


ROOT = Path(__file__).resolve().parent
SCHEMA_PATH = ROOT / "ACTION_REQUIRED.schema.json"
QUEUE_DIR = ROOT / "queue"


class ProducerValidationError(ValueError):
    """Raised before an invalid producer payload can enter the queue."""


def load_schema(path: Path = SCHEMA_PATH) -> Dict[str, Any]:
    try:
        schema = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ProducerValidationError("ACTION_REQUIRED schema is unavailable") from exc
    if not isinstance(schema, dict):
        raise ProducerValidationError("ACTION_REQUIRED schema is malformed")
    return schema


def validate_producer_event(
    event: Any, *, schema_path: Path = SCHEMA_PATH, allow_test: bool = False
) -> Dict[str, Any]:
    """Validate the schema subset used by ACTION_REQUIRED.schema.json."""
    schema = load_schema(schema_path)
    if not isinstance(event, dict):
        raise ProducerValidationError("event must be a JSON object")

    properties = schema.get("properties")
    required = schema.get("required")
    if not isinstance(properties, dict) or not isinstance(required, list):
        raise ProducerValidationError("ACTION_REQUIRED schema is malformed")

    unknown = set(event) - set(properties)
    if schema.get("additionalProperties") is False and unknown:
        raise ProducerValidationError("event contains unsupported fields")
    missing = [key for key in required if key not in event]
    if missing:
        raise ProducerValidationError("event is missing required fields: {}".format(
            ", ".join(sorted(missing))
        ))

    identifiers = ("opportunity_id", "issue_id", "event_id")
    if not any(isinstance(event.get(key), str) and event[key].strip() for key in identifiers):
        raise ProducerValidationError("event requires an opportunity_id, issue_id, or event_id")

    for key, value in event.items():
        rule = properties[key]
        expected_type = rule.get("type")
        if expected_type == "string" and not isinstance(value, str):
            raise ProducerValidationError("{} must be a string".format(key))
        if expected_type == "boolean" and not isinstance(value, bool):
            raise ProducerValidationError("{} must be a boolean".format(key))
        if isinstance(value, str):
            if len(value) < int(rule.get("minLength", 0)):
                raise ProducerValidationError("{} is shorter than the schema minimum".format(key))
            if "maxLength" in rule and len(value) > int(rule["maxLength"]):
                raise ProducerValidationError("{} exceeds the schema maximum".format(key))
        if "const" in rule and value != rule["const"]:
            raise ProducerValidationError("{} does not match the schema constant".format(key))
        if "enum" in rule and value not in rule["enum"]:
            raise ProducerValidationError("{} is not in the schema allowlist".format(key))

    action_kind = event.get("action_kind")
    is_test = event.get("test") is True
    if action_kind == "test" and not is_test:
        raise ProducerValidationError("test action_kind requires test: true")
    if is_test and action_kind != "test":
        raise ProducerValidationError("test: true requires test action_kind")
    if not allow_test and (is_test or action_kind == "test"):
        raise ProducerValidationError("production event producer does not create test events")

    return dict(event)


def build_action_required_event(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Build a production event only after its complete output passes the schema."""
    return validate_producer_event(dict(payload), allow_test=False)


def write_action_required_event(
    payload: Dict[str, Any], output_path: Path, *, queue_dir: Path = QUEUE_DIR
) -> Path:
    """Atomically create one validated queue file without overwriting existing data."""
    event = build_action_required_event(payload)
    queue_root = queue_dir.resolve()
    if output_path.is_symlink():
        raise ProducerValidationError("output path must not be a symlink")
    resolved_parent = output_path.parent.resolve()
    if resolved_parent != queue_root or output_path.suffix != ".json":
        raise ProducerValidationError("output must be a JSON file directly inside the queue")
    if output_path.exists():
        raise ProducerValidationError("producer refuses to overwrite an existing queue event")

    queue_root.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=output_path.name + ".", dir=str(queue_root)
    )
    try:
        os.fchmod(descriptor, 0o644)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(event, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        try:
            os.link(temporary_name, str(output_path))
        except FileExistsError as exc:
            raise ProducerValidationError(
                "producer refuses to overwrite an existing queue event"
            ) from exc
        os.unlink(temporary_name)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise
    return output_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create one validated ACTION_REQUIRED event")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        written = write_action_required_event(payload, args.output)
    except (OSError, UnicodeError, json.JSONDecodeError, ProducerValidationError) as exc:
        print("PRODUCER_REJECTED {}".format(exc))
        return 1
    print("PRODUCER_VALIDATED output={}".format(written.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
