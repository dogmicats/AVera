// ==UserScript==
// @name         AVera Browser Companion (浏览器伴侣)
// @namespace    https://github.com/dogmicats/AVera
// @version      1.0.3
// @description  在 JavDB / JavBus / AVBase / JavLibrary / DMM / MissAV 实时叠加 AVera 库内状态与统一画质徽章（已在库 / 可洗版 / 订阅池 / 已忽略），支持动态懒加载补徽章、隐藏已有、可视化连接配置、单片一键建档刮削入库、直达 AVera 详情与多页温和导入。
// @author       AVera Contributors
// @license      PolyForm-Noncommercial-1.0.0
// @updateURL    https://raw.githubusercontent.com/dogmicats/AVera/main/apps/userscript/avera-companion.user.js
// @downloadURL  https://raw.githubusercontent.com/dogmicats/AVera/main/apps/userscript/avera-companion.user.js
// @match        https://javdb.com/*
// @match        https://*.javdb.com/*
// @match        https://javdb*.com/*
// @match        https://www.javbus.com/*
// @match        https://*.javbus.com/*
// @match        https://*.busjav.*/*
// @match        https://www.avbase.net/*
// @match        https://www.javlibrary.com/*
// @match        https://*.javlibrary.com/*
// @match        https://www.dmm.co.jp/*
// @match        https://missav.com/*
// @match        https://missav.ws/*
// @match        https://missav.ai/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @connect      127.0.0.1
// @connect      localhost
// @connect      *
// ==/UserScript==

(function () {
  "use strict";

  const CODE_RE = /\b([A-Z]{2,8}-?\d{2,6})\b/i;
  const getBase = () => (GM_getValue("avera_base", "http://127.0.0.1:8780") || "").replace(/\/+$/, "");
  const getToken = () => (GM_getValue("avera_token", "") || "").trim();
  const getHideOwned = () => Boolean(GM_getValue("avera_hide_owned", false));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function normalizeCode(raw) {
    const s = String(raw || "").trim().toUpperCase();
    const m = s.match(/([A-Z]{2,8})-?(\d{2,6})/);
    if (!m) return "";
    return `${m[1]}-${m[2]}`;
  }

  function averaRequest(method, path, payload) {
    return new Promise((resolve, reject) => {
      const token = getToken();
      const base = getBase();
      if (!base) {
        reject(new Error("未配置 AVera 服务地址"));
        return;
      }
      GM_xmlhttpRequest({
        method,
        url: `${base}/api/v1${path}`,
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        data: payload !== undefined ? JSON.stringify(payload) : undefined,
        timeout: 25000,
        onload: (res) => {
          try {
            const data = JSON.parse(res.responseText || "{}");
            if (res.status >= 200 && res.status < 300) resolve(data);
            else reject(new Error(data.detail || `HTTP ${res.status}`));
          } catch (e) {
            reject(e);
          }
        },
        ontimeout: () => reject(new Error("连接 AVera 超时")),
        onerror: () => reject(new Error("无法连接到 AVera 服务，请核对地址与令牌")),
      });
    });
  }

  const averaGet = (path) => averaRequest("GET", path);
  const averaPost = (path, payload) => averaRequest("POST", path, payload);

  function injectStyle() {
    if (document.getElementById("avera-us-style")) return;
    const style = document.createElement("style");
    style.id = "avera-us-style";
    style.textContent = `
      .avera-badge-wrap {
        position: absolute; top: 8px; left: 8px; z-index: 25;
        display: flex; flex-wrap: wrap; gap: 4px; max-width: calc(100% - 16px);
        pointer-events: none;
      }
      .avera-badge {
        padding: 3px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
        backdrop-filter: blur(8px); border: 1px solid rgba(255,255,255,0.22);
        color: #fff; background: rgba(11,11,15,0.86); line-height: 1.25;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      }
      .avera-badge.owned { background: rgba(217,83,130,0.94); }
      .avera-badge.upgrade { background: rgba(212,145,59,0.95); color: #1A1105; border-color: rgba(244,201,126,0.75); }
      .avera-badge.wanted { background: rgba(78,122,230,0.92); color: #fff; }
      .avera-badge.tomb { background: rgba(90,90,104,0.88); color: #d0d0d8; }
      .avera-badge.mark { background: rgba(18,16,22,0.88); color: #FF9EBF; border-color: rgba(255,158,191,0.4); }
      .avera-card-dimmed { opacity: 0.24 !important; filter: grayscale(0.65); transition: opacity 0.2s; }
      .avera-card-dimmed:hover { opacity: 0.92 !important; filter: none; }
      .avera-float-bar {
        position: fixed; right: 18px; bottom: 18px; z-index: 99999;
        display: flex; flex-wrap: wrap; align-items: center; gap: 7px; max-width: calc(100vw - 36px);
        padding: 9px 12px; border-radius: 18px;
        background: rgba(16,14,21,0.94); border: 1px solid rgba(242,140,176,0.42);
        box-shadow: 0 14px 36px rgba(0,0,0,0.58); backdrop-filter: blur(14px);
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      }
      .avera-us-btn {
        border: 0; border-radius: 999px; padding: 6px 12px; cursor: pointer;
        font-size: 12px; font-weight: 700; color: #fff; white-space: nowrap;
        background: linear-gradient(132deg, #D95382, #F28CB0);
        transition: filter 0.15s, opacity 0.15s;
      }
      .avera-us-btn:hover { filter: brightness(1.08); }
      .avera-us-btn:disabled { opacity: 0.55; cursor: wait; }
      .avera-us-btn.ghost {
        background: rgba(255,255,255,0.09); border: 1px solid rgba(255,255,255,0.18); font-weight: 600;
      }
      .avera-us-btn.active {
        background: rgba(217,83,130,0.28); border: 1px solid rgba(242,140,176,0.65); color: #FFCEE0;
      }
      .avera-us-btn.danger {
        background: rgba(255,90,90,0.22); border: 1px solid rgba(255,90,90,0.45); color: #ffb3b3;
      }
      .avera-settings-panel {
        position: fixed; right: 18px; bottom: 72px; z-index: 100000; width: 340px; max-width: calc(100vw - 36px);
        padding: 16px; border-radius: 18px; color: #f4f2f7;
        background: rgba(18,15,24,0.97); border: 1px solid rgba(242,140,176,0.45);
        box-shadow: 0 20px 48px rgba(0,0,0,0.68); backdrop-filter: blur(18px);
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      }
      .avera-settings-panel h4 { margin: 0 0 10px 0; font-size: 14px; font-weight: 700; color: #fff; }
      .avera-settings-panel label { display: block; font-size: 11px; color: #b4adc0; margin-bottom: 4px; }
      .avera-settings-panel input {
        width: 100%; box-sizing: border-box; margin-bottom: 10px; padding: 8px 10px; border-radius: 10px;
        border: 1px solid rgba(255,255,255,0.16); background: rgba(255,255,255,0.06); color: #fff; font-size: 12px;
      }
      .avera-settings-status { font-size: 11.5px; margin-top: 8px; min-height: 16px; color: #9EF0C8; }
    `;
    document.head.appendChild(style);
  }

  function openSettingsPanel() {
    const existing = document.getElementById("avera-settings-panel");
    if (existing) {
      existing.remove();
      return;
    }
    const panel = document.createElement("div");
    panel.id = "avera-settings-panel";
    panel.className = "avera-settings-panel";
    panel.innerHTML = `
      <h4>AVera 浏览器伴侣设置</h4>
      <label>AVera 服务地址（局域网或公网地址）</label>
      <input id="avera-cfg-base" placeholder="http://127.0.0.1:8780" />
      <label>Userscript 令牌（在 AVera 设置 → 外部接入签发）</label>
      <input id="avera-cfg-token" type="password" placeholder="粘贴最小权限令牌" />
      <div style="display:flex; gap:8px; margin-top:4px;">
        <button id="avera-cfg-test" class="avera-us-btn ghost" style="flex:1;">测通连接</button>
        <button id="avera-cfg-save" class="avera-us-btn" style="flex:1;">保存并刷新</button>
        <button id="avera-cfg-close" class="avera-us-btn ghost">✕</button>
      </div>
      <div id="avera-cfg-status" class="avera-settings-status"></div>
    `;
    document.body.appendChild(panel);
    const baseInput = panel.querySelector("#avera-cfg-base");
    const tokInput = panel.querySelector("#avera-cfg-token");
    const statusEl = panel.querySelector("#avera-cfg-status");
    baseInput.value = getBase();
    tokInput.value = getToken();

    panel.querySelector("#avera-cfg-close").addEventListener("click", () => panel.remove());
    panel.querySelector("#avera-cfg-test").addEventListener("click", async () => {
      GM_setValue("avera_base", baseInput.value.trim().replace(/\/+$/, ""));
      GM_setValue("avera_token", tokInput.value.trim());
      statusEl.style.color = "#d8d2e2";
      statusEl.textContent = "正在检测连接…";
      try {
        const h = await averaGet("/health");
        statusEl.style.color = "#6EE7B7";
        statusEl.textContent = `✓ 连接正常（AVera ${h.version || "已就绪"}）`;
      } catch (err) {
        statusEl.style.color = "#FF8FA0";
        statusEl.textContent = `✕ ${err.message}`;
      }
    });
    panel.querySelector("#avera-cfg-save").addEventListener("click", () => {
      GM_setValue("avera_base", baseInput.value.trim().replace(/\/+$/, ""));
      GM_setValue("avera_token", tokInput.value.trim());
      panel.remove();
      window.location.reload();
    });
  }

  GM_registerMenuCommand("⚙ 打开 AVera 伴侣可视化配置", openSettingsPanel);

  function collectCardsFromRoot(rootDoc) {
    const cards = [];
    const seenEl = new Set();
    const pushCard = (el, rawCode, rawTitle) => {
      if (!el || seenEl.has(el)) return;
      const code = normalizeCode(rawCode);
      if (!code) return;
      seenEl.add(el);
      cards.push({ el, code, title: String(rawTitle || "").trim() });
    };

    // 1. JavDB
    rootDoc.querySelectorAll(".movie-list .item a.box").forEach((a) => {
      const strong = a.querySelector(".video-title strong");
      pushCard(a, strong ? strong.textContent : "", (a.querySelector(".video-title") || {}).textContent);
    });
    // 2. JavBus
    rootDoc.querySelectorAll(".movie-box").forEach((a) => {
      const dates = a.querySelectorAll("date");
      const img = a.querySelector("img");
      pushCard(a, dates.length ? dates[0].textContent : "", img ? img.getAttribute("title") : "");
    });
    // 3. JavLibrary
    rootDoc.querySelectorAll(".videos .video a").forEach((a) => {
      const idEl = a.querySelector(".id");
      const titleEl = a.querySelector(".title");
      pushCard(a, idEl ? idEl.textContent : "", titleEl ? titleEl.textContent : "");
    });
    // 4. AVBase / MissAV / DMM generic card links
    rootDoc.querySelectorAll("a[href]").forEach((a) => {
      if (seenEl.has(a) || a.closest(".avera-float-bar") || a.closest(".avera-settings-panel")) return;
      if (!a.querySelector("img")) return;
      const txt = `${a.textContent || ""} ${a.getAttribute("title") || ""} ${a.getAttribute("href") || ""}`;
      const m = txt.match(CODE_RE);
      if (m) pushCard(a, m[1], a.getAttribute("title") || a.textContent);
    });
    return cards;
  }

  function detectDetailCode() {
    const candidates = [
      document.querySelector(".panel-block .value")?.textContent,
      document.querySelector(".header + span")?.textContent,
      document.querySelector("#video_id .text")?.textContent,
      document.querySelector("h1")?.textContent,
      document.querySelector("h3")?.textContent,
      document.title,
      window.location.pathname,
    ];
    for (const c of candidates) {
      const code = normalizeCode(c);
      if (code) return code;
    }
    return "";
  }

  function findNextPageUrl(rootDoc, curUrl) {
    const nextEl = rootDoc.querySelector(
      "a.pagination-next[href], a#next[href], li.next a[href], .pagination a[rel='next'], a.page.next[href]",
    );
    if (!nextEl || nextEl.hasAttribute("disabled") || nextEl.classList.contains("is-disabled")) return "";
    const href = nextEl.getAttribute("href");
    if (!href || href.startsWith("#")) return "";
    try {
      return new URL(href, curUrl).toString();
    } catch {
      return "";
    }
  }

  function isJavDbCollectionPage() {
    const p = window.location.pathname || "";
    return /\/users\/(want_watch|watched|list)|\/lists\//.test(p);
  }

  const badgeCache = new Map();
  const stampedEls = new WeakSet();
  let hideOwned = getHideOwned();

  function applyCardBadge(card, info) {
    if (!info || info.status === "missing") return;
    card.el.style.position = "relative";
    const old = card.el.querySelector(".avera-badge-wrap");
    if (old) old.remove();

    const wrap = document.createElement("div");
    wrap.className = "avera-badge-wrap";

    const main = document.createElement("span");
    main.className = "avera-badge";
    if (info.status === "owned") {
      main.classList.add("owned");
      main.textContent = "✓ 已在库";
    } else if (info.status === "tombstoned") {
      main.classList.add("tomb");
      main.textContent = "已忽略";
    } else {
      main.classList.add("wanted");
      main.textContent = "★ 订阅池中";
    }
    wrap.appendChild(main);

    if (info.upgrade_available || info.can_upgrade) {
      const up = document.createElement("span");
      up.className = "avera-badge upgrade";
      up.textContent = "↑ 可洗版";
      wrap.appendChild(up);
    }

    if (Array.isArray(info.marks) && info.marks.length > 0) {
      for (const m of info.marks.slice(0, 3)) {
        const mk = document.createElement("span");
        mk.className = "avera-badge mark";
        mk.textContent = String(m);
        wrap.appendChild(mk);
      }
    }

    card.el.appendChild(wrap);
    card.el.dataset.averaStatus = info.status;
    if (info.status === "owned" && !(info.upgrade_available || info.can_upgrade) && hideOwned) {
      card.el.classList.add("avera-card-dimmed");
    } else {
      card.el.classList.remove("avera-card-dimmed");
    }
  }

  function refreshOwnedDimming() {
    document.querySelectorAll("[data-avera-status='owned']").forEach((el) => {
      const hasUpgrade = Boolean(el.querySelector(".avera-badge.upgrade"));
      if (hideOwned && !hasUpgrade) el.classList.add("avera-card-dimmed");
      else el.classList.remove("avera-card-dimmed");
    });
  }

  async function renderBadges(cards) {
    if (!cards.length || !getToken()) return;
    const pending = cards.filter((c) => !stampedEls.has(c.el));
    if (!pending.length) return;
    pending.forEach((c) => stampedEls.add(c.el));

    const toQuery = [...new Set(pending.map((c) => c.code).filter((code) => !badgeCache.has(code)))];
    if (toQuery.length > 0) {
      try {
        const res = await averaPost("/catalog/check-batch", { numbers: toQuery });
        const map = res.results || {};
        for (const code of toQuery) {
          badgeCache.set(code, map[code] || map[code.toUpperCase()] || { status: "missing" });
        }
      } catch {
        return;
      }
    }
    for (const c of pending) {
      applyCardBadge(c, badgeCache.get(c.code));
    }
  }

  function importSummary(r) {
    if (!r.ok) return "导入未完成，请核对后重试";
    const labels = [["inserted_new", "新增"], ["marked_wanted", "设为想看"], ["already_wanted", "已有想看"],
      ["merged_links", "合并线索"], ["upgrade_available", "可洗版"], ["skipped_owned", "已有片源"],
      ["skipped_tombstoned", "已忽略"], ["skipped_deferred", "已暂缓"], ["filtered_items", "已过滤"]];
    const parts = labels
      .filter(([key]) => Number(r[key] || 0) > 0)
      .map(([key, label]) => `${label} ${Number(r[key] || 0)}`);
    const other = (r.results || []).filter((item) => item.outcome !== "skipped_filtered" && !labels.some(([key]) => key === item.outcome)).length;
    if (other) parts.push(`未更改或待核对 ${other}`);
    return parts.length ? parts.join(" · ") : "本次无新增变更";
  }

  async function mountFloatingBar(cards) {
    const oldBar = document.getElementById("avera-float-bar");
    if (oldBar) oldBar.remove();
    const bar = document.createElement("div");
    bar.id = "avera-float-bar";
    bar.className = "avera-float-bar";

    const detailCode = detectDetailCode();
    const pageTitle = (document.querySelector("h3, h1, strong.current-title")?.textContent || document.title).trim();

    if (detailCode) {
      let existingItemId = 0;
      if (getToken()) {
        try {
          const check = await averaPost("/catalog/check-batch", { numbers: [detailCode] });
          const info = (check.results || {})[detailCode];
          if (info && info.item_id) existingItemId = Number(info.item_id);
        } catch {
          // ignore offline
        }
      }

      // 已有直达 AVera 详情，未入库跳转片库预填建档
      const quickAddBtn = document.createElement("button");
      quickAddBtn.className = "avera-us-btn";
      quickAddBtn.textContent = existingItemId > 0 ? `▶ 直开 AVera 详情 (${detailCode})` : `+ 去片库建档 (${detailCode})`;
      quickAddBtn.addEventListener("click", () => {
        if (existingItemId > 0) {
          window.open(`${getBase()}/#/item/${existingItemId}`, "_blank", "noopener,noreferrer");
          return;
        }
        if (!getToken()) {
          openSettingsPanel();
          return;
        }
        window.open(`${getBase()}/#/library?q=${encodeURIComponent(detailCode)}`, "_blank", "noopener,noreferrer");
      });
      bar.appendChild(quickAddBtn);

      // 加入订阅池（带页面磁链线索）
      const poolBtn = document.createElement("button");
      poolBtn.className = "avera-us-btn ghost";
      poolBtn.textContent = "★ 加入想看/订阅池";
      poolBtn.addEventListener("click", async () => {
        if (!getToken()) {
          openSettingsPanel();
          return;
        }
        const magnets = [...document.querySelectorAll('a[href^="magnet:"], a[href^="ed2k:"]')]
          .map((a) => a.href)
          .slice(0, 10);
        poolBtn.disabled = true;
        poolBtn.textContent = "同步中…";
        try {
          const r = await averaPost("/pool/import-batch", {
            source_channel: "userscript_import",
            items: [{ number: detailCode, title: pageTitle, links: magnets, state: "wanted" }],
          });
          const item = (r.results || []).find((entry) => (entry.number || entry.canonical_key || "").toUpperCase() === detailCode.toUpperCase());
          poolBtn.textContent = r.ok && item?.message ? item.message : "未确认加入，请到 AVera 核对";
        } catch (err) {
          poolBtn.textContent = `失败: ${err.message}`;
        } finally {
          poolBtn.disabled = false;
        }
      });
      bar.appendChild(poolBtn);
    }

    if (cards.length > 0) {
      const dimBtn = document.createElement("button");
      dimBtn.className = `avera-us-btn ${hideOwned ? "active" : "ghost"}`;
      dimBtn.textContent = hideOwned ? "已淡化在库片" : "淡化已在库";
      dimBtn.addEventListener("click", () => {
        hideOwned = !hideOwned;
        GM_setValue("avera_hide_owned", hideOwned);
        dimBtn.className = `avera-us-btn ${hideOwned ? "active" : "ghost"}`;
        dimBtn.textContent = hideOwned ? "已淡化在库片" : "淡化已在库";
        refreshOwnedDimming();
      });
      bar.appendChild(dimBtn);

      const batchBtn = document.createElement("button");
      batchBtn.className = "avera-us-btn";
      batchBtn.textContent = `⚡ 导入本页 (${cards.length})`;
      batchBtn.addEventListener("click", async () => {
        if (!getToken()) {
          openSettingsPanel();
          return;
        }
        batchBtn.disabled = true;
        batchBtn.textContent = "批量对账导入中…";
        try {
          const latestCards = collectCardsFromRoot(document);
          const r = await averaPost("/pool/import-batch", {
            source_channel: "userscript_import",
            items: latestCards.map((c) => ({ number: c.code, title: c.title, state: "wanted" })),
          });
          batchBtn.textContent = importSummary(r);
        } catch (err) {
          batchBtn.textContent = `失败: ${err.message}`;
        } finally {
          batchBtn.disabled = false;
        }
      });
      bar.appendChild(batchBtn);

      const nextInitial = findNextPageUrl(document, window.location.href);
      if (nextInitial) {
        let cancelRequested = false;
        const multiBtn = document.createElement("button");
        multiBtn.className = "avera-us-btn ghost";
        multiBtn.textContent = isJavDbCollectionPage() ? "📚 全量温和导入" : "📚 温和翻页导入";

        const cancelBtn = document.createElement("button");
        cancelBtn.className = "avera-us-btn danger";
        cancelBtn.textContent = "停止";
        cancelBtn.style.display = "none";
        cancelBtn.addEventListener("click", () => {
          cancelRequested = true;
          cancelBtn.textContent = "停止中…";
        });

        multiBtn.addEventListener("click", async () => {
          if (!getToken()) {
            openSettingsPanel();
            return;
          }
          const defPages = isJavDbCollectionPage() ? "20" : "5";
          const rawMax = window.prompt(
            `最多温和扫描几页？（默认 ${defPages} 页，上限 50 页；每页随机停顿 1.3–2.0 秒零风控）：`,
            defPages,
          );
          if (rawMax === null) return;
          const maxPages = Math.max(1, Math.min(50, parseInt(rawMax, 10) || Number(defPages)));
          cancelRequested = false;
          multiBtn.disabled = true;
          cancelBtn.style.display = "inline-block";

          const collected = new Map();
          for (const c of collectCardsFromRoot(document)) collected.set(c.code, c.title);

          let curUrl = window.location.href;
          let nextUrl = findNextPageUrl(document, curUrl);
          let pageNo = 1;
          try {
            while (nextUrl && pageNo < maxPages && !cancelRequested) {
              pageNo += 1;
              multiBtn.textContent = `翻页 ${pageNo}/${maxPages}（已采 ${collected.size} 部）…`;
              await sleep(1300 + Math.floor(Math.random() * 700));
              if (cancelRequested) break;
              const resp = await fetch(nextUrl, { credentials: "include" });
              if (!resp.ok) break;
              const html = await resp.text();
              const doc = new DOMParser().parseFromString(html, "text/html");
              for (const c of collectCardsFromRoot(doc)) {
                if (!collected.has(c.code)) collected.set(c.code, c.title);
              }
              curUrl = nextUrl;
              nextUrl = findNextPageUrl(doc, curUrl);
            }
            const items = [...collected.entries()].map(([number, title]) => ({
              number,
              title,
              state: "wanted",
            }));
            multiBtn.textContent = `对账导入 ${items.length} 部…`;
            const r = await averaPost("/pool/import-batch", {
              source_channel: "userscript_import",
              items,
            });
            multiBtn.textContent = `${pageNo} 页：${importSummary(r)}`;
          } catch (err) {
            multiBtn.textContent = `中断: ${err.message}`;
          } finally {
            multiBtn.disabled = false;
            cancelBtn.style.display = "none";
          }
        });
        bar.appendChild(multiBtn);
        bar.appendChild(cancelBtn);
      }
    }

    const cfgBtn = document.createElement("button");
    cfgBtn.className = "avera-us-btn ghost";
    cfgBtn.textContent = getToken() ? "⚙" : "⚙ 连接 AVera";
    cfgBtn.title = "设置 AVera 地址与令牌";
    cfgBtn.addEventListener("click", openSettingsPanel);
    bar.appendChild(cfgBtn);

    document.body.appendChild(bar);
  }

  injectStyle();
  const initialCards = collectCardsFromRoot(document);
  void renderBadges(initialCards);
  void mountFloatingBar(initialCards);

  // 动态懒加载 / 无限滚动监听：自动为新出现的卡片叠加 AVera 徽章
  let mutTimer = null;
  const obs = new MutationObserver(() => {
    if (mutTimer) clearTimeout(mutTimer);
    mutTimer = setTimeout(() => {
      void renderBadges(collectCardsFromRoot(document));
    }, 550);
  });
  obs.observe(document.body, { childList: true, subtree: true });
})();
