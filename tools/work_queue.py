"""Local AVera work queue. No network, worker invocation or application access."""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

LANES = ("backend", "frontend", "merge", "ux")
FINAL = {"done", "cancelled"}


def queue_path(root: Path) -> Path:
    # Resolve against the common checkout even from an older linked worktree.
    common = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        encoding="utf-8",
    ).strip()
    git_dir = Path(common).resolve()
    if git_dir.name != ".git" or not (git_dir.parent / "AGENTS.md").is_file():
        raise ValueError("无法确认主工作区，请从主工作区调用，勿创建第二份队列")
    return git_dir.parent / ".avera-local" / "dispatch" / "queue.sqlite3"


def key(raw: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", raw):
        raise argparse.ArgumentTypeError("标识请使用字母、数字、点、短横线或下划线")
    return raw


def nonempty(raw: str) -> str:
    if not raw.strip() or len(raw) > 1000 or not raw.isprintable():
        raise argparse.ArgumentTypeError("请提供一行简短的脱敏说明")
    return raw.strip()


def instant(raw: str) -> int:
    dt = datetime.fromisoformat(raw)
    if not dt.tzinfo:
        raise argparse.ArgumentTypeError("时间须包含时区，如 +08:00")
    return int(dt.timestamp())


def stamp(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def options(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json", action="store_true")
    p.add_argument("--full", action="store_true", help="展开全部在办、可领与等待项")
    commands = p.add_subparsers(dest="op", required=True)
    commands.add_parser("tick", help="检查依赖、期限和可领取工作，绝不自动发出外部请求")
    commands.add_parser("show", help="只读快照，不执行恢复")
    commands.add_parser("history").add_argument("id", type=key)
    for op in ("add", "claim", "note", "prioritize", "yield", "block", "signal", "done", "cancel"):
        sub = commands.add_parser(op)
        sub.add_argument("event" if op == "signal" else "id", type=key)
        sub.add_argument("--by", type=key, required=True)
        if op != "claim":
            sub.add_argument("--note", type=nonempty, required=True)
        if op == "add":
            sub.add_argument("lane", choices=LANES)
            sub.add_argument("--ref", type=nonempty, required=True)
        if op in ("add", "prioritize"):
            sub.add_argument("--priority", type=int, choices=range(4), default=2 if op == "add" else None,
                             required=op == "prioritize")
            sub.add_argument("--why", type=nonempty)
        if op in ("add", "block"):
            sub.add_argument("--after", nargs="+", type=key, default=[])
            sub.add_argument("--event", type=key)
            sub.add_argument("--at", type=instant)
        if op in ("note", "block"):
            marker = sub.add_mutually_exclusive_group()
            marker.add_argument("--stalled", action="store_true", help="标记异常停滞，保留首次时间")
            if op == "note":
                marker.add_argument("--progress", action="store_true", help="确认进展，解除停滞提醒")
        if op == "yield":
            sub.add_argument("--for-task", type=key)
    for name in ("show", "tick"):
        commands.choices[name].add_argument("--full", action="store_true", default=argparse.SUPPRESS)
    return p.parse_args(argv)


def schedule(rows):
    # Count passed delivery opportunities, not wall time spent waiting for external input.
    def rank(r):
        aged = r["skips"] >= 3 and r["priority"] >= 2
        level = 2 if aged else r["priority"]
        return level, not aged, not r["resume"], r["seq"]

    active = {r["lane"]: r for r in rows if r["state"] == "active"}
    ready = sorted((r for r in rows if r["state"] == "ready"), key=rank)
    heads = {}
    for r in ready:
        heads.setdefault(r["lane"], r)
    return active, heads, ready


def read_tasks(db):
    rows = {k: json.loads(raw) for k, raw in db.execute("SELECT id,body FROM tasks")}
    # Older cards released the lane without retaining the follow-up contact.
    legacy = {k for k, r in rows.items() if r["state"] == "waiting" and not r.get("followup_by")}
    if legacy:
        for k, who in db.execute("SELECT id,who FROM log WHERE action='block' ORDER BY rowid DESC"):
            if k in legacy:
                rows[k]["followup_by"] = who
                legacy.remove(k)
                if not legacy:
                    break
        for k in legacy:
            rows[k]["followup_by"] = rows[k]["source"]
    return rows


def update(db, args, now):
    db.execute("BEGIN IMMEDIATE")
    db.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS log (id TEXT, at TEXT, who TEXT, action TEXT, detail TEXT)")
    rows = read_tasks(db)
    dirty = set()
    changes = []
    op = args.op

    def save(r, action, detail, who=None):
        dirty.add(r["id"])
        r["updated"] = stamp(now)
        db.execute("INSERT INTO log VALUES (?,?,?,?,?)",
                   (r["id"], stamp(now), who or args.by, action, detail))
        changes.append([r["id"], action])

    def task(tid):
        if tid not in rows:
            raise ValueError(f"未登记 {tid}")
        return rows[tid]

    def waits(r):
        if args.at is not None and args.at <= now:
            raise ValueError("复查时间必须在将来")
        if op == "block" and not (args.event or args.at or args.after):
            raise ValueError("挂起必须提供恢复条件")
        def check(dep, seen):
            if dep == r["id"]:
                raise ValueError("依赖成环")
            if dep in seen:
                return
            seen.add(dep)
            item = task(dep)
            if item["state"] == "cancelled":
                raise ValueError("依赖已取消，需重新评估")
            for ancestor in item["after"]:
                check(ancestor, seen)
        seen = set()
        for dep in args.after:
            check(dep, seen)
        if op == "block" and not (args.at or args.event) and all(
                task(dep)["state"] == "done" for dep in args.after):
            raise ValueError("依赖已全部完成，请核对实际阻塞原因")
        r.update(after=list(dict.fromkeys(args.after)), event=args.event, at=args.at,
                 state="waiting", owner=None, followup_by=args.by)

    def wake():
        if op == "note":  # A message must not reschedule unrelated work.
            return
        for r in rows.values():
            if r["state"] != "waiting":
                continue
            if r["event"] or (r["at"] is not None and now < r["at"]):
                continue
            if any(task(d)["state"] != "done" for d in r["after"]):
                continue
            r.pop("followup_by", None)
            r.update(state="ready", at=None)
            save(r, "ready", "条件齐备，领取后先复核现场", "queue")

    wake()
    if op in ("add", "prioritize") and args.priority < 2 and not args.why:
        raise ValueError("P0/P1 必须单列影响、紧急依据或用户明确要求")
    if op == "add":
        if args.id in rows:
            raise ValueError("编号已存在，请核对原卡并使用 note，不能覆盖或重复派发")
        r = dict(id=args.id, seq=len(rows)+1, lane=args.lane, source=args.by, ref=args.ref,
                 goal=args.note, note=args.note, priority=args.priority, why=args.why,
                 skips=0, resume=False, created=stamp(now))
        waits(r)
        rows[r["id"]] = r
        save(r, "add", json.dumps(r, ensure_ascii=False))
    elif op == "signal":
        targets = [r for r in rows.values() if r["state"] == "waiting" and r["event"] == args.event]
        if not targets:
            raise ValueError("无对应等待项，未缓存旧信号")
        for r in targets:
            r["event"] = None
            save(r, "signal", f"{args.event} {args.note}")
    elif op != "tick":
        r = task(args.id)
        if r["state"] in FINAL:
            raise ValueError("已结项，补充工作另建关联项")
        if op in ("note", "block") and (args.stalled or getattr(args, "progress", False)):
            if (r["owner"] or r.get("followup_by") or r["source"]) != args.by:
                raise ValueError("仅负责人可标记或解除停滞")
            if args.stalled:
                r.setdefault("stalled_since", now)
            else:
                r.pop("stalled_since", None)
            save(r, "stalled" if args.stalled else "progress", args.note)
        if op == "claim":
            active, heads, _ = schedule(rows.values())
            lane = r["lane"]
            if lane in active:
                raise ValueError(f"该角色正在处理 {active[lane]['id']}，先在安全点交接")
            if heads.get(lane) is not r:
                raise ValueError("未满足恢复条件或尚未排到该项")
            if (lane == "backend" and r["priority"] >= 2 and "merge" in heads
                    and "merge" not in active):
                raise ValueError("优先收回可整合成果，若有阻塞请先登记恢复条件")
            r.update(state="active", owner=args.by, resume=False, skips=0)
            save(r, "claim", r["note"])
        elif op == "note":
            save(r, "note", args.note)
            r["latest"] = args.note
            r.pop("checkpoint_newer", None)
        elif op == "prioritize":
            r.update(priority=args.priority, why=args.why)
            save(r, op, f"P{r['priority']} {args.why or ''} {args.note}")
        else:
            if r["state"] == "active" and r["owner"] != args.by:
                raise ValueError("不可代替当前负责人改写执行状态")
            if op in ("yield", "done") and r["state"] != "active":
                raise ValueError("仅在办卡可以交回或验收")
            if op == "block":
                resume = r["state"] == "active" or r["resume"]
                waits(r)
                r.update(resume=resume, skips=0)
                save(r, op, json.dumps([args.note, r["after"], r["event"], r["at"]], ensure_ascii=False))
            elif op == "yield":
                if args.for_task:
                    target = task(args.for_task)
                    if (target["state"] != "ready" or target["lane"] != r["lane"]
                            or target["priority"] >= min(2, r["priority"])
                            or schedule(rows.values())[1].get(r["lane"]) is not target):
                        raise ValueError("只允许为排首位且更紧急的 P0/P1 让路")
                r.update(state="ready", resume=True, owner=None)
                save(r, op, f"{args.for_task or 'handoff'} {args.note}")
            else:
                if op == "done":
                    for other in rows.values():
                        if other["state"] == "ready" and other["lane"] == r["lane"]:
                            other["skips"] += 1
                            dirty.add(other["id"])
                r.update(state="done" if op == "done" else "cancelled", owner=None)
                save(r, op, args.note)
            r["note"] = args.note
            if r.get("latest"):
                r["checkpoint_newer"] = True
    wake()
    for tid in dirty:
        db.execute("INSERT OR REPLACE INTO tasks VALUES (?,?)", (tid, json.dumps(rows[tid], ensure_ascii=False)))
    db.commit()
    return list(rows.values()), changes

def run(argv, path, now=None):
    args = options(argv)
    now = int(time.time()) if now is None else now
    changes = []
    if args.op in ("show", "history"):
        if not path.is_file():
            raise ValueError("未找到本地队列，请核对主工作区与交接，切勿从副本另开")
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            if args.op == "history":
                return {"history": list(db.execute(
                    "SELECT at,who,action,detail FROM log WHERE id=? ORDER BY rowid", (args.id,)))}
            db.execute("BEGIN")
            rows = list(read_tasks(db).values())
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=8)) as db:
            rows, changes = update(db, args, now)
    active, heads, ready = schedule(rows)
    cancelled = {r["id"] for r in rows if r["state"] == "cancelled"}
    waiting = sorted((r for r in rows if r["state"] == "waiting"), key=lambda t: t["seq"])
    alerts = []
    for lane, head in heads.items():
        current = active.get(lane)
        if current and head["priority"] < min(2, current["priority"]):
            alerts.append(f"P{head['priority']} {head['id']} 等待 {current['id']} 安全交接")
    if "merge" in heads and "merge" not in active:
        alerts.append("主线优先整合 " + heads["merge"]["id"] + "，有阻塞先登记并释放")
    if sum(r["lane"] == "merge" for r in ready + list(active.values())) >= 2:
        alerts.append("已有多批待收尾，前端先补交付缺口，暂停扩展无关候选")
    for r in rows:
        if "stalled_since" in r and r["state"] not in FINAL:
            minutes = (now - r["stalled_since"]) // 60
            if minutes >= 15:
                who = r["owner"] or r.get("followup_by") or r["source"]
                action = "主动报告影响与可选方案" if minutes >= 30 else "排查阻塞原因"
                alerts.append(f"{r['id']} {who} 异常停滞 {minutes} 分钟，请{action}")
    for r in waiting:
        if cancelled.intersection(r["after"]):
            alerts.append(r["id"]+" 依赖已取消，请重排，禁止按成功放行")
    return dict(active=list(active.values()), ready=ready, waiting=waiting, alerts=alerts, changes=changes)


def report(data, full=False):
    if "history" in data:
        return "\n".join(" ".join(row) for row in data["history"]) or "没有该编号的记录"
    lines = list(data["alerts"])
    if data["changes"]:
        lines.append("本次变化  " + "  ".join(f"{k} {action}" for k, action in data["changes"]))
    if not full:
        active, ready, waiting = (data[k] for k in ("active", "ready", "waiting"))
        lines.append(f"在办 {len(active)} · 可领 {len(ready)} · 等待 {len(waiting)}")
        heads = {}
        for r in ready:
            heads.setdefault(r["lane"], r)
        for r in [*active, *heads.values()]:
            status = r["owner"] or "候选"
            note = r["note"] if r.get("checkpoint_newer") else (r.get("latest") or r["note"])
            brief = note if len(note) <= 72 else note[:71] + "…"
            lines.append(f"{r['lane']} P{r['priority']} {r['id']} {status} · {brief}")
        if waiting:
            events = Counter(r["event"] for r in waiting if r["event"])
            deps = sum(bool(r["after"]) for r in waiting)
            timers = sum(r["at"] is not None for r in waiting)
            lines.append(f"等待条件 · {len(events)} 种事件 · {deps} 项含依赖 · {timers} 项定时")
            common = [f"{event} ×{count}" for event, count in events.most_common(3) if count > 1]
            if common:
                lines.append("共同等待 · " + " · ".join(common))
            urgent = [r["id"] for r in waiting if r["priority"] < 2]
            if urgent:
                lines.append("紧急阻塞 · " + " · ".join(urgent))
        lines.append("展开全部用 show --full，查原记录用 history 编号")
        return "\n".join(lines)
    for name, title in (("active", "在办"), ("ready", "可领"), ("waiting", "等待")):
        lines.append(f"{title}  {len(data[name])}")
        for r in data[name]:
            flags = [r["owner"] or r.get("followup_by", ""), "续做" if r["resume"] else "",
                     "久候" if r["skips"] >= 3 else "", r["event"] or "",
                     stamp(r["at"]) if r["at"] is not None else ""]
            if r["after"] and name == "waiting":
                flags.append("依赖 " + ",".join(r["after"]))
            lines.append(f"  {r['lane']} P{r['priority']} {r['id']} " + " ".join(filter(None, flags)))
            lines.append("    " + r["note"] + " [" + r["ref"] + "]")
            if r.get("latest"):
                lines.append("    补充 " + r["latest"])
            if r.get("why"):
                lines.append("    排期依据 " + r["why"])
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        output = run(sys.argv[1:], queue_path(Path(__file__).resolve().parents[1]))
        print(json.dumps(output, ensure_ascii=False) if "--json" in sys.argv else report(output, full="--full" in sys.argv))
    except (OSError, subprocess.CalledProcessError, ValueError, sqlite3.Error) as error:
        sys.exit(str(error))
