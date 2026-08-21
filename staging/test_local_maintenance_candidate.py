#!/usr/bin/env python3
from __future__ import annotations

import ast
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent
CANDIDATE = ROOT / "runner_local_maintenance_candidate.py"
LIVE = Path(__file__).resolve().parents[1] / "executor" / "runner.py"


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise AssertionError("cannot load {}".format(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def git(cwd: Path, *args: str, check: bool = True):
    environment = os.environ.copy()
    environment.update({
        "HOME": str(cwd),
        "XDG_CONFIG_HOME": str(cwd / ".config"),
        "GIT_CONFIG_GLOBAL": str(cwd / ".gitconfig-empty"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "TMPDIR": str(cwd / ".tmp") + os.sep,
    })
    (cwd / ".tmp").mkdir(exist_ok=True)
    completed = subprocess.run(
        ["/usr/bin/git", *args], cwd=cwd, env=environment,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if check and completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)
    return completed


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RepoFixture:
    def __init__(self, root: Path):
        self.root = root
        self.remote = root / "remote.git"
        self.seed = root / "seed"
        self.work = root / "work"
        git(root, "init", "--bare", str(self.remote))
        self.seed.mkdir()
        git(self.seed, "init", "-b", "main")
        self.configure(self.seed)
        (self.seed / ".gitignore").write_text(
            ".local/\nruntime/\nignored.txt\n", encoding="utf-8"
        )
        (self.seed / "tasks").mkdir()
        (self.seed / "results").mkdir()
        (self.seed / "results" / ".keep").write_text("", encoding="utf-8")
        (self.seed / "tasks" / "task.json").write_text(
            '{"status":"ready"}\n', encoding="utf-8"
        )
        (self.seed / "app.txt").write_text("base\n", encoding="utf-8")
        git(self.seed, "add", ".")
        git(self.seed, "commit", "-m", "base")
        git(self.seed, "remote", "add", "origin", str(self.remote))
        git(self.seed, "push", "-u", "origin", "main")
        git(root, "clone", "-b", "main", str(self.remote), str(self.work))
        self.configure(self.work)
        (self.work / ".local").mkdir()
        (self.work / "runtime").mkdir()
        (self.work / ".local" / "runner.py").write_text(
            "live runner sentinel\n", encoding="utf-8"
        )
        (self.work / "runtime" / "runner.lock").write_text(
            "lock sentinel\n", encoding="utf-8"
        )
        (self.work / "unrelated.txt").write_text(
            "untracked sentinel\n", encoding="utf-8"
        )
        (self.work / "ignored.txt").write_text(
            "ignored sentinel\n", encoding="utf-8"
        )
        self.sentinels = [
            self.work / ".local" / "runner.py",
            self.work / "runtime" / "runner.lock",
            self.work / "unrelated.txt",
            self.work / "ignored.txt",
        ]
        self.sentinel_hashes = {path: sha256(path) for path in self.sentinels}

    @staticmethod
    def configure(repo: Path):
        git(repo, "config", "user.email", "audit-email-placeholder")
        git(repo, "config", "user.name", "Maintenance Test")

    def peer(self) -> Path:
        peer = self.root / "peer"
        git(self.root, "clone", "-b", "main", str(self.remote), str(peer))
        self.configure(peer)
        return peer

    def module(self):
        module = load_module(CANDIDATE, "candidate_{}_{}".format(os.getpid(), id(self)))
        module.REPO = self.work.resolve()
        module.run.__kwdefaults__["cwd"] = module.REPO
        return module

    def assert_preserved(self, case: unittest.TestCase):
        case.assertEqual(
            {path: sha256(path) for path in self.sentinels},
            self.sentinel_hashes,
        )
        case.assertFalse(self.active_operation())

    def active_operation(self) -> bool:
        directory = Path(git(self.work, "rev-parse", "--git-dir").stdout.strip())
        if not directory.is_absolute():
            directory = self.work / directory
        markers = ("MERGE_HEAD", "rebase-apply", "rebase-merge", "CHERRY_PICK_HEAD", "REVERT_HEAD")
        return any((directory / marker).exists() for marker in markers) or bool(
            git(self.work, "ls-files", "-u").stdout.strip()
        )


class MaintenanceCase(unittest.TestCase):
    def fixture(self):
        temporary = tempfile.TemporaryDirectory(prefix="revenue-agent-maintenance-")
        self.addCleanup(temporary.cleanup)
        return RepoFixture(Path(temporary.name))


class InputAuthorizationTests(MaintenanceCase):
    def test_reproduces_live_in_repo_authorization_loss_and_candidate_fixes_it(self):
        fx = self.fixture()
        source = fx.work / "source.txt"
        source.write_text("read-only source\n", encoding="utf-8")
        before = sha256(source)
        baseline = load_module(LIVE, "live_authorization_reproduction")
        baseline.REPO = fx.work.resolve()
        candidate = fx.module()

        self.assertEqual(baseline.validate_authorized_paths([str(source)]), [])
        self.assertEqual(candidate.validate_authorized_paths([str(source)]), [source.resolve()])
        self.assertEqual(sha256(source), before)

    def test_external_explicit_file_is_literal_read_only_and_never_writable(self):
        fx = self.fixture()
        candidate = fx.module()
        source = fx.root / "external-source.txt"
        source.write_text("external read-only\n", encoding="utf-8")
        workspace = fx.work / "runtime-test" / "workspace"
        workspace.mkdir(parents=True)
        validated = candidate.validate_authorized_paths([str(source)])
        profile = candidate.make_sandbox_profile(workspace, validated).read_text(encoding="utf-8")

        self.assertEqual(validated, [source.resolve()])
        self.assertIn('(allow file-read* (literal "{}"))'.format(source.resolve()), profile)
        self.assertIn('(allow file-write* (subpath "{}"))'.format(workspace), profile)
        self.assertNotIn('(allow file-write* (literal "{}"))'.format(source.resolve()), profile)

    def test_macos_sandbox_reads_declared_source_but_blocks_source_write(self):
        fx = self.fixture()
        candidate = fx.module()
        source = fx.root / "declared-source.txt"
        source.write_text("immutable input\n", encoding="utf-8")
        before = sha256(source)
        workspace = fx.work / "sandbox-run" / "workspace"
        workspace.mkdir(parents=True)
        profile = candidate.make_sandbox_profile(
            workspace, candidate.validate_authorized_paths([str(source)])
        )
        read = subprocess.run(
            ["/usr/bin/sandbox-exec", "-f", str(profile), "/bin/cat", str(source)],
            cwd=workspace, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=False,
        )
        write = subprocess.run(
            [
                "/usr/bin/sandbox-exec", "-f", str(profile), "/bin/sh", "-c",
                'printf "changed\\n" > "$1"', "sandbox-write", str(source),
            ],
            cwd=workspace, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=False,
        )

        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(read.stdout, "immutable input\n")
        self.assertNotEqual(write.returncode, 0)
        self.assertEqual(sha256(source), before)

    def test_macos_var_alias_uses_canonical_resolved_comparison(self):
        suffix = "revenue-agent-maintenance-canonical"
        self.assertEqual(Path("/var/tmp") .resolve() / suffix, Path("/private/var/tmp").resolve() / suffix)


class SyncIntegrationTests(MaintenanceCase):
    def test_repeated_polls_are_idempotent(self):
        fx = self.fixture()
        module = fx.module()
        module.sync_repo()
        first = git(fx.work, "rev-parse", "HEAD").stdout.strip()
        module.sync_repo()
        self.assertEqual(git(fx.work, "rev-parse", "HEAD").stdout.strip(), first)
        fx.assert_preserved(self)

    def test_upstream_unrelated_commit_fast_forwards(self):
        fx = self.fixture()
        peer = fx.peer()
        (peer / "upstream.txt").write_text("upstream\n", encoding="utf-8")
        git(peer, "add", "upstream.txt")
        git(peer, "commit", "-m", "upstream unrelated")
        git(peer, "push", "origin", "main")
        fx.module().sync_repo()
        self.assertEqual((fx.work / "upstream.txt").read_text(encoding="utf-8"), "upstream\n")
        fx.assert_preserved(self)

    def test_pending_local_result_and_upstream_unrelated_commit_merge_safely(self):
        fx = self.fixture()
        peer = fx.peer()
        (fx.work / "results" / "local.txt").write_text("local result\n", encoding="utf-8")
        git(fx.work, "add", "results/local.txt")
        git(fx.work, "commit", "-m", "pending local result")
        (peer / "upstream.txt").write_text("upstream\n", encoding="utf-8")
        git(peer, "add", "upstream.txt")
        git(peer, "commit", "-m", "upstream unrelated")
        git(peer, "push", "origin", "main")

        fx.module().sync_repo()

        self.assertEqual((fx.work / "results" / "local.txt").read_text(encoding="utf-8"), "local result\n")
        self.assertEqual((fx.work / "upstream.txt").read_text(encoding="utf-8"), "upstream\n")
        self.assertEqual(len(git(fx.work, "show", "-s", "--format=%P", "HEAD").stdout.split()), 2)
        fx.assert_preserved(self)

    def test_concurrent_remote_task_state_conflict_fails_without_mutation(self):
        fx = self.fixture()
        peer = fx.peer()
        (fx.work / "tasks" / "task.json").write_text('{"status":"running"}\n', encoding="utf-8")
        git(fx.work, "commit", "-am", "local claim")
        local_head = git(fx.work, "rev-parse", "HEAD").stdout.strip()
        (peer / "tasks" / "task.json").write_text('{"status":"succeeded"}\n', encoding="utf-8")
        git(peer, "commit", "-am", "remote completion")
        git(peer, "push", "origin", "main")
        remote_head = git(peer, "rev-parse", "HEAD").stdout.strip()

        module = fx.module()
        with self.assertRaises(module.SyncRejected):
            module.sync_repo()

        self.assertEqual(git(fx.work, "rev-parse", "HEAD").stdout.strip(), local_head)
        self.assertEqual(git(fx.remote, "rev-parse", "main").stdout.strip(), remote_head)
        fx.assert_preserved(self)

    def test_interrupted_fetch_then_restart(self):
        fx = self.fixture()
        module = fx.module()
        git(fx.work, "remote", "set-url", "origin", str(fx.root / "missing.git"))
        with self.assertRaises(RuntimeError):
            module.sync_repo()
        fx.assert_preserved(self)
        git(fx.work, "remote", "set-url", "origin", str(fx.remote))
        module.sync_repo()
        fx.assert_preserved(self)

    def test_rejected_push_preserves_pending_commit_then_restart(self):
        fx = self.fixture()
        (fx.work / "results" / "local.txt").write_text("pending\n", encoding="utf-8")
        git(fx.work, "add", "results/local.txt")
        git(fx.work, "commit", "-m", "pending result")
        pending = git(fx.work, "rev-parse", "HEAD").stdout.strip()
        hooks = fx.remote / "hooks"
        hook = hooks / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o700)

        module = fx.module()
        with self.assertRaises(module.SyncRejected):
            module.sync_repo()
        self.assertEqual(git(fx.work, "rev-parse", "HEAD").stdout.strip(), pending)
        fx.assert_preserved(self)
        hook.unlink()
        fx.module().sync_repo()
        self.assertEqual(git(fx.remote, "rev-parse", "main").stdout.strip(), pending)
        fx.assert_preserved(self)

    def test_interrupted_safe_merge_then_restart(self):
        fx = self.fixture()
        peer = fx.peer()
        (fx.work / "results" / "local.txt").write_text("local\n", encoding="utf-8")
        git(fx.work, "add", "results/local.txt")
        git(fx.work, "commit", "-m", "local")
        (peer / "upstream.txt").write_text("remote\n", encoding="utf-8")
        git(peer, "add", "upstream.txt")
        git(peer, "commit", "-m", "remote")
        git(peer, "push", "origin", "main")
        module = fx.module()
        original = module.publish_safe_merge

        def interrupted(local_head, remote_head):
            raise module.SyncRejected("simulated sync interruption")

        module.publish_safe_merge = interrupted
        with self.assertRaises(module.SyncRejected):
            module.sync_repo()
        fx.assert_preserved(self)
        module.publish_safe_merge = original
        module.sync_repo()
        fx.assert_preserved(self)

    def test_active_git_operation_is_left_for_manual_review(self):
        fx = self.fixture()
        marker = fx.work / ".git" / "MERGE_HEAD"
        marker.write_text("operator state\n", encoding="utf-8")
        module = fx.module()
        with self.assertRaises(module.SyncRejected):
            module.sync_repo()
        self.assertEqual(marker.read_text(encoding="utf-8"), "operator state\n")
        marker.unlink()
        fx.assert_preserved(self)

    def test_uncommitted_tracked_changes_fail_closed(self):
        fx = self.fixture()
        (fx.work / "app.txt").write_text("operator edit\n", encoding="utf-8")
        module = fx.module()
        with self.assertRaises(module.SyncRejected):
            module.sync_repo()
        self.assertEqual((fx.work / "app.txt").read_text(encoding="utf-8"), "operator edit\n")
        fx.assert_preserved(self)

    def test_non_main_branch_fails_closed(self):
        fx = self.fixture()
        git(fx.work, "switch", "-c", "review/test")
        module = fx.module()
        with self.assertRaises(module.SyncRejected):
            module.sync_repo()
        self.assertEqual(git(fx.work, "branch", "--show-current").stdout.strip(), "review/test")
        fx.assert_preserved(self)


class PreservationTests(unittest.TestCase):
    def test_candidate_diff_is_limited_to_sync_and_authorized_path_handling(self):
        live_tree = ast.parse(LIVE.read_text(encoding="utf-8"))
        candidate_tree = ast.parse(CANDIDATE.read_text(encoding="utf-8"))
        allowed = {
            "SyncRejected", "git_dir", "git_operation_active", "ensure_sync_safe",
            "git_revision", "is_ancestor", "publish_safe_merge", "sync_repo",
            "validate_authorized_paths",
        }

        def definitions(tree):
            return {
                node.name: node for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name not in allowed
            }

        live_defs = definitions(live_tree)
        candidate_defs = definitions(candidate_tree)
        self.assertEqual(set(live_defs), set(candidate_defs))
        for name, node in live_defs.items():
            with self.subTest(name=name):
                self.assertEqual(ast.dump(node), ast.dump(candidate_defs[name]))

    def test_no_destructive_or_rewriting_git_command_tokens(self):
        tree = ast.parse(CANDIDATE.read_text(encoding="utf-8"))
        command_tokens = []
        for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
            if call.args and isinstance(call.args[0], ast.List):
                command_tokens.extend(
                    item.value for item in call.args[0].elts
                    if isinstance(item, ast.Constant) and isinstance(item.value, str)
                )
        forbidden = {"clean", "reset", "--hard", "pull", "rebase", "--autostash", "--abort"}
        self.assertFalse(forbidden.intersection(command_tokens))

    def test_security_limits_policy_sandbox_and_codex_invocation_are_identical(self):
        live = load_module(LIVE, "live_security_contract")
        candidate = load_module(CANDIDATE, "candidate_security_contract")
        for name in (
            "MAX_PROMPT_BYTES", "MAX_LOG_BYTES", "MAX_ARTIFACT_FILES",
            "MAX_ARTIFACT_BYTES", "POLICY_PREFIX", "PROHIBITED_PATTERNS",
        ):
            self.assertEqual(getattr(candidate, name), getattr(live, name), name)
        live_tree = ast.parse(LIVE.read_text(encoding="utf-8"))
        candidate_tree = ast.parse(CANDIDATE.read_text(encoding="utf-8"))

        def named(tree, name):
            return next(node for node in tree.body if getattr(node, "name", None) == name)

        for name in ("make_sandbox_profile", "execute_task", "safe_copy_artifacts", "load_task"):
            self.assertEqual(ast.dump(named(live_tree, name)), ast.dump(named(candidate_tree, name)))

    def test_candidate_and_tests_compile(self):
        compile(CANDIDATE.read_text(encoding="utf-8"), str(CANDIDATE), "exec")
        compile(Path(__file__).read_text(encoding="utf-8"), str(Path(__file__)), "exec")


if __name__ == "__main__":
    unittest.main(verbosity=2)
