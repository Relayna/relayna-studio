"""Poll the standalone watcher against scripted GitHub responses, without a live PR."""

import json
import subprocess
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

pytest.importorskip("fcntl")
SCRIPT = Path(__file__).resolve().parents[1] / ".agents/skills/babysit-pr/scripts/pr-wait"
SPEC = spec_from_loader("pr_wait", SourceFileLoader("pr_wait", str(SCRIPT)))
pr_wait = module_from_spec(SPEC)
SPEC.loader.exec_module(pr_wait)


def page(*nodes, cursor=None):
    return {"nodes": list(nodes), "pageInfo": {"hasNextPage": bool(cursor), "endCursor": cursor}}


def comment(login="greptile-apps", kind="Bot", body="reviewed aaaaaaa"):
    return {
        "id": login,
        "url": f"https://example.test/{login}",
        "body": body,
        "author": {"login": login, "__typename": kind},
    }


@pytest.fixture
def pr():
    return {
        "id": "PR",
        "url": "https://example.test/1",
        "headRefOid": "a" * 40,
        "baseRefName": "main",
        "baseRef": {"target": {"oid": "c" * 40}},
        "state": "OPEN",
        "mergeStateStatus": "CLEAN",
        "comments": page(),
        "reviews": page(),
        "reviewThreads": page(),
    }


@pytest.fixture
def watcher(monkeypatch, tmp_path, pr):
    monkeypatch.setattr(pr_wait, "STATE_DIR", tmp_path)
    w = pr_wait.Watcher("example/studio", 1, "ready", 5)
    w.checks = {"build": {"bucket": "pass", "link": "build"}}
    w.pages = {}
    w.refs = pr

    def gh(args, allow=(0,)):
        if args[:2] == ["api", "graphql"]:
            if "id=PR" in args or "id=thread" in args:
                cursor = next(x.split("=", 1)[1] for x in args if x.startswith("cursor="))
                data = {"node": w.pages[cursor]}
            else:
                data = {"repository": {"pullRequest": pr}, "viewer": {"login": "viewer"}}
            return subprocess.CompletedProcess(args, 0, json.dumps({"data": data}))
        if args[:2] == ["pr", "view"]:
            return subprocess.CompletedProcess(args, 0, json.dumps(w.refs))
        raise AssertionError(args)

    monkeypatch.setattr(pr_wait, "gh", gh)
    monkeypatch.setattr(pr_wait, "gh_lines", lambda args: ["build"])
    monkeypatch.setattr(w, "fetch_checks", lambda: w.checks)
    monkeypatch.setattr(w, "behind", lambda *args: "")
    return w


def expect_exit(watcher, code):
    with pytest.raises(SystemExit) as result:
        watcher.poll()
    assert result.value.code == code


def test_follows_threads_and_replies_and_blocks_even_an_empty_unresolved_thread(watcher, pr, capsys):
    pr["comments"] = page(comment())
    pr["reviewThreads"] = page(
        {
            "id": "thread",
            "isResolved": True,
            "path": "file",
            "line": 2,
            "comments": page(comment("author", "User"), cursor="replies"),
        },
        cursor="threads",
    )
    watcher.pages["threads"] = {
        "reviewThreads": page({"id": "open", "isResolved": False, "path": "file", "line": 1, "comments": page()})
    }
    watcher.pages["replies"] = {"comments": page(comment("reader", "User", "reply"))}
    watcher.baseline = False
    watcher.poll()
    expect_exit(watcher, 1)
    out = capsys.readouterr().out
    assert "thread reply from reader" in out
    assert "blocked by 1 unresolved" in out


@pytest.mark.parametrize(
    "login,kind", [("human-greptile", "User"), ("greptile-apps", "User"), ("fake-greptile", "Bot")]
)
def test_only_recognized_bot_authors_can_supply_review_evidence(watcher, pr, login, kind):
    evidence = comment(login, kind)
    pr["comments"] = page(evidence)
    pr["reviews"] = page(dict(evidence, state="APPROVED", commit={"oid": pr["headRefOid"]}))
    watcher.poll()
    watcher.poll()
    pr["reviews"] = page(dict(comment("macroscopeapp"), state="COMMENTED", commit={"oid": pr["headRefOid"]}))
    expect_exit(watcher, 0)


@pytest.mark.parametrize("bucket", ["skipping", "cancel", "fail", "pending"])
def test_unsuccessful_review_check_does_not_prove_review(watcher, bucket):
    watcher.checks["Greptile"] = {"bucket": bucket, "link": "check"}
    watcher.poll()
    watcher.poll()
    watcher.checks["Greptile"]["bucket"] = "pass"
    watcher.poll()
    expect_exit(watcher, 0)


@pytest.mark.parametrize("error", ["HTTP 403", "Not Found (HTTP 404)"])
def test_retarget_refreshes_required_jobs_and_partial_discovery_cannot_pass(watcher, pr, monkeypatch, error):
    watcher.until = "green"
    watcher.poll()
    pr["baseRefName"] = "release/1"

    def discover(args):
        assert "release%2F1" in args[1]
        assert "--paginate" in args
        if "/protection/" in args[1]:
            raise pr_wait.GhError(error, False)
        return ["build"]

    monkeypatch.setattr(pr_wait, "gh_lines", discover)
    with pytest.raises(pr_wait.GhError):
        watcher.poll()
    monkeypatch.setattr(pr_wait, "gh_lines", lambda args: ["build", "deploy"])
    watcher.poll()
    watcher.poll()
    watcher.checks["deploy"] = {"bucket": "pass"}
    watcher.poll()
    expect_exit(watcher, 0)


def test_checks_must_be_stable_on_one_head_and_never_mixed_across_a_push(watcher, pr):
    watcher.until = "green"
    watcher.poll()
    watcher.refs = {**pr, "headRefOid": "b" * 40}
    with pytest.raises(pr_wait.GhError, match="moved"):
        watcher.poll()
    pr.update(watcher.refs)
    watcher.poll()
    expect_exit(watcher, 0)


def test_new_head_needs_two_polls_even_with_identical_check_results(watcher, pr):
    watcher.until = "green"
    watcher.poll()
    pr["headRefOid"] = "b" * 40
    watcher.poll()
    expect_exit(watcher, 0)


def test_advisory_bot_does_not_block_a_real_review_or_replace_it(watcher, pr):
    watcher.checks["CodeRabbit"] = {"bucket": "pass", "description": ""}
    watcher.poll()
    watcher.poll()
    watcher.checks["CodeRabbit"]["bucket"] = "pending"
    pr["reviews"] = page(cursor="reviews")
    watcher.pages["reviews"] = {"reviews": page(dict(comment(), state="COMMENTED", commit={"oid": pr["headRefOid"]}))}
    expect_exit(watcher, 0)


def test_no_classic_protection_still_gates_every_ci_check(watcher, monkeypatch):
    def discover(args):
        if "/protection/" in args[1]:
            raise pr_wait.GhError("Branch not protected (HTTP 404)", False)
        return []

    monkeypatch.setattr(pr_wait, "gh_lines", discover)
    watcher.checks["lint"] = {"bucket": "fail", "link": "lint"}
    expect_exit(watcher, 1)
