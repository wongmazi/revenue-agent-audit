#!/usr/bin/python3
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent
MODULE_PATH = ROOT / "revenue_action_notifier.py"
PLIST_PATH = ROOT / "com.example.revenue-action-notifier.plist.template"


def load_module():
    spec = importlib.util.spec_from_file_location("revenue_action_notifier_tested", MODULE_PATH)
    if spec is None or spec.loader is None:
        raise AssertionError("cannot load notifier module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


notifier = load_module()


def real_event():
    return {
        "event_type": "ACTION_REQUIRED",
        "opportunity_id": "opp-123",
        "action_kind": "submit_bid_or_client_message",
        "requires_account_holder": True,
        "channel": "Example marketplace",
        "project": "Example project",
        "link": "https://example.invalid/opportunities/123",
        "suggested_quote": "USD 100",
        "estimated_net_profit": "USD 80",
        "risk": "Confirm scope before submitting",
        "owner_action": "Review and formally submit the bid",
        "suggested_reply": "Hello, I can deliver the requested scope.",
    }


def run_git(repo, *arguments, check=True):
    return subprocess.run(
        ["/usr/bin/git", "-C", str(repo)] + list(arguments),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=check,
    )


def commit_file(repo, name, contents, message):
    path = Path(repo) / name
    path.write_text(contents, encoding="utf-8")
    run_git(repo, "add", name)
    run_git(repo, "commit", "-m", message)


def write_test_event(directory, name="queued-test.json"):
    path = Path(directory) / name
    path.write_text(json.dumps(notifier.simulation_event(), sort_keys=True), encoding="utf-8")
    return path


class ValidationTests(unittest.TestCase):
    def test_accepts_only_account_holder_action(self):
        event = notifier.validate_event(real_event())
        self.assertEqual(event["identity"], "opp-123")
        self.assertEqual(event["action_kind"], "submit_bid_or_client_message")

    def test_rejects_non_action_required_event(self):
        event = real_event()
        event["event_type"] = "SCAN_COMPLETE"
        with self.assertRaises(notifier.EventRejected):
            notifier.validate_event(event)

    def test_rejects_test_marker_without_explicit_test_true(self):
        for source, key, value in (
            ("action-required-TEST.json", None, None),
            ("event.json", "event_id", "test-event-123"),
            ("event.json", "project", "Customer TEST project"),
        ):
            with self.subTest(source=source, key=key):
                event = real_event()
                if key:
                    event[key] = value
                with self.assertRaisesRegex(notifier.EventRejected, "test marker"):
                    notifier.validate_event(event, source=source)

    def test_test_true_is_rejected_without_live_test_authorization(self):
        event = notifier.simulation_event()
        with self.assertRaises(notifier.EventRejected):
            notifier.process_event(
                event,
                source="queued-test.json",
                mode="send",
                state=notifier.empty_state(),
                send=lambda _message: self.fail("test message must not be sent"),
            )

    def test_real_action_required_is_not_affected_by_test_gate(self):
        event = notifier.validate_event(real_event(), source="production-action.json")
        self.assertFalse(event["test"])

    def test_rejects_normal_operational_event_kind(self):
        for action_kind in ("health_check", "sample_complete", "codex_test", "no_opportunity"):
            with self.subTest(action_kind=action_kind):
                event = real_event()
                event["action_kind"] = action_kind
                with self.assertRaises(notifier.EventRejected):
                    notifier.validate_event(event)

    def test_rejects_action_not_reserved_for_account_holder(self):
        event = real_event()
        event["requires_account_holder"] = False
        with self.assertRaises(notifier.EventRejected):
            notifier.validate_event(event)

    def test_rejects_privacy_and_credential_fields(self):
        for key in ("recipient", "phone_number", "email", "token", "otp", "apple_id"):
            with self.subTest(key=key):
                event = real_event()
                event[key] = "forbidden"
                with self.assertRaises(notifier.EventRejected):
                    notifier.validate_event(event)

    def test_rejects_email_address_in_message_text(self):
        event = real_event()
        event["suggested_reply"] = "Contact person at example.invalid"
        event["suggested_reply"] = event["suggested_reply"].replace(" at ", "@")
        with self.assertRaises(notifier.EventRejected):
            notifier.validate_event(event)

    def test_rejects_phone_number_in_message_text(self):
        event = real_event()
        event["suggested_reply"] = "Call " + "+1 " + "(415) " + "555-" + "0100"
        with self.assertRaises(notifier.EventRejected):
            notifier.validate_event(event)

    def test_rejects_credential_query_parameter_in_link(self):
        event = real_event()
        event["link"] = "https://example.invalid/action?token=forbidden"
        with self.assertRaises(notifier.EventRejected):
            notifier.validate_event(event)

    def test_format_is_exact_and_complete(self):
        event = notifier.validate_event(real_event())
        message = notifier.format_message(event)
        self.assertEqual(message.splitlines()[0], "[Revenue Agent · ACTION_REQUIRED]")
        self.assertEqual(
            [line.split("：", 1)[0] for line in message.splitlines()[1:]],
            ["渠道", "项目", "链接", "建议报价", "预计净利润", "风险", "我只需要做", "建议回复"],
        )

    def test_same_opportunity_and_action_has_stable_dedup_key(self):
        first = notifier.validate_event(real_event())
        changed = real_event()
        changed["suggested_quote"] = "USD 120"
        second = notifier.validate_event(changed)
        self.assertEqual(notifier.dedup_key(first), notifier.dedup_key(second))


class ProcessingTests(unittest.TestCase):
    def test_dry_run_never_calls_sender_and_deduplicates_separately(self):
        state = notifier.empty_state()
        sent = []
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status, key = notifier.process_event(
                real_event(), source="event.json", mode="dry-run", state=state,
                send=lambda message: sent.append(message),
            )
            duplicate, duplicate_key = notifier.process_event(
                real_event(), source="event.json", mode="dry-run", state=state,
                send=lambda message: sent.append(message),
            )
        self.assertEqual(status, "dry-run")
        self.assertEqual(duplicate, "dry-run-duplicate")
        self.assertEqual(key, duplicate_key)
        self.assertEqual(sent, [])
        self.assertIn(key, state["dry_run_seen"])
        self.assertNotIn(key, state["sent"])
        self.assertIn("[Revenue Agent · ACTION_REQUIRED]", output.getvalue())

    def test_send_calls_trusted_sender_once_and_then_deduplicates(self):
        state = notifier.empty_state()
        sent = []
        with contextlib.redirect_stdout(io.StringIO()):
            status, key = notifier.process_event(
                real_event(), source="event.json", mode="send", state=state,
                send=lambda message: sent.append(message),
            )
            duplicate, _ = notifier.process_event(
                real_event(), source="event.json", mode="send", state=state,
                send=lambda message: sent.append(message),
            )
        self.assertEqual(status, "sent")
        self.assertEqual(duplicate, "duplicate")
        self.assertEqual(len(sent), 1)
        self.assertIn(key, state["sent"])

    def test_test_event_requires_explicit_test_mode(self):
        event = notifier.simulation_event()
        with self.assertRaises(notifier.EventRejected):
            notifier.validate_event(event)
        self.assertTrue(notifier.validate_event(event, allow_test=True)["test"])

    def test_explicit_one_shot_authorization_accepts_queued_test(self):
        sent = []
        status, _ = notifier.process_event(
            notifier.simulation_event(),
            source="queued-test.json",
            mode="send",
            state=notifier.empty_state(),
            send=sent.append,
            allow_test=True,
        )
        self.assertEqual(status, "sent")
        self.assertEqual(len(sent), 1)

    def test_one_shot_is_consumed_before_sender_call(self):
        with tempfile.TemporaryDirectory() as directory:
            authorization = Path(directory) / "authorization.json"
            event_path = write_test_event(directory)
            grant = notifier.arm_one_shot_test_authorization(event_path, authorization)
            binding = {
                key: grant[key] for key in ("event_id", "file_sha256", "action_hash")
            }
            calls = []
            state = notifier.empty_state()
            persisted = []

            def sender(_message):
                self.assertFalse(authorization.exists())
                self.assertEqual(len(state["failed"]), 1)
                self.assertEqual(
                    persisted,
                    ["before-sender", "before-sender", "before-sender"],
                )
                current = next(iter(state["failed"].values()))
                self.assertEqual(current["error_class"], "AttemptInProgress")
                calls.append("attempted")

            status, _ = notifier.process_event(
                notifier.simulation_event(),
                source="queued-test.json",
                mode="send",
                state=state,
                send=sender,
                allow_test=True,
                consume_test_authorization=lambda: notifier.consume_one_shot_test_authorization(
                    binding, authorization
                ),
                persist_state=lambda: persisted.append("before-sender"),
            )
            self.assertEqual(status, "sent")
            self.assertEqual(calls, ["attempted"])
            self.assertFalse(authorization.exists())

    def test_failed_test_consumes_authorization_and_is_not_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            authorization = Path(directory) / "authorization.json"
            event_path = write_test_event(directory)
            grant = notifier.arm_one_shot_test_authorization(event_path, authorization)
            binding = {
                key: grant[key] for key in ("event_id", "file_sha256", "action_hash")
            }
            state = notifier.empty_state()
            calls = []

            def failing_sender(_message):
                self.assertFalse(authorization.exists())
                calls.append("attempted")
                raise notifier.SenderFailure("ImsgExit", 7)

            output = io.StringIO()
            errors = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status, key = notifier.process_event(
                    notifier.simulation_event(),
                    source="queued-test.json",
                    mode="send",
                    state=state,
                    send=failing_sender,
                    allow_test=True,
                    consume_test_authorization=lambda: notifier.consume_one_shot_test_authorization(
                        binding, authorization
                    ),
                )
                duplicate, _ = notifier.process_event(
                    notifier.simulation_event(),
                    source="queued-test.json",
                    mode="send",
                    state=state,
                    send=failing_sender,
                    allow_test=True,
                )
            self.assertEqual(status, "failed")
            self.assertEqual(duplicate, "failed-no-retry")
            self.assertEqual(calls, ["attempted"])
            self.assertFalse(authorization.exists())
            self.assertIn(key, state["failed"])
            self.assertIn("AUTHORIZATION_CONSUMED event_ref=action-required-test", output.getvalue())
            self.assertIn("ATTEMPT event_ref=action-required-test", output.getvalue())
            self.assertIn(
                "FAILED event_ref=action-required-test error_class=ImsgExit imsg_exit_code=7",
                errors.getvalue(),
            )

    def test_imsg_nonzero_exit_is_preserved(self):
        with mock.patch.object(notifier, "_load_local_recipient", return_value="local"), \
             mock.patch.object(notifier, "_require_imsg", return_value=Path("/opt/homebrew/bin/imsg")), \
             mock.patch.object(notifier, "_run_isolated", return_value=(7, "", "ignored")):
            with self.assertRaises(notifier.SenderFailure) as raised:
                notifier.invoke_imsg_sender("safe message")
        self.assertEqual(raised.exception.error_class, "ImsgExit")
        self.assertEqual(raised.exception.imsg_exit_code, 7)

    def test_imsg_transport_uses_only_fixed_send_command(self):
        observed = []

        def run(command, *, input_text, timeout_seconds):
            observed.append((command, input_text, timeout_seconds))
            return 0, "{}", ""

        with mock.patch.object(notifier, "_load_local_recipient", return_value="local"), \
             mock.patch.object(notifier, "_require_imsg", return_value=Path("/opt/homebrew/bin/imsg")), \
             mock.patch.object(notifier, "_run_isolated", side_effect=run):
            notifier.invoke_imsg_sender("safe message")
        self.assertEqual(observed[0][0][0:2], ["/opt/homebrew/bin/imsg", "send"])
        self.assertIn("--service", observed[0][0])
        self.assertIn("imessage", observed[0][0])
        self.assertEqual(observed[0][1], "")

    def test_sender_timeout_terminates_without_retry(self):
        with self.assertRaises(notifier.SenderFailure) as raised:
            notifier._run_isolated(
                [sys.executable, "-c", "import time; time.sleep(5)"],
                input_text="",
                timeout_seconds=1,
            )
        self.assertEqual(raised.exception.error_class, "TimeoutExpired")

    def test_one_shot_authorization_is_private_and_consumable_once(self):
        with tempfile.TemporaryDirectory() as directory:
            authorization = Path(directory) / "authorization.json"
            event_path = write_test_event(directory)
            now = notifier.dt.datetime.now(notifier.dt.timezone.utc)
            grant = notifier.arm_one_shot_test_authorization(
                event_path, authorization, now=now
            )
            binding = {
                key: grant[key] for key in ("event_id", "file_sha256", "action_hash")
            }
            self.assertEqual(authorization.stat().st_mode & 0o777, 0o600)
            current = notifier.read_valid_one_shot_test_authorization(authorization, now=now)
            self.assertTrue(notifier.authorization_matches_binding(current, binding))
            notifier.consume_one_shot_test_authorization(binding, authorization)
            self.assertFalse(authorization.exists())
            self.assertIsNone(
                notifier.read_valid_one_shot_test_authorization(authorization, now=now)
            )

    def test_one_shot_authorization_rejects_different_file_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            authorization = Path(directory) / "authorization.json"
            event_path = write_test_event(directory)
            grant = notifier.arm_one_shot_test_authorization(event_path, authorization)
            event = notifier.simulation_event()
            different = notifier.test_authorization_binding(
                event, source=event_path.name, file_sha256="0" * 64
            )
            self.assertFalse(notifier.authorization_matches_binding(grant, different))
            with self.assertRaisesRegex(RuntimeError, "binding changed"):
                notifier.consume_one_shot_test_authorization(different, authorization)
            self.assertTrue(authorization.exists())

    def test_one_shot_authorization_binds_event_and_action_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            authorization = Path(directory) / "authorization.json"
            event_path = write_test_event(directory)
            grant = notifier.arm_one_shot_test_authorization(event_path, authorization)
            for key in ("event_id", "action_hash"):
                with self.subTest(key=key):
                    changed = dict(grant)
                    changed[key] = "0" * (64 if key == "action_hash" else 1)
                    self.assertFalse(notifier.authorization_matches_binding(grant, changed))

    def test_one_shot_authorization_requires_explicit_event_id(self):
        event = notifier.simulation_event()
        event.pop("event_id")
        event["opportunity_id"] = "test-opportunity"
        with self.assertRaisesRegex(notifier.EventRejected, "explicit event_id"):
            notifier.test_authorization_binding(
                event, source="queued-test.json", file_sha256="0" * 64
            )

    def test_failed_test_is_terminal_without_fresh_authorization(self):
        event = notifier.simulation_event()
        normalized = notifier.validate_event(event, allow_test=True, source="queued-test.json")
        key = notifier.dedup_key(normalized)
        state = notifier.empty_state()
        state["failed"][key] = {
            "event_ref": normalized["identity"],
            "error_class": "ImsgExit",
            "imsg_exit_code": 7,
        }
        status, returned_key = notifier.process_event(
            event,
            source="queued-test.json",
            mode="send",
            state=state,
            send=lambda _message: self.fail("terminal event must not be retried"),
            allow_test=False,
        )
        self.assertEqual(status, "failed-no-retry")
        self.assertEqual(returned_key, key)

    def test_terminal_test_cannot_be_reauthorized(self):
        event = notifier.simulation_event()
        binding = notifier.test_authorization_binding(
            event, source="queued-test.json", file_sha256="0" * 64
        )
        for bucket in ("sent", "failed"):
            with self.subTest(bucket=bucket):
                state = notifier.empty_state()
                state[bucket][binding["action_hash"]] = {"event_ref": binding["event_id"]}
                with self.assertRaises(RuntimeError):
                    notifier.require_fresh_test_binding(binding, state)

    def test_expired_one_shot_authorization_is_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            authorization = Path(directory) / "authorization.json"
            event_path = write_test_event(directory)
            now = notifier.dt.datetime(2026, 8, 18, tzinfo=notifier.dt.timezone.utc)
            notifier.arm_one_shot_test_authorization(
                event_path, authorization, now=now, ttl_seconds=1
            )
            later = now + notifier.dt.timedelta(seconds=2)
            self.assertFalse(
                notifier.read_valid_one_shot_test_authorization(authorization, now=later)
            )
            self.assertFalse(authorization.exists())

    def test_state_is_private_and_contains_no_message_or_recipient(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "state.json"
            state = notifier.empty_state()
            with contextlib.redirect_stdout(io.StringIO()):
                notifier.process_event(real_event(), source="event.json", mode="dry-run", state=state)
            notifier.write_state(state_path, state)
            self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)
            serialized = state_path.read_text(encoding="utf-8")
            self.assertNotIn("suggested_reply", serialized)
            self.assertNotIn("allowedSender", serialized)
            self.assertIn('"failed": {}', serialized)

    def test_queue_rejects_symlink_event(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.json"
            target.write_text(json.dumps(real_event()), encoding="utf-8")
            link = root / "event.json"
            link.symlink_to(target)
            with self.assertRaises(notifier.EventRejected):
                notifier.read_event(link)

    def test_cli_simulation_is_dry_run_and_does_not_load_sender(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state.json"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(MODULE_PATH),
                    "--mode", "dry-run",
                    "--simulate-test",
                    "--state-file", str(state),
                    "--config-file", str(Path(directory) / "missing-config.json"),
                ],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("ACTION_REQUIRED: TEST", completed.stdout)
            self.assertIn("SUMMARY mode=dry-run processed=1 rejected=0", completed.stdout)


class StaticSafetyTests(unittest.TestCase):
    def test_launchagent_enables_live_send_without_test_flags(self):
        source = PLIST_PATH.read_text(encoding="utf-8")
        self.assertIn("<string>send</string>", source)
        self.assertIn("<string>--confirm-send-action-required</string>", source)
        self.assertIn("<string>--sync-main</string>", source)
        self.assertNotIn("<string>dry-run</string>", source)
        self.assertNotIn("--simulate-test", source)
        self.assertNotIn("--allow-test-send", source)
        self.assertNotIn("--arm-one-shot-test-send", source)
        self.assertNotIn("allowedSender", source)
        self.assertNotIn("recipient", source.lower())

    def test_schema_and_tracked_files_contain_no_contact_address(self):
        paths = [
            MODULE_PATH,
            PLIST_PATH,
            ROOT.parent / "action_required" / "ACTION_REQUIRED.schema.json",
            ROOT.parent / "action_required" / "README.md",
        ]
        for path in paths:
            with self.subTest(path=path.name):
                source = path.read_text(encoding="utf-8")
                self.assertIsNone(notifier.EMAIL_RE.search(source))
                self.assertIsNone(notifier.PHONE_RE.search(source))

    def test_notifier_and_tests_compile(self):
        compile(MODULE_PATH.read_text(encoding="utf-8"), str(MODULE_PATH), "exec")
        compile(Path(__file__).read_text(encoding="utf-8"), str(Path(__file__)), "exec")

    def test_sync_uses_no_destructive_git_commands(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        self.assertNotIn('["reset"', source)
        self.assertNotIn('["clean"', source)
        self.assertNotIn("--hard", source)
        self.assertNotIn("--force", source)

    def test_notifier_has_only_imsg_transport(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        self.assertIn('/opt/homebrew/bin/imsg', source)
        for forbidden in (
            "osascript", "send_imessage", "sender-module", "allow-test-send",
            "probe-messages", "AppleScript", "AppleEvent",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)


class SafeMainSyncTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.remote = root / "remote.git"
        self.seed = root / "seed"
        self.production = root / "production"
        subprocess.run(["/usr/bin/git", "init", "--bare", str(self.remote)], check=True, stdout=subprocess.PIPE)
        subprocess.run(["/usr/bin/git", "init", "-b", "main", str(self.seed)], check=True, stdout=subprocess.PIPE)
        for repo in (self.seed,):
            run_git(repo, "config", "user.name", "Notifier Test")
            run_git(repo, "config", "user.email", "audit-email-placeholder")
        run_git(self.seed, "remote", "add", "origin", str(self.remote))
        commit_file(self.seed, "base.txt", "base\n", "base")
        run_git(self.seed, "push", "-u", "origin", "main")
        subprocess.run(["/usr/bin/git", "clone", "--branch", "main", str(self.remote), str(self.production)], check=True, stdout=subprocess.PIPE)
        run_git(self.production, "config", "user.name", "Notifier Test")
        run_git(self.production, "config", "user.email", "audit-email-placeholder")

    def tearDown(self):
        self.temporary.cleanup()

    def sync(self):
        return notifier.safe_sync_main(self.production, expected_origin=str(self.remote))

    def test_fast_forwards_origin_main(self):
        commit_file(self.seed, "next.txt", "next\n", "next")
        run_git(self.seed, "push", "origin", "main")
        expected = run_git(self.seed, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(self.sync(), expected)
        self.assertEqual(run_git(self.production, "rev-parse", "HEAD").stdout.strip(), expected)

    def test_dirty_checkout_fails_closed(self):
        (self.production / "dirty.txt").write_text("dirty\n", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "dirty"):
            self.sync()

    def test_diverged_checkout_fails_closed(self):
        commit_file(self.production, "local.txt", "local\n", "local")
        commit_file(self.seed, "remote.txt", "remote\n", "remote")
        run_git(self.seed, "push", "origin", "main")
        with self.assertRaisesRegex(RuntimeError, "ahead or diverged"):
            self.sync()

    def test_in_progress_git_operation_fails_closed(self):
        git_dir = Path(run_git(self.production, "rev-parse", "--absolute-git-dir").stdout.strip())
        (git_dir / "MERGE_HEAD").write_text("blocked\n", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "operation is in progress"):
            self.sync()


if __name__ == "__main__":
    unittest.main(verbosity=2)
