(() => {
  let csrfToken = "";
  let setupRequired = false;
  let currentRole = "viewer";
  let selectedProvider = "local";

  const $ = (id) => document.getElementById(id);

  const TABLE_LABELS = {
    favorites: "收藏影片",
    history: "观看进度",
    watch_later: "稍后再看",
    user_ratings: "个人评分",
    user_comments: "我的影评",
    annotations: "时间轴亮点",
    collections: "自建片单",
    collection_items: "片单关联条目",
    meta_override: "手工修改锁定",
    subtitle_owned: "外挂字幕记录",
    media_palettes: "动态氛围色卡",
    media_chapters: "已拆解剧情章节",
    story_scripts: "轻小说脚本",
    pending_pick: "待选与忽略清单",
    translations_backfill: "已翻译缓存",
  };

  const PROVIDER_META = {
    local: {
      hint: "适合本地硬盘、移动硬盘或 NAS 挂载文件夹。自动读取伴生信息与多版本分片；拔盘后保留档案与观影记忆不丢失。",
      rootLabel: "文件夹路径（容器内挂载点，如 /media 或本机路径）",
      rootPlaceholder: "例如 /media 或 F:\\Media",
      needsEmby: false,
    },
    strm: {
      hint: "适合 115 / CloudDrive2 / OpenList 生成的 .strm 虚拟片库。开启零风控保护：绝不扫描远程视频内容。",
      rootLabel: "网盘虚拟目录路径（容器内挂载点，如 /media2）",
      rootPlaceholder: "例如 /media2",
      needsEmby: false,
    },
    emby: {
      hint: "直接只读桥接你现有的 Emby 影库，无需重刮几千部旧片，还能顺带同步收藏和观看进度。",
      rootLabel: "Emby 服务地址",
      rootPlaceholder: "例如 http://192.168.1.10:8096",
      needsEmby: true,
    },
    jellyfin: {
      hint: "直接只读桥接你现有的 Jellyfin 影库，局域网默认强制直连不绕代理。",
      rootLabel: "Jellyfin 服务地址",
      rootPlaceholder: "例如 http://192.168.1.10:8096",
      needsEmby: true,
    },
  };

  const PROVIDER_CN = {
    local: "本地只读目录",
    strm: "网盘虚拟库",
    emby: "Emby 桥接",
    jellyfin: "Jellyfin 桥接",
    legacy_amane: "旧版片库",
  };

  function setStatus(id, text, isErr = false) {
    const el = $(id);
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("err", isErr);
  }

  function showNotice(id, text, isErr = false) {
    const el = $(id);
    if (!el) return;
    if (!text) {
      el.classList.add("hidden");
      return;
    }
    el.textContent = text;
    el.classList.toggle("err", isErr);
    el.classList.remove("hidden");
  }

  function setStepState(activeStep) {
    document.querySelectorAll("#mig-stepper .step").forEach((li) => {
      const n = Number(li.dataset.step);
      li.classList.toggle("done", n < activeStep);
      li.classList.toggle("active", n === activeStep);
    });
    const btnDry = $("btn-mig-dry");
    const btnRun = $("btn-mig-run");
    if (activeStep === 1) {
      btnDry.className = "btn-primary avera-cta-primary";
      btnRun.className = "glass-btn";
      btnRun.disabled = true;
    } else if (activeStep === 2) {
      btnDry.className = "glass-btn";
      btnRun.className = "btn-primary avera-cta-primary";
      btnRun.disabled = false;
    } else {
      btnDry.className = "glass-btn";
      btnRun.className = "glass-btn";
      btnRun.disabled = false;
    }
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    if (csrfToken && options.method && options.method !== "GET") {
      headers["X-AVera-CSRF"] = csrfToken;
    }
    const resp = await fetch(`./api/v1${path}`, Object.assign({ credentials: "same-origin" }, options, { headers }));
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `请求失败（状态 ${resp.status}）`);
    }
    return data;
  }

  function renderStatCards(container, cards) {
    container.textContent = "";
    for (const c of cards) {
      const box = document.createElement("div");
      box.className = "stat-card";
      const lbl = document.createElement("div");
      lbl.className = "stat-label";
      lbl.textContent = c.label;
      const val = document.createElement("div");
      val.className = "stat-val";
      val.textContent = String(c.value);
      box.appendChild(lbl);
      box.appendChild(val);
      container.appendChild(box);
    }
  }

  function renderReadableList(ul, lines) {
    ul.textContent = "";
    for (const text of lines) {
      const li = document.createElement("li");
      li.textContent = text;
      ul.appendChild(li);
    }
  }

  function switchTab(target) {
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === target));
    document.querySelectorAll(".panel").forEach((p) => p.classList.add("hidden"));
    const panel = $(`tab-${target}`);
    if (panel) panel.classList.remove("hidden");
    if (target === "backup" && currentRole === "admin") {
      loadBackupPanel();
    } else if (target === "scraper" && currentRole === "admin") {
      loadScraperPanel();
    } else if (target === "quality" && currentRole === "admin") {
      loadQualityPanel();
    }
  }

  function updateProviderForm(provider) {
    selectedProvider = provider;
    document.querySelectorAll("#lib-provider-pills .source-pill").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.provider === provider);
    });
    const meta = PROVIDER_META[provider] || PROVIDER_META.local;
    $("lib-provider-hint").textContent = meta.hint;
    $("lib-root-label").textContent = meta.rootLabel;
    $("lib-root").placeholder = meta.rootPlaceholder;
    $("lib-apikey-wrap").classList.toggle("hidden", !meta.needsEmby);
    $("lib-user-wrap").classList.toggle("hidden", !meta.needsEmby);
  }

  function showSignedIn(user) {
    currentRole = user.role || "viewer";
    const isAdmin = currentRole === "admin";
    $("auth-section").classList.add("hidden");
    $("console-root").classList.remove("hidden");
    $("btn-logout").classList.remove("hidden");
    $("server-meta").textContent = `已登录：${user.username}（${isAdmin ? "管理员" : "观影账号"}）`;

    const banner = $("role-banner");
    if (!isAdmin) {
      banner.textContent = "当前为普通观影账号，可浏览片库与搜索；搬家、网络与备份功能仅管理员可用。";
      banner.classList.remove("hidden");
      $("btn-toggle-add-lib").classList.add("hidden");
      $("lib-admin-box").classList.add("hidden");
      document.querySelectorAll('.tab[data-admin="1"]').forEach((t) => t.classList.add("hidden"));
      switchTab("libraries");
    } else {
      banner.classList.add("hidden");
      $("btn-toggle-add-lib").classList.remove("hidden");
      document.querySelectorAll('.tab[data-admin="1"]').forEach((t) => t.classList.remove("hidden"));
      switchTab("migration");
      loadProxies();
      loadBackupPanel();
    }
    loadLibraries();
    loadCatalog();
    loadPathMappings();
  }

  function showAuth(isSetup) {
    setupRequired = isSetup;
    $("auth-section").classList.remove("hidden");
    $("console-root").classList.add("hidden");
    $("btn-logout").classList.add("hidden");
    $("auth-title").textContent = isSetup ? "首次启动 · 创建管理员账号" : "管理员登录";
    $("auth-desc").textContent = isSetup
      ? "欢迎使用 AVera，先设置本机管理员密码（至少 6 位），就能马上进入向导。"
      : "请输入账号密码登录；连续输错 5 次会自动锁定 15 分钟以保护账号安全。";
    $("btn-auth-submit").textContent = isSetup ? "创建并进入" : "登录";
  }

  async function init() {
    const picker = $("theme-picker");
    const savedTheme = localStorage.getItem("avera_theme") || "rose";
    document.documentElement.dataset.theme = savedTheme;
    picker.value = savedTheme;
    picker.addEventListener("change", () => {
      document.documentElement.dataset.theme = picker.value;
      localStorage.setItem("avera_theme", picker.value);
    });

    setStepState(1);
    updateProviderForm("local");

    try {
      const caps = await api("/capabilities");
      $("server-meta").textContent = `AVera ${caps.version}`;
      if (caps.storage && caps.storage.default_legacy_dir && !$("mig-legacy-dir").value) {
        $("mig-legacy-dir").value = caps.storage.default_legacy_dir;
      }
      if (caps.storage && caps.storage.default_legacy_user_dir && !$("mig-legacy-user-dir").value) {
        $("mig-legacy-user-dir").value = caps.storage.default_legacy_user_dir;
      }
      if (caps.setup_required) {
        showAuth(true);
        return;
      }
      const me = await api("/auth/me");
      csrfToken = me.csrf_token || "";
      showSignedIn(me);
    } catch {
      showAuth(false);
    }
  }

  $("btn-auth-submit").addEventListener("click", async () => {
    const username = $("auth-user").value.trim();
    const password = $("auth-pass").value;
    if (!username || password.length < 6) {
      setStatus("auth-msg", "请填写用户名，且密码不少于 6 位。", true);
      return;
    }
    setStatus("auth-msg", "正在验证…", false);
    try {
      if (setupRequired) {
        await api("/auth/setup", { method: "POST", body: JSON.stringify({ username, password }) });
      }
      const res = await api("/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password, device_name: "AVera Web Console", device_type: "web" }),
      });
      csrfToken = res.csrf_token || "";
      setStatus("auth-msg", "", false);
      showSignedIn(res.user);
    } catch (err) {
      setStatus("auth-msg", err.message, true);
    }
  });

  $("btn-logout").addEventListener("click", async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } catch {}
    csrfToken = "";
    showAuth(false);
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // --- Tab 1: Migration Wizard ---

  $("mig-legacy-dir").addEventListener("input", () => {
    setStepState(1);
    showNotice("mig-inline-msg", "", false);
  });
  $("mig-legacy-user-dir").addEventListener("input", () => {
    setStepState(1);
    showNotice("mig-inline-msg", "", false);
  });

  $("btn-mig-go-lib").addEventListener("click", () => {
    switchTab("libraries");
    loadCatalog();
  });

  async function runMigration(endpoint) {
    const legacyDir = $("mig-legacy-dir").value.trim();
    if (!legacyDir) {
      showNotice("mig-inline-msg", "请先填写「① 旧版 Amane 主库数据目录（amane/data）」，再点击检查。", true);
      return;
    }
    const body = {
      legacy_dir: legacyDir,
      legacy_user_dir: $("mig-legacy-user-dir").value.trim(),
      translations_db_path: $("mig-trans-db").value.trim(),
      link_mode: $("mig-link-mode").value,
    };
    showNotice("mig-inline-msg", "正在扫描与核对，请稍候…", false);
    try {
      const res = await api(endpoint, { method: "POST", body: JSON.stringify(body) });
      $("mig-result-card").classList.remove("hidden");
      $("mig-output").textContent = JSON.stringify(res, null, 2);

      if (res.mode === "dry_run") {
        const totalFound = (res.catalog_items || 0) + (res.user_records_total || 0);
        $("mig-result-title").textContent = "第一步检查完成 · 待搬运清单";
        $("mig-result-badge").textContent = res.conflicts === 0 ? "✓ 0 冲突，可放心迁移" : `发现 ${res.conflicts} 处冲突`;
        renderStatCards($("mig-summary"), [
          { label: "旧片库影片", value: `${res.catalog_items} 部` },
          { label: "观影与个人记录", value: `${res.user_records_total} 条` },
          { label: "已缓存翻译", value: `${res.translations_ok} 条` },
          { label: "预计耗时", value: `约 ${res.estimated_seconds} 秒` },
        ]);

        const lines = [];
        const dryLibs = res.libraries || [];
        if (dryLibs.length) {
          lines.push(`✓ 将按原分组保留 ${dryLibs.length} 个媒体库：${dryLibs.map((x) => x.name).join(" / ")}`);
        }
        const ut = res.user_tables || {};
        for (const [tbl, cnt] of Object.entries(ut)) {
          if (cnt > 0) {
            lines.push(`✓ 发现 ${TABLE_LABELS[tbl] || tbl}：${cnt} 条`);
          }
        }
        const subFiles = res.disk_assets && res.disk_assets.subtitles_dir ? res.disk_assets.subtitles_dir.files : 0;
        if (subFiles > 0) lines.push(`✓ 发现外挂字幕文件：${subFiles} 份`);
        if (!lines.length) {
          lines.push("提示：该目录下暂未发现旧版数据文件，请确认路径是否正确。");
        }
        renderReadableList($("mig-checklist"), lines);

        if (totalFound > 0) {
          setStepState(2);
          showNotice("mig-inline-msg", "检查通过！未改动旧版任何文件。确认清单无误后，请点亮着的「② 确认无误，开始迁移」。", false);
        } else {
          setStepState(1);
          showNotice("mig-inline-msg", "该目录里没有找到可迁移的旧版数据，请核对文件夹路径。", true);
        }
      } else {
        const isInc = res.mode === "incremental";
        const recMap = res.reconciliation || {};
        const recVals = Object.values(recMap);
        const totalMig = recVals.reduce((a, x) => a + (x.migrated || 0), 0);
        const totalGhost = recVals.reduce((a, x) => a + (x.ghost_retained || 0), 0);
        const subCopied = (res.files && res.files.subtitles && res.files.subtitles.migrated_files) || 0;

        $("mig-result-title").textContent = isInc ? "增量同步完成 · 最新记录已合拢" : "第二步迁移完成 · 逐项对账单";
        $("mig-result-badge").textContent = "✓ 零遗漏完成";
        renderStatCards($("mig-summary"), [
          { label: "导入影片", value: `${(res.catalog && res.catalog.items_imported) || 0} 部` },
          { label: "已搬运记录", value: `${totalMig} 条` },
          { label: "缺片幽灵留档", value: `${totalGhost} 条` },
          { label: "外挂字幕", value: `${subCopied} 份` },
        ]);

        const lines = [];
        const migLibs = (res.catalog && res.catalog.libraries) || [];
        if (migLibs.length) {
          lines.push(`✓ 已 1:1 转为 AVera 普通媒体库（${migLibs.length} 个）：${migLibs.map((x) => x.name).join(" / ")}`);
        }
        for (const [tbl, info] of Object.entries(recMap)) {
          if ((info.source || 0) > 0) {
            const ghostNote = info.ghost_retained ? `（其中 ${info.ghost_retained} 条已留档防丢）` : "";
            lines.push(`✓ ${TABLE_LABELS[tbl] || tbl}：源 ${info.source} 条 → 已落库 ${info.migrated} 条${ghostNote}`);
          }
        }
        renderReadableList($("mig-checklist"), lines);
        setStepState(3);
        $("btn-mig-go-lib").classList.remove("hidden");
        showNotice(
          "mig-inline-msg",
          isInc
            ? "同步完成！旧版最新记录已合并进来，你在 AVera 里更晚的进度已自动保留。"
            : "搬家完成！原媒体库分组已直接转正，手工改过的标题和封面已自动加锁，现在可以点「去片库看看迁移结果 →」。",
          false
        );
        loadLibraries();
        loadCatalog();
      }
    } catch (err) {
      showNotice("mig-inline-msg", `无法执行：${err.message}`, true);
    }
  }

  $("btn-mig-dry").addEventListener("click", () => runMigration("/migration/dry-run"));
  $("btn-mig-run").addEventListener("click", () => runMigration("/migration/run"));
  $("btn-mig-inc").addEventListener("click", () => runMigration("/migration/incremental"));

  // --- Tab 2: Libraries & Standard Film Cards ---

  $("btn-toggle-add-lib").addEventListener("click", () => {
    $("lib-admin-box").classList.toggle("hidden");
  });
  $("btn-lib-cancel").addEventListener("click", () => {
    $("lib-admin-box").classList.add("hidden");
  });
  document.querySelectorAll("#lib-provider-pills .source-pill").forEach((btn) => {
    btn.addEventListener("click", () => updateProviderForm(btn.dataset.provider));
  });

  // Single shared MarkBadges component (DESIGN_UI_RULES.md §2.2: server-side marks only)
  function renderMarkBadges(marks) {
    const wrap = document.createElement("div");
    wrap.className = "mark-badges";
    for (const m of marks || []) {
      const b = document.createElement("span");
      b.className = "mark-badge";
      b.textContent = m;
      wrap.appendChild(b);
    }
    return wrap;
  }

  // --- Shared Display Title Formatter (DESIGN_UI_RULES.md §2.1) ---
  const TITLE_TPL_KEY = "avera_title_template_v1";
  const DEFAULT_TITLE_TEMPLATE = [
    { key: "number", label: "番号", enabled: true },
    { key: "title", label: "翻译标题", enabled: true },
    { key: "actors", label: "演员", enabled: true },
    { key: "original_title", label: "原标题", enabled: false },
    { key: "year", label: "发行年份", enabled: false },
    { key: "studio", label: "片商", enabled: false },
    { key: "series", label: "系列", enabled: false },
  ];

  function loadTitleTemplate() {
    try {
      const saved = JSON.parse(localStorage.getItem(TITLE_TPL_KEY) || "null");
      if (Array.isArray(saved) && saved.length) {
        const byKey = Object.fromEntries(DEFAULT_TITLE_TEMPLATE.map((x) => [x.key, x]));
        const out = [];
        for (const item of saved) {
          if (item && byKey[item.key]) {
            out.push({ key: item.key, label: byKey[item.key].label, enabled: Boolean(item.enabled) });
          }
        }
        for (const def of DEFAULT_TITLE_TEMPLATE) {
          if (!out.some((x) => x.key === def.key)) out.push({ ...def });
        }
        return out;
      }
    } catch {}
    return DEFAULT_TITLE_TEMPLATE.map((x) => ({ ...x }));
  }

  let titleTemplate = loadTitleTemplate();
  let lastCatalogItems = [];

  function saveTitleTemplate() {
    try {
      localStorage.setItem(TITLE_TPL_KEY, JSON.stringify(titleTemplate));
    } catch {}
  }

  function formatDisplayTitle(it, tpl) {
    const template = tpl || titleTemplate;
    const parts = [];
    for (const seg of template) {
      if (!seg.enabled) continue;
      let val = "";
      if (seg.key === "number") {
        val = (it.number || "").trim();
      } else if (seg.key === "title") {
        val = (it.title || it.original_title || "").trim();
      } else if (seg.key === "original_title") {
        val = (it.original_title || "").trim();
      } else if (seg.key === "actors") {
        const acts = Array.isArray(it.actors) ? it.actors.filter(Boolean) : [];
        if (acts.length > 2) val = `${acts.slice(0, 2).join(" / ")} 等${acts.length}人`;
        else if (acts.length > 0) val = acts.join(" / ");
      } else if (seg.key === "year") {
        val = (it.release_date || "").slice(0, 4).trim();
      } else if (seg.key === "studio") {
        val = (it.studio || "").trim();
      } else if (seg.key === "series") {
        val = (it.series || "").trim();
      }
      if (val && !parts.includes(val)) parts.push(val);
    }
    if (!parts.length) {
      return it.number || it.title || it.canonical_key || "";
    }
    return parts.join(" · ");
  }

  function renderTitleTemplateEditor() {
    const wrap = $("title-tpl-list");
    if (!wrap) return;
    wrap.textContent = "";
    const sampleItem = lastCatalogItems[0] || {
      number: "SSIS-406",
      title: "才色兼备女上司周末限定约会",
      original_title: "才色兼備な女上司が思う存分に羽目を外し",
      actors: ["葵司"],
      release_date: "2022-05-20",
      studio: "S1 NO.1 STYLE",
      series: "经典系列",
    };
    const prevEl = $("title-tpl-preview");
    if (prevEl) {
      prevEl.textContent = `实时预览：${formatDisplayTitle(sampleItem, titleTemplate)}`;
    }
    titleTemplate.forEach((seg, idx) => {
      const pill = document.createElement("div");
      pill.className = "tpl-pill";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = seg.enabled;
      chk.addEventListener("change", () => {
        seg.enabled = chk.checked;
        saveTitleTemplate();
        renderTitleTemplateEditor();
        rerenderCatalogGrid();
      });
      const lbl = document.createElement("span");
      lbl.textContent = seg.label;
      const up = document.createElement("button");
      up.type = "button";
      up.textContent = "◀";
      up.title = "左移";
      up.disabled = idx === 0;
      up.addEventListener("click", () => {
        if (idx <= 0) return;
        [titleTemplate[idx - 1], titleTemplate[idx]] = [titleTemplate[idx], titleTemplate[idx - 1]];
        saveTitleTemplate();
        renderTitleTemplateEditor();
        rerenderCatalogGrid();
      });
      const dn = document.createElement("button");
      dn.type = "button";
      dn.textContent = "▶";
      dn.title = "右移";
      dn.disabled = idx === titleTemplate.length - 1;
      dn.addEventListener("click", () => {
        if (idx >= titleTemplate.length - 1) return;
        [titleTemplate[idx], titleTemplate[idx + 1]] = [titleTemplate[idx + 1], titleTemplate[idx]];
        saveTitleTemplate();
        renderTitleTemplateEditor();
        rerenderCatalogGrid();
      });
      pill.appendChild(chk);
      pill.appendChild(lbl);
      pill.appendChild(up);
      pill.appendChild(dn);
      wrap.appendChild(pill);
    });
  }

  function rerenderCatalogGrid() {
    const grid = $("cat-grid");
    if (!grid || !lastCatalogItems.length) return;
    grid.textContent = "";
    for (const it of lastCatalogItems) {
      grid.appendChild(renderFilmCard(it));
    }
  }

  const btnTplReset = $("btn-tpl-reset");
  if (btnTplReset) {
    btnTplReset.addEventListener("click", () => {
      titleTemplate = DEFAULT_TITLE_TEMPLATE.map((x) => ({ ...x }));
      saveTitleTemplate();
      renderTitleTemplateEditor();
      rerenderCatalogGrid();
    });
  }

  // Standard PosterCard renderer (DESIGN_UI_RULES.md §2.1)
  function renderFilmCard(it) {
    const card = document.createElement("div");
    card.className = "item-card";

    const posterWrap = document.createElement("div");
    posterWrap.className = "item-poster-wrap";
    if (it.has_poster && it.urls && it.urls.thumb_sm) {
      const img = document.createElement("img");
      img.src = `.${it.urls.thumb_sm}`;
      img.alt = it.number || it.title || "";
      img.loading = "lazy";
      posterWrap.appendChild(img);
    } else {
      const ph = document.createElement("div");
      ph.className = "item-poster-placeholder";
      ph.textContent = it.number || it.canonical_key || "AVera";
      posterWrap.appendChild(ph);
    }

    const hist = it.history;
    if (hist && hist.duration > 0 && hist.position > 0) {
      const pct = Math.min(100, Math.max(2, Math.round((hist.position / hist.duration) * 100)));
      const track = document.createElement("div");
      track.className = "item-progress-track";
      const fill = document.createElement("div");
      fill.className = "item-progress-fill";
      fill.style.width = `${pct}%`;
      track.appendChild(fill);
      posterWrap.appendChild(track);
    }
    card.appendChild(posterWrap);

    const body = document.createElement("div");
    body.className = "item-body";

    const head = document.createElement("div");
    head.className = "item-head";
    const code = document.createElement("div");
    code.className = "code";
    const offlineTag = it.source_count > 0 && !it.is_online ? " · 离线" : "";
    code.textContent = `${it.number || it.title || it.canonical_key}${offlineTag}`;
    head.appendChild(code);
    if (it.score && Number(it.score) > 0) {
      const sc = document.createElement("span");
      sc.className = "item-score";
      sc.textContent = `★ ${Number(it.score).toFixed(1)}`;
      head.appendChild(sc);
    }
    body.appendChild(head);

    const title = document.createElement("div");
    title.className = "title";
    const displayTitle = formatDisplayTitle(it, titleTemplate);
    title.title = displayTitle;
    title.textContent = displayTitle;
    body.appendChild(title);

    if ((it.marks || []).length) {
      body.appendChild(renderMarkBadges(it.marks));
    }

    const meta = document.createElement("div");
    meta.className = "meta";
    const locked = (it.locked_fields || []).length ? " · 已锁" : "";
    meta.textContent = `${(it.actors || []).slice(0, 3).join(", ") || "未知演员"} · ${it.source_count} 片源${locked}`;
    body.appendChild(meta);

    card.appendChild(body);
    card.addEventListener("click", () => openFilmDetail(it.canonical_key));
    return card;
  }

  let activeActorFilter = "";
  let currentDetailKey = "";

  async function openFilmDetail(canonicalKey) {
    currentDetailKey = canonicalKey;
    const modal = $("film-detail-modal");
    modal.classList.remove("hidden");
    setStatus("det-msg", "", false);
    $("det-title").textContent = "加载档案中…";
    try {
      const it = await api(`/catalog/items/${encodeURIComponent(canonicalKey)}`);
      $("det-code").textContent = it.number || it.canonical_key;
      const scVals = Object.values(it.scores || {}).filter((v) => Number(v) > 0);
      $("det-score").textContent = scVals.length ? `★ ${Number(scVals[0]).toFixed(2)}` : "";
      const locked = it.locked_fields || [];
      $("det-lock-pill").classList.toggle("hidden", !locked.length);
      $("det-lock-pill").textContent = locked.length ? `🔒 已锁定：${locked.join(", ")}` : "";

      const posterEl = $("det-poster");
      if (it.urls && it.urls.thumb_md) {
        posterEl.src = `.${it.urls.thumb_md}&_t=${Date.now()}`;
      } else {
        posterEl.removeAttribute("src");
      }

      const mWrap = $("det-marks");
      mWrap.textContent = "";
      for (const m of it.marks || []) {
        const b = document.createElement("span");
        b.className = "mark-badge";
        b.textContent = m;
        mWrap.appendChild(b);
      }

      const hitSrcs = it.scrape_sources || [];
      $("det-sources-hit").textContent = hitSrcs.length
        ? `命中数据源：${hitSrcs.join(" + ")}`
        : "本地文件 / NFO 来源";

      $("det-title").textContent = it.title || it.number;
      $("det-orig-title").textContent =
        it.original_title && it.original_title !== it.title ? `原名：${it.original_title}` : "";
      const mins = it.runtime_sec ? `${Math.round(it.runtime_sec / 60)} 分钟` : "";
      const parts = [it.release_date, mins, it.studio, it.series, it.director ? `导演：${it.director}` : ""].filter(Boolean);
      $("det-meta-line").textContent = parts.join(" · ") || "基础档案已入库";

      const actWrap = $("det-actors");
      actWrap.textContent = "";
      for (const a of it.actors || []) {
        const ch = document.createElement("span");
        ch.className = "chip clickable";
        ch.textContent = a;
        ch.addEventListener("click", () => {
          activeActorFilter = a;
          modal.classList.add("hidden");
          loadCatalog();
        });
        actWrap.appendChild(ch);
      }
      if (!(it.actors || []).length) {
        const em = document.createElement("span");
        em.className = "dim";
        em.textContent = "暂无演员标注";
        actWrap.appendChild(em);
      }

      const tagWrap = $("det-tags");
      tagWrap.textContent = "";
      for (const t of (it.tags || []).slice(0, 18)) {
        const ch = document.createElement("span");
        ch.className = "chip";
        ch.textContent = t;
        tagWrap.appendChild(ch);
      }
      if (!(it.tags || []).length) {
        const em = document.createElement("span");
        em.className = "dim";
        em.textContent = "暂无标签";
        tagWrap.appendChild(em);
      }

      $("det-plot").textContent = it.plot || "暂无简介（如源站提供日文简介，可在「洗版与补译」一键补译）。";

      const fList = $("det-files");
      fList.textContent = "";
      for (const s of it.sources || []) {
        const li = document.createElement("li");
        const disc = s.disc_part ? ` [${s.disc_part}]` : "";
        const vtags = (s.version_tags || []).length ? ` · ${s.version_tags.join("/")}` : "";
        const fname = (s.file_path || "").split(/[\\/]/).pop() || s.file_path || "(仅元数据档案)";
        li.textContent = `${s.library_key || s.provider}${disc}：${fname}${vtags}`;
        fList.appendChild(li);
      }
      if (!(it.sources || []).length) {
        const li = document.createElement("li");
        li.textContent = "外网直接刮削档案（暂未关联本地视频文件）";
        fList.appendChild(li);
      }

      if (it.completeness) {
        const t1 = Object.entries(it.completeness.tier1 || {})
          .map(([k, v]) => `${k}:${v}`)
          .slice(0, 5)
          .join(" / ");
        const t2 = Object.entries(it.completeness.tier2 || {})
          .filter(([, v]) => v !== "not_applicable")
          .map(([k, v]) => `${k}:${v}`)
          .join(" / ");
        $("det-completeness").textContent = `完整度账本：Tier0=${it.completeness.tier0} ｜ Tier1(${t1})${t2 ? ` ｜ Tier2(${t2})` : ""}`;
      } else {
        $("det-completeness").textContent = "";
      }

      $("det-edit-title").value = it.title || "";
      $("det-edit-cover").value = "";
    } catch (err) {
      $("det-title").textContent = `加载失败：${err.message}`;
    }
  }

  $("btn-det-close").addEventListener("click", () => $("film-detail-modal").classList.add("hidden"));
  $("film-detail-modal").addEventListener("click", (e) => {
    if (e.target === $("film-detail-modal")) $("film-detail-modal").classList.add("hidden");
  });

  $("btn-det-save-lock").addEventListener("click", async () => {
    if (!currentDetailKey) return;
    const fields = {};
    const newTitle = $("det-edit-title").value.trim();
    if (newTitle) fields.title = newTitle;
    const newCover = $("det-edit-cover").value.trim();
    if (!Object.keys(fields).length && !newCover) {
      setStatus("det-msg", "请至少修改标题或填入新封面地址。", true);
      return;
    }
    try {
      const res = await api(`/user/meta-override/${encodeURIComponent(currentDetailKey)}`, {
        method: "PUT",
        body: JSON.stringify({ fields, cover: newCover }),
      });
      setStatus("det-msg", `✓ 已保存并锁定字段（${(res.locked_fields || []).join(", ")}），后续重刮绝不覆盖。`, false);
      await openFilmDetail(currentDetailKey);
      loadCatalog();
    } catch (err) {
      setStatus("det-msg", err.message, true);
    }
  });

  $("btn-det-rescrape").addEventListener("click", async () => {
    if (!currentDetailKey) return;
    setStatus("det-msg", "正在连外网重新刮削并校验手改锁…", false);
    try {
      const res = await api("/scraper/run", {
        method: "POST",
        body: JSON.stringify({ number: currentDetailKey, use_cache: false, persist: true }),
      });
      if (res.ok) {
        setStatus("det-msg", `✓ 重刮完成（${res.elapsed_ms || 0}ms · 命中 ${(res.sources_hit || []).join("+")}），锁定字段纹丝不动！`, false);
      } else {
        setStatus("det-msg", `重刮未命中：${res.reason_human || ""}`, true);
      }
      await openFilmDetail(currentDetailKey);
      loadCatalog();
    } catch (err) {
      setStatus("det-msg", err.message, true);
    }
  });

  $("btn-live-scrape").addEventListener("click", async () => {
    const raw = $("live-scrape-input").value.trim();
    if (!raw) {
      showNotice("live-scrape-msg", "请先输入一个真番号（如 SSIS-406 / GIGP-73 / SIRO-5000 / 010123-001）。", true);
      return;
    }
    showNotice("live-scrape-msg", `正在经分流代理实时刮削「${raw}」并智能裁剪竖版封面，请稍候…`, false);
    try {
      const res = await api("/scraper/run", {
        method: "POST",
        body: JSON.stringify({ number: raw, use_cache: false, persist: true }),
      });
      if (res.ok) {
        const cropInfo = res.poster_crop && res.poster_crop.ok
          ? ` · 竖版人脸智能裁剪中心 x=${res.poster_crop.subject_center_x}`
          : "";
        showNotice(
          "live-scrape-msg",
          `✓ 刮削成功！${res.canonical_key}（${res.elapsed_ms}ms · 命中 ${(res.sources_hit || []).join(" + ")}${cropInfo}）—— 已自动置顶，点击海报卡片可看完整档案。`,
          false
        );
        $("live-scrape-input").value = "";
        await loadCatalog();
        openFilmDetail(res.canonical_key);
      } else {
        showNotice("live-scrape-msg", `未命中：${res.reason_human || "已归入待处理收件箱"}`, true);
        loadScraperPanel();
      }
    } catch (err) {
      showNotice("live-scrape-msg", `刮削失败：${err.message}`, true);
    }
  });

  async function loadLibraries() {
    const container = $("lib-list");
    container.textContent = "";
    try {
      const res = await api("/libraries");
      const items = res.items || [];
      $("lib-list-wrap").classList.toggle("hidden", !items.length);
      for (const lib of items) {
        const chip = document.createElement("div");
        chip.className = "chip";
        const label = document.createElement("span");
        label.textContent = `${lib.name} · ${PROVIDER_CN[lib.provider] || lib.provider}`;
        chip.appendChild(label);
        if (currentRole === "admin") {
          const scanBtn = document.createElement("button");
          scanBtn.className = "glass-btn";
          scanBtn.textContent = "立即扫描";
          scanBtn.addEventListener("click", async () => {
            scanBtn.textContent = "扫描中…";
            try {
              const sres = await api(`/libraries/${encodeURIComponent(lib.library_key)}/scan`, { method: "POST" });
              setStatus("lib-msg", `✓ 扫描完成：识别 ${sres.items_upserted || sres.items_synced || sres.items_imported || 0} 部影片。`, false);
              await loadCatalog();
            } catch (err) {
              setStatus("lib-msg", `扫描失败：${err.message}`, true);
            } finally {
              scanBtn.textContent = "立即扫描";
            }
          });
          chip.appendChild(scanBtn);
        }
        container.appendChild(chip);
      }
    } catch (err) {
      setStatus("lib-msg", err.message, true);
    }
  }

  async function loadCatalog() {
    const grid = $("cat-grid");
    grid.textContent = "";
    const q = encodeURIComponent($("cat-search").value.trim());
    const actorParam = activeActorFilter ? `&actor=${encodeURIComponent(activeActorFilter)}` : "";
    const fStrip = $("cat-filter-strip");
    fStrip.textContent = "";
    if (activeActorFilter) {
      fStrip.classList.remove("hidden");
      const ch = document.createElement("span");
      ch.className = "chip clickable";
      ch.textContent = `当前筛选演员：${activeActorFilter}  ✕`;
      ch.addEventListener("click", () => {
        activeActorFilter = "";
        loadCatalog();
      });
      fStrip.appendChild(ch);
    } else {
      fStrip.classList.add("hidden");
    }
    try {
      const res = await api(`/catalog/items?limit=60&q=${q}${actorParam}`);
      lastCatalogItems = res.items || [];
      renderTitleTemplateEditor();
      for (const it of lastCatalogItems) {
        grid.appendChild(renderFilmCard(it));
      }
      if (!(res.items || []).length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        empty.textContent = $("cat-search").value.trim()
          ? "没有找到匹配影片，请尝试换个关键词或编号。"
          : "片库暂时是空的：点右上角「+ 接入新片源」，或切到「从旧版搬家」一键导入即可看到影片。";
        grid.appendChild(empty);
      }
    } catch (err) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = `加载片库失败：${err.message}`;
      grid.appendChild(empty);
    }
  }

  $("btn-lib-add").addEventListener("click", async () => {
    const name = $("lib-name").value.trim();
    const root = $("lib-root").value.trim();
    const meta = PROVIDER_META[selectedProvider] || PROVIDER_META.local;
    const apiKey = $("lib-apikey").value.trim();
    const username = $("lib-username").value.trim();
    if (!name || !root) {
      setStatus("lib-msg", "请填写片库名称与路径/服务地址。", true);
      return;
    }
    if (meta.needsEmby && !apiKey) {
      setStatus("lib-msg", "接入 Emby / Jellyfin 需要填写 API 密钥。", true);
      return;
    }
    const slug = `${selectedProvider}-${Date.now().toString(36)}`;
    const config = meta.needsEmby ? { base_url: root, api_key: apiKey, username } : {};
    try {
      await api("/libraries", {
        method: "POST",
        body: JSON.stringify({
          library_key: slug,
          name,
          provider: selectedProvider,
          root_path: root,
          read_only: true,
          config,
        }),
      });
      setStatus("lib-msg", "✓ 已添加只读片源，点击下方「立即扫描」即可入库。", false);
      $("lib-name").value = "";
      $("lib-root").value = "";
      $("lib-apikey").value = "";
      $("lib-username").value = "";
      await loadLibraries();
    } catch (err) {
      setStatus("lib-msg", err.message, true);
    }
  });

  $("btn-lib-refresh").addEventListener("click", loadCatalog);
  $("btn-cat-search").addEventListener("click", loadCatalog);

  // --- Tab 3: 4 Real Network Channels & Path Mapping ---

  async function loadProxies() {
    try {
      const res = await api("/network/proxies");
      const ch = res.channels || {};
      if (ch.scraper_proxy) $("px-scraper").placeholder = `当前已配置：${ch.scraper_proxy}（留空保持或填新地址）`;
      if (ch.ai_proxy) $("px-ai").placeholder = `当前已配置：${ch.ai_proxy}（留空保持或填新地址）`;
      const sites = ch.site_proxies || {};
      const firstDomain = Object.keys(sites)[0];
      if (firstDomain) {
        $("px-site-domain").value = firstDomain;
        $("px-site-proxy").placeholder = `当前已配置：${sites[firstDomain]}`;
      }
    } catch {}
  }

  $("btn-px-save").addEventListener("click", async () => {
    const payload = {
      scraper_proxy: $("px-scraper").value.trim(),
      ai_proxy: $("px-ai").value.trim(),
    };
    const dom = $("px-site-domain").value.trim();
    const spx = $("px-site-proxy").value.trim();
    if (dom && spx) {
      payload.site_proxies = { [dom]: spx };
    } else {
      payload.site_proxies = {};
    }
    try {
      await api("/network/proxies", { method: "PUT", body: JSON.stringify(payload) });
      showNotice("px-msg", "✓ 四个网络通道设置已保存（内网地址始终强制直连）。", false);
      loadProxies();
    } catch (err) {
      showNotice("px-msg", `保存失败：${err.message}`, true);
    }
  });

  document.querySelectorAll("[data-test-channel]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const ch = btn.dataset.testChannel;
      const outId = `px-res-${ch}`;
      const defaultTargets = {
        local_direct: `${window.location.origin}/api/v1/health`,
        scraper_proxy: "https://example.com",
        site_proxy: `https://${$("px-site-domain").value.trim() || "www.dmm.co.jp"}`,
        ai_proxy: "https://api.deepseek.com",
      };
      setStatus(outId, "测通中…", false);
      try {
        const res = await api("/network/proxies/test", {
          method: "POST",
          body: JSON.stringify({ channel: ch, target_url: defaultTargets[ch] }),
        });
        if (res.ok) {
          setStatus(outId, `✓ 畅通（${res.latency_ms}ms · ${res.used_proxy ? "走代理" : "直连"}）`, false);
        } else {
          setStatus(outId, `未连通（${res.used_proxy ? "代理不可达" : "直连失败"}，请检查网络）`, true);
        }
      } catch (err) {
        setStatus(outId, `测通失败：${err.message}`, true);
      }
    });
  });

  async function loadPathMappings() {
    const wrap = $("pm-list");
    wrap.textContent = "";
    try {
      const res = await api("/path-mappings");
      const items = res.items || [];
      if (!items.length) {
        const d = document.createElement("div");
        d.className = "dim";
        d.textContent = "目前没有配置路径对照规则（只使用本地目录时无需配置）。";
        wrap.appendChild(d);
        return;
      }
      const ul = document.createElement("ul");
      ul.className = "readable-list";
      for (const it of items) {
        const li = document.createElement("li");
        li.textContent = `${it.name}：${it.source_prefix}  →  ${it.target_prefix}${it.desktop_smb_prefix ? "（桌面直读 " + it.desktop_smb_prefix + "）" : ""}`;
        ul.appendChild(li);
      }
      wrap.appendChild(ul);
    } catch {}
  }

  $("btn-pm-add").addEventListener("click", async () => {
    const name = $("pm-name").value.trim();
    const src = $("pm-src").value.trim();
    const dst = $("pm-dst").value.trim();
    if (!name || !src || !dst) {
      setStatus("pm-msg", "请填写规则名称、对方路径前缀与 AVera 路径前缀。", true);
      return;
    }
    try {
      await api("/path-mappings", {
        method: "POST",
        body: JSON.stringify({
          name,
          source_prefix: src,
          target_prefix: dst,
          desktop_smb_prefix: $("pm-smb").value.trim(),
        }),
      });
      setStatus("pm-msg", "✓ 路径对照规则已保存。", false);
      $("pm-name").value = "";
      $("pm-src").value = "";
      $("pm-dst").value = "";
      $("pm-smb").value = "";
      await loadPathMappings();
    } catch (err) {
      setStatus("pm-msg", err.message, true);
    }
  });

  // --- Tab 4: Real Backup List + Download/Upload Restore + Rollback + Cleanup ---

  async function loadBackupPanel() {
    try {
      const [listRes, rbRes] = await Promise.all([
        api("/backup/list"),
        api("/backup/rollback-info"),
      ]);
      const items = listRes.items || [];
      if (!items.length) {
        renderReadableList($("bk-list"), ["还没有热备记录，点击上方「立即热备一份」即可创建。"]);
      } else {
        renderReadableList(
          $("bk-list"),
          items.slice(0, 6).map((b) => `✓ ${b.filename}（${(b.size_bytes / 1024).toFixed(1)} KB · ${b.modified_at.replace("T", " ").replace("Z", "")}）`)
        );
      }
      $("btn-bk-rollback").classList.toggle("hidden", !rbRes.available);
    } catch {}
  }

  $("btn-bk-hot").addEventListener("click", async () => {
    setStatus("bk-hot-msg", "正在备份…", false);
    try {
      const res = await api("/backup/hot", { method: "POST" });
      setStatus("bk-hot-msg", `✓ 已生成热备（${(res.size_bytes / 1024).toFixed(1)} KB）`, false);
      await loadBackupPanel();
    } catch (err) {
      setStatus("bk-hot-msg", `备份失败：${err.message}`, true);
    }
  });

  $("btn-bk-download").addEventListener("click", async () => {
    showNotice("bk-port-msg", "正在打包你的观影记忆…", false);
    try {
      const data = await api("/backup/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `avera-backup-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showNotice("bk-port-msg", `✓ 已开始下载备份文件（共含 ${data.count} 部影片的观影记忆、收藏、评分与片单）。`, false);
    } catch (err) {
      showNotice("bk-port-msg", `导出失败：${err.message}`, true);
    }
  });

  $("bk-import-file").addEventListener("change", async (ev) => {
    const file = ev.target.files && ev.target.files[0];
    ev.target.value = "";
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      if (!parsed || !Array.isArray(parsed.items)) {
        showNotice("bk-port-msg", "这不是有效的 AVera 备份文件。", true);
        return;
      }
      showNotice("bk-port-msg", "正在合并恢复（已自动拍一份撤回快照）…", false);
      const res = await api("/backup/import", {
        method: "POST",
        body: JSON.stringify({
          items: parsed.items,
          tombstones: parsed.tombstones || [],
          mode: "merge",
          dry_run: false,
        }),
      });
      const ap = res.applied || {};
      showNotice(
        "bk-port-msg",
        `✓ 恢复完成：收藏 ${ap.favorites || 0} 条 · 评分 ${ap.ratings || 0} 条 · 进度 ${ap.history || 0} 条 · 片单 ${ap.collections || 0} 条（不满意可点「撤销上次恢复」）。`,
        false
      );
      await loadBackupPanel();
      loadCatalog();
    } catch (err) {
      showNotice("bk-port-msg", `恢复失败：${err.message}`, true);
    }
  });

  $("btn-bk-rollback").addEventListener("click", async () => {
    try {
      await api("/backup/rollback", { method: "POST" });
      showNotice("bk-port-msg", "✓ 已撤销上次恢复，观影记忆已回到恢复前的状态。", false);
      await loadBackupPanel();
    } catch (err) {
      showNotice("bk-port-msg", `撤销失败：${err.message}`, true);
    }
  });

  $("btn-hk-run").addEventListener("click", async () => {
    setStatus("hk-msg", "正在清理…", false);
    try {
      const res = await api("/housekeeping/run", { method: "POST" });
      const th = res.thumbs || {};
      const freedKb = ((th.freed_bytes || 0) / 1024).toFixed(1);
      setStatus(
        "hk-msg",
        `✓ 清理完成：清除旧版缩略图 ${th.stale_versions_purged || 0} 张、超限缓存 ${th.evicted_files || 0} 张（释放 ${freedKb} KB），数据库空间已整理。`,
        false
      );
    } catch (err) {
      setStatus("hk-msg", `清理失败：${err.message}`, true);
    }
  });

  // --- Tab 5: Scraper Health, Triage Inbox & Hot-Reload Rules (M2) ---

  async function loadScraperPanel() {
    try {
      const [hRes, tRes, aRes] = await Promise.all([
        api("/scraper/sources/health"),
        api("/triage/inbox?status=open"),
        api("/scraper/affixes"),
      ]);
      $("rule-pack-pill").textContent = `规则包 v${hRes.rule_pack_version || "内置"}`;

      const healthBySrc = {};
      for (const h of hRes.health || []) healthBySrc[h.source_id] = h;
      const metaList = hRes.sources_meta || (hRes.configured_sources || []).map((sid) => ({
        source_id: sid, label: sid, tier: 0, enabled: true,
      }));
      const hGrid = $("source-health-grid");
      hGrid.textContent = "";
      for (const sm of metaList) {
        const sid = sm.source_id;
        const info = healthBySrc[sid] || { state: "healthy", cooldown_remaining_sec: 0, last_error: "" };
        const box = document.createElement("div");
        box.className = `source-card${info.state === "tripped" ? " tripped" : ""}`;
        const hd = document.createElement("div");
        hd.className = "source-card-head";
        const nameEl = document.createElement("span");
        nameEl.textContent = sm.label || sid;
        const tierEl = document.createElement("span");
        tierEl.className = "mark-badge";
        tierEl.textContent = `T${sm.tier ?? 0}`;
        hd.appendChild(nameEl);
        hd.appendChild(tierEl);
        box.appendChild(hd);

        const val = document.createElement("div");
        val.className = "dim";
        val.style.fontSize = "12px";
        if (!sm.enabled) {
          val.textContent = "未启用（按需选配）";
        } else if (info.state === "tripped") {
          val.textContent = `⚡ 熔断冷却中（余 ${info.cooldown_remaining_sec}s · 自动切备源）`;
        } else if (info.state === "degraded") {
          val.textContent = "⚠ 降级重试中";
        } else {
          val.textContent = "✓ 正常待命";
        }
        box.appendChild(val);

        if (info.state !== "healthy" && sm.enabled) {
          const rbtn = document.createElement("button");
          rbtn.className = "glass-btn";
          rbtn.style.marginTop = "4px";
          rbtn.style.padding = "4px 10px";
          rbtn.style.fontSize = "11px";
          rbtn.textContent = "解除熔断";
          rbtn.addEventListener("click", async () => {
            await api(`/scraper/sources/${encodeURIComponent(sid)}/reset`, { method: "POST" });
            loadScraperPanel();
          });
          box.appendChild(rbtn);
        }
        hGrid.appendChild(box);
      }

      const tWrap = $("triage-list");
      tWrap.textContent = "";
      const items = tRes.items || [];
      if (!items.length) {
        const em = document.createElement("div");
        em.className = "empty-state";
        em.textContent = "✓ 当前没有待处理异常，全部影片均已顺利识别。";
        tWrap.appendChild(em);
      }
      for (const it of items) {
        const card = document.createElement("div");
        card.className = "triage-item";
        const head = document.createElement("div");
        head.className = "triage-head";
        const fname = document.createElement("strong");
        fname.textContent = it.file_path.split(/[\\/]/).pop() || it.file_path;
        const badge = document.createElement("span");
        badge.className = "safe-pill";
        badge.textContent = it.status === "red" ? "待人工纠偏" : "备源暂代";
        head.appendChild(fname);
        head.appendChild(badge);
        card.appendChild(head);

        const why = document.createElement("div");
        why.className = "dim";
        why.textContent = `原因：${it.reason_human} ｜ 影响：${it.impact_scope}`;
        card.appendChild(why);

        const fixRow = document.createElement("div");
        fixRow.className = "triage-fix-row";
        const numIn = document.createElement("input");
        numIn.type = "text";
        numIn.placeholder = "输入正确番号（如 SSIS-406）";
        numIn.value = it.extracted_number || "";

        const chkLbl = document.createElement("label");
        chkLbl.className = "chk-inline";
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = true;
        chkLbl.appendChild(chk);
        chkLbl.appendChild(document.createTextNode("记住此站广告前后缀"));

        const fixBtn = document.createElement("button");
        fixBtn.className = "btn-primary avera-cta-primary";
        fixBtn.textContent = "重新识别";
        fixBtn.addEventListener("click", async () => {
          const val = numIn.value.trim();
          if (!val) {
            showNotice("triage-msg", "请输入正确番号后再点重新识别。", true);
            return;
          }
          try {
            const fres = await api(`/triage/${it.id}/fix`, {
              method: "POST",
              body: JSON.stringify({ manual_number: val, learn_affix: chk.checked }),
            });
            const learnedN = (fres.learned_rules || []).length;
            showNotice(
              "triage-msg",
              fres.ok
                ? `✓ 已纠偏入库（${val}）${learnedN ? `，并自动记住 ${learnedN} 条广告前后缀规则` : ""}。`
                : `已记录前缀但线上源暂未查到 ${val}，可检查代理或先标为私藏。`,
              !fres.ok
            );
            loadScraperPanel();
            loadCatalog();
          } catch (err) {
            showNotice("triage-msg", err.message, true);
          }
        });

        const nonStdBtn = document.createElement("button");
        nonStdBtn.className = "glass-btn";
        nonStdBtn.textContent = "标为无番号私藏";
        nonStdBtn.addEventListener("click", async () => {
          await api(`/triage/${it.id}/non-standard`, { method: "POST", body: JSON.stringify({}) });
          showNotice("triage-msg", "✓ 已归入无番号私藏分组，移出收件箱。", false);
          loadScraperPanel();
          loadCatalog();
        });

        const diagBtn = document.createElement("button");
        diagBtn.className = "glass-btn";
        diagBtn.textContent = "复制脱敏诊断包";
        diagBtn.addEventListener("click", async () => {
          const bundle = await api(`/triage/${it.id}/diagnostics`);
          const txt = JSON.stringify(bundle, null, 2);
          try {
            await navigator.clipboard.writeText(txt);
            showNotice("triage-msg", "✓ 已复制脱敏诊断包到剪贴板（不含任何密码或密钥），可直接交给 AI 排查。", false);
          } catch {
            showNotice("triage-msg", `脱敏诊断包已生成（规则包 v${bundle.active_rule_pack_version}）。`, false);
          }
        });

        fixRow.appendChild(numIn);
        fixRow.appendChild(chkLbl);
        fixRow.appendChild(fixBtn);
        fixRow.appendChild(nonStdBtn);
        fixRow.appendChild(diagBtn);
        card.appendChild(fixRow);
        tWrap.appendChild(card);
      }

      const affWrap = $("affix-list");
      affWrap.textContent = "";
      const rules = aRes.items || [];
      if (!rules.length) {
        const d = document.createElement("span");
        d.className = "dim";
        d.textContent = "暂无已学习规则（在收件箱纠偏时勾选「记住此站广告前后缀」会自动积累）。";
        affWrap.appendChild(d);
      }
      for (const r of rules) {
        const ch = document.createElement("span");
        ch.className = "chip";
        ch.textContent = `${r.kind === "prefix" ? "前缀" : "后缀"}：${r.pattern}（命中 ${r.hit_count} 次）`;
        affWrap.appendChild(ch);
      }
    } catch {}
  }

  $("btn-scraper-refresh").addEventListener("click", loadScraperPanel);
  $("btn-rules-rollback").addEventListener("click", async () => {
    try {
      const res = await api("/scraper/rules/rollback", { method: "POST" });
      setStatus("rules-msg", `✓ 已回滚至规则包 v${res.rolled_back_to}`, false);
      loadScraperPanel();
    } catch (err) {
      setStatus("rules-msg", err.message, true);
    }
  });

  // --- Tab 6: Quality Upgrade & LLM Backfill Translator (M2) ---

  let llmPaused = false;
  let llmPresets = [];

  function populateHourSelects() {
    for (const id of ["llm-win-start", "llm-win-end"]) {
      const sel = $(id);
      if (!sel || sel.options.length > 0) continue;
      for (let h = 0; h < 24; h++) {
        const opt = document.createElement("option");
        opt.value = String(h);
        opt.textContent = `${String(h).padStart(2, "0")}:00`;
        sel.appendChild(opt);
      }
    }
  }

  function applyLlmPreset(presetId, currentModel = "") {
    const p = llmPresets.find((x) => x.id === presetId) || llmPresets[0];
    const mSel = $("llm-model-select");
    mSel.textContent = "";
    const models = (p && p.models) || [];
    for (const m of models) {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = m;
      mSel.appendChild(opt);
    }
    const custOpt = document.createElement("option");
    custOpt.value = "__custom__";
    custOpt.textContent = "自定义输入模型名…";
    mSel.appendChild(custOpt);

    if (p && p.base_url && presetId !== "custom") {
      $("llm-base-url").value = p.base_url;
    }

    const wantModel = currentModel || (p && p.default_model) || "";
    if (models.includes(wantModel)) {
      mSel.value = wantModel;
      $("llm-model-custom-wrap").classList.add("hidden");
      $("llm-model").value = wantModel;
    } else {
      mSel.value = "__custom__";
      $("llm-model-custom-wrap").classList.remove("hidden");
      $("llm-model").value = wantModel;
    }
  }

  function syncWindowPresetUi() {
    const val = $("llm-win-preset").value;
    const isCustom = val === "custom";
    $("llm-win-start-wrap").classList.toggle("hidden", !isCustom);
    $("llm-win-end-wrap").classList.toggle("hidden", !isCustom);
    if (val === "all_day") {
      $("llm-win-start").value = "0";
      $("llm-win-end").value = "0";
    } else if (val === "night_0_8" || val === "weekday_plus_night") {
      $("llm-win-start").value = "0";
      $("llm-win-end").value = "8";
    }
  }

  function detectWindowPreset(startH, endH, weekdayAll) {
    if (startH === endH) return "all_day";
    if (startH === 0 && endH === 8) return weekdayAll ? "weekday_plus_night" : "night_0_8";
    return "custom";
  }

  function fmtSize(bytes) {
    const b = Number(bytes || 0);
    if (b >= 1024 ** 3) return `${(b / 1024 ** 3).toFixed(2)} GB`;
    if (b >= 1024 ** 2) return `${(b / 1024 ** 2).toFixed(1)} MB`;
    if (b >= 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${b} B`;
  }

  async function loadQualityPanel() {
    try {
      const [qRes, rRes, uRes, cRes] = await Promise.all([
        api("/quality/redundant"),
        api("/quality/recycle-bin"),
        api("/llm/usage"),
        api("/llm/config"),
      ]);
      $("qual-reclaim-pill").textContent = qRes.duplicate_groups
        ? `可释放 ${fmtSize(qRes.reclaimable_bytes)}（${qRes.duplicate_groups} 组）`
        : "✓ 暂无冗余旧版";

      const gWrap = $("qual-groups");
      gWrap.textContent = "";
      if (!(qRes.groups || []).length) {
        const em = document.createElement("div");
        em.className = "dim";
        em.textContent = "片库很整洁，未发现可清理的低画质重复版本（分片 CD1/CD2 不会误判为重复）。";
        gWrap.appendChild(em);
      }
      for (const g of qRes.groups || []) {
        const card = document.createElement("div");
        card.className = "triage-item";
        const hd = document.createElement("div");
        hd.className = "label-strong";
        hd.textContent = `${g.canonical_key} · ${g.title || ""}`;
        card.appendChild(hd);

        const cmp = document.createElement("div");
        cmp.className = "ver-compare";
        const bestBox = document.createElement("div");
        bestBox.className = "ver-box best";
        bestBox.textContent = `★ 保留最佳版：${g.keep_best.quality_label}（${fmtSize(g.keep_best.file_size)}）`;
        cmp.appendChild(bestBox);

        for (const red of g.redundant) {
          const rBox = document.createElement("div");
          rBox.className = "ver-box";
          rBox.textContent = `可清理旧版：${red.quality_label}（${fmtSize(red.file_size)}）`;
          const btn = document.createElement("button");
          btn.className = "glass-btn";
          btn.style.marginTop = "6px";
          btn.textContent = "安全移入回收站";
          btn.addEventListener("click", async () => {
            if (!window.confirm(`确认把 ${g.canonical_key} 的低配旧版移入可恢复回收站吗？（不会直接硬删，可随时还原）`)) {
              return;
            }
            const res = await api("/quality/recycle", {
              method: "POST",
              body: JSON.stringify({ source_id: red.source_id, confirmed: true }),
            });
            if (!res.ok) {
              showNotice(
                "qual-msg",
                `${res.reason_human || "无法移动旧版文件"} ${res.action_hint || ""}`,
                true
              );
              return;
            }
            showNotice(
              "qual-msg",
              `✓ 已在原盘同卷原子移入可恢复回收站，释放 ${fmtSize(res.freed_bytes)}。`,
              false
            );
            loadQualityPanel();
          });
          rBox.appendChild(btn);
          cmp.appendChild(rBox);
        }
        card.appendChild(cmp);
        gWrap.appendChild(card);
      }

      const recWrap = $("recycle-list");
      recWrap.textContent = "";
      const activeRec = (rRes.items || []).filter((x) => !x.restored_at);
      if (!activeRec.length) {
        const em = document.createElement("div");
        em.className = "dim";
        em.textContent = "回收站为空。";
        recWrap.appendChild(em);
      }
      for (const rec of activeRec.slice(0, 6)) {
        const row = document.createElement("div");
        row.className = "triage-head";
        const lbl = document.createElement("span");
        lbl.className = "dim";
        lbl.textContent = `${rec.canonical_key} · ${rec.original_path.split(/[\\/]/).pop()}（${(rec.file_size / 1048576).toFixed(1)} MB）`;
        const btn = document.createElement("button");
        btn.className = "glass-btn";
        btn.textContent = "一键还原";
        btn.addEventListener("click", async () => {
          await api(`/quality/recycle-bin/${rec.id}/restore`, { method: "POST" });
          showNotice("qual-msg", `✓ 已将 ${rec.canonical_key} 还原回原位置。`, false);
          loadQualityPanel();
        });
        row.appendChild(lbl);
        row.appendChild(btn);
        recWrap.appendChild(row);
      }

      // LLM budget dashboard
      llmPaused = Boolean(uRes.paused);
      $("btn-llm-pause").textContent = llmPaused ? "恢复 AI 任务" : "紧急暂停 AI";
      const bp = uRes.today_backfill_pool || {};
      const lp = uRes.today_light_pool || {};
      renderStatCards($("llm-stats"), [
        { label: "补译池今日用量", value: `${bp.tok_total || 0} / ${bp.token_limit || 0}` },
        { label: "日常池今日用量", value: `${lp.tok_total || 0} / ${lp.token_limit || 0}` },
        { label: "今日预估费用", value: `$${((bp.cost_usd || 0) + (lp.cost_usd || 0)).toFixed(4)}` },
        { label: "保险丝状态", value: uRes.circuit_tripped ? "已熔断停机" : llmPaused ? "已手动暂停" : "✓ 正常受控" },
      ]);

      populateHourSelects();
      llmPresets = cRes.presets || [];
      const cfg = cRes.config || {};
      const matchedPreset = llmPresets.find((p) => p.base_url && cfg.base_url && p.base_url === cfg.base_url);
      const pid = matchedPreset ? matchedPreset.id : (cfg.base_url ? "custom" : "deepseek");
      $("llm-preset").value = pid;
      applyLlmPreset(pid, cfg.model || "");
      if (cfg.base_url) $("llm-base-url").value = cfg.base_url;
      if (cfg.api_key_masked) $("llm-apikey").placeholder = `已配置（${cfg.api_key_masked}），留空保持不变`;

      const dailyVal = String(cfg.daily_backfill_item_limit || 20);
      const dSel = $("llm-daily-items");
      if (![...dSel.options].some((o) => o.value === dailyVal)) {
        const opt = document.createElement("option");
        opt.value = dailyVal;
        opt.textContent = `${dailyVal} 部 / 天`;
        dSel.appendChild(opt);
      }
      dSel.value = dailyVal;

      const sH = Number(cfg.window_start_hour || 0);
      const eH = Number(cfg.window_end_hour || 0);
      $("llm-win-start").value = String(sH);
      $("llm-win-end").value = String(eH);
      $("llm-win-preset").value = detectWindowPreset(sH, eH, Boolean(cfg.window_weekday_all));
      syncWindowPresetUi();
    } catch {}
  }

  $("llm-preset").addEventListener("change", () => {
    applyLlmPreset($("llm-preset").value);
  });

  $("llm-model-select").addEventListener("change", () => {
    const val = $("llm-model-select").value;
    if (val === "__custom__") {
      $("llm-model-custom-wrap").classList.remove("hidden");
    } else {
      $("llm-model-custom-wrap").classList.add("hidden");
      $("llm-model").value = val;
    }
  });

  $("llm-win-preset").addEventListener("change", syncWindowPresetUi);

  $("btn-quality-refresh").addEventListener("click", loadQualityPanel);

  $("btn-llm-pause").addEventListener("click", async () => {
    await api(`/llm/pause?paused=${!llmPaused}`, { method: "POST" });
    loadQualityPanel();
  });

  $("btn-llm-reset-breaker").addEventListener("click", async () => {
    await api("/llm/reset-breaker", { method: "POST" });
    setStatus("llm-cfg-msg", "✓ 熔断器已重置。", false);
    loadQualityPanel();
  });

  function currentLlmModelValue() {
    const sel = $("llm-model-select").value;
    return sel === "__custom__" ? $("llm-model").value.trim() : sel;
  }

  $("btn-llm-test").addEventListener("click", async () => {
    setStatus("llm-cfg-msg", "正在测试模型连通性…", false);
    try {
      const res = await api("/llm/test", {
        method: "POST",
        body: JSON.stringify({
          base_url: $("llm-base-url").value.trim(),
          model: currentLlmModelValue(),
          api_key: $("llm-apikey").value.trim(),
        }),
      });
      if (res.ok) {
        setStatus("llm-cfg-msg", `✓ 连通成功（${res.latency_ms}ms · ${res.used_proxy ? "走 AI 代理" : "直连"}）`, false);
      } else {
        setStatus("llm-cfg-msg", res.error || "连接失败，请检查地址与密钥。", true);
      }
    } catch (err) {
      setStatus("llm-cfg-msg", `测试失败：${err.message}`, true);
    }
  });

  $("btn-llm-save").addEventListener("click", async () => {
    const wp = $("llm-win-preset").value;
    const presetObj = llmPresets.find((p) => p.id === $("llm-preset").value);
    try {
      await api("/llm/config", {
        method: "PUT",
        body: JSON.stringify({
          base_url: $("llm-base-url").value.trim(),
          model: currentLlmModelValue(),
          api_key: $("llm-apikey").value.trim() || undefined,
          daily_backfill_item_limit: Number($("llm-daily-items").value || 20),
          window_start_hour: Number($("llm-win-start").value || 0),
          window_end_hour: Number($("llm-win-end").value || 0),
          window_weekday_all: wp === "weekday_plus_night",
          price_in_per_m: presetObj ? presetObj.price_in_per_m : undefined,
          price_out_per_m: presetObj ? presetObj.price_out_per_m : undefined,
          disable_thinking: presetObj ? presetObj.disable_thinking : true,
        }),
      });
      $("llm-apikey").value = "";
      setStatus("llm-cfg-msg", "✓ AI 预设与预算限额已保存（密钥只写不回显）。", false);
      loadQualityPanel();
    } catch (err) {
      setStatus("llm-cfg-msg", err.message, true);
    }
  });

  $("btn-tr-plan").addEventListener("click", async () => {
    const res = await api("/translate/plan?limit=30");
    const cands = res.candidates || [];
    if (!cands.length) {
      showNotice("tr-msg", "✓ 片库里没有需要补译的日文标题或简介（0 消耗）。", false);
      renderReadableList($("tr-candidates"), []);
      return;
    }
    showNotice("tr-msg", `预检完成（0 消耗）：发现 ${res.total} 部影片含有待补译的日文字段。`, false);
    renderReadableList(
      $("tr-candidates"),
      cands.slice(0, 8).map((c) => `${c.canonical_key}（待译：${c.fields.join(" / ")}）· ${c.title}`)
    );
  });

  $("btn-tr-run").addEventListener("click", async () => {
    showNotice("tr-msg", "正在按预算保险丝串行执行补译…", false);
    try {
      const res = await api("/translate/backfill", {
        method: "POST",
        body: JSON.stringify({ limit: 10, ignore_window: false }),
      });
      if (res.stopped_reason) {
        showNotice("tr-msg", `已受保险丝保护停止：${res.stopped_reason}`, true);
      } else {
        showNotice(
          "tr-msg",
          `✓ 补译完成：新翻译 ${res.translated} 项 · 命中缓存 ${res.cache_hits} 项 · 质量拒收 ${res.failed} 项。`,
          false
        );
      }
      loadQualityPanel();
      loadCatalog();
    } catch (err) {
      showNotice("tr-msg", err.message, true);
    }
  });

  $("btn-qual-export").addEventListener("click", async () => {
    try {
      const resp = await fetch("./api/v1/quality/redundant/export", { credentials: "same-origin" });
      if (!resp.ok) throw new Error(`导出失败（HTTP ${resp.status}）`);
      const text = await resp.text();
      const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `avera-redundant-cleanup-${new Date().toISOString().slice(0, 10)}.txt`;
      a.click();
      URL.revokeObjectURL(url);
      showNotice("qual-msg", "✓ 已导出待清理旧版清单（可在只读盘宿主机或 NAS 文件管理器对照清理）。", false);
    } catch (err) {
      showNotice("qual-msg", err.message, true);
    }
  });

  init();
})();
