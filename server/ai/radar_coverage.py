"""Bounded per-target coverage, independent of which works the viewer wants."""
import json
from collections import Counter
from dataclasses import dataclass, field

SOURCES = ("avbase", "javdb", "javbus", "r18dev_local", "plugin", "fanza", "javdatabase")
CONTINUATION = "仍有较早的作品未查完"


def unpack(raw):
    try:
        obj = json.loads(raw or "{}")
        return obj if isinstance(obj, dict) else {}
    except (ValueError, TypeError):
        return {}


def merge_sources(old, new):
    return ", ".join(dict.fromkeys(part.strip() for value in (old, new)
                                    for part in (value or "").split(",") if part.strip()))


def positions(scope):
    return {name: pos["page"] for name in ("avbase", "javdb", "javbus", "javdatabase")
            if isinstance((pos := scope.get(name)), dict)
            and type(pos.get("page")) is int and 1 < pos["page"] < 1000000}


def public(raw, name):
    """No URLs, aliases, anchors or untrusted source messages leave the cursor."""
    state = unpack(raw).get(name)
    if not isinstance(state, dict):
        return None
    report = state.get("_coverage")
    report = report if isinstance(report, dict) else {}
    output = {"next_pages": positions(state), "legacy": not report}
    if report.get("prefix_missing") is True:
        output["prefix_missing"] = True
    if not report and not output["next_pages"]:
        return None
    for key in ("scanned", "expected", "unique", "owned", "filtered", "folded", "eligible", "batches"):
        val = report.get(key)
        if type(val) is int and 0 <= val < 10**8:
            output[key] = val
    for key in ("counts", "exclusive", "problems"):
        values = report.get(key, {})
        if isinstance(values, dict):
            output[key] = {k: v for k, v in values.items() if k in SOURCES and (
                (key != "problems" and type(v) is int and 0 <= v < 10**8) or
                (key == "problems" and v in ("unavailable", "changed", "login", "cooldown", "interrupted", "identity", "timeout", "limited")))}
    if report.get("phase") in ("continuing", "incomplete", "checked"):
        output["phase"] = report["phase"]
    if report.get("incremental") is True:
        output["incremental"] = True
    if isinstance(report.get("incremental_sources"), list):
        output["incremental_sources"] = [k for k in ("javdb", "javbus") if k in report["incremental_sources"]]
    statuses = report.get("statuses")
    if isinstance(statuses, dict):
        output["statuses"] = {k: v for k, v in statuses.items() if k in SOURCES and
                              v in ("checked", "not_ready", "deferred", "standby", "no_link", "no_match", "pending", "partial", "unavailable")}
    if not report:
        av = state.get("avbase")
        if isinstance(av, dict) and type(av.get("count")) is int and 0 < av["count"] < 10**8:
            output["scanned"] = av["count"]
    return output


def classify(reason):
    if "同名" in reason or "身份" in reason:
        return "identity"
    if "超时" in reason:
        return "timeout"
    if "限流" in reason:
        return "limited"
    if "登录" in reason or "验证" in reason:
        return "login"
    if "冷却" in reason:
        return "cooldown"
    if "变化" in reason or "重复" in reason:
        return "changed"
    if "后续" in reason or "重试" in reason:
        return "interrupted"
    return "unavailable"


@dataclass
class Scan:
    # These sets belong to this job. The independent catalogue has its own retention scope.
    seen: set = field(default_factory=set)
    counts: dict = field(default_factory=dict)
    decisions: Counter = field(default_factory=Counter)
    batches: int = 0
    added: int = 0
    problems: dict = field(default_factory=dict)
    statuses: dict = field(default_factory=dict)
    head: str = ""
    heads: dict = field(default_factory=dict)
    incremental_sources: set = field(default_factory=set)
    av_incremental: bool = False

    def accept(self, found):
        self.batches += 1
        for number, row in found.items():
            for part in str(row.get("source") or "").split(","):
                source = part.strip().lower()
                self.counts.setdefault(source if source in SOURCES else "plugin", set()).add(number)
        new = [item for key, item in found.items() if key not in self.seen]
        self.seen.update(found)
        return new

    def finish(self, scope, error):
        details = scope.pop("_sample", {})
        self.problems.update(details.get("problems", {}))
        self.statuses.update(details.get("statuses", {}))
        self.head = details.get("head") or self.head
        phase = "continuing" if (positions(scope) and error.startswith(CONTINUATION)) else "incomplete" if error or self.problems else "checked"
        report = dict(phase=phase, unique=len(self.seen.union(*self.counts.values())), batches=self.batches,
                      counts={k: len(v) for k, v in self.counts.items()}, problems=self.problems,
                      **self.decisions)
        occurrences = Counter(k for numbers in self.counts.values() for k in numbers)
        report["exclusive"] = {site: sum(occurrences[k] == 1 for k in numbers)
                               for site, numbers in self.counts.items()}
        report["statuses"] = self.statuses
        if self.head:
            report["head"] = self.head
        self.heads.update(details.get("heads", {}))
        report["heads"] = self.heads
        self.incremental_sources.update(details.get("incremental_sources", []))
        report["incremental_sources"] = sorted(self.incremental_sources)
        self.av_incremental |= bool(details.get("incremental"))
        if self.av_incremental:
            report["incremental"] = True
        for key in ("scanned", "expected"):
            if details.get(key):
                report[key] = details[key]
        scope["_coverage"] = report
        return report
