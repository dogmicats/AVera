"""Exercise the team workflow with isolated databases, never the active queue."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
from threading import Barrier

import pytest

from tools.work_queue import queue_path, report, run


@pytest.fixture
def q(tmp_path):
    def call(line, now=100):
        argv = line.split()
        if argv[0] not in ("history", "tick", "show") and "--by" not in argv:
            argv += ["--by", "lead"]
        if argv[0] == "add":
            argv += ["--ref", "docs/detailed.md", "--note", "scope"]
        return run(argv, tmp_path / "tasks.db", now)
    return call


def ids(d, group="ready"):
    return [r["id"] for r in d[group]]


def test_receipt_returns_to_integrator_before_new_work(q):
    q("add a backend")
    q("add b frontend")
    q("add review ux")
    q("add release merge --after a b")
    q("claim a")
    q("claim b --by neon")
    state = q("claim review --by check")
    assert set(ids(state, "active")) == {"a", "b", "review"}
    q("done b --by neon --note patch")
    q("add new backend")
    assert ids(q("tick"), "waiting") == ["release"]
    q("done a --note api")
    with pytest.raises(ValueError, match="整合"):
        q("claim new")
    q("claim release")
    q("block release --event idle --note save")
    q("claim new")
    state = q("signal idle --note observed")
    assert ids(state) == ["release"]
    assert "new" in ids(state, "active")


def test_ordinary_intake_and_precise_preemption(q):
    q("add g backend")
    q("claim g")
    q("add later backend")
    with pytest.raises(ValueError):
        q("yield g --for-task later --note stop")
    with pytest.raises(ValueError):
        q("add urgent backend --priority 1")
    q("add evidence backend --priority 1 --why rolling")
    state = q("add stop backend --priority 0 --why incident")
    assert ids(state, "active") == ["g"] and "stop" in state["alerts"][0]
    with pytest.raises(ValueError):
        q("claim stop")
    q("yield g --for-task stop --note checkpoint")
    q("claim stop")
    q("done stop --note safe")
    q("claim evidence")
    assert ids(q("done evidence --note saved")) == ["g", "later"]
    assert q("show")["ready"][0]["note"] == "checkpoint"


def test_timed_resume_and_evidence_both_required(q):
    q("add scoped backend")
    q("claim scoped")
    q("block scoped --event quota --at 1970-01-01T00:02:00Z --note limitation")
    q("signal quota --note permitted")
    assert not ids(q("tick", 119))
    assert not ids(q("show", 120))
    assert ids(q("tick", 120)) == ["scoped"]
    assert not q("tick", 121)["changes"]
    with pytest.raises(ValueError):
        q("signal quota --note duplicate")
    assert "permitted" in report(q("history scoped"))


def test_external_signal_never_inferred_from_time(q):
    q("add w backend --event natural-download")
    assert ids(q("tick", 10000000), "waiting") == ["w"]
    with pytest.raises(ValueError):
        q("signal unrelated --note wait")
    assert ids(q("signal natural-download --note observed")) == ["w"]


def test_atomic_intake_and_claim(q):
    q("tick")
    def race(cmd):
        barrier = Barrier(2)
        def worker(who):
            barrier.wait(timeout=5)
            try:
                q(cmd + " --by " + who)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            assert sum(pool.map(worker, ("one", "two"))) == 1
    race("add same frontend")
    race("claim same")
    state = q("note same --note extra --by planner")
    assert len(state["active"]) == 1 and state["active"][0]["goal"] == "scope"
    with pytest.raises(ValueError):
        q("done same --note false")
    assert len(q("history same")["history"]) == 4


def test_cycle_cancel_and_replan(q):
    q("add a backend")
    q("add b frontend --after a")
    with pytest.raises(ValueError, match="成环"):
        q("block a --after b --note loop")
    assert ids(q("show")) == ["a"]
    state = q("cancel a --note withdrawn")
    assert ids(state, "waiting") == ["b"] and state["alerts"]
    assert ids(q("block b --event replan --note revisit"), "waiting") == ["b"]
    assert ids(q("signal replan --note revised")) == ["b"]


def test_aging_and_no_duplicate_execution(q):
    q("add first backend --priority 3")
    for i in range(3):
        q(f"add b{i} backend")
        q(f"claim b{i}")
        q(f"done b{i} --note delivered")
    q("add another backend")
    assert ids(q("tick")) == ["first", "another"]
    with pytest.raises(ValueError):
        q("add first frontend")
    q("claim first")
    q("done first --note checked")
    with pytest.raises(ValueError):
        q("claim first")


def test_reopen_session_and_reprioritize(q):
    q("add a backend")
    q("claim a --by codex")
    q("add b backend")
    q("prioritize b --priority 1 --why requested --note immediate")
    q("yield a --by codex --for-task b --note saved")
    assert ids(q("claim b"), "active") == ["b"]
    q("done b --note receipt")
    assert q("claim a --by other")["active"][0]["note"] == "saved"


def test_delivery_backlog_and_no_fake_block(q):
    q("add a merge")
    q("claim a")
    assert "多批" in report(q("add b merge"))
    q("done a --note accepted")
    with pytest.raises(ValueError, match="依赖已全部完成"):
        q("block b --after a --note workaround")
    assert ids(q("show")) == ["b"]


def test_linked_worktree_shares_live_checkout_location(tmp_path):
    root, second = tmp_path / "main tree", tmp_path / "linked"
    def git(*args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "-c", "core.hooksPath=" + str(tmp_path / "empty-hooks"),
                        "-c", "commit.gpgSign=false", *args], check=True, capture_output=True)
    git("init", str(root))
    (root / "AGENTS.md").write_text("temporary test checkout", encoding="utf-8")
    git("-C", str(root), "add", "AGENTS.md")
    git("-C", str(root), "commit", "-m", "isolated fixture")
    git("-C", str(root), "worktree", "add", "--detach", str(second))
    assert queue_path(root) == queue_path(second) == root.resolve() / ".avera-local/dispatch/queue.sqlite3"
    run("add shared backend --by main --ref spec --note test".split(), queue_path(root))
    assert ids(run(["show"], queue_path(second))) == ["shared"]


def test_summary_full_and_legacy_followup(tmp_path):
    import json
    import sqlite3
    from contextlib import closing
    path = tmp_path / "old.db"
    def command(line):
        return run(line.split(), path, 100)
    for key in ("one", "two"):
        command(f"add {key} backend --by desk --ref spec --note scope --event window")
    command("block one --by lead --event window --note saved")
    with closing(sqlite3.connect(path)) as db:
        for key, body in db.execute("SELECT id,body FROM tasks").fetchall():
            row = json.loads(body)
            row.pop("followup_by", None)
            db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(row), key))
        db.commit()
    before = path.read_bytes()
    data = command("show --full")
    assert [r["followup_by"] for r in data["waiting"]] == ["lead", "desk"]
    assert "1 种事件" in report(data) and "saved" not in report(data)
    assert "window ×2" in report(data)
    assert "saved" in report(data, full=True) and "lead" in report(data, full=True)
    assert path.read_bytes() == before
    assert ids(command("signal window --by lead --note confirmed")) == ["one", "two"]


def test_messages_do_not_release_due_work(q):
    q("add old backend --at 1970-01-01T00:02:00Z")
    q("add next frontend")
    state = q("note next --by side --note handoff", 125)
    assert ids(state, "waiting") == ["old"]
    assert "handoff" in report(state)
    assert "old" in ids(q("tick", 125))


def test_explicit_stall_reminder_is_not_permission(q):
    q("add copy backend")
    q("claim copy")
    assert not q("show", 9999)["alerts"]
    q("block copy --stalled --event checked --note stuck", 10000)
    with pytest.raises(ValueError, match="负责人"):
        q("note copy --by other --progress --note false", 10001)
    q("note copy --stalled --note still", 10200)
    assert not q("show", 10899)["alerts"]
    assert "排查" in report(q("show", 10900))
    data = q("tick", 11800)
    assert "主动报告" in report(data) and ids(data, "waiting") == ["copy"]
    assert not q("note copy --progress --note moving", 11801)["alerts"]
    assert ids(q("show", 20000), "waiting") == ["copy"]
    assert "progress" in report(q("history copy"))

def test_latest_checkpoint_wins_over_old_message(q):
    q("add urgent merge --priority 1 --why blocked")
    q("claim urgent")
    q("note urgent --by peer --note oldmessage")
    data = q("block urgent --event safe --note checkpoint")
    assert "紧急阻塞 · urgent" in report(data)
    ready = q("signal safe --note reviewed")
    assert "checkpoint" in report(ready) and "oldmessage" in report(ready, full=True)
    assert "newmessage" in report(q("note urgent --note newmessage"))
