#!/usr/bin/python3
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise AssertionError("cannot load module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


producer = load_module("action_required_producer_tested", ROOT / "producer.py")
notifier = load_module(
    "action_required_notifier_contract", REPO / "notifier" / "revenue_action_notifier.py"
)


def real_event():
    return {
        "event_type": "ACTION_REQUIRED",
        "event_id": "real-opportunity-123",
        "action_kind": "submit_bid_or_client_message",
        "requires_account_holder": True,
        "channel": "Example marketplace",
        "project": "Example production opportunity",
        "link": "https://example.invalid/opportunities/123",
        "suggested_quote": "USD 100",
        "estimated_net_profit": "USD 80",
        "risk": "Account holder must review scope before bidding",
        "owner_action": "Review and formally submit the proposal",
        "suggested_reply": "A concise proposal draft.",
    }


class ProducerContractTests(unittest.TestCase):
    def test_valid_real_event_passes_producer_and_notifier(self):
        event = producer.build_action_required_event(real_event())
        accepted = notifier.validate_event(event, source="real-opportunity-123.json")
        self.assertEqual(accepted["action_kind"], "submit_bid_or_client_message")
        self.assertFalse(accepted["test"])

    def test_missing_action_kind_is_rejected_before_output(self):
        event = real_event()
        event.pop("action_kind")
        with self.assertRaisesRegex(producer.ProducerValidationError, "action_kind"):
            producer.build_action_required_event(event)

    def test_action_kind_outside_schema_is_rejected(self):
        event = real_event()
        event["action_kind"] = "submit_proposal"
        with self.assertRaisesRegex(producer.ProducerValidationError, "allowlist"):
            producer.build_action_required_event(event)

    def test_production_builder_rejects_test_events(self):
        event = real_event()
        event["event_id"] = "test-event-123"
        event["action_kind"] = "test"
        event["test"] = True
        with self.assertRaisesRegex(producer.ProducerValidationError, "does not create test"):
            producer.build_action_required_event(event)

    def test_schema_action_kinds_match_notifier_allowlist(self):
        schema = producer.load_schema()
        schema_kinds = set(schema["properties"]["action_kind"]["enum"]) - {"test"}
        self.assertEqual(schema_kinds, notifier.ALLOWED_ACTION_KINDS)

    def test_writer_refuses_overwrite_and_outside_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            queue = root / "queue"
            queue.mkdir()
            target = queue / "event.json"
            producer.write_action_required_event(real_event(), target, queue_dir=queue)
            with self.assertRaisesRegex(producer.ProducerValidationError, "overwrite"):
                producer.write_action_required_event(real_event(), target, queue_dir=queue)
            with self.assertRaisesRegex(producer.ProducerValidationError, "inside the queue"):
                producer.write_action_required_event(
                    real_event(), root / "outside.json", queue_dir=queue
                )

    def test_all_present_queue_events_pass_both_contracts(self):
        for path in sorted((ROOT / "queue").glob("*.json")):
            event = json.loads(path.read_text(encoding="utf-8"))
            if event.get("test") is True:
                continue
            producer.validate_producer_event(event)
            notifier.validate_event(event, source=path.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
