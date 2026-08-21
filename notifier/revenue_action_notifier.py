#!/usr/bin/python3
"""Fail-closed ACTION_REQUIRED notifier for the local Revenue Agent."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import tempfile
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


DEFAULT_REPO = Path("/Users/AUDIT_USER/revenue-agent-audit")
DEFAULT_QUEUE = DEFAULT_REPO / "action_required" / "queue"
DEFAULT_SUPPORT = Path("/Users/AUDIT_USER/Library/Application Support/CodexIMessageWatcher")
DEFAULT_STATE = DEFAULT_SUPPORT / "revenue_notification_state.json"
DEFAULT_CONFIG = DEFAULT_SUPPORT / "config.json"
DEFAULT_TEST_AUTHORIZATION = DEFAULT_SUPPORT / "revenue_test_send_authorization.json"
DEFAULT_IMSG = Path("/opt/homebrew/bin/imsg")
EXPECTED_ORIGIN = "https://github.com/example-owner/revenue-agent-audit.git"

MAX_EVENT_BYTES = 64 * 1024
MAX_QUEUE_FILES = 100
MAX_STATE_ITEMS = 5000
TEST_AUTHORIZATION_TTL_SECONDS = 24 * 60 * 60
SENDER_TIMEOUT_SECONDS = 20
PROBE_TIMEOUT_SECONDS = 5

ALLOWED_ACTION_KINDS = {
    "login_or_registration",
    "identity_verification",
    "submit_bid_or_client_message",
    "accept_contract",
    "confirm_quote_or_commitment",
    "payment_or_withdrawal",
    "account_holder_only",
}

DISPLAY_FIELDS = (
    ("channel", "渠道"),
    ("project", "项目"),
    ("link", "链接"),
    ("suggested_quote", "建议报价"),
    ("estimated_net_profit", "预计净利润"),
    ("risk", "风险"),
    ("owner_action", "我只需要做"),
    ("suggested_reply", "建议回复"),
)

ALLOWED_EVENT_KEYS = {
    "event_type",
    "event_id",
    "opportunity_id",
    "issue_id",
    "action_kind",
    "requires_account_holder",
    "channel",
    "project",
    "link",
    "suggested_quote",
    "estimated_net_profit",
    "risk",
    "owner_action",
    "suggested_reply",
    "test",
}

FORBIDDEN_KEY_FRAGMENTS = {
    "recipient",
    "sender",
    "appleid",
    "apple_id",
    "phone",
    "mobile",
    "email",
    "token",
    "password",
    "credential",
    "secret",
    "otp",
    "2fa",
    "messages_database",
    "chat_database",
}

EMAIL_RE = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
PHONE_RE = re.compile(r"(?<![A-Za-z0-9])\+?\d(?:[\s().-]*\d){7,}(?![A-Za-z0-9])")
SENSITIVE_URL_RE = re.compile(
    r"[?&](?:token|access_token|api_key|key|signature|sig|auth|code)=",
    re.I,
)
HTTP_RE = re.compile(r"^https?://[^\s]+$", re.I)
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")
TEST_RE = re.compile(r"test", re.I)
TEST_IDENTIFIER_KEYS = (
    "event_id",
    "opportunity_id",
    "issue_id",
    "project",
    "channel",
    "action_kind",
)


class EventRejected(ValueError):
    """Raised when an event is not eligible for notification."""


class SenderFailure(RuntimeError):
    """Sanitized sender failure safe for structured logs."""

    def __init__(self, error_class: str, imsg_exit_code: Optional[int] = None):
        super().__init__(error_class)
        self.error_class = error_class
        self.imsg_exit_code = imsg_exit_code


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _text(event: Dict[str, Any], key: str, *, required: bool = False, limit: int = 2000) -> str:
    value = event.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise EventRejected("{} must be text".format(key))
    value = value.strip()
    if required and not value:
        raise EventRejected("{} is required".format(key))
    if len(value) > limit:
        raise EventRejected("{} exceeds the length limit".format(key))
    if EMAIL_RE.search(value):
        raise EventRejected("event text must not contain an email address")
    if key != "link" and PHONE_RE.search(value):
        raise EventRejected("event text must not contain a phone number")
    return value


def _check_keys(event: Dict[str, Any]) -> None:
    unknown = set(event) - ALLOWED_EVENT_KEYS
    if unknown:
        raise EventRejected("event contains unsupported fields")
    for raw_key in event:
        normalized = raw_key.lower().replace("-", "_")
        if any(fragment in normalized for fragment in FORBIDDEN_KEY_FRAGMENTS):
            raise EventRejected("event contains a forbidden privacy or credential field")


def _looks_like_test(event: Dict[str, Any], source: str) -> bool:
    values = [source]
    values.extend(event.get(key) for key in TEST_IDENTIFIER_KEYS)
    return any(isinstance(value, str) and TEST_RE.search(value) for value in values)


def validate_event(
    event: Any, *, allow_test: bool = False, source: str = ""
) -> Dict[str, Any]:
    if not isinstance(event, dict):
        raise EventRejected("event must be a JSON object")
    _check_keys(event)
    if event.get("event_type") != "ACTION_REQUIRED":
        raise EventRejected("only ACTION_REQUIRED events are permitted")
    is_test = event.get("test", False)
    if not isinstance(is_test, bool):
        raise EventRejected("test must be boolean")
    inferred_test = _looks_like_test(event, source)
    if inferred_test and not is_test:
        raise EventRejected("test marker requires explicit test: true")
    action_kind = event.get("action_kind")
    if is_test:
        if not allow_test or action_kind != "test":
            raise EventRejected("test events are permitted only in explicit test mode")
    elif action_kind not in ALLOWED_ACTION_KINDS:
        raise EventRejected("action_kind is not an account-holder action")
    if event.get("requires_account_holder") is not True:
        raise EventRejected("requires_account_holder must be true")

    identity_values = [
        event.get("opportunity_id"),
        event.get("issue_id"),
        event.get("event_id"),
    ]
    identity = next((value for value in identity_values if isinstance(value, str) and value.strip()), "")
    if not identity or not ID_RE.fullmatch(identity.strip()):
        raise EventRejected("a safe opportunity_id, issue_id, or event_id is required")

    normalized = dict(event)
    for key, _label in DISPLAY_FIELDS:
        normalized[key] = _text(
            event,
            key,
            required=key in {"channel", "project", "owner_action"},
            limit=4000 if key == "suggested_reply" else 1000,
        )
    link = normalized["link"]
    if link and not HTTP_RE.fullmatch(link):
        raise EventRejected("link must be blank or an http/https URL")
    if link and SENSITIVE_URL_RE.search(link):
        raise EventRejected("link must not contain credential-like query parameters")
    normalized["identity"] = identity.strip()
    normalized["action_kind"] = action_kind
    normalized["test"] = is_test
    return normalized


def dedup_key(event: Dict[str, Any]) -> str:
    material = "\0".join(
        [event["identity"], str(event["action_kind"]), event["owner_action"].strip().lower()]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def format_message(event: Dict[str, Any]) -> str:
    lines = ["[Revenue Agent · ACTION_REQUIRED]"]
    for key, label in DISPLAY_FIELDS:
        lines.append("{}：{}".format(label, event.get(key, "")))
    return "\n".join(lines)


def read_event(path: Path) -> Dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise EventRejected("queue entry must be a regular non-symlink file")
    if path.stat().st_size > MAX_EVENT_BYTES:
        raise EventRejected("queue entry exceeds 64 KiB")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise EventRejected("queue entry is not valid UTF-8 JSON") from exc


def empty_state() -> Dict[str, Any]:
    return {"version": 1, "sent": {}, "failed": {}, "dry_run_seen": {}}


def read_state(path: Path) -> Dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty_state()
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("notification state is unreadable") from exc
    if not isinstance(value, dict) or value.get("version") != 1:
        raise RuntimeError("notification state has an unsupported format")
    value.setdefault("failed", {})
    for key in ("sent", "failed", "dry_run_seen"):
        if not isinstance(value.get(key), dict):
            raise RuntimeError("notification state is malformed")
    return value


def _trim_state_bucket(bucket: Dict[str, Any]) -> Dict[str, Any]:
    if len(bucket) <= MAX_STATE_ITEMS:
        return bucket
    ordered = sorted(bucket.items(), key=lambda item: str(item[1].get("recorded_at", "")))
    return dict(ordered[-MAX_STATE_ITEMS:])


def write_state(path: Path, state: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(str(path.parent), 0o700)
    state["sent"] = _trim_state_bucket(state["sent"])
    state["failed"] = _trim_state_bucket(state["failed"])
    state["dry_run_seen"] = _trim_state_bucket(state["dry_run_seen"])
    descriptor, temporary_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary_name, str(path))
        os.chmod(str(path), 0o600)
    except Exception:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary_name)
        raise


def _write_private_json(path: Path, value: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(str(path.parent), 0o700)
    descriptor, temporary_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary_name, str(path))
        os.chmod(str(path), 0o600)
    except Exception:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary_name)
        raise


def event_file_sha256(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise EventRejected("queue entry must be a regular non-symlink file")
    if path.stat().st_size > MAX_EVENT_BYTES:
        raise EventRejected("queue entry exceeds 64 KiB")
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise EventRejected("queue entry is unreadable") from exc


def test_authorization_binding(
    raw_event: Any, *, source: str, file_sha256: str
) -> Dict[str, str]:
    if not re.fullmatch(r"[0-9a-f]{64}", file_sha256):
        raise RuntimeError("test authorization file hash is malformed")
    event = validate_event(raw_event, allow_test=True, source=source)
    if not event["test"]:
        raise EventRejected("one-shot authorization requires a test event")
    event_id = raw_event.get("event_id") if isinstance(raw_event, dict) else None
    if not isinstance(event_id, str) or not ID_RE.fullmatch(event_id.strip()):
        raise EventRejected("one-shot test authorization requires an explicit event_id")
    return {
        "event_id": event_id.strip(),
        "file_sha256": file_sha256,
        "action_hash": dedup_key(event),
    }


def arm_one_shot_test_authorization(
    event_path: Path,
    path: Path = DEFAULT_TEST_AUTHORIZATION,
    *,
    now: Optional[dt.datetime] = None,
    ttl_seconds: int = TEST_AUTHORIZATION_TTL_SECONDS,
) -> Dict[str, str]:
    current = now or dt.datetime.now(dt.timezone.utc)
    if current.tzinfo is None:
        raise RuntimeError("test authorization time must be timezone-aware")
    expires = current + dt.timedelta(seconds=ttl_seconds)
    raw_event = read_event(event_path)
    binding = test_authorization_binding(
        raw_event, source=event_path.name, file_sha256=event_file_sha256(event_path)
    )
    value = {
        "version": 2,
        "grant_id": secrets.token_hex(16),
        "remaining": 1,
        "created_at": current.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "expires_at": expires.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        **binding,
    }
    _write_private_json(path, value)
    return value


def read_valid_one_shot_test_authorization(
    path: Path = DEFAULT_TEST_AUTHORIZATION, *, now: Optional[dt.datetime] = None
) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("test authorization must be a regular non-symlink file")
    details = path.stat()
    if details.st_uid != os.getuid() or details.st_mode & 0o077:
        raise RuntimeError("test authorization ownership or permissions are unsafe")
    if details.st_size > 4096:
        raise RuntimeError("test authorization is oversized")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("test authorization is unreadable") from exc
    if not isinstance(value, dict) or set(value) != {
        "version", "grant_id", "remaining", "created_at", "expires_at",
        "event_id", "file_sha256", "action_hash",
    }:
        raise RuntimeError("test authorization is malformed")
    if value.get("version") != 2 or value.get("remaining") != 1:
        raise RuntimeError("test authorization is malformed")
    grant_id = value.get("grant_id")
    if not isinstance(grant_id, str) or not re.fullmatch(r"[0-9a-f]{32}", grant_id):
        raise RuntimeError("test authorization is malformed")
    if not isinstance(value.get("event_id"), str) or not ID_RE.fullmatch(value["event_id"]):
        raise RuntimeError("test authorization is malformed")
    for key in ("file_sha256", "action_hash"):
        if not isinstance(value.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", value[key]):
            raise RuntimeError("test authorization is malformed")
    try:
        expires = dt.datetime.fromisoformat(str(value["expires_at"]).replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError("test authorization expiry is malformed") from exc
    current = now or dt.datetime.now(dt.timezone.utc)
    if expires <= current:
        path.unlink()
        return None
    return value


def authorization_matches_binding(
    authorization: Optional[Dict[str, Any]], binding: Dict[str, str]
) -> bool:
    return authorization is not None and all(
        authorization.get(key) == binding[key]
        for key in ("event_id", "file_sha256", "action_hash")
    )


def require_fresh_test_binding(
    binding: Dict[str, str], state: Dict[str, Any]
) -> None:
    action_hash = binding["action_hash"]
    if action_hash in state["sent"]:
        raise RuntimeError("test action was already sent")
    if action_hash in state["failed"]:
        raise RuntimeError("test action is terminally failed and cannot be reauthorized")


def consume_one_shot_test_authorization(
    expected_binding: Dict[str, str], path: Path = DEFAULT_TEST_AUTHORIZATION
) -> None:
    current = read_valid_one_shot_test_authorization(path)
    if not authorization_matches_binding(current, expected_binding):
        raise RuntimeError("test authorization binding changed before consumption")
    consumed = path.with_name(path.name + ".consumed." + secrets.token_hex(8))
    try:
        os.replace(str(path), str(consumed))
    except FileNotFoundError as exc:
        raise RuntimeError("test authorization disappeared before consumption") from exc
    with contextlib.suppress(OSError):
        consumed.unlink()


@contextlib.contextmanager
def state_lock(state_path: Path) -> Iterable[None]:
    lock_path = state_path.with_suffix(state_path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = lock_path.open("a+", encoding="utf-8")
    os.chmod(str(lock_path), 0o600)
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise RuntimeError("another notifier instance is active") from exc
    try:
        yield
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _load_local_recipient(config_path: Path) -> str:
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("existing watcher configuration is unavailable") from exc
    recipient = config.get("allowedSender") if isinstance(config, dict) else None
    if not isinstance(recipient, str) or not recipient.strip():
        raise RuntimeError("existing watcher recipient is unavailable")
    return recipient.strip()


def _require_imsg(imsg_path: Path = DEFAULT_IMSG) -> Path:
    if not imsg_path.exists() or not os.access(str(imsg_path), os.X_OK):
        raise SenderFailure("ImsgUnavailable", None)
    resolved = imsg_path.resolve()
    if not resolved.is_file():
        raise SenderFailure("ImsgUnavailable", None)
    details = resolved.stat()
    if details.st_mode & 0o022:
        raise SenderFailure("ImsgUnsafePermissions", None)
    return imsg_path


def _terminate_process_group(process: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.communicate(timeout=2)


def _run_isolated(
    command: List[str], *, input_text: str, timeout_seconds: int
) -> Tuple[int, str, str]:
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(input=input_text, timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        _terminate_process_group(process)
        raise SenderFailure("TimeoutExpired", None)
    return process.returncode, stdout, stderr


def invoke_imsg_sender(
    message: str,
    *,
    config_path: Path = DEFAULT_CONFIG,
    imsg_path: Path = DEFAULT_IMSG,
    timeout_seconds: int = SENDER_TIMEOUT_SECONDS,
) -> None:
    recipient = _load_local_recipient(config_path)
    executable = _require_imsg(imsg_path)
    command = [
        str(executable),
        "send",
        "--to", recipient,
        "--service", "imessage",
        "--text", message,
        "--json",
    ]
    returncode, _stdout, _stderr = _run_isolated(
        command, input_text="", timeout_seconds=timeout_seconds
    )
    if returncode:
        raise SenderFailure("ImsgExit", returncode)


def probe_imsg_transport(
    imsg_path: Path = DEFAULT_IMSG, timeout_seconds: int = PROBE_TIMEOUT_SECONDS
) -> Tuple[bool, str]:
    try:
        executable = _require_imsg(imsg_path)
        returncode, stdout, _stderr = _run_isolated(
            [str(executable), "--version"], input_text="", timeout_seconds=timeout_seconds
        )
    except SenderFailure as exc:
        return False, exc.error_class
    version = stdout.strip().splitlines()
    if returncode != 0 or not version:
        return False, "ImsgVersionCheckFailed"
    return True, version[-1][:80]


def _record(
    bucket: Dict[str, Any], key: str, event: Dict[str, Any], source: str,
    **safe_details: Any
) -> None:
    record = {
        "event_ref": event["identity"],
        "action_kind": event["action_kind"],
        "source": source,
        "recorded_at": utc_now(),
    }
    record.update(safe_details)
    bucket[key] = record


def process_event(
    raw_event: Any,
    *,
    source: str,
    mode: str,
    state: Dict[str, Any],
    send: Optional[Callable[[str], None]] = None,
    allow_test: bool = False,
    consume_test_authorization: Optional[Callable[[], None]] = None,
    persist_state: Optional[Callable[[], None]] = None,
) -> Tuple[str, str]:
    event = validate_event(raw_event, allow_test=True, source=source)
    key = dedup_key(event)
    message = format_message(event)
    if key in state["sent"]:
        return "duplicate", key
    if mode == "dry-run":
        if key in state["dry_run_seen"]:
            return "dry-run-duplicate", key
        print("DRY_RUN source={} dedup={}".format(source, key))
        print(message)
        _record(state["dry_run_seen"], key, event, source)
        return "dry-run", key
    if key in state["failed"]:
        return "failed-no-retry", key
    if event["test"] and not allow_test:
        raise EventRejected("test notification requires explicit test-send authorization")
    if send is None:
        raise RuntimeError("send mode requires the trusted local sender")
    if event["test"] and consume_test_authorization is not None:
        _record(
            state["failed"], key, event, source,
            error_class="AuthorizationConsumptionPending", imsg_exit_code="none",
        )
        if persist_state is not None:
            persist_state()
        consume_test_authorization()
        _record(
            state["failed"], key, event, source,
            error_class="AuthorizationConsumedNoSend", imsg_exit_code="none",
        )
        if persist_state is not None:
            persist_state()
        print("AUTHORIZATION_CONSUMED event_ref={}".format(event["identity"]))
    print("ATTEMPT event_ref={}".format(event["identity"]))
    _record(
        state["failed"], key, event, source,
        error_class="AttemptInProgress", imsg_exit_code="none",
    )
    if persist_state is not None:
        persist_state()
    try:
        send(message)
    except SenderFailure as exc:
        failure = exc
    except subprocess.CalledProcessError as exc:
        failure = SenderFailure("SenderProcessError", exc.returncode)
    except subprocess.TimeoutExpired:
        failure = SenderFailure("TimeoutExpired", None)
    except Exception:
        failure = SenderFailure("SenderError", None)
    else:
        failure = None
    if failure is not None:
        code = failure.imsg_exit_code if failure.imsg_exit_code is not None else "none"
        print(
            "FAILED event_ref={} error_class={} imsg_exit_code={}".format(
                event["identity"], failure.error_class, code
            ),
            file=sys.stderr,
        )
        _record(
            state["failed"], key, event, source,
            error_class=failure.error_class,
            imsg_exit_code=code,
        )
        return "failed", key
    state["failed"].pop(key, None)
    _record(state["sent"], key, event, source)
    print("SENT event_ref={} dedup={}".format(event["identity"], key))
    return "sent", key


def simulation_event() -> Dict[str, Any]:
    return {
        "event_type": "ACTION_REQUIRED",
        "event_id": "action-required-test",
        "action_kind": "test",
        "requires_account_holder": True,
        "test": True,
        "channel": "TEST",
        "project": "ACTION_REQUIRED: TEST",
        "link": "",
        "suggested_quote": "仅测试，不构成报价",
        "estimated_net_profit": "仅测试",
        "risk": "Dry-run；不会发送 iMessage",
        "owner_action": "确认 dry-run 输出格式",
        "suggested_reply": "这是 Revenue Agent ACTION_REQUIRED 通知测试。",
    }


def queue_files(queue_dir: Path) -> List[Path]:
    if not queue_dir.exists():
        return []
    if queue_dir.is_symlink() or not queue_dir.is_dir():
        raise RuntimeError("queue directory must be a real directory")
    files = sorted(queue_dir.glob("*.json"))
    if len(files) > MAX_QUEUE_FILES:
        raise RuntimeError("queue contains more than 100 JSON files")
    return files


def require_production_queue_event(path: Path) -> Path:
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("authorization target must be a regular queue file")
    resolved = path.resolve()
    if resolved.parent != DEFAULT_QUEUE.resolve() or resolved.suffix != ".json":
        raise RuntimeError("authorization target must be a JSON file in the production queue")
    return resolved


def _git(repo: Path, arguments: List[str]) -> str:
    environment = os.environ.copy()
    environment["GIT_TERMINAL_PROMPT"] = "0"
    completed = subprocess.run(
        ["/usr/bin/git", "-C", str(repo)] + arguments,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
        check=False,
    )
    if completed.returncode:
        detail = completed.stderr.strip().splitlines()
        reason = detail[-1] if detail else "git command failed"
        raise RuntimeError("safe main sync failed: {}".format(reason))
    return completed.stdout.strip()


def _require_clean_main(repo: Path, *, expected_origin: str) -> None:
    if repo.is_symlink() or not repo.is_dir():
        raise RuntimeError("safe main sync failed: repository path is not a real directory")
    if _git(repo, ["rev-parse", "--show-toplevel"]) != str(repo.resolve()):
        raise RuntimeError("safe main sync failed: unexpected repository root")
    if _git(repo, ["symbolic-ref", "--quiet", "--short", "HEAD"]) != "main":
        raise RuntimeError("safe main sync failed: production checkout is not on main")
    if _git(repo, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"]) != "origin/main":
        raise RuntimeError("safe main sync failed: main does not track origin/main")
    if _git(repo, ["remote", "get-url", "origin"]).rstrip("/") != expected_origin.rstrip("/"):
        raise RuntimeError("safe main sync failed: unexpected origin URL")
    if _git(repo, ["status", "--porcelain=v1", "--untracked-files=all"]):
        raise RuntimeError("safe main sync failed: production checkout is dirty")
    git_dir = Path(_git(repo, ["rev-parse", "--absolute-git-dir"]))
    operation_markers = (
        "MERGE_HEAD",
        "CHERRY_PICK_HEAD",
        "REVERT_HEAD",
        "BISECT_LOG",
        "rebase-apply",
        "rebase-merge",
    )
    if any((git_dir / marker).exists() for marker in operation_markers):
        raise RuntimeError("safe main sync failed: a git operation is in progress")


def safe_sync_main(repo: Path = DEFAULT_REPO, *, expected_origin: str = EXPECTED_ORIGIN) -> str:
    """Fast-forward a clean production main from origin/main or fail closed."""
    _require_clean_main(repo, expected_origin=expected_origin)
    _git(
        repo,
        [
            "fetch",
            "--no-tags",
            "origin",
            "refs/heads/main:refs/remotes/origin/main",
        ],
    )
    _require_clean_main(repo, expected_origin=expected_origin)
    local_head = _git(repo, ["rev-parse", "HEAD"])
    remote_head = _git(repo, ["rev-parse", "refs/remotes/origin/main"])
    if local_head == remote_head:
        print("SYNC status=up-to-date commit={}".format(local_head))
        return local_head
    ancestor = subprocess.run(
        ["/usr/bin/git", "-C", str(repo), "merge-base", "--is-ancestor", local_head, remote_head],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if ancestor.returncode != 0:
        raise RuntimeError("safe main sync failed: main is ahead or diverged")
    _git(repo, ["merge", "--ff-only", "refs/remotes/origin/main"])
    _require_clean_main(repo, expected_origin=expected_origin)
    updated_head = _git(repo, ["rev-parse", "HEAD"])
    if updated_head != remote_head:
        raise RuntimeError("safe main sync failed: fast-forward result mismatch")
    print("SYNC status=fast-forward commit={}".format(updated_head))
    return updated_head


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Revenue Agent ACTION_REQUIRED notifier")
    parser.add_argument("--mode", choices=("dry-run", "send"), default="dry-run")
    parser.add_argument("--queue-dir", type=Path, default=DEFAULT_QUEUE)
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--config-file", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--simulate-test", action="store_true")
    parser.add_argument("--confirm-send-action-required", action="store_true")
    parser.add_argument("--sync-main", action="store_true")
    parser.add_argument("--arm-one-shot-test-send", action="store_true")
    parser.add_argument("--authorize-event", type=Path)
    parser.add_argument("--probe-imsg", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.probe_imsg:
        responsive, detail = probe_imsg_transport()
        if responsive:
            print("IMSG_PROBE status=passed version={}".format(detail))
            return 0
        print("IMSG_PROBE status=failed error_class={}".format(detail), file=sys.stderr)
        return 5
    if args.arm_one_shot_test_send:
        if args.simulate_test or args.authorize_event is None:
            print("arming requires exactly one production --authorize-event", file=sys.stderr)
            return 2
        try:
            event_path = require_production_queue_event(args.authorize_event)
            with state_lock(DEFAULT_STATE):
                raw_event = read_event(event_path)
                binding = test_authorization_binding(
                    raw_event,
                    source=event_path.name,
                    file_sha256=event_file_sha256(event_path),
                )
                require_fresh_test_binding(binding, read_state(DEFAULT_STATE))
                authorization = arm_one_shot_test_authorization(event_path)
        except (EventRejected, RuntimeError) as exc:
            print("AUTHORIZATION_FAILED {}".format(exc), file=sys.stderr)
            return 4
        print(
            "ONE_SHOT_TEST_AUTHORIZATION_READY event_ref={} file_sha256={} "
            "action_hash={} expires_at={}".format(
                authorization["event_id"], authorization["file_sha256"],
                authorization["action_hash"], authorization["expires_at"],
            )
        )
        return 0
    if args.mode == "send" and not args.confirm_send_action_required:
        print("send mode requires --confirm-send-action-required", file=sys.stderr)
        return 2
    if args.mode == "send" and args.simulate_test:
        print("simulated tests are dry-run only", file=sys.stderr)
        return 2
    processed = 0
    rejected = 0
    failed = 0
    with state_lock(args.state_file):
        if args.sync_main:
            try:
                safe_sync_main(DEFAULT_REPO)
            except RuntimeError as exc:
                print("SYNC_FAILED {}".format(exc), file=sys.stderr)
                return 3
        sender = None
        if args.mode == "send":
            sender = lambda message: invoke_imsg_sender(
                message,
                config_path=args.config_file,
            )
        try:
            one_shot_test_authorization = read_valid_one_shot_test_authorization()
        except RuntimeError as exc:
            print("AUTHORIZATION_FAILED {}".format(exc), file=sys.stderr)
            return 4
        state = read_state(args.state_file)
        entries: List[Tuple[str, Any, str]] = []
        if args.simulate_test:
            simulated = simulation_event()
            simulated_hash = hashlib.sha256(
                json.dumps(simulated, sort_keys=True).encode("utf-8")
            ).hexdigest()
            entries.append(("simulation", simulated, simulated_hash))
        else:
            for path in queue_files(args.queue_dir):
                try:
                    entries.append((path.name, read_event(path), event_file_sha256(path)))
                except EventRejected as exc:
                    print("REJECTED source={} reason={}".format(path.name, exc), file=sys.stderr)
                    rejected += 1
        for source, event, file_sha256 in entries:
            try:
                test_candidate = isinstance(event, dict) and event.get("test") is True
                binding = (
                    test_authorization_binding(
                        event, source=source, file_sha256=file_sha256
                    )
                    if test_candidate else None
                )
                using_one_shot = (
                    args.mode == "send"
                    and test_candidate
                    and binding is not None
                    and authorization_matches_binding(
                        one_shot_test_authorization, binding
                    )
                )
                status, _key = process_event(
                    event,
                    source=source,
                    mode=args.mode,
                    state=state,
                    send=sender,
                    allow_test=(
                        (args.mode == "dry-run" and args.simulate_test)
                        or using_one_shot
                    ),
                    consume_test_authorization=(
                        (lambda binding=binding: consume_one_shot_test_authorization(binding))
                        if using_one_shot else None
                    ),
                    persist_state=lambda: write_state(args.state_file, state),
                )
                if using_one_shot and status in {"sent", "failed"}:
                    one_shot_test_authorization = None
                if status == "failed":
                    failed += 1
                print("STATUS source={} status={}".format(source, status))
                processed += 1
            except EventRejected as exc:
                print("REJECTED source={} reason={}".format(source, exc), file=sys.stderr)
                rejected += 1
        write_state(args.state_file, state)
    print(
        "SUMMARY mode={} processed={} rejected={} failed={}".format(
            args.mode, processed, rejected, failed
        )
    )
    return 1 if rejected or failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
