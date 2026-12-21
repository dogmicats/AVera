"""Owner-scoped, bounded online subtitle review. Nothing in a trial becomes a library track."""
from __future__ import annotations

from collections import Counter
import hashlib
import math
import queue
import threading
import time
import uuid

import httpx

from server.ai.avsubtitles_site import SiteIssue
from server.ai.subtitle_evidence import family
from server.ai.subtitle_providers import lang_tag_of
from server.db.canonical import code_search_variants
from server.media.classifier import catalog_content_type


def _key():
    return uuid.uuid4().hex


def _normalized_candidate_name(name: object) -> str:
    raw = str(name or "").replace("\\", "/")
    return " ".join(raw.rsplit("/", 1)[-1].strip().casefold().split())


def _failure(exc):
    if isinstance(exc, SiteIssue):
        return exc.state, str(exc)
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "timeout", "来源响应超时，其他结果仍可使用。"
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
        return "limited", "该站正在限流，请稍后重试。"
    if "验证码" in str(exc) or "captcha" in str(exc).lower():
        return "captcha", "请先完成这个来源的验证。"
    if isinstance(exc, ValueError) and str(exc).startswith(("正文语言", "没有可核对", "没有足够的正文",
                                                           "没有可读取", "这份字幕与", "没有可用")):
        return "error", str(exc)[:90]
    return "error", "暂时无法读取。可重试这一项或选择其他来源。"


class Review:
    def __init__(self, user, meta, q, language, lab):
        self.owner = user
        self.meta = meta
        self.key = _key()
        self.q = q
        self.lang = language
        self.lab = lab
        self.sites = {}
        self.rows = {}
        self.candidates = {}
        self.checked = {}
        self.quick_save_intents: dict[str, object] = {}
        self.expires = time.monotonic() + 1200

    def running(self):
        return (any(x["state"] in ("waiting", "searching") for x in self.sites.values())
                or any(x["state"] in ("checking", "waiting", "downloading", "saving") for x in self.rows.values()))

    def public(self):
        # Never include the signed provider reference, decoded text, remote address, file path or session.
        hint = ("试查结果保留 20 分钟，重启后清空。不会加入片库。"
                if self.lab else "同一编号可能有多个剪辑，保存后仍可在播放器选择原字幕。")
        if not self.meta.get("runtime_sec"):
            hint += "没有可核对的本片实测时长。"
        items = sorted((dict(x) for x in self.rows.values()),
                       key=lambda x: (x["score_kind"] != "full", -x["score"], x["name"]))
        providers = []
        for site in self.sites.values():
            public = dict(site)
            until = public.pop("_until", None)
            if until is not None:
                public["retry_after"] = max(0, math.ceil(until - time.monotonic()))
            providers.append(public)
        return dict(id=self.key, q=self.q, lab=self.lab, running=self.running(), hint=hint,
                    providers=providers, items=items)


class SubtitleReview:
    # Providers with strict per-day download quotas stay on-demand to avoid burning the user's daily quota on search.
    _DAILY_QUOTA_PROVIDERS = frozenset({"avsubtitles"})
    _AUTO_WORKERS = 3

    def __init__(self, service):
        self.service = service
        self.lock = threading.RLock()
        self.sessions = {}
        self.legacy_checked = {}
        self.active = 0
        self.slots = threading.BoundedSemaphore(4)
        self.stop = threading.Event()
        self.threads = set()
        self._auto_queue: queue.Queue = queue.Queue()
        self._auto_threads: list[threading.Thread] = []

    def _prune(self):
        self.legacy_checked = {k: v for k, v in self.legacy_checked.items() if v[0] > time.monotonic()}
        for key, row in list(self.sessions.items()):
            if row.expires <= time.monotonic() and not row.running():
                del self.sessions[key]

    def remember(self, user, ck, provider, ref, data, lang):
        """Old score and save routes are separate requests. Never share checked content across users."""
        with self.lock:
            self._prune()
            key = user, ck, provider, hashlib.sha256(ref.encode()).digest()
            self.legacy_checked[key] = (time.monotonic() + 600, data, lang)
            while len(self.legacy_checked) > 42 or sum(len(v[1]) for v in self.legacy_checked.values()) > 16 * 1024**2:
                del self.legacy_checked[next(iter(self.legacy_checked))]

    def recalled(self, user, ck, provider, ref):
        with self.lock:
            self._prune()
            entry = self.legacy_checked.get((user, ck, provider, hashlib.sha256(ref.encode()).digest()))
            return entry[1:] if entry else None

    def _spawn(self, fn, *args):
        def run():
            try:
                with self.slots:
                    if not self.stop.is_set():
                        fn(*args)
            finally:
                with self.lock:
                    self.active -= 1
                    self.threads.discard(threading.current_thread())

        if self.stop.is_set():
            raise ValueError("服务器正在重连，请稍后再试。")
        thread = threading.Thread(target=run, name="subtitle-review", daemon=True)
        self.threads.add(thread)
        self.active += 1
        try:
            thread.start()
        except BaseException:
            self.active -= 1
            self.threads.discard(thread)
            raise

    def close(self):
        with self.lock:
            self.stop.set()
            current = list(self.threads)
            auto_threads = list(self._auto_threads)
        for thread in current:
            thread.join(timeout=2)
        for thread in auto_threads:
            if thread is not threading.current_thread():
                thread.join(timeout=2)
        with self.lock:
            self._auto_threads.clear()
            self.sessions.clear()
            self.legacy_checked.clear()

    def _find(self, user, key):
        self._prune()
        review = self.sessions.get(key)
        if not review or review.owner != user:
            raise KeyError()
        return review

    def get(self, user, key):
        with self.lock:
            return self._find(user, key)

    def saved_trials(self, user):
        with self.lock:
            self._prune()
            return [{"id": r.key, "q": r.q, "saved": sum(x["state"] == "saved" for x in r.rows.values())}
                    for r in reversed(self.sessions.values()) if r.lab and r.owner == user]

    def erase(self, user, key):
        with self.lock:
            r = self._find(user, key)
            if not r.lab or r.running():
                raise ValueError("请等待试查结束后再清理。")
            del self.sessions[key]

    def start(self, user, meta, q, language, lab=False):
        with self.lock:
            self._prune()
            for old in reversed(self.sessions.values()):
                if (old.owner, old.meta, old.q, old.lang, old.lab) == (user, meta, q, language, lab):
                    return old.public()
            own = [r for r in self.sessions.values() if r.owner == user]
            if len(own) >= 10:
                idle = next((r for r in own if not r.running() and not r.checked), None)
                if idle:
                    del self.sessions[idle.key]
                else:
                    raise ValueError("已有多次试查，请稍后再试或清理不用的临时结果。")
            if len(self.sessions) >= 40 or self.active >= 12 or sum(r.running() for r in own) >= 3:
                raise ValueError("字幕来源正在处理其他请求，稍后再试。")
            review = Review(user, meta, q, language, lab)
            self.sessions[review.key] = review
            from server.ai.subtitles import NATIVE_CN_TYPES
            ct = catalog_content_type(meta.get("content_type"))
            for provider in self.service.providers.all():
                pid = provider.provider_id
                if lab and pid != "avsubtitles":
                    continue
                state = "waiting"
                if ct in NATIVE_CN_TYPES:
                    state = "unsupported"
                elif ct in {"anime", "western"}:
                    if pid not in {"xunlei", "subtitlecat"}:
                        state = "unsupported"
                elif not provider.enabled_by_default:
                    state = "disabled"
                review.sites[pid] = dict(id=pid, name=provider.display_name, state=state, counts={})
                if state == "waiting":
                    self._spawn(self._search, review, pid)
            return review.public()

    def _search(self, r, pid):
        with self.lock:
            site = r.sites[pid]
            site.update(state="searching", message="")
        try:
            provider = self.service.providers.get(pid)
            if not provider:
                raise SiteIssue("disabled", "此来源已停用。")
            queries = code_search_variants(r.q, max_variants=2) or [r.q]
            results = list(provider.search(queries[0]))
            if len(queries) > 1:
                if pid == "avsubtitles":
                    if not results:
                        try:
                            results.extend(provider.search(queries[1]))
                        except Exception:
                            pass
                else:
                    for alt_q in queries[1:]:
                        try:
                            results.extend(provider.search(alt_q))
                        except Exception:
                            pass
            unique: list[tuple[dict, str]] = []
            seen_names: dict[tuple[str, str, str], int] = {}
            for candidate in results[:48]:
                data = candidate.to_dict(number=r.meta["number"], title=r.meta.get("title", ""))
                if data["provider"] != pid:
                    continue
                tag = data.get("lang_tag") or lang_tag_of(data["lang"], data["name"])
                dedup_key = (pid, _normalized_candidate_name(data.get("name")), tag)
                pos = seen_names.get(dedup_key)
                if pos is None:
                    seen_names[dedup_key] = len(unique)
                    unique.append((data, tag))
                elif float(data.get("score") or 0) > float(unique[pos][0].get("score") or 0):
                    unique[pos] = (data, tag)
            items = {}
            counts = Counter()
            for data, tag in unique:
                group = family(tag)
                counts[group or "other"] += 1
                if r.lang != "all" and group != r.lang:
                    continue
                item = {k: data[k] for k in ("provider", "name", "lang", "lang_tag", "score", "score_kind", "reasons")}
                item.update(state="found", id=_key())
                if data.get("note"):
                    item["reasons"] = [*item["reasons"], data["note"][:140]]
                items[data["ref"]] = (data, item)
            new_rows = []
            with self.lock:
                previous = {v["ref"] for v in r.candidates.values()}
                for ref, (data, row) in items.items():
                    if ref not in previous:
                        r.rows[row["id"]] = row
                        r.candidates[row["id"]] = data
                        new_rows.append(row)
                site.pop("_until", None)
                site.update(state="ready" if items else "empty", counts=dict(counts),
                            message="这个来源有其他语言的字幕。" if counts and not items else "")
                provider_obj = self.service.providers.get(pid)
                has_daily_quota = pid in self._DAILY_QUOTA_PROVIDERS or bool(getattr(provider_obj, "daily_quota", False))
                if new_rows and not r.lab and not has_daily_quota and not self.stop.is_set():
                    ranked = sorted(
                        new_rows,
                        key=lambda row: (-int(row.get("score") or 0), str(row.get("name") or "")),
                    )
                    for row in ranked:
                        row.update(state="waiting", wait_seconds=0, message="")
                        self._auto_queue.put((r, row["id"]))
                    self._ensure_auto_workers()
        except Exception as exc:
            state, message = _failure(exc)
            with self.lock:
                if state == "limited":
                    self._hold(r, pid, exc)
                else:
                    site.update(state="error" if state == "busy" else state, message=message)

    def _ensure_auto_workers(self):
        self._auto_threads = [t for t in self._auto_threads if t.is_alive()]
        while len(self._auto_threads) < self._AUTO_WORKERS and not self.stop.is_set():
            worker = threading.Thread(
                target=self._auto_worker,
                name=f"subtitle-auto-check-{len(self._auto_threads) + 1}",
                daemon=True,
            )
            self._auto_threads.append(worker)
            worker.start()

    def _auto_worker(self):
        while not self.stop.is_set():
            try:
                r, key = self._auto_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                with self.lock:
                    row = r.rows.get(key)
                    if not row or row.get("state") != "waiting":
                        run = False
                    else:
                        site = r.sites.get(row.get("provider"), {})
                        if site.get("_until", 0) > time.monotonic():
                            row.update(state="failed", wait_seconds=0, message=site.get("message") or "该站正在限流，请稍后重试。")
                            run = False
                        else:
                            row.update(state="checking", wait_seconds=0, message="")
                            run = True
                if run:
                    self._check(r, key)
            except Exception:
                pass
            finally:
                self._auto_queue.task_done()

    def _hold(self, source, pid, exc):
        """Propagate the site wait across open reviews without invalidating already verified bytes."""
        until = time.monotonic() + getattr(exc, "retry_after", 90)
        for session in self.sessions.values():
            site = session.sites.get(pid)
            if site and (session is source or site["state"] in ("empty", "ready", "limited")):
                site.update(state="limited", message=_failure(exc)[1],
                            _until=max(until, site.get("_until", 0)))

    def _check(self, r, key):
        row = r.rows[key]
        def progress(phase, left):
            with self.lock:
                if self.stop.is_set():
                    raise InterruptedError()
                row.update(state=phase, wait_seconds=left)
        quick_authorize = None
        try:
            scores, raw = self.service._measure_candidate(r.candidates[key], r.meta, progress=progress)
            with self.lock:
                used = sum(len(buf) for review in self.sessions.values() for buf in review.checked.values())
                if used + len(raw) > 48 * 1024 * 1024:
                    raise SiteIssue("error", "临时区已满，请清理不再使用的试查或稍后再试。")
                tag = scores["lang_tag"]
                if r.candidates[key].get("note"):
                    scores["reasons"].append(r.candidates[key]["note"][:140])
                row.update(scores, state="verified", wait_seconds=0, message="")
                if tag in ("cht", "chs") and scores["detail"].get("script"):
                    row["lang"] = "简体中文" if tag == "chs" else "繁体中文"
                r.checked[key] = raw
                quick_authorize = r.quick_save_intents.pop(key, None)
        except Exception as exc:
            with self.lock:
                state, reason = _failure(exc)
                row.update(state="failed", wait_seconds=0, message=reason)
                r.quick_save_intents.pop(key, None)
                if state == "limited":
                    self._hold(r, row["provider"], exc)
            return
        if quick_authorize is not None:
            self._finish_quick_save(r, key, quick_authorize)

    def _quick_save(self, r, key):
        if key not in r.rows or key not in r.candidates:
            with self.lock:
                r.quick_save_intents.pop(key, None)
            return
        self._check(r, key)

    def _finish_quick_save(self, r, key, authorize):
        with self.lock:
            row = r.rows.get(key)
            if not row or row.get("state") != "verified" or key not in r.checked:
                return
            row.update(state="saving", message="")
            raw = r.checked[key]
        try:
            authorize()
            if r.lab:
                value = hashlib.sha256(raw).hexdigest()
            else:
                candidate = r.candidates[key]
                result = self.service.save_online_subtitle(
                    canonical_key=r.meta["canonical_key"],
                    provider=candidate["provider"], name=candidate["name"], ref=candidate["ref"],
                    _checked_raw=raw, _checked_lang=row["lang_tag"], _check_active=authorize,
                    _managed_only=True,
                )
                value = result["subtitle_id"]
        except Exception:
            with self.lock:
                row = r.rows.get(key)
                if row:
                    row.update(state="verified", message="未保存。请确认权限、作品和空间后再试。")
            return
        with self.lock:
            row = r.rows.get(key)
            if row:
                row.update(state="saved", receipt=value,
                           message="已存入临时区。" if r.lab else "已加入影片字幕，原选择保留。")

    def action(self, user, session, op, key, authorize):
        with self.lock:
            r = self._find(user, session)
            if op in ("retry", "check"):
                pid = key if op == "retry" else r.rows.get(key, {}).get("provider")
                if r.sites.get(pid, {}).get("_until", 0) > time.monotonic():
                    raise ValueError(r.sites[pid]["message"])
            if op == "retry":
                site = r.sites.get(key)
                if not site or site["state"] in ("disabled", "unsupported", "ready"):
                    raise ValueError("当前来源无需重试。")
                if site["state"] not in ("waiting", "searching"):
                    if self.active >= 12:
                        raise ValueError("请求较多，请稍后再试。")
                    site.pop("_until", None)
                    site.update(state="waiting", message="")
                    self._spawn(self._search, r, key)
                return r.public()
            row = r.rows.get(key)
            if not row:
                raise KeyError()
            if op == "check":
                if row["state"] not in ("found", "failed", "waiting"):
                    return r.public()
                is_quota_site = row.get("provider") in self._DAILY_QUOTA_PROVIDERS
                busy_manual = is_quota_site and any(
                    q.owner == user and any(
                        v.get("provider") == row.get("provider") and v["state"] in ("checking", "waiting", "downloading")
                        for v in q.rows.values()
                    )
                    for q in self.sessions.values()
                )
                if self.active >= 12 or busy_manual:
                    raise ValueError("上一份还在核对，请等它完成。")
                row.update(state="checking", message="")
                self._spawn(self._check, r, key)
                return r.public()
            if op == "quick_save":
                if row["state"] in ("saved", "saving"):
                    return r.public()
                if row["state"] in ("found", "failed"):
                    if key not in r.candidates:
                        raise KeyError()
                    if self.active >= 12:
                        raise ValueError("请求较多，请稍后再试。")
                    r.quick_save_intents[key] = authorize
                    row.update(state="checking", message="")
                    self._spawn(self._quick_save, r, key)
                    return r.public()
                if row["state"] in ("checking", "waiting", "downloading"):
                    r.quick_save_intents[key] = authorize
                    return r.public()
                if row["state"] != "verified" or key not in r.checked:
                    raise ValueError("请先重新核对。")
            if op != "save" and op != "quick_save":
                raise ValueError("请先核对这份字幕的正文。")
            if key not in r.checked:
                raise ValueError("请先核对这份字幕的正文。")
            if row["state"] in ("saved", "saving"):
                return r.public()
            if row["state"] != "verified":
                raise ValueError("请先重新核对。")
            row.update(state="saving")
            raw = r.checked[key]
        try:
            authorize()
            if r.lab:
                # A standalone, owner-private memory shelf. Its only persistence is the review lifetime.
                value = hashlib.sha256(raw).hexdigest()
            else:
                candidate = r.candidates[key]
                result = self.service.save_online_subtitle(canonical_key=r.meta["canonical_key"],
                            provider=candidate["provider"], name=candidate["name"], ref=candidate["ref"],
                            _checked_raw=raw, _checked_lang=row["lang_tag"], _check_active=authorize,
                            _managed_only=True)
                value = result["subtitle_id"]
        except Exception:
            with self.lock:
                row.update(state="verified", message="未保存。请确认权限、作品和空间后再试。")
            raise
        with self.lock:
            row.update(state="saved", receipt=value, message="已存入临时区。" if r.lab else "已加入影片字幕，原选择保留。")
            return r.public()
