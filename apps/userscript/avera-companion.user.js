// ==UserScript==
// @name         AVera Browser Companion (JavDB / JavBus)
// @namespace    https://github.com/dogmicats/AVera
// @version      0.3.1
// @description  在 JavDB / JavBus 实时叠加 AVera 库内状态徽章（已在库 / 可洗版 / 已想看 / 已忽略），支持详情页直达 AVera、单片一键拉入与列表多页温和导入（零风控）。
// @author       AVera Contributors
// @license      MIT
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

  GM_registerMenuCommand("⚙ 设置 AVera 服务地址与轻授权令牌", () => {
    const base = window.prompt("请输入 AVera 服务地址（如 http://127.0.0.1:8780）：", getBase());
    if (base !== null) GM_setValue("avera_base", base.trim());
    const tok = window.prompt("请输入 AVera curate 作用域令牌（在 AVera 控制台「插件与 MCP」生成）：", getToken());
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
        onerror: () => reject(new Error("无法连接到 AVera 服务，请检查地址与令牌")),
      });
    });
  }

  function injectStyle() {
    if (document.getElementById("avera-us-style")) return;
    const style = document.createElement("style");
    style.id = "avera-us-style";
    style.textContent = `
      .avera-badge {
        position: absolute; top: 8px; left: 8px; z-index: 20;
        padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
        backdrop-filter: blur(8px); border: 1px solid rgba(255,255,255,0.22);
        color: #fff; background: rgba(11,11,15,0.82); pointer-events: none;
      }
      .avera-badge.owned { background: rgba(217,83,130,0.92); }
      .avera-badge.wanted { background: rgba(235,176,58,0.90); color: #0b0b0f; }
      .avera-badge.tomb { background: rgba(90,90,104,0.85); color: #d0d0d8; }
      .avera-float-bar {
        position: fixed; right: 20px; bottom: 20px; z-index: 9999;
        display: flex; flex-wrap: wrap; gap: 8px; padding: 10px 14px; border-radius: 999px;
        background: rgba(18,16,22,0.92); border: 1px solid rgba(242,140,176,0.45);
        box-shadow: 0 12px 32px rgba(0,0,0,0.55); backdrop-filter: blur(12px);
      }
      .avera-us-btn {
        border: 0; border-radius: 999px; padding: 7px 14px; cursor: pointer;
        font-size: 12px; font-weight: 700; color: #fff;
        background: linear-gradient(135deg, #D95382, #F28CB0);
      }
      .avera-us-btn.ghost {
        background: rgba(255,255,255,0.1); border: 1px solid rgba(255,255,255,0.18);
      }
    `;
    document.head.appendChild(style);
  }

  function collectCardsFromRoot(rootDoc) {
    const cards = [];
    // JavDB grid items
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
    // JavDB `.pagination-next` or JavBus `a#next`
    const nextEl = rootDoc.querySelector("a.pagination-next[href], a#next[href], li.next a[href]");
    if (!nextEl) return "";
    const href = nextEl.getAttribute("href");
    if (!href || href.startsWith("#")) return "";
    try {
      return new URL(href, curUrl).toString();
    } catch {
      return "";
    }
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
        const badge = document.createElement("span");
        badge.className = "avera-badge";
        if (info.status === "owned") {
          badge.classList.add("owned");
          const mk = (info.marks || []).length ? ` · ${info.marks.join(" ")}` : "";
          badge.textContent = `✓ 已在库${mk}`;
        } else if (info.status === "tombstoned") {
          badge.classList.add("tomb");
          badge.textContent = "已忽略";
        } else {
          badge.classList.add("wanted");
          badge.textContent = "★ 订阅池中";
        }
        c.el.appendChild(badge);
      }
    } catch {}
  }

  function mountFloatingBar(cards) {
    const bar = document.createElement("div");
    bar.className = "avera-float-bar";

    // Detect single detail page code (JavDB /v/... or JavBus /<NUMBER>)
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
        const magnets = [...document.querySelectorAll('a[href^="magnet:"]')].map((a) => a.href).slice(0, 5);
        addBtn.textContent = "同步中…";
        try {
          const r = await averaPost("/pool/import-batch", {
            source_channel: "userscript_import",
            items: [{ number: code, title: pageTitle, links: magnets, state: "wanted" }],
          });
          addBtn.textContent = r.skipped_owned ? "✓ 库内已有更优版" : "✓ 已加入订阅池";
        } catch (err) {
          addBtn.textContent = `失败: ${err.message}`;
        }
      });
      bar.appendChild(addBtn);

      // Direct deep-link straight to this film inside AVera!
      const openBtn = document.createElement("button");
      openBtn.className = "avera-us-btn ghost";
      openBtn.textContent = `▶ 在 AVera 中打开 ${code}`;
      openBtn.addEventListener("click", () => {
        window.open(`${getBase()}/#/?q=${encodeURIComponent(code)}`, "_blank");
      });
      bar.appendChild(openBtn);
    }

    if (cards.length > 0) {
      const batchBtn = document.createElement("button");
      batchBtn.className = "avera-us-btn";
      batchBtn.textContent = `⚡ 导入本页 (${cards.length})`;
      batchBtn.addEventListener("click", async () => {
        batchBtn.textContent = "批量对账导入中…";
        try {
          const r = await averaPost("/pool/import-batch", {
            source_channel: "userscript_import",
            items: cards.map((c) => ({ number: c.code, title: c.title, state: "wanted" })),
          });
          batchBtn.textContent = `✓ 新增 ${r.inserted_new} · 可洗版 ${r.upgrade_available} · 跳过已有 ${r.skipped_owned}`;
        } catch (err) {
          batchBtn.textContent = `失败: ${err.message}`;
        }
      });
      bar.appendChild(batchBtn);

      // Gentle multi-page list importer (reuses user's live browser session with 1.2s-1.8s polite pacing)
      const nextInitial = findNextPageUrl(document, window.location.href);
      if (nextInitial) {
        const multiBtn = document.createElement("button");
        multiBtn.className = "avera-us-btn ghost";
        multiBtn.textContent = "📚 温和翻页导入多页";
        multiBtn.addEventListener("click", async () => {
          const rawMax = window.prompt("最多温和扫描几页？（默认 5 页，上限 20 页，每页间隔约 1.5 秒防风控）：", "5");
          if (rawMax === null) return;
          const maxPages = Math.max(1, Math.min(20, parseInt(rawMax, 10) || 5));
          multiBtn.disabled = true;
          const collected = new Map();
          for (const c of cards) collected.set(c.code, c.title);

          let curUrl = window.location.href;
          let nextUrl = findNextPageUrl(document, curUrl);
          let pageNo = 1;
          try {
            while (nextUrl && pageNo < maxPages) {
              pageNo += 1;
              multiBtn.textContent = `温和翻页 ${pageNo}/${maxPages}（已集 ${collected.size} 部）…`;
              await sleep(1200 + Math.floor(Math.random() * 600));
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
            multiBtn.textContent = `正在导入 ${items.length} 部到 AVera…`;
            const r = await averaPost("/pool/import-batch", {
              source_channel: "userscript_import",
              items,
            });
            multiBtn.textContent = `✓ ${pageNo} 页完成：新增 ${r.inserted_new} · 可洗版 ${r.upgrade_available} · 跳过 ${r.skipped_owned}`;
          } catch (err) {
            multiBtn.textContent = `中断: ${err.message}`;
          } finally {
            multiBtn.disabled = false;
          }
        });
        bar.appendChild(multiBtn);
      }
    }

    if (bar.children.length) document.body.appendChild(bar);
  }

  injectStyle();
  const cards = collectCardsFromRoot(document);
  renderBadges(cards);
  mountFloatingBar(cards);
})();
