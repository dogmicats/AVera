// ==UserScript==
// @name         AVera Browser Companion (JavDB / JavBus)
// @namespace    https://github.com/dogmicats/AVera
// @version      0.4.0
// @description  在 JavDB / JavBus 实时叠加 AVera 服务端统一 marks 与库内状态徽章（已在库 / 可洗版 / 已想看 / 已忽略），支持详情页直达 AVera、单片一键拉入与想看/片单页多页温和全量导入（零爬虫风控）。
// @author       AVera Contributors
// @license      MIT
// @updateURL    https://raw.githubusercontent.com/dogmicats/AVera/main/apps/userscript/avera-companion.user.js
// @downloadURL  https://raw.githubusercontent.com/dogmicats/AVera/main/apps/userscript/avera-companion.user.js
// @match        https://javdb.com/*
// @match        https://*.javdb.com/*
// @match        https://www.javbus.com/*
// @match        https://*.busjav.*/*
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

  const getBase = () => (GM_getValue("avera_base", "http://127.0.0.1:8780") || "").replace(/\/+$/, "");
  const getToken = () => (GM_getValue("avera_token", "") || "").trim();
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  GM_registerMenuCommand("⚙ 设置 AVera 服务地址与最小权限令牌", () => {
    const base = window.prompt("请输入 AVera 服务地址（如 http://127.0.0.1:8780）：", getBase());
    if (base !== null) GM_setValue("avera_base", base.trim());
    const tok = window.prompt(
      "请输入 AVera userscript 作用域令牌（在 AVera 管理工作台「插件 / MCP / 会话」签发）：",
      getToken(),
    );
    if (tok !== null) GM_setValue("avera_token", tok.trim());
    window.location.reload();
  });

  function averaPost(path, payload) {
    return new Promise((resolve, reject) => {
      const token = getToken();
      GM_xmlhttpRequest({
        method: "POST",
        url: `${getBase()}/api/v1${path}`,
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        data: JSON.stringify(payload),
        onload: (res) => {
          try {
            const data = JSON.parse(res.responseText || "{}");
            if (res.status >= 200 && res.status < 300) resolve(data);
            else reject(new Error(data.detail || `HTTP ${res.status}`));
          } catch (e) {
            reject(e);
          }
        },
        onerror: () => reject(new Error("无法连接到 AVera 服务，请检查地址与 userscript 令牌")),
      });
    });
  }

  function injectStyle() {
    if (document.getElementById("avera-us-style")) return;
    const style = document.createElement("style");
    style.id = "avera-us-style";
    style.textContent = `
      .avera-badge-wrap {
        position: absolute; top: 8px; left: 8px; z-index: 20;
        display: flex; flex-wrap: wrap; gap: 4px; max-width: calc(100% - 16px);
        pointer-events: none;
      }
      .avera-badge {
        padding: 3px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
        backdrop-filter: blur(8px); border: 1px solid rgba(255,255,255,0.22);
        color: #fff; background: rgba(11,11,15,0.84); line-height: 1.25;
      }
      .avera-badge.owned { background: rgba(217,83,130,0.92); }
      .avera-badge.upgrade { background: rgba(212,145,59,0.94); color: #1A1105; border-color: rgba(244,201,126,0.7); }
      .avera-badge.wanted { background: rgba(78,122,230,0.92); color: #fff; }
      .avera-badge.tomb { background: rgba(90,90,104,0.88); color: #d0d0d8; }
      .avera-badge.mark { background: rgba(18,16,22,0.88); color: #FF9EBF; border-color: rgba(255,158,191,0.4); }
      .avera-float-bar {
        position: fixed; right: 20px; bottom: 20px; z-index: 9999;
        display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
        padding: 10px 14px; border-radius: 999px;
        background: rgba(18,16,22,0.92); border: 1px solid rgba(242,140,176,0.45);
        box-shadow: 0 12px 32px rgba(0,0,0,0.55); backdrop-filter: blur(12px);
      }
      .avera-us-btn {
        border: 0; border-radius: 999px; padding: 7px 14px; cursor: pointer;
        font-size: 12px; font-weight: 700; color: #fff;
        background: linear-gradient(132deg, #D95382, #F28CB0);
      }
      .avera-us-btn:disabled { opacity: 0.55; cursor: wait; }
      .avera-us-btn.ghost {
        background: rgba(255,255,255,0.10); border: 1px solid rgba(255,255,255,0.20);
      }
      .avera-us-btn.danger {
        background: rgba(255,90,90,0.22); border: 1px solid rgba(255,90,90,0.45); color: #ffb3b3;
      }
    `;
    document.head.appendChild(style);
  }

  function collectCardsFromRoot(rootDoc) {
    const cards = [];
    // JavDB grid items (standard listings, want_watch_videos, user lists, actor filmography)
    rootDoc.querySelectorAll(".movie-list .item a.box").forEach((a) => {
      const strong = a.querySelector(".video-title strong");
      const code = strong ? strong.textContent.trim() : "";
      const title = (a.querySelector(".video-title") || {}).textContent || "";
      if (code) cards.push({ el: a, code: code.toUpperCase(), title: title.trim() });
    });
    // JavBus grid items
    rootDoc.querySelectorAll(".movie-box").forEach((a) => {
      const dates = a.querySelectorAll("date");
      const code = dates.length ? dates[0].textContent.trim() : "";
      const img = a.querySelector("img");
      const title = img ? img.getAttribute("title") || "" : "";
      if (code) cards.push({ el: a, code: code.toUpperCase(), title: title.trim() });
    });
    return cards;
  }

  function findNextPageUrl(rootDoc, curUrl) {
    const nextEl = rootDoc.querySelector(
      "a.pagination-next[href], a#next[href], li.next a[href], .pagination a[rel='next']",
    );
    if (!nextEl) return "";
    if (nextEl.hasAttribute("disabled") || nextEl.classList.contains("is-disabled")) return "";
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

  async function renderBadges(cards) {
    if (!cards.length || !getToken()) return;
    const nums = [...new Set(cards.map((c) => c.code))];
    try {
      const res = await averaPost("/catalog/check-batch", { numbers: nums });
      const map = res.results || {};
      for (const c of cards) {
        const info = map[c.code.toUpperCase()] || map[c.code];
        if (!info || info.status === "missing") continue;
        c.el.style.position = "relative";
        const old = c.el.querySelector(".avera-badge-wrap");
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

        // 服务端统一计算的可洗版状态提示
        if (info.upgrade_available || info.can_upgrade) {
          const up = document.createElement("span");
          up.className = "avera-badge upgrade";
          up.textContent = "↑ 可洗版";
          wrap.appendChild(up);
        }

        // 严格消费服务端统一 compute_marks() 输出的 marks，客户端绝不私推
        if (Array.isArray(info.marks) && info.marks.length > 0) {
          for (const m of info.marks.slice(0, 3)) {
            const mk = document.createElement("span");
            mk.className = "avera-badge mark";
            mk.textContent = String(m);
            wrap.appendChild(mk);
          }
        }
        c.el.appendChild(wrap);
      }
    } catch {
      // ignore offline or unconfigured token
    }
  }

  function mountFloatingBar(cards) {
    const bar = document.createElement("div");
    bar.className = "avera-float-bar";

    // 单片详情页识别（JavDB /v/... 或 JavBus /<NUMBER>）
    const detailCodeEl = document.querySelector(".panel-block .value") || document.querySelector(".header + span");
    const h3 = document.querySelector("h3") || document.querySelector("strong.current-title");
    const pageTitle = h3 ? h3.textContent.trim() : document.title;
    const codeMatch = (detailCodeEl ? detailCodeEl.textContent : pageTitle).match(/[A-Z0-9]{2,8}-\d{2,6}/i);

    if (codeMatch) {
      const code = codeMatch[0].toUpperCase();
      const addBtn = document.createElement("button");
      addBtn.className = "avera-us-btn";
      addBtn.textContent = `+ 加入 AVera 订阅池 (${code})`;
      addBtn.addEventListener("click", async () => {
        const magnets = [...document.querySelectorAll('a[href^="magnet:"], a[href^="ed2k:"]')]
          .map((a) => a.href)
          .slice(0, 8);
        addBtn.textContent = "同步中…";
        try {
          const r = await averaPost("/pool/import-batch", {
            source_channel: "userscript_import",
            items: [{ number: code, title: pageTitle, links: magnets, state: "wanted" }],
          });
          const result = r.results?.[0];
          if (r.skipped_channel_disabled) {
            addBtn.textContent = "导入已停用，可在订阅池开启";
          } else if (r.skipped_tombstone) {
            addBtn.textContent = "已忽略 · 可在订阅池恢复";
          } else if (result?.status === "deferred") {
            addBtn.textContent = "已延后 · 保留原安排";
          } else if (result?.linked) {
            addBtn.textContent = "✓ 已合入原条目";
          } else if (r.skipped_filtered && !r.inserted_new) {
            addBtn.textContent = "未新增 · 请查看订阅池条件";
          } else if (r.upgrade_available) {
            addBtn.textContent = "↑ 已入池（可洗版升级）";
          } else if (r.skipped_owned) {
            addBtn.textContent = "✓ 库内已有片源";
          } else {
            addBtn.textContent = "✓ 已加入订阅池";
          }
        } catch (err) {
          addBtn.textContent = `失败: ${err.message}`;
        }
      });
      bar.appendChild(addBtn);

      const openBtn = document.createElement("button");
      openBtn.className = "avera-us-btn ghost";
      openBtn.textContent = `▶ 在 AVera 中打开 ${code}`;
      openBtn.addEventListener("click", () => {
        window.open(`${getBase()}/#/library?q=${encodeURIComponent(code)}`, "_blank");
      });
      bar.appendChild(openBtn);
    }

    if (cards.length > 0) {
      const batchBtn = document.createElement("button");
      batchBtn.className = "avera-us-btn";
      batchBtn.textContent = `⚡ 导入本页 (${cards.length})`;
      batchBtn.addEventListener("click", async () => {
        batchBtn.disabled = true;
        batchBtn.textContent = "批量对账导入中…";
        try {
          const r = await averaPost("/pool/import-batch", {
            source_channel: "userscript_import",
            items: cards.map((c) => ({ number: c.code, title: c.title, state: "wanted" })),
          });
          batchBtn.textContent = `✓ 新增 ${r.inserted_new} · 可洗版 ${r.upgrade_available} · 跳过已有 ${r.skipped_owned}`;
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
        multiBtn.textContent = isJavDbCollectionPage() ? "📚 想看/片单温和全量导入" : "📚 温和翻页导入多页";

        const cancelBtn = document.createElement("button");
        cancelBtn.className = "avera-us-btn danger";
        cancelBtn.textContent = "停止";
        cancelBtn.style.display = "none";
        cancelBtn.addEventListener("click", () => {
          cancelRequested = true;
          cancelBtn.textContent = "正在停止…";
        });

        multiBtn.addEventListener("click", async () => {
          const defPages = isJavDbCollectionPage() ? "20" : "5";
          const rawMax = window.prompt(
            "最多温和扫描几页？（默认 " + defPages + " 页，上限 50 页；复用当前登录态，每页随机停顿 1.3–2.0 秒零风控）：",
            defPages,
          );
          if (rawMax === null) return;
          const maxPages = Math.max(1, Math.min(50, parseInt(rawMax, 10) || Number(defPages)));
          cancelRequested = false;
          multiBtn.disabled = true;
          cancelBtn.style.display = "inline-block";
          cancelBtn.textContent = "停止";

          const collected = new Map();
          for (const c of cards) collected.set(c.code, c.title);

          let curUrl = window.location.href;
          let nextUrl = findNextPageUrl(document, curUrl);
          let pageNo = 1;
          try {
            while (nextUrl && pageNo < maxPages && !cancelRequested) {
              pageNo += 1;
              multiBtn.textContent = `温和翻页 ${pageNo}/${maxPages}（已采集 ${collected.size} 部）…`;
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
            multiBtn.textContent = `正在对账导入 ${items.length} 部到 AVera…`;
            const r = await averaPost("/pool/import-batch", {
              source_channel: "userscript_import",
              items,
            });
            multiBtn.textContent = `✓ ${pageNo} 页完成：新增 ${r.inserted_new} · 可洗版 ${r.upgrade_available} · 跳过 ${r.skipped_owned}`;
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

    if (bar.children.length) document.body.appendChild(bar);
  }

  injectStyle();
  const cards = collectCardsFromRoot(document);
  renderBadges(cards);
  mountFloatingBar(cards);
})();
