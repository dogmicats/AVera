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
    } else if (target === "catalog") {
      loadCollections();
      loadCatalog();
    } else if (target === "libraries" && currentRole === "admin") {
      loadLibraries();
    } else if (target === "scraper" && currentRole === "admin") {
      loadScraperPanel();
    } else if (target === "quality" && currentRole === "admin") {
      loadQualityPanel();
    } else if (target === "caretaker" && currentRole === "admin") {
      loadCaretakerPanel();
    } else if (target === "pool") {
      loadPoolPanel();
    } else if (target === "ai") {
      loadAiPanel();
    } else if (target === "migration" && currentRole === "admin") {
      if (!migPollTimer) restoreMigrationStateOnLoad();
    } else if (target === "ecosystem" && currentRole === "admin") {
      loadEcosystemPanel();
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
    const modeWrap = $("lib-emby-mode-wrap");
    const extraWrap = $("lib-emby-extra");
    const mountWrap = $("lib-mount-wrap");
    if (modeWrap) modeWrap.classList.toggle("hidden", !meta.needsEmby);
    if (extraWrap) extraWrap.classList.toggle("hidden", !meta.needsEmby);
    if (mountWrap) mountWrap.classList.toggle("hidden", meta.needsEmby);
    if (!meta.needsEmby && typeof loadMountedDirsDropdown === "function") {
      loadMountedDirsDropdown("");
    }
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
      switchTab("catalog");
    } else {
      banner.classList.add("hidden");
      $("btn-toggle-add-lib").classList.remove("hidden");
      document.querySelectorAll('.tab[data-admin="1"]').forEach((t) => t.classList.remove("hidden"));
      switchTab("migration");
      loadMigrationAutoDetect();
      restoreMigrationStateOnLoad();
      loadProxies();
      loadBackupPanel();
    }
    loadLibraries();
    loadSmartGroups();
    loadContentTypeChips();
    renderFeatureFilterChips();
    loadCollections();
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
      const hashMatch = (window.location.hash || "").match(/[?&]q=([^&]+)/);
      if (hashMatch) {
        const qVal = decodeURIComponent(hashMatch[1]);
        if (qVal && $("cat-search")) {
          switchTab("catalog");
          $("cat-search").value = qVal;
          loadCatalog();
        }
      }
    } catch {
      if (migPollTimer) {
      clearInterval(migPollTimer);
      migPollTimer = null;
    }
    const gpill = $("global-mig-pill");
    if (gpill) gpill.classList.add("hidden");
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
    if (migPollTimer) {
      clearInterval(migPollTimer);
      migPollTimer = null;
    }
    const gpill = $("global-mig-pill");
    if (gpill) gpill.classList.add("hidden");
    showAuth(false);
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // --- Tab 1: Multi-Platform Onboarding Identity Picker & Migration Wizard ---

  function renderEmbyViewsPicker(wrapEl, views, preselectedIds) {
    if (!wrapEl) return;
    wrapEl.textContent = "";
    const list = views || [];
    if (!list.length) {
      wrapEl.classList.add("hidden");
      return;
    }
    wrapEl.classList.remove("hidden");
    const preSet = Array.isArray(preselectedIds) && preselectedIds.length ? new Set(preselectedIds.map(String)) : null;

    const tip = document.createElement("div");
    tip.className = "dim";
    tip.style.fontSize = "12px";
    tip.textContent = "请只勾选需要导入 AVera 的成人 / JAV 媒体库（已自动识别正经影视/剧集库并默认取消勾选）：";
    wrapEl.appendChild(tip);

    for (const vw of list) {
      const lbl = document.createElement("label");
      lbl.className = `emby-view-item${vw.suggested_nsfw ? " suggested" : ""}`;
      const left = document.createElement("span");
      left.className = "emby-view-left";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.value = String(vw.id);
      chk.checked = preSet ? preSet.has(String(vw.id)) : Boolean(vw.suggested_nsfw);
      const nameEl = document.createElement("span");
      nameEl.className = "emby-view-name";
      nameEl.textContent = vw.name || vw.id;
      const cntEl = document.createElement("span");
      cntEl.className = "emby-view-count";
      cntEl.textContent = `${Number(vw.item_count || 0).toLocaleString()} 部`;
      left.appendChild(chk);
      left.appendChild(nameEl);
      left.appendChild(cntEl);

      const hint = document.createElement("span");
      hint.className = "emby-view-hint";
      hint.textContent = vw.category_hint || "";
      lbl.appendChild(left);
      lbl.appendChild(hint);
      wrapEl.appendChild(lbl);
    }
  }

  function getSelectedEmbyViewIds(wrapEl) {
    if (!wrapEl || wrapEl.classList.contains("hidden")) return [];
    return Array.from(wrapEl.querySelectorAll('input[type="checkbox"]:checked')).map((c) => c.value);
  }

  function setOnboardSource(mode) {
    document.querySelectorAll("#onboard-source-cards .onboard-card").forEach((b) => {
      b.classList.toggle("active", b.dataset.onboard === mode);
    });
    const pAmane = $("onboard-panel-amane");
    const pEmby = $("onboard-panel-emby");
    const pNfo = $("onboard-panel-nfo");
    const pJvedio = $("onboard-panel-jvedio");
    const pOther = $("onboard-panel-other");
    const userDirField = $("mig-user-dir-field");
    if (pAmane) pAmane.classList.toggle("hidden", mode !== "amane_harmony" && mode !== "amane_upstream");
    if (pEmby) pEmby.classList.toggle("hidden", mode !== "emby_jellyfin");
    if (pNfo) pNfo.classList.toggle("hidden", mode !== "local_nfo");
    if (pJvedio) pJvedio.classList.toggle("hidden", mode !== "jvedio");
    if (pOther) pOther.classList.toggle("hidden", mode !== "other_tools");
    if (userDirField) userDirField.classList.toggle("hidden", mode === "amane_upstream");
  }

  document.querySelectorAll("#onboard-source-cards .onboard-card").forEach((btn) => {
    btn.addEventListener("click", () => setOnboardSource(btn.dataset.onboard));
  });
  const btnOtherNfo = $("btn-ob-other-to-nfo");
  if (btnOtherNfo) btnOtherNfo.addEventListener("click", () => setOnboardSource("local_nfo"));
  const btnOtherEmby = $("btn-ob-other-to-emby");
  if (btnOtherEmby) btnOtherEmby.addEventListener("click", () => setOnboardSource("emby_jellyfin"));

  const btnObEmbyViews = $("btn-ob-emby-views");
  if (btnObEmbyViews) {
    btnObEmbyViews.addEventListener("click", async () => {
      const url = $("ob-emby-url").value.trim();
      const apiKey = $("ob-emby-apikey").value.trim();
      const username = $("ob-emby-user").value.trim();
      if (!url || !apiKey) {
        setStatus("ob-emby-msg", "请先填写 Emby/Jellyfin 服务器地址与 API 密钥。", true);
        return;
      }
      btnObEmbyViews.disabled = true;
      setStatus("ob-emby-msg", "正在只读拉取 Emby/Jellyfin 媒体库列表…", false);
      try {
        const res = await api("/libraries/emby/preview-views", {
          method: "POST",
          body: JSON.stringify({ base_url: url, api_key: apiKey, username }),
        });
        renderEmbyViewsPicker($("ob-emby-views-wrap"), res.views || [], null);
        setStatus("ob-emby-msg", `✓ 已连接用户「${res.selected_user || "默认"}」，发现 ${(res.views || []).length} 个媒体库，请勾选你要导入的库再点下方同步。`, false);
      } catch (err) {
        setStatus("ob-emby-msg", err.message, true);
      } finally {
        btnObEmbyViews.disabled = false;
      }
    });
  }

  const btnObEmby = $("btn-ob-emby-connect");
  if (btnObEmby) {
    btnObEmby.addEventListener("click", async () => {
      const provider = $("ob-emby-provider").value;
      const name = $("ob-emby-name").value.trim() || (provider === "jellyfin" ? "Jellyfin 媒体库" : "Emby 媒体库");
      const url = $("ob-emby-url").value.trim();
      const apiKey = $("ob-emby-apikey").value.trim();
      const username = $("ob-emby-user").value.trim();
      const syncMode = $("ob-emby-sync-mode") ? $("ob-emby-sync-mode").value : "full";
      const onlyJav = $("ob-emby-jav-only") ? $("ob-emby-jav-only").checked : true;
      const selectedViews = getSelectedEmbyViewIds($("ob-emby-views-wrap"));
      if (!url || !apiKey) {
        setStatus("ob-emby-msg", "请填写服务器地址与 API 密钥。", true);
        return;
      }
      if (!$("ob-emby-views-wrap").classList.contains("hidden") && !selectedViews.length) {
        setStatus("ob-emby-msg", "请至少勾选 1 个需要导入的 Emby 媒体库。", true);
        return;
      }
      btnObEmby.disabled = true;
      setStatus("ob-emby-msg", "正在以只读方式同步所选媒体库与观影记忆…", false);
      try {
        const slug = `${provider}-${Date.now().toString(36)}`;
        await api("/libraries", {
          method: "POST",
          body: JSON.stringify({
            library_key: slug,
            name,
            provider,
            root_path: url,
            read_only: true,
            config: {
              base_url: url,
              api_key: apiKey,
              username,
              selected_view_ids: selectedViews,
              sync_mode: syncMode,
              only_jav_pattern: onlyJav,
            },
          }),
        });
        const sres = await api(`/libraries/${encodeURIComponent(slug)}/scan`, { method: "POST" });
        const summaryTxt =
          syncMode === "memory_only"
            ? `✓ 已将 Emby 收藏（${sres.favorites_imported || 0}）、观影进度（${sres.history_imported || 0}）与缺失元数据（${sres.metadata_enriched || 0} 部）精准合并到已有 ${sres.matched_existing || 0} 部作品档案（零重复媒体库）！`
            : `✓ 已同步 ${sres.items_synced || 0} 部作品、收藏 ${sres.favorites_imported || 0} 条、观影进度 ${sres.history_imported || 0} 条（本地同文件去重 ${sres.sources_deduped_local || 0} 份 · 过滤非 JAV ${sres.filtered_non_jav || 0} 部）！`;
        setStatus("ob-emby-msg", summaryTxt, false);
        await loadLibraries();
        await loadCatalog();
        switchTab("catalog");
      } catch (err) {
        setStatus("ob-emby-msg", `接入失败：${err.message}`, true);
      } finally {
        btnObEmby.disabled = false;
      }
    });
  }

  const btnObNfo = $("btn-ob-nfo-connect");
  if (btnObNfo) {
    btnObNfo.addEventListener("click", async () => {
      const provider = $("ob-nfo-provider").value;
      const name = $("ob-nfo-name").value.trim();
      const root = $("ob-nfo-path").value.trim();
      if (!name || !root) {
        setStatus("ob-nfo-msg", "请填写片库名称与文件夹路径。", true);
        return;
      }
      btnObNfo.disabled = true;
      setStatus("ob-nfo-msg", "正在以只读方式接入目录并识别现有 .nfo 与本地封面…", false);
      try {
        const slug = `${provider}-${Date.now().toString(36)}`;
        await api("/libraries", {
          method: "POST",
          body: JSON.stringify({
            library_key: slug,
            name,
            provider,
            root_path: root,
            read_only: true,
            config: {},
          }),
        });
        const sres = await api(`/libraries/${encodeURIComponent(slug)}/scan`, { method: "POST" });
        setStatus(
          "ob-nfo-msg",
          `✓ 已识别 ${sres.items_upserted || 0} 部影片（原盘零改动）！正在切往片库…`,
          false
        );
        await loadLibraries();
        await loadCatalog();
        switchTab("catalog");
      } catch (err) {
        setStatus("ob-nfo-msg", `接入失败：${err.message}`, true);
      } finally {
        btnObNfo.disabled = false;
      }
    });
  }

  $("mig-legacy-dir").addEventListener("input", () => {
    setStepState(1);
    showNotice("mig-inline-msg", "", false);
  });
  $("mig-legacy-user-dir").addEventListener("input", () => {
    setStepState(1);
    showNotice("mig-inline-msg", "", false);
  });

  $("btn-mig-go-lib").addEventListener("click", () => {
    switchTab("catalog");
    loadCatalog();
  });

  let migAutoReady = false;
  let migPendingMappings = {}; // source_prefix -> { name, source_prefix, target_prefix, enabled }

  function renderMigMediaPathChecks(libraries) {
    const box = $("mig-media-map-box");
    const list = $("mig-media-map-list");
    const hint = $("mig-media-map-hint");
    if (!box || !list) return;
    migPendingMappings = {};
    list.innerHTML = "";
    const libs = libraries || [];
    if (!libs.length) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const directN = libs.filter((x) => x.status === "direct").length;
    const autoN = libs.filter((x) => x.status === "auto_matched").length;
    const unmN = libs.filter((x) => x.status === "unmounted").length;
    if (hint) {
      if (unmN === 0 && autoN === 0) {
        hint.textContent = `全部 ${directN} 个旧媒体库路径均已直接连通，搬家完成后即可直接播放，无需额外配置。`;
      } else if (unmN === 0) {
        hint.textContent = `已自动发现 ${autoN} 个媒体库的新挂载位置并完成抽检验证，点「开始迁移」时将自动接通，无需手写路径映射。`;
      } else {
        hint.textContent = `已直通 ${directN} 个 · 自动找回 ${autoN} 个 · 待确认 ${unmN} 个（也可先搬个人数据，日后挂载影片盘后再一键接通）。`;
      }
    }

    for (const lb of libs) {
      const row = document.createElement("div");
      row.className = "step-box";
      row.style.margin = "8px 0";
      row.style.padding = "10px 12px";

      const badge =
        lb.status === "direct"
          ? "🟢 已直通"
          : lb.status === "auto_matched"
            ? "🟡 已自动找回"
            : "🔴 暂未找到挂载目录";

      const head = document.createElement("div");
      head.style.display = "flex";
      head.style.justifyContent = "space-between";
      head.style.alignItems = "center";
      head.style.gap = "8px";
      const strongName = document.createElement("strong");
      strongName.textContent = lb.name || "媒体库";
      const badgeEl = document.createElement("span");
      badgeEl.className = "safe-pill";
      badgeEl.textContent = badge;
      head.appendChild(strongName);
      head.appendChild(badgeEl);
      row.appendChild(head);

      const desc = document.createElement("div");
      desc.className = "dim";
      desc.style.marginTop = "4px";
      desc.textContent = lb.reason || "";
      row.appendChild(desc);

      if (lb.status === "auto_matched" && lb.legacy_root && lb.suggested_target) {
        migPendingMappings[lb.legacy_root] = {
          name: `${lb.name || "媒体库"}（自动接通）`,
          source_prefix: lb.legacy_root,
          target_prefix: lb.suggested_target,
          enabled: true,
        };
        const chkWrap = document.createElement("label");
        chkWrap.style.display = "flex";
        chkWrap.style.alignItems = "center";
        chkWrap.style.gap = "8px";
        chkWrap.style.marginTop = "6px";
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = true;
        chk.addEventListener("change", () => {
          if (migPendingMappings[lb.legacy_root]) {
            migPendingMappings[lb.legacy_root].enabled = chk.checked;
          }
        });
        const span = document.createElement("span");
        span.appendChild(document.createTextNode("搬家时自动接通："));
        const cSrc = document.createElement("code");
        cSrc.textContent = lb.legacy_root || "";
        const cDst = document.createElement("code");
        cDst.textContent = lb.suggested_target || "";
        span.appendChild(cSrc);
        span.appendChild(document.createTextNode(" → "));
        span.appendChild(cDst);
        chkWrap.appendChild(chk);
        chkWrap.appendChild(span);
        row.appendChild(chkWrap);
      } else if (lb.status === "unmounted" && lb.legacy_root) {
        const ctrl = document.createElement("div");
        ctrl.style.display = "flex";
        ctrl.style.gap = "8px";
        ctrl.style.marginTop = "8px";
        ctrl.style.flexWrap = "wrap";

        const inp = document.createElement("input");
        inp.type = "text";
        inp.style.flex = "1";
        inp.style.minWidth = "220px";
        inp.placeholder = `填入当前环境中「${lb.name || "该库"}」对应的文件夹路径（如 /media/...）`;

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "glass-btn";
        btn.textContent = "抽检并接通此目录";

        const msg = document.createElement("div");
        msg.className = "dim";
        msg.style.width = "100%";
        if (lb.sample_file) {
          msg.textContent = `抽检样本参考：${lb.sample_file}`;
        }

        btn.addEventListener("click", async () => {
          const cand = inp.value.trim();
          if (!cand) {
            msg.textContent = "请先填入当前挂载的文件夹路径。";
            return;
          }
          msg.textContent = "正在抽检样本影片…";
          try {
            const vres = await api("/migration/verify-media-path", {
              method: "POST",
              body: JSON.stringify({
                legacy_root: lb.legacy_root,
                candidate_dir: cand,
                sample_rels: lb.sample_rels || [],
              }),
            });
            msg.textContent = vres.reason || "";
            if (vres.matched && vres.resolved_target) {
              inp.value = vres.resolved_target;
              migPendingMappings[lb.legacy_root] = {
                name: `${lb.name || "媒体库"}（手动确认）`,
                source_prefix: lb.legacy_root,
                target_prefix: vres.resolved_target,
                enabled: true,
              };
              const pill = head.querySelector(".safe-pill");
              if (pill) pill.textContent = "🟢 已验证待接通";
            }
          } catch (err) {
            msg.textContent = `验证失败：${err.message}`;
          }
        });

        ctrl.appendChild(inp);
        ctrl.appendChild(btn);
        ctrl.appendChild(msg);
        row.appendChild(ctrl);
      }

      list.appendChild(row);
    }
  }

  function getConfirmedMigPathMappings() {
    return Object.values(migPendingMappings)
      .filter((x) => x && x.enabled && x.source_prefix && x.target_prefix)
      .map((x) => ({
        name: x.name,
        source_prefix: x.source_prefix,
        target_prefix: x.target_prefix,
      }));
  }

  async function loadMigrationAutoDetect() {
    try {
      const det = await api("/migration/auto-detect");
      migAutoReady = !!det.ready;
      const banner = $("mig-auto-banner");
      const details = $("mig-path-details");
      const summary = $("mig-path-summary");
      if (det.ready) {
        if (banner) {
          banner.textContent = `✓ ${det.hint}`;
          banner.classList.remove("hidden", "error");
        }
        if (details) details.open = false;
        if (summary) summary.textContent = "已自动识别旧版挂载目录（如需手动覆盖路径点此展开）";
        if (det.legacy_dir && !$("mig-legacy-dir").value) $("mig-legacy-dir").value = det.legacy_dir;
        if (det.legacy_user_dir && !$("mig-legacy-user-dir").value) $("mig-legacy-user-dir").value = det.legacy_user_dir;
        if (det.legacy_resources_dir && $("mig-legacy-res-dir") && !$("mig-legacy-res-dir").value) {
          $("mig-legacy-res-dir").value = det.legacy_resources_dir;
        }
      } else {
        if (banner) banner.classList.add("hidden");
        if (details) details.open = true;
      }
    } catch {
      migAutoReady = false;
    }
  }

  let migPollTimer = null;
  let migPollErrors = 0;

  function formatDurationShort(sec) {
    const s = Math.max(0, Number(sec || 0));
    if (s < 60) return `${s.toFixed(1)}s`;
    const m = Math.floor(s / 60);
    const rem = Math.round(s % 60);
    return `${m}分${rem}秒`;
  }

  function updateGlobalMigPill(prog) {
    const pill = $("global-mig-pill");
    if (!pill) return;
    if (!prog || prog.status === "idle") {
      pill.classList.add("hidden");
      return;
    }
    if (prog.running) {
      const pct = Math.max(0, Math.min(100, Number(prog.percent || 0)));
      const eta = prog.eta_text ? ` · ${prog.eta_text}` : "";
      pill.textContent = `${prog.mode === "dry_run" ? "检查中" : "搬家进行中"} ${pct}%${eta}`;
      pill.classList.remove("hidden");
    } else if (prog.status === "interrupted" || prog.status === "cancelled") {
      pill.textContent = "⏸ 搬家已暂停 · 点击断点续传";
      pill.classList.remove("hidden");
    } else {
      pill.classList.add("hidden");
    }
  }

  function renderMigProgress(prog) {
    const box = $("mig-progress-box");
    const fill = $("mig-progress-fill");
    const lbl = $("mig-progress-label");
    const meta = $("mig-progress-meta");
    const det = $("mig-progress-detail");
    const stagesUl = $("mig-progress-stages");
    const tip = $("mig-progress-tip");
    if (!box || !prog) return;
    updateGlobalMigPill(prog);
    if (prog.status === "idle" && !prog.running) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const pct = Math.max(0, Math.min(100, Number(prog.percent || 0)));
    if (fill) fill.style.width = `${pct}%`;
    if (lbl) lbl.textContent = prog.phase_label || "正在处理…";
    const metaParts = [`${pct}%`, `已耗时 ${formatDurationShort(prog.elapsed_sec)}`];
    if (prog.running && prog.speed_text) metaParts.push(prog.speed_text);
    if (prog.running && prog.eta_text) metaParts.push(prog.eta_text);
    if (meta) meta.textContent = metaParts.join(" · ");
    if (det) det.textContent = prog.detail || "";

    if (stagesUl) {
      stagesUl.textContent = "";
      const iconMap = {
        pending: "○",
        running: "◉",
        done: "✓",
        skipped: "–",
        interrupted: "⏸",
        error: "✕",
      };
      for (const st of prog.stages || []) {
        const li = document.createElement("li");
        li.className = `mig-stage-item ${st.status || "pending"}`;
        const icon = iconMap[st.status] || "○";
        const extra = st.detail ? `（${st.detail}）` : "";
        li.textContent = `${icon} ${st.label}${extra}`;
        stagesUl.appendChild(li);
      }
    }

    if (tip) {
      if (prog.running) {
        tip.textContent = "✓ 任务在服务端后台独立运行，放心刷新网页、切换标签页或关闭浏览器，随时回来继续看进度。";
      } else if (prog.status === "interrupted" || prog.status === "cancelled") {
        tip.textContent = "已完成的数据和文件已安全保存，点击「继续完成迁移（断点续传）」将自动跳过已完成部分。";
      } else if (prog.status === "completed") {
        tip.textContent = prog.finished_at ? `任务已安全完成（刷新页面也会保留这份结果清单）。` : "";
      } else {
        tip.textContent = "";
      }
    }

    const bCancel = $("btn-mig-cancel");
    const bResume = $("btn-mig-resume");
    if (bCancel) bCancel.classList.toggle("hidden", !prog.running);
    if (bResume) {
      const showResume = !prog.running && Boolean(prog.can_resume) && (prog.status === "interrupted" || prog.status === "cancelled" || prog.status === "failed");
      bResume.classList.toggle("hidden", !showResume);
    }
  }

  function setMigButtonsBusy(busy) {
    const bDry = $("btn-mig-dry");
    const bRun = $("btn-mig-run");
    const bInc = $("btn-mig-inc");
    const bRes = $("btn-mig-resume");
    if (bDry) bDry.disabled = busy;
    if (bInc) bInc.disabled = busy;
    if (bRes) bRes.disabled = busy;
    if (bRun && busy) bRun.disabled = true;
  }

  async function restoreMigrationStateOnLoad() {
    let pRes = null;
    try {
      pRes = await api("/migration/progress");
    } catch {
      return;
    }
    const prog = pRes && pRes.progress;
    if (!prog || prog.status === "idle") return;
    renderMigProgress(prog);
    if (prog.running) {
      startMigrationProgressPolling();
    } else if (prog.status === "completed" && prog.result) {
      setMigButtonsBusy(false);
      renderMigrationResult(prog.result);
    } else if (prog.status === "interrupted" || prog.status === "cancelled") {
      setMigButtonsBusy(false);
      showNotice(
        "mig-inline-msg",
        prog.detail || "上次迁移中途暂停或因服务重启中断，已完成部分已安全落盘，点「继续完成迁移（断点续传）」即可接着跑完。",
        false
      );
    } else if (prog.status === "failed") {
      setMigButtonsBusy(false);
      showNotice("mig-inline-msg", `上次任务未完成：${prog.error || "未知错误"}`, true);
    }
  }

  function renderMigrationResult(res) {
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
      renderMigMediaPathChecks(dryLibs);
      if (dryLibs.length) {
        lines.push(`✓ 将按原分组保留 ${dryLibs.length} 个媒体库：${dryLibs.map((x) => x.name).join(" / ")}`);
      }
      const ut = res.user_tables || {};
      for (const [tbl, cnt] of Object.entries(ut)) {
        if (cnt > 0) {
          lines.push(`✓ 发现 ${TABLE_LABELS[tbl] || tbl}：${cnt} 条`);
        }
      }
      const resInfo = res.disk_assets && res.disk_assets.resources_dir;
      if (resInfo && resInfo.files > 0) {
        lines.push(`✓ 发现缩略图与剧照资源：${resInfo.files}${resInfo.truncated ? "+" : ""} 份${resInfo.truncated ? "（大目录快速采样，搬家时全量搬运）" : ""}`);
      }
      const subInfo = res.disk_assets && res.disk_assets.subtitles_dir;
      if (subInfo && subInfo.files > 0) {
        lines.push(`✓ 发现外挂字幕文件：${subInfo.files}${subInfo.truncated ? "+" : ""} 份`);
      }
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
      const mapBox = $("mig-media-map-box");
      if (mapBox) mapBox.classList.add("hidden");
      const appliedPm = res.applied_path_mappings;
      if (appliedPm && appliedPm.saved_count > 0) {
        lines.push(`✓ 已自动写入并接通 ${appliedPm.saved_count} 条影片盘路径映射，搬家后可直接播放`);
      }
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
  }

  function startMigrationProgressPolling() {
    if (migPollTimer) clearInterval(migPollTimer);
    migPollErrors = 0;
    setMigButtonsBusy(true);
    const pollOnce = async () => {
      let data = null;
      try {
        data = await api("/migration/progress");
        migPollErrors = 0;
      } catch (err) {
        migPollErrors += 1;
        if (migPollErrors >= 10) {
          clearInterval(migPollTimer);
          migPollTimer = null;
          setMigButtonsBusy(false);
          showNotice("mig-inline-msg", `暂时连接不上服务端（${err.message}），任务仍在后台运行，稍后刷新页面即可自动恢复进度。`, true);
        }
        return;
      }
      const prog = data && data.progress;
      if (!prog) return;
      renderMigProgress(prog);
      if (!prog.running) {
        clearInterval(migPollTimer);
        migPollTimer = null;
        setMigButtonsBusy(false);
        if (prog.status === "failed" || prog.phase === "error") {
          showNotice("mig-inline-msg", `无法执行：${prog.error || "未知错误"}`, true);
        } else if (prog.status === "cancelled" || prog.status === "interrupted") {
          showNotice(
            "mig-inline-msg",
            prog.detail || "任务已安全暂停，随时可点击「继续完成迁移（断点续传）」。",
            false
          );
        } else if (prog.result) {
          renderMigrationResult(prog.result);
        }
      }
    };
    pollOnce();
    migPollTimer = setInterval(pollOnce, 500);
  }

  async function runMigration(endpoint) {
    const legacyDir = $("mig-legacy-dir").value.trim();
    if (!legacyDir && !migAutoReady) {
      showNotice("mig-inline-msg", "请先填写「① 旧版 Amane 主库数据目录」，再点击检查。", true);
      return;
    }
    const resModeEl = $("mig-resources-mode");
    const resMode = resModeEl ? resModeEl.value : "smart_webp";
    const isUpstreamOnly = Boolean(document.querySelector('#onboard-source-cards .onboard-card.active[data-onboard="amane_upstream"]'));
    const body = {
      legacy_dir: legacyDir,
      legacy_user_dir: isUpstreamOnly ? "" : $("mig-legacy-user-dir").value.trim(),
      legacy_resources_dir: $("mig-legacy-res-dir") ? $("mig-legacy-res-dir").value.trim() : "",
      translations_db_path: $("mig-trans-db").value.trim(),
      link_mode: $("mig-link-mode").value,
      include_resources: resMode !== "skip",
      resources_mode: resMode,
      path_mappings: endpoint === "/migration/dry-run" ? [] : getConfirmedMigPathMappings(),
      async_mode: true,
    };
    showNotice("mig-inline-msg", "", false);
    renderMigProgress({ running: true, status: "running", percent: 3, phase_label: "正在启动后台任务…", elapsed_sec: 0, detail: "" });
    setMigButtonsBusy(true);
    try {
      const res = await api(endpoint, { method: "POST", body: JSON.stringify(body) });
      if (res && res.accepted) {
        if (res.already_running) {
          showNotice("mig-inline-msg", "检测到后台已有搬家任务正在执行，已自动接回实时进度。", false);
        }
        if (res.progress) renderMigProgress(res.progress);
        startMigrationProgressPolling();
      } else {
        setMigButtonsBusy(false);
        renderMigProgress({ running: false, status: "completed", percent: 100, phase_label: "已完成", elapsed_sec: 0, detail: "" });
        renderMigrationResult(res);
      }
    } catch (err) {
      setMigButtonsBusy(false);
      showNotice("mig-inline-msg", `无法执行：${err.message}`, true);
    }
  }

  $("btn-mig-dry").addEventListener("click", () => runMigration("/migration/dry-run"));
  $("btn-mig-run").addEventListener("click", () => runMigration("/migration/run"));
  $("btn-mig-inc").addEventListener("click", () => runMigration("/migration/incremental"));

  const btnMigCancel = $("btn-mig-cancel");
  if (btnMigCancel) {
    btnMigCancel.addEventListener("click", async () => {
      btnMigCancel.disabled = true;
      try {
        const res = await api("/migration/cancel", { method: "POST" });
        if (res && res.progress) renderMigProgress(res.progress);
        showNotice("mig-inline-msg", "正在安全保存当前进度并暂停，请稍候 1–2 秒…", false);
      } catch (err) {
        showNotice("mig-inline-msg", `暂停失败：${err.message}`, true);
      } finally {
        btnMigCancel.disabled = false;
      }
    });
  }

  const btnMigResume = $("btn-mig-resume");
  if (btnMigResume) {
    btnMigResume.addEventListener("click", async () => {
      showNotice("mig-inline-msg", "", false);
      setMigButtonsBusy(true);
      try {
        const resModeEl = $("mig-resources-mode");
        const resMode = resModeEl ? resModeEl.value : "";
        const res = await api("/migration/resume", {
          method: "POST",
          body: JSON.stringify(
            resMode ? { resources_mode: resMode, include_resources: resMode !== "skip" } : {}
          ),
        });
        if (res && res.progress) renderMigProgress(res.progress);
        startMigrationProgressPolling();
      } catch (err) {
        setMigButtonsBusy(false);
        showNotice("mig-inline-msg", `继续执行失败：${err.message}`, true);
      }
    });
  }

  const btnMigRepairPosters = $("btn-mig-repair-posters");
  if (btnMigRepairPosters) {
    btnMigRepairPosters.addEventListener("click", async () => {
      btnMigRepairPosters.disabled = true;
      showNotice("mig-inline-msg", "正在根据旧主库修复已迁影片的本地裁切海报与横图挂接（约 2 秒）…", false);
      try {
        const res = await api("/migration/repair-posters", {
          method: "POST",
          body: JSON.stringify({
            legacy_dir: $("mig-legacy-dir").value.trim(),
            legacy_user_dir: $("mig-legacy-user-dir").value.trim(),
            legacy_resources_dir: $("mig-legacy-res-dir") ? $("mig-legacy-res-dir").value.trim() : "",
          }),
        });
        showNotice(
          "mig-inline-msg",
          `✓ 修复完成：补齐竖版海报 ${res.repaired_posters || 0} 部 · 横图封面 ${res.repaired_fanart || 0} 部 · 单源去重剧照 ${res.repaired_stills || 0} 部 · 校准演员性别与资料 ${res.repaired_actors || 0} 位！现在去「片库与接入」即可看到完整海报墙与准确男女演员。`,
          false
        );
        loadCatalog();
      } catch (err) {
        showNotice("mig-inline-msg", `修复失败：${err.message}`, true);
      } finally {
        btnMigRepairPosters.disabled = false;
      }
    });
  }

  const globalMigPill = $("global-mig-pill");
  if (globalMigPill) {
    globalMigPill.addEventListener("click", () => {
      switchTab("migration");
      const box = $("mig-progress-box");
      if (box) box.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  }

  // --- Tab 2: Libraries & Standard Film Cards ---

  let editingLibraryKey = "";
  let editingVirtualLibKey = "";
  let cachedLibraries = [];
  let activeLibraryKey = "";
  let activeLibraryName = "";

  let cachedMountEntries = [];
  let currentMountBrowsePath = "";

  async function loadMountedDirsDropdown(drillPath) {
    const sel = $("lib-mount-select");
    const upBtn = $("btn-lib-mount-up");
    const hint = $("lib-mount-hint");
    if (!sel) return;
    currentMountBrowsePath = String(drillPath || "");
    if (upBtn) upBtn.classList.toggle("hidden", !currentMountBrowsePath);
    sel.textContent = "";
    const loadingOpt = document.createElement("option");
    loadingOpt.value = "";
    loadingOpt.textContent = "正在读取已挂载目录…";
    sel.appendChild(loadingOpt);
    try {
      const qs = currentMountBrowsePath ? `?path=${encodeURIComponent(currentMountBrowsePath)}` : "";
      const res = await api(`/libraries/browse-mounts${qs}`);
      const entries = (res && res.entries) || [];
      cachedMountEntries = entries;
      sel.textContent = "";
      const ph = document.createElement("option");
      ph.value = "";
      ph.textContent = currentMountBrowsePath
        ? `当前目录：${currentMountBrowsePath}（共 ${entries.length} 个子文件夹，点此挑选…）`
        : entries.length
          ? `📂 点此直接挑选已挂载的大目录或子文件夹（发现 ${entries.length} 项）…`
          : "未自动检测到 /media 挂载点（可在下方直接手动输入路径）";
      sel.appendChild(ph);

      const ctNames = {
        jav: "🇯🇵 JAV",
        fc2: "📹 FC2",
        anime: "🎨 里番",
        cn: "🎬 国产厂牌",
        cn_selfie: "🔥 国产自拍/网黄",
        western: "🌍 欧美",
        comic_3d: "🧊 3D/AI漫剧",
        clip: "📱 小视频",
      };
      for (const e of entries) {
        const opt = document.createElement("option");
        opt.value = e.path;
        const prefix = e.is_root ? (e.is_cloud_hint ? "☁️ [挂载根] " : "💾 [挂载根] ") : (e.is_cloud_hint ? "  └ ☁️ " : "  └ 📁 ");
        const ctHint = e.suggested_content_type && ctNames[e.suggested_content_type] ? ` · 推荐:${ctNames[e.suggested_content_type]}` : "";
        opt.textContent = `${prefix}${e.path}${ctHint}`;
        sel.appendChild(opt);
      }
      if (hint) {
        hint.textContent = currentMountBrowsePath
          ? `已进入 ${currentMountBrowsePath}，可继续选中子目录点「进入下级 ↘」或点「↖ 返回全部大目录」。`
          : entries.length
            ? "直接从下拉菜单挑子文件夹即可自动填路径、库名并推荐大类；想看更深一层可点「进入下级 ↘」。"
            : "当前未检测到默认挂载目录，你仍可在下方输入框手动填写任何已挂载路径。";
      }
    } catch (err) {
      sel.textContent = "";
      const eo = document.createElement("option");
      eo.value = "";
      eo.textContent = `读取目录失败（可手动填写下方路径）：${err.message}`;
      sel.appendChild(eo);
    }
  }

  if ($("lib-mount-select")) {
    $("lib-mount-select").addEventListener("change", () => {
      const val = $("lib-mount-select").value;
      if (!val) return;
      $("lib-root").value = val;
      const hit = cachedMountEntries.find((x) => x.path === val);
      if (hit) {
        if (!$("lib-name").value.trim()) {
          $("lib-name").value = hit.name || val.split("/").filter(Boolean).pop() || "";
        }
        if (hit.suggested_content_type && $("lib-default-ctype") && !$("lib-default-ctype").value) {
          selectLibCategoryCard(hit.suggested_content_type);
        }
      }
    });
  }
  if ($("btn-lib-mount-drill")) {
    $("btn-lib-mount-drill").addEventListener("click", () => {
      const target = ($("lib-mount-select") && $("lib-mount-select").value) || ($("lib-root") && $("lib-root").value.trim()) || "";
      if (!target) {
        setStatus("lib-msg", "请先在下拉菜单里选一个文件夹，再点「进入下级」。", true);
        return;
      }
      loadMountedDirsDropdown(target);
    });
  }
  if ($("btn-lib-mount-up")) {
    $("btn-lib-mount-up").addEventListener("click", () => loadMountedDirsDropdown(""));
  }
  if ($("btn-lib-mount-refresh")) {
    $("btn-lib-mount-refresh").addEventListener("click", () => loadMountedDirsDropdown(currentMountBrowsePath));
  }

  function openLibraryEditor(lib) {
    editingLibraryKey = lib ? String(lib.library_key || "") : "";
    const box = $("lib-admin-box");
    const vBox = $("vlib-admin-box");
    if (vBox) vBox.classList.add("hidden");
    const titleEl = $("lib-form-title");
    const pills = $("lib-provider-pills");
    const viewsWrap = $("lib-emby-views-wrap");
    if (viewsWrap) {
      viewsWrap.textContent = "";
      viewsWrap.classList.add("hidden");
    }
    if (lib) {
      if (titleEl) titleEl.textContent = `编辑资源库：${lib.name || lib.library_key}`;
      updateProviderForm(lib.provider || "local");
      if (pills) pills.classList.add("hidden");
      $("lib-name").value = lib.name || "";
      $("lib-root").value = lib.root_path || "";
      $("lib-apikey").value = "";
      const cfg = lib.config || {};
      $("lib-username").value = cfg.username || "";
      if ($("lib-emby-sync-mode")) $("lib-emby-sync-mode").value = cfg.sync_mode || "memory_only";
      if ($("lib-emby-jav-only")) $("lib-emby-jav-only").checked = cfg.only_jav_pattern !== false;
      if ($("lib-show-as-media")) $("lib-show-as-media").checked = lib.show_as_media_library !== false;
      selectLibCategoryCard(cfg.default_content_type || "");
      $("btn-lib-add").textContent = "保存修改";
    } else {
      if (titleEl) titleEl.textContent = "添加目录 / 片源（全程只读，绝不改动原盘文件）";
      if (pills) pills.classList.remove("hidden");
      updateProviderForm("local");
      $("lib-name").value = "";
      $("lib-root").value = "";
      $("lib-apikey").value = "";
      $("lib-username").value = "";
      if ($("lib-emby-sync-mode")) $("lib-emby-sync-mode").value = "memory_only";
      if ($("lib-emby-jav-only")) $("lib-emby-jav-only").checked = true;
      if ($("lib-show-as-media")) $("lib-show-as-media").checked = true;
      selectLibCategoryCard("");
      $("btn-lib-add").textContent = "保存目录";
    }
    box.classList.remove("hidden");
    box.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function renderVirtualLibSourceChips(selectedKeys) {
    const wrap = $("vlib-sources-wrap");
    if (!wrap) return;
    wrap.textContent = "";
    const selSet = new Set((selectedKeys || []).map(String));
    const resLibs = (cachedLibraries || []).filter((x) => !x.is_virtual && x.provider !== "virtual");
    if (!resLibs.length) {
      const sp = document.createElement("span");
      sp.className = "dim";
      sp.style.fontSize = "12px";
      sp.textContent = "暂无已接入的资源库（可直接填上方文件夹路径）。";
      wrap.appendChild(sp);
      return;
    }
    for (const rl of resLibs) {
      const lbl = document.createElement("label");
      lbl.className = "inline-check chip";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.value = String(rl.library_key);
      chk.checked = selSet.has(String(rl.library_key));
      const tx = document.createElement("span");
      tx.textContent = `${rl.name || rl.library_key}（${rl.item_count || 0} 部）`;
      lbl.appendChild(chk);
      lbl.appendChild(tx);
      wrap.appendChild(lbl);
    }
  }

  function openVirtualLibEditor(vlib) {
    editingVirtualLibKey = vlib ? String(vlib.library_key || "") : "";
    const box = $("vlib-admin-box");
    const rBox = $("lib-admin-box");
    if (rBox) rBox.classList.add("hidden");
    const subWrap = $("vlib-subfolders-wrap");
    if (subWrap) {
      subWrap.textContent = "";
      subWrap.classList.add("hidden");
    }
    const cfg = (vlib && vlib.config) || {};
    const rules = cfg.rules || {};
    if ($("vlib-form-title")) {
      $("vlib-form-title").textContent = vlib
        ? `🗂️ 编辑自建媒体库：${vlib.name || vlib.library_key}`
        : "🗂️ 自建媒体库（严格指定文件夹 / 合并多资源库 / 可选附加规则）";
    }
    $("vlib-name").value = vlib ? (vlib.name || "") : "";
    $("vlib-folders").value = (cfg.folder_prefixes || []).join("\n");
    $("vlib-rule-prefixes").value = (rules.prefixes || []).join(", ");
    $("vlib-rule-vtags").value = (rules.version_tags || []).join(", ");
    $("vlib-rule-studios").value = (rules.studios || []).join(", ");
    $("vlib-rule-tags").value = (rules.tags || []).join(", ");
    renderVirtualLibSourceChips(cfg.source_library_keys || []);
    setStatus("vlib-msg", "", false);
    box.classList.remove("hidden");
    box.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  $("btn-toggle-add-lib").addEventListener("click", () => {
    const box = $("lib-admin-box");
    if (!box.classList.contains("hidden") && !editingLibraryKey) {
      box.classList.add("hidden");
    } else {
      openLibraryEditor(null);
    }
  });
  const btnToggleVlib = $("btn-toggle-add-vlib");
  if (btnToggleVlib) {
    btnToggleVlib.addEventListener("click", () => {
      const box = $("vlib-admin-box");
      if (!box.classList.contains("hidden") && !editingVirtualLibKey) {
        box.classList.add("hidden");
      } else {
        openVirtualLibEditor(null);
      }
    });
  }
  const btnVlibCancel = $("btn-vlib-cancel");
  if (btnVlibCancel) {
    btnVlibCancel.addEventListener("click", () => {
      editingVirtualLibKey = "";
      $("vlib-admin-box").classList.add("hidden");
    });
  }
  const btnVlibProbe = $("btn-vlib-probe-folders");
  if (btnVlibProbe) {
    btnVlibProbe.addEventListener("click", async () => {
      const rootP = $("vlib-probe-root").value.trim();
      if (!rootP) {
        setStatus("vlib-msg", "请先输入一个容器内已挂载的根目录（如 /media）。", true);
        return;
      }
      btnVlibProbe.disabled = true;
      setStatus("vlib-msg", "正在读取一级子文件夹…", false);
      try {
        const res = await api("/libraries/inspect-subfolders", {
          method: "POST",
          body: JSON.stringify({ root_path: rootP }),
        });
        const subs = res.subfolders || [];
        const wrap = $("vlib-subfolders-wrap");
        wrap.textContent = "";
        if (!subs.length) {
          wrap.classList.add("hidden");
          setStatus("vlib-msg", "该目录下没有找到一级子文件夹，可直接把该目录路径填进上方。", false);
          return;
        }
        wrap.classList.remove("hidden");
        const curFolders = () =>
          $("vlib-folders").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
        const curSet = new Set(curFolders());
        for (const sf of subs) {
          const lbl = document.createElement("label");
          lbl.className = "emby-view-item";
          const left = document.createElement("span");
          left.className = "emby-view-left";
          const chk = document.createElement("input");
          chk.type = "checkbox";
          chk.checked = curSet.has(sf.path);
          chk.addEventListener("change", () => {
            const list = curFolders().filter((p) => p !== sf.path);
            if (chk.checked) list.push(sf.path);
            $("vlib-folders").value = list.join("\n");
          });
          const nm = document.createElement("span");
          nm.className = "emby-view-name";
          nm.textContent = sf.name;
          const pt = document.createElement("span");
          pt.className = "emby-view-hint";
          pt.textContent = sf.path;
          left.appendChild(chk);
          left.appendChild(nm);
          lbl.appendChild(left);
          lbl.appendChild(pt);
          wrap.appendChild(lbl);
        }
        setStatus("vlib-msg", `✓ 已读取 ${subs.length} 个子文件夹，勾选即可加入上方指定文件夹列表。`, false);
      } catch (err) {
        setStatus("vlib-msg", err.message, true);
      } finally {
        btnVlibProbe.disabled = false;
      }
    });
  }
  const btnVlibSave = $("btn-vlib-save");
  if (btnVlibSave) {
    btnVlibSave.addEventListener("click", async () => {
      const name = $("vlib-name").value.trim();
      const folderPrefixes = $("vlib-folders").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      const sourceKeys = Array.from(
        document.querySelectorAll('#vlib-sources-wrap input[type="checkbox"]:checked')
      ).map((c) => c.value);
      const splitCsv = (id) => ($(id) ? $(id).value : "").split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      const rules = {
        prefixes: splitCsv("vlib-rule-prefixes"),
        version_tags: splitCsv("vlib-rule-vtags"),
        studios: splitCsv("vlib-rule-studios"),
        tags: splitCsv("vlib-rule-tags"),
      };
      const hasRules = Object.values(rules).some((arr) => arr.length > 0);
      if (!name) {
        setStatus("vlib-msg", "请填写自建媒体库名称。", true);
        return;
      }
      if (!folderPrefixes.length && !sourceKeys.length && !hasRules) {
        setStatus("vlib-msg", "请至少指定 1 个文件夹、勾选 1 个来源资源库，或填写 1 条归类规则。", true);
        return;
      }
      const cfg = {
        folder_prefixes: folderPrefixes,
        source_library_keys: sourceKeys,
        rules,
        show_as_media_library: true,
      };
      try {
        if (editingVirtualLibKey) {
          await api(`/libraries/${encodeURIComponent(editingVirtualLibKey)}`, {
            method: "PUT",
            body: JSON.stringify({ name, config: cfg }),
          });
          setStatus("lib-msg", `✓ 已更新自建媒体库「${name}」。`, false);
          editingVirtualLibKey = "";
        } else {
          const slug = `vlib-${Date.now().toString(36)}`;
          await api("/libraries", {
            method: "POST",
            body: JSON.stringify({
              library_key: slug,
              name,
              provider: "virtual",
              root_path: folderPrefixes[0] || "",
              read_only: true,
              config: cfg,
            }),
          });
          setStatus("lib-msg", `✓ 已创建自建媒体库「${name}」，现已在「片库与媒体库」分栏生效！`, false);
        }
        $("vlib-admin-box").classList.add("hidden");
        await loadLibraries();
        await loadCatalog();
      } catch (err) {
        setStatus("vlib-msg", err.message, true);
      }
    });
  }
  $("btn-lib-cancel").addEventListener("click", () => {
    editingLibraryKey = "";
    $("lib-admin-box").classList.add("hidden");
  });
  document.querySelectorAll("#lib-provider-pills .source-pill").forEach((btn) => {
    btn.addEventListener("click", () => updateProviderForm(btn.dataset.provider));
  });

  const btnLibEmbyViews = $("btn-lib-emby-views");
  if (btnLibEmbyViews) {
    btnLibEmbyViews.addEventListener("click", async () => {
      const url = $("lib-root").value.trim();
      const apiKey = $("lib-apikey").value.trim();
      const username = $("lib-username").value.trim();
      btnLibEmbyViews.disabled = true;
      setStatus("lib-msg", "正在拉取 Emby/Jellyfin 媒体库列表…", false);
      try {
        const res = await api("/libraries/emby/preview-views", {
          method: "POST",
          body: JSON.stringify({ base_url: url, api_key: apiKey, username, library_key: editingLibraryKey }),
        });
        renderEmbyViewsPicker($("lib-emby-views-wrap"), res.views || [], null);
        setStatus("lib-msg", `✓ 已连接，发现 ${(res.views || []).length} 个媒体库，请勾选要导入的库后点「保存」。`, false);
      } catch (err) {
        setStatus("lib-msg", err.message, true);
      } finally {
        btnLibEmbyViews.disabled = false;
      }
    });
  }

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
  function _formatRuntimeLabel(sec) {
    const rt = Number(sec || 0);
    if (!rt || rt <= 0) return "";
    const mins = Math.floor(rt / 60);
    const secs = rt % 60;
    return mins >= 60
      ? `${Math.floor(mins / 60)}:${String(mins % 60).padStart(2, "0")}:${String(secs).padStart(2, "0")}`
      : `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

  function _shouldShowCardCode(it, displayTitle) {
    const num = String(it.number || "").trim();
    const ct = String(it.content_type || "jav").toLowerCase();
    if (!num) return false;
    if (/^FP-/i.test(num) || num === String(it.canonical_key || "").trim() && !/^[A-Z0-9]{2,8}-\d{2,6}/i.test(num)) {
      return false;
    }
    const normNum = num.replace(/\s+/g, "").toLowerCase();
    const normTitle = String(displayTitle || "").replace(/\s+/g, "").toLowerCase();
    if (normNum && normTitle && (normTitle === normNum || normTitle.startsWith(normNum) || normNum.startsWith(normTitle))) {
      return false;
    }
    if (ct === "cn_selfie" || ct === "western" || ct === "clip") {
      return /^[A-Z]{2,8}-\d{2,6}/i.test(num);
    }
    return true;
  }

  function renderFilmCard(it) {
    const card = document.createElement("div");
    const isSelected = catBatchMode && selectedBatchIds.has(Number(it.id));
    card.className = `item-card${catBatchMode ? " batch-mode" : ""}${isSelected ? " batch-selected" : ""}`;
    card.dataset.itemId = String(it.id || "");

    const posterWrap = document.createElement("div");
    posterWrap.className = "item-poster-wrap";
    if (catBatchMode) {
      const chk = document.createElement("span");
      chk.className = "item-batch-check";
      chk.textContent = isSelected ? "✓" : "";
      posterWrap.appendChild(chk);
    }
    if (it.has_poster && it.urls && it.urls.thumb_sm) {
      const img = document.createElement("img");
      img.src = `.${it.urls.thumb_sm}`;
      img.alt = it.title || it.number || "";
      img.loading = "lazy";
      posterWrap.appendChild(img);
    } else {
      const ph = document.createElement("div");
      ph.className = "item-poster-placeholder";
      ph.textContent = it.title || it.number || it.canonical_key || "AVera";
      posterWrap.appendChild(ph);
    }

    const ctBadges = {
      fc2: "📹 FC2",
      anime: "🎨 里番",
      cn: "🎬 国产厂牌",
      cn_studio: "🎬 国产厂牌",
      cn_selfie: "🔥 国产自拍",
      western: "🌍 欧美",
      comic_3d: "🧊 3D/漫剧",
      clip: "📱 小视频",
    };
    const ctKey = String(it.content_type || "jav").toLowerCase();
    if (it.is_series_card) {
      const cb = document.createElement("span");
      cb.className = "item-ctype-badge";
      const wt = it.watched_episodes > 0 ? ` · 已看 ${it.watched_episodes}` : "";
      const cmp = it.compilation_count > 0 ? ` + ${it.compilation_count}合集` : "";
      cb.textContent = `📚 共 ${it.episode_count || 1} 集${cmp}${wt}`;
      posterWrap.appendChild(cb);
    } else if (ctBadges[ctKey] || it.episode_no) {
      const cb = document.createElement("span");
      cb.className = "item-ctype-badge";
      cb.textContent = [ctBadges[ctKey] || "", it.episode_no || ""].filter(Boolean).join(" · ");
      posterWrap.appendChild(cb);
    }
    const durLabel = _formatRuntimeLabel(it.runtime_sec);
    if (durLabel) {
      const db = document.createElement("span");
      db.className = "item-dur-badge";
      db.textContent = durLabel;
      posterWrap.appendChild(db);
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

    const rawTitle = String(it.title || "").trim();
    const displayTitle = it.is_series_card && it.series_title
      ? `《${it.series_title}》`
      : (ctKey === "western" || ctKey === "cn_selfie" || ctKey === "cn_studio" || ctKey === "cn")
        ? (rawTitle || it.number || it.canonical_key)
        : formatDisplayTitle(it, titleTemplate);
    const offlineTag = it.source_count > 0 && !it.is_online ? "离线" : "";
    const hasScore = it.score && Number(it.score) > 0;
    const dateShort = it.release_date ? String(it.release_date).slice(0, 10) : "";
    const primaryActor = (it.actors || [])[0] ? String(it.actors[0]).trim() : "";

    let headerBadge = "";
    if (ctKey === "western") {
      headerBadge = [it.studio || "", dateShort].filter(Boolean).join(" · ");
    } else if (ctKey === "cn_selfie") {
      headerBadge = [primaryActor, dateShort].filter(Boolean).join(" · ");
    } else if (ctKey === "cn_studio" || ctKey === "cn") {
      const hasCnCode = _shouldShowCardCode(it, displayTitle);
      headerBadge = [hasCnCode ? it.number : "", it.studio || ""].filter(Boolean).join(" · ");
    } else if (_shouldShowCardCode(it, displayTitle)) {
      headerBadge = String(it.number || "");
    }

    if (headerBadge || hasScore || offlineTag) {
      const head = document.createElement("div");
      head.className = "item-head";
      const code = document.createElement("div");
      code.className = "code";
      code.textContent = [headerBadge, offlineTag].filter(Boolean).join(" · ");
      head.appendChild(code);
      if (hasScore) {
        const sc = document.createElement("span");
        sc.className = "item-score";
        sc.textContent = `★ ${Number(it.score).toFixed(1)}`;
        head.appendChild(sc);
      }
      body.appendChild(head);
    }

    let cleanCardTitle = displayTitle || it.number || it.canonical_key;
    if (ctKey === "cn_selfie" && primaryActor && cleanCardTitle.toLowerCase().startsWith(primaryActor.toLowerCase())) {
      const stripped = cleanCardTitle.slice(primaryActor.length).replace(/^[\s\-_·:：]+/, "");
      if (stripped.length >= 4 && !/^#\d+$/.test(stripped)) cleanCardTitle = stripped;
    }

    const title = document.createElement("div");
    title.className = "title";
    title.title = cleanCardTitle;
    title.textContent = cleanCardTitle;
    body.appendChild(title);

    if ((it.marks || []).length) {
      body.appendChild(renderMarkBadges(it.marks));
    }

    const meta = document.createElement("div");
    meta.className = "meta";
    const locked = (it.locked_fields || []).length ? "已锁" : "";
    let metaParts = [];
    if (ctKey === "western") {
      metaParts = [
        (it.actors || []).slice(0, 3).join(", ") || "未标演员",
        `${it.source_count || 0} 片源`,
        locked,
      ];
    } else if (ctKey === "cn_selfie") {
      const tagHint = (it.tags || []).slice(0, 2).join(" · ");
      metaParts = [
        tagHint || (primaryActor ? "" : "未归集"),
        `${it.source_count || 0} 片源`,
        locked,
      ];
    } else {
      const actorText = (it.actors || []).slice(0, 3).join(", ");
      const studioText = !actorText && it.studio ? String(it.studio) : "";
      metaParts = [
        actorText || studioText || "未归集",
        dateShort,
        `${it.source_count || 0} 片源`,
        locked,
      ];
    }
    meta.textContent = metaParts.filter(Boolean).join(" · ");
    body.appendChild(meta);

    card.appendChild(body);
    card.addEventListener("click", () => {
      if (catBatchMode) {
        const iid = Number(it.id);
        if (selectedBatchIds.has(iid)) selectedBatchIds.delete(iid);
        else selectedBatchIds.add(iid);
        const nowSel = selectedBatchIds.has(iid);
        card.classList.toggle("batch-selected", nowSel);
        const chkEl = card.querySelector(".item-batch-check");
        if (chkEl) chkEl.textContent = nowSel ? "✓" : "";
        updateBatchBarCount();
        return;
      }
      openFilmDetail(it.canonical_key);
    });
    return card;
  }

  let activeActorFilter = "";
  let currentDetailKey = "";
  let currentDetailItem = null;

  async function openFilmDetail(canonicalKey) {
    currentDetailKey = canonicalKey;
    currentDetailItem = null;
    const modal = $("film-detail-modal");
    modal.classList.remove("hidden");
    setStatus("det-msg", "", false);
    $("det-title").textContent = "加载档案中…";
    try {
      const it = await api(`/catalog/items/${encodeURIComponent(canonicalKey)}`);
      currentDetailItem = it;
      $("det-code").textContent = it.number || it.canonical_key;
      const scVals = Object.values(it.scores || {}).filter((v) => Number(v) > 0);
      $("det-score").textContent = scVals.length ? `★ ${Number(scVals[0]).toFixed(2)}` : "";
      const locked = it.locked_fields || [];
      $("det-lock-pill").classList.toggle("hidden", !locked.length);
      $("det-lock-pill").textContent = locked.length ? `🔒 已锁定：${locked.join(", ")}` : "";

      const posterEl = $("det-poster");
      let posterFallback = document.getElementById("det-poster-fallback");
      if (posterFallback) posterFallback.remove();
      const showPosterFallback = (reasonText) => {
        posterEl.classList.add("hidden");
        posterEl.removeAttribute("src");
        let fb = document.getElementById("det-poster-fallback");
        if (!fb) {
          fb = document.createElement("div");
          fb.id = "det-poster-fallback";
          fb.className = "detail-poster-fallback";
          posterEl.insertAdjacentElement("afterend", fb);
        }
        fb.textContent = reasonText || "封面图暂不可用（可点下方重刮补齐）";
      };
      posterEl.onerror = () => showPosterFallback("封面图加载失败（外链不可达或本地图缺失）");
      if (it.urls && it.urls.thumb_md) {
        posterEl.classList.remove("hidden");
        posterEl.src = `.${it.urls.thumb_md}&_t=${Date.now()}`;
      } else {
        showPosterFallback("暂无封面图");
      }

      const mWrap = $("det-marks");
      mWrap.textContent = "";
      for (const m of it.marks || []) {
        const b = document.createElement("span");
        b.className = "mark-badge";
        b.textContent = m;
        mWrap.appendChild(b);
      }

      const scrapeSourceNames = {
        legacy_amane: "旧版迁移",
        local_structured: "本地解析",
        local: "本地目录",
        nfo: "本地 NFO",
        tpdb: "ThePornDB",
        stashdb: "StashDB",
        fansdb: "FansDB",
        bangumi: "Bangumi",
        dlsite: "DLsite",
        javdb: "JavDB",
        javbus: "JavBus",
        javlibrary: "JavLibrary",
        dmm: "DMM",
        fanza: "FANZA",
        giga: "GIGA 官网",
        fc2: "FC2",
        emby: "Emby",
        jellyfin: "Jellyfin",
      };
      const hitSrcs = (it.scrape_sources || []).map((x) => scrapeSourceNames[String(x).toLowerCase()] || x);
      const extIds = Object.keys(it.external_ids || {}).map((x) => scrapeSourceNames[String(x).toLowerCase()] || x);
      const allSrcs = Array.from(new Set([...extIds, ...hitSrcs]));
      $("det-sources-hit").textContent = allSrcs.length
        ? `资料来源：${allSrcs.join(" + ")}`
        : "资料来源：本地文件 / NFO";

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

      const fmtSize = (bytes) => {
        const b = Number(bytes || 0);
        if (!b || b <= 0) return "";
        if (b >= 1024 * 1024 * 1024) return `${(b / (1024 * 1024 * 1024)).toFixed(2)} GB`;
        if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} MB`;
        return `${Math.round(b / 1024)} KB`;
      };

      const fList = $("det-files");
      fList.textContent = "";
      for (const s of it.sources || []) {
        const li = document.createElement("li");
        li.className = "source-diag-item";

        const head = document.createElement("div");
        head.className = "source-diag-head";

        const meta = document.createElement("div");
        meta.className = "source-diag-meta";
        const icon = s.is_cloud_mount ? "☁️" : (s.provider === "emby" || s.provider === "jellyfin" ? "🎬" : "💾");
        const libLabel = s.library_name || s.library_key || s.provider || "未知库";
        const libStrong = document.createElement("strong");
        libStrong.textContent = `${icon} ${libLabel}`;
        meta.appendChild(libStrong);

        const onlinePill = document.createElement("span");
        onlinePill.className = "safe-pill";
        onlinePill.textContent = s.is_online ? "● 在线" : "○ 离线";
        meta.appendChild(onlinePill);

        const sz = fmtSize(s.file_size);
        if (sz) {
          const szSp = document.createElement("span");
          szSp.className = "dim";
          szSp.textContent = sz;
          meta.appendChild(szSp);
        }
        if (s.disc_part) {
          const dp = document.createElement("span");
          dp.className = "safe-pill";
          dp.textContent = `分片 ${s.disc_part}`;
          meta.appendChild(dp);
        }
        if ((s.version_tags || []).length) {
          const vt = document.createElement("span");
          vt.className = "dim";
          vt.textContent = s.version_tags.join(" / ");
          meta.appendChild(vt);
        }
        head.appendChild(meta);

        const fullPath = s.file_path || s.stream_ref || "";
        if (fullPath) {
          const copyBtn = document.createElement("button");
          copyBtn.type = "button";
          copyBtn.className = "glass-btn";
          copyBtn.style.cssText = "padding:3px 8px;font-size:11px;";
          copyBtn.textContent = "📋 复制路径";
          copyBtn.addEventListener("click", async () => {
            try {
              await navigator.clipboard.writeText(fullPath);
              copyBtn.textContent = "✓ 已复制";
              setTimeout(() => { copyBtn.textContent = "📋 复制路径"; }, 1400);
            } catch {
              copyBtn.textContent = "请选中下方路径复制";
            }
          });
          head.appendChild(copyBtn);
        }
        li.appendChild(head);

        const pathEl = document.createElement("div");
        pathEl.className = "source-diag-path";
        pathEl.textContent = fullPath || s.filename || "已授权在线片源";
        li.appendChild(pathEl);

        fList.appendChild(li);
      }
      if (!(it.sources || []).length) {
        const li = document.createElement("li");
        li.className = "source-diag-item";
        li.textContent = "外网直接刮削档案（暂未关联本地视频文件）";
        fList.appendChild(li);
      }

      const diagParts = [];
      const ctLbl = CONTENT_TYPE_LABELS[String(it.content_type || "jav").toLowerCase()] || it.content_type || "JAV";
      diagParts.push(`识别分类：${ctLbl}`);
      if (!it.has_poster) diagParts.push("缺本地封面");
      if (!it.plot) diagParts.push("缺剧情简介");
      if (!(it.actors || []).length) diagParts.push("缺演员标注");
      if (it.completeness && it.completeness.tier0 && it.completeness.tier0 !== "complete") {
        diagParts.push("基础资料待补全");
      }
      $("det-completeness").textContent = `档案体检：${diagParts.join(" · ")}`;

      $("det-edit-title").value = it.title || "";
      $("det-edit-cover").value = "";
      if ($("det-ctype-select")) $("det-ctype-select").value = (it.content_type || "jav").toLowerCase();
      if ($("det-promote-row")) {
        const showPromote = Boolean(it.is_non_standard) || (it.content_type || "") === "clip";
        $("det-promote-row").classList.toggle("hidden", !showPromote);
        if ($("det-promote-input")) $("det-promote-input").value = "";
      }
      if ($("btn-det-exclude-group")) {
        $("btn-det-exclude-group").classList.toggle("hidden", !activeGroupKey);
      }
      const epWrap = $("det-episodes-wrap");
      const epList = $("det-episodes-list");
      if (epWrap && epList) {
        epWrap.classList.add("hidden");
        epList.textContent = "";
        if (it.episode_group_key) {
          try {
            const epRes = await api(`/catalog/items/${encodeURIComponent(canonicalKey)}/episodes`);
            const eps = epRes.episodes || [];
            if (eps.length >= 2) {
              epWrap.classList.remove("hidden");
              for (const ep of eps) {
                const b = document.createElement("button");
                b.type = "button";
                b.className = `chip clickable${ep.is_current ? " active-coll" : ""}`;
                b.textContent = ep.episode_no || ep.number || ep.title;
                b.addEventListener("click", () => openFilmDetail(ep.canonical_key));
                epList.appendChild(b);
              }
            }
          } catch {}
        }
      }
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

  if ($("btn-det-set-ctype")) {
    $("btn-det-set-ctype").addEventListener("click", async () => {
      if (!currentDetailKey) return;
      const nextCt = $("det-ctype-select").value;
      try {
        await api("/catalog/items/batch-reclassify", {
          method: "POST",
          body: JSON.stringify({ canonical_keys: [currentDetailKey], content_type: nextCt, lock: true }),
        });
        setStatus("det-msg", `✓ 已改归类并加锁（后续扫库永不覆盖）。`, false);
        await openFilmDetail(currentDetailKey);
        loadContentTypeChips();
        loadSmartGroups();
        loadCatalog();
      } catch (err) {
        setStatus("det-msg", err.message, true);
      }
    });
  }

  if ($("btn-det-promote")) {
    $("btn-det-promote").addEventListener("click", async () => {
      if (!currentDetailKey) return;
      const num = $("det-promote-input").value.trim();
      if (!num) {
        setStatus("det-msg", "请输入正式番号（如 SSIS-406）。", true);
        return;
      }
      try {
        const res = await api(`/catalog/items/${encodeURIComponent(currentDetailKey)}/promote`, {
          method: "POST",
          body: JSON.stringify({ target_number: num, scrape_now: false }),
        });
        const msg = res.merged
          ? `✓ 已无损合并进已有作品 ${res.canonical_key}（零重复卡片）。`
          : `✓ 已提升为正式番号 ${res.canonical_key}。`;
        setStatus("det-msg", msg, false);
        currentDetailKey = res.canonical_key;
        await openFilmDetail(res.canonical_key);
        loadContentTypeChips();
        loadSmartGroups();
        loadCatalog();
      } catch (err) {
        setStatus("det-msg", err.message, true);
      }
    });
  }

  if ($("btn-det-exclude-group")) {
    $("btn-det-exclude-group").addEventListener("click", async () => {
      if (!currentDetailKey || !activeGroupKey) return;
      try {
        await api(`/groups/${encodeURIComponent(activeGroupKey)}/exclude-item`, {
          method: "POST",
          body: JSON.stringify({ canonical_key: currentDetailKey, remove: false }),
        });
        setStatus("det-msg", "✓ 已从当前分组永久踢出（不会再自动回来）。", false);
        $("film-detail-modal").classList.add("hidden");
        loadSmartGroups();
        loadCatalog();
      } catch (err) {
        setStatus("det-msg", err.message, true);
      }
    });
  }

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

  let libLoadSeq = 0;

  function _libraryPathHint(rootPath) {
    const parts = String(rootPath || "").replace(/\\/g, "/").split("/").filter(Boolean);
    if (parts.length >= 2) return parts[parts.length - 2];
    return parts[0] || "";
  }

  function renderCatalogLibrariesBar(items) {
    const bar = $("cat-libraries-bar");
    if (!bar) return;
    bar.textContent = "";
    const mediaLibs = (items || []).filter((x) => x.show_as_media_library !== false);
    const nameCounts = {};
    for (const lb of mediaLibs) {
      const nm = String(lb.name || lb.library_key || "").trim();
      nameCounts[nm] = (nameCounts[nm] || 0) + 1;
    }

    const allBtn = document.createElement("button");
    allBtn.type = "button";
    allBtn.className = `chip clickable${!activeLibraryKey ? " active-coll" : ""}`;
    allBtn.textContent = "全部目录";
    allBtn.addEventListener("click", () => {
      activeLibraryKey = "";
      activeLibraryName = "";
      activeGroupKey = "";
      activeGroupObj = null;
      catPage = 1;
      renderSmartGroupsBar();
      renderCatalogLibrariesBar(cachedLibraries);
      loadCatalog();
    });
    bar.appendChild(allBtn);

    for (const lb of mediaLibs) {
      const btn = document.createElement("button");
      btn.type = "button";
      const isAct = activeLibraryKey === lb.library_key;
      btn.className = `chip clickable${isAct ? " active-coll" : ""}`;
      const prefix = lb.is_cloud_mount ? "☁️ " : (lb.provider === "emby" || lb.provider === "jellyfin" ? "🎬 " : "💾 ");
      const baseName = String(lb.name || lb.library_key || "").trim();
      const dupHint = (nameCounts[baseName] || 0) > 1 ? _libraryPathHint(lb.root_path) : "";
      btn.textContent = `${prefix}${baseName}${dupHint ? ` · ${dupHint}` : ""} (${lb.item_count || 0})`;
      btn.title = lb.root_path || lb.library_key || baseName;
      btn.addEventListener("click", () => {
        if (activeLibraryKey === lb.library_key) {
          activeLibraryKey = "";
          activeLibraryName = "";
        } else {
          activeLibraryKey = lb.library_key;
          activeLibraryName = baseName;
        }
        activeGroupKey = "";
        activeGroupObj = null;
        catPage = 1;
        renderSmartGroupsBar();
        renderCatalogLibrariesBar(cachedLibraries);
        loadCatalog();
      });
      bar.appendChild(btn);
    }
  }

  async function loadLibraries() {
    const seq = ++libLoadSeq;
    const container = $("lib-list");
    const vContainer = $("vlib-list");
    const vWrap = $("vlib-list-wrap");
    try {
      const res = await api("/libraries");
      if (seq !== libLoadSeq) return; // Ignore stale concurrent response -> NEVER duplicate cards!
      const items = res.items || [];
      cachedLibraries = items;
      renderCatalogLibrariesBar(items);

      const virtualLibs = items.filter((x) => x.is_virtual || x.provider === "virtual");
      const resourceLibs = items.filter((x) => !x.is_virtual && x.provider !== "virtual");

      if (vContainer && vWrap) {
        vContainer.textContent = "";
        vWrap.classList.toggle("hidden", !virtualLibs.length);
        for (const vl of virtualLibs) {
          const card = document.createElement("div");
          card.className = "library-card";
          const head = document.createElement("div");
          head.className = "library-card-head";
          const nm = document.createElement("strong");
          nm.textContent = `${vl.name || vl.library_key}（${vl.item_count || 0} 部）`;
          const pill = document.createElement("span");
          pill.className = "safe-pill";
          pill.textContent = "🗂️ 自建媒体库";
          head.appendChild(nm);
          head.appendChild(pill);
          card.appendChild(head);

          const cfg = vl.config || {};
          const descParts = [];
          if ((cfg.folder_prefixes || []).length) descParts.push(`指定文件夹：${cfg.folder_prefixes.join(" / ")}`);
          if ((cfg.source_library_keys || []).length) descParts.push(`合并资源库：${cfg.source_library_keys.length} 个`);
          const rl = cfg.rules || {};
          const rSummary = [
            ...(rl.prefixes || []).map((x) => `前缀:${x}`),
            ...(rl.version_tags || []).map((x) => `版本:${x}`),
            ...(rl.studios || []).map((x) => `厂牌:${x}`),
            ...(rl.tags || []).map((x) => `标签:${x}`),
          ];
          if (rSummary.length) descParts.push(`规则：${rSummary.join(" · ")}`);
          const pathEl = document.createElement("div");
          pathEl.className = "library-card-path";
          pathEl.textContent = descParts.join(" ｜ ") || "自定义媒体库";
          pathEl.title = pathEl.textContent;
          card.appendChild(pathEl);

          const actions = document.createElement("div");
          actions.className = "library-card-actions";
          const openBtn = document.createElement("button");
          openBtn.className = "glass-btn";
          openBtn.textContent = "进入查看";
          openBtn.addEventListener("click", () => {
            activeLibraryKey = vl.library_key;
            activeLibraryName = vl.name || vl.library_key;
            renderCatalogLibrariesBar(cachedLibraries);
            switchTab("catalog");
            loadCatalog();
          });
          actions.appendChild(openBtn);
          if (currentRole === "admin") {
            const editBtn = document.createElement("button");
            editBtn.className = "glass-btn";
            editBtn.textContent = "编辑";
            editBtn.addEventListener("click", () => openVirtualLibEditor(vl));
            actions.appendChild(editBtn);

            const delBtn = document.createElement("button");
            delBtn.className = "glass-btn danger-ghost";
            delBtn.textContent = "移除";
            delBtn.addEventListener("click", async () => {
              if (!window.confirm(`确定移除自建媒体库「${vl.name}」吗？（不会影响底层资源库、硬盘文件或你的收藏进度）`)) return;
              await api(`/libraries/${encodeURIComponent(vl.library_key)}?remove_orphan_items=false`, { method: "DELETE" });
              if (activeLibraryKey === vl.library_key) {
                activeLibraryKey = "";
                activeLibraryName = "";
              }
              setStatus("lib-msg", `✓ 已移除自建媒体库「${vl.name}」。`, false);
              await loadLibraries();
              await loadCatalog();
            });
            actions.appendChild(delBtn);
          }
          card.appendChild(actions);
          vContainer.appendChild(card);
        }
      }

      container.textContent = "";
      $("lib-list-wrap").classList.toggle("hidden", !resourceLibs.length);
      for (const lib of resourceLibs) {
        const card = document.createElement("div");
        card.className = "library-card";

        const head = document.createElement("div");
        head.className = "library-card-head";
        const nm = document.createElement("strong");
        const cntTxt = typeof lib.item_count === "number" ? `（${lib.item_count} 部）` : "";
        nm.textContent = `${lib.name || lib.library_key}${cntTxt}`;
        const isCloudLib = lib.provider === "strm" || Boolean(lib.is_cloud_mount);
        const typePill = document.createElement("span");
        typePill.className = "safe-pill";
        const isMemOnly = (lib.config || {}).sync_mode === "memory_only";
        const pureResTag = lib.show_as_media_library === false ? " · 纯资源库" : "";
        const ctLabels = {
          jav: "🇯🇵 JAV",
          fc2: "📹 FC2",
          anime: "🎨 里番",
          cn: "🎬 国产厂牌",
          cn_selfie: "🔥 国产自拍",
          western: "🌍 欧美",
          comic_3d: "🧊 3D/漫剧",
          clip: "📱 小视频",
        };
        const libDefCt = (lib.config || {}).default_content_type || "";
        const catTag = ctLabels[libDefCt] ? ` · ${ctLabels[libDefCt]}` : "";
        typePill.textContent =
          (lib.provider === "emby" || lib.provider === "jellyfin"
            ? (isMemOnly ? `🧠 ${PROVIDER_CN[lib.provider] || lib.provider}·仅记忆` : `🎬 ${PROVIDER_CN[lib.provider] || lib.provider}`)
            : isCloudLib
              ? "☁️ 网盘防风控"
              : "💾 本地硬盘") + catTag + pureResTag;
        head.appendChild(nm);
        head.appendChild(typePill);
        card.appendChild(head);

        const pathEl = document.createElement("div");
        pathEl.className = "library-card-path";
        pathEl.textContent = lib.root_path || PROVIDER_CN[lib.provider] || "";
        pathEl.title = lib.root_path || "";
        card.appendChild(pathEl);

        if (currentRole === "admin") {
          const actions = document.createElement("div");
          actions.className = "library-card-actions";

          if (lib.provider === "local" || lib.provider === "strm") {
            const cloudBtn = document.createElement("button");
            cloudBtn.className = "glass-btn";
            cloudBtn.textContent = lib.is_cloud_mount ? "改为本地盘" : "设为网盘防风控";
            cloudBtn.title = "开启网盘防风控：跳过已入库文件免读 NFO、禁止后台拉流，播片走 4MiB 块缓存";
            cloudBtn.addEventListener("click", async () => {
              try {
                const nextVal = !lib.is_cloud_mount;
                await api(`/libraries/${encodeURIComponent(lib.library_key)}`, {
                  method: "PUT",
                  body: JSON.stringify({ is_cloud_mount: nextVal }),
                });
                setStatus("lib-msg", `✓ 已将「${lib.name}」设为${nextVal ? "网盘挂载防风控模式" : "本地物理盘模式"}。`, false);
                await loadLibraries();
              } catch (err) {
                setStatus("lib-msg", err.message, true);
              }
            });
            actions.appendChild(cloudBtn);
          }

          const scanBtn = document.createElement("button");
          scanBtn.className = "glass-btn";
          const scanLabel = isCloudLib ? "☁️ 温和增量扫描" : (lib.provider === "emby" || lib.provider === "jellyfin" ? "增量同步影库" : "扫描新增影片");
          scanBtn.textContent = scanLabel;
          scanBtn.title = isCloudLib
            ? "网盘防风控模式：仅扫描新增文件，自动跳过已入库文件不读 NFO"
            : "检查该片源里新增的影片，新片会自动进入后台刮削流水线";
          scanBtn.addEventListener("click", async () => {
            if (isCloudLib) {
              const okCloud = window.confirm(
                `「${lib.name}」为网盘挂载库：搬家过来的旧片已经自动挂接完成，无需手动扫描。\n\n仅在你刚往网盘新传了影片时才需要点此按钮（将自动跳过已入库文件并温和限速，防触发网盘风控）。确定继续？`
              );
              if (!okCloud) return;
            }
            scanBtn.textContent = "扫描中…";
            scanBtn.disabled = true;
            try {
              const sres = await api(`/libraries/${encodeURIComponent(lib.library_key)}/scan`, { method: "POST" });
              const newN = (sres.new_canonical_keys || []).length;
              const enqN = Number(sres.pipeline_enqueued || 0);
              const skipSidecar = Number(sres.skipped_sidecar_files || 0);
              const skipCloud = Number(sres.skipped_existing_cloud || 0);
              const extras = [];
              if (enqN > 0) extras.push(`已推入后台刮削流水线 ${enqN} 部`);
              if (skipCloud > 0) extras.push(`网盘防风控跳过已入库 ${skipCloud} 部`);
              if (skipSidecar > 0) extras.push(`自动过滤花絮/短片 ${skipSidecar} 份`);
              if (sres.truncated) extras.push("⚠️ 已达单次扫描上限，目录仍有未扫文件，请再点一次扫描或调大上限");
              const extraTxt = extras.length ? `（${extras.join(" · ")}）` : "";
              setStatus(
                "lib-msg",
                `✓ 扫描完成：新增发现 ${newN} 部、共核对 ${sres.items_upserted || sres.items_synced || sres.items_imported || 0} 部影片${extraTxt}。`,
                Boolean(sres.truncated)
              );
              await loadCatalog();
              await loadIngestPipelineStatus();
            } catch (err) {
              setStatus("lib-msg", `扫描失败：${err.message}`, true);
            } finally {
              scanBtn.textContent = scanLabel;
              scanBtn.disabled = false;
            }
          });
          actions.appendChild(scanBtn);

          const editBtn = document.createElement("button");
          editBtn.className = "glass-btn";
          editBtn.textContent = "编辑";
          editBtn.addEventListener("click", () => openLibraryEditor(lib));
          actions.appendChild(editBtn);

          const delBtn = document.createElement("button");
          delBtn.className = "glass-btn danger-ghost";
          delBtn.textContent = "移除";
          delBtn.title = "仅从 AVera 移除媒体库记录，绝不删除硬盘或网盘里的任何视频文件";
          delBtn.addEventListener("click", async () => {
            const ok = window.confirm(
              `确定从 AVera 移除媒体库「${lib.name || lib.library_key}」吗？\n\n安全保证：\n• 绝不会删除你硬盘或网盘里的任何视频与字幕文件；\n• 你的收藏、评分、观影进度等个人记忆全部完整保留。`
            );
            if (!ok) return;
            delBtn.disabled = true;
            try {
              const dres = await api(`/libraries/${encodeURIComponent(lib.library_key)}?remove_orphan_items=true`, {
                method: "DELETE",
              });
              setStatus(
                "lib-msg",
                `✓ 已移除媒体库「${dres.name}」（清理索引 ${dres.removed_sources || 0} 条 · 原盘文件与个人记忆 100% 完好）。`,
                false
              );
              await loadLibraries();
              await loadCatalog();
            } catch (err) {
              setStatus("lib-msg", `移除失败：${err.message}`, true);
            } finally {
              delBtn.disabled = false;
            }
          });
          actions.appendChild(delBtn);
          card.appendChild(actions);
        }
        container.appendChild(card);
      }
      loadIngestPipelineStatus();
    } catch (err) {
      setStatus("lib-msg", err.message, true);
    }
  }

  let pipelinePollTimer = null;

  async function loadIngestPipelineStatus() {
    const sumEl = $("lib-pipeline-summary");
    const recEl = $("lib-pipeline-recent");
    const gotoBtn = $("btn-pipeline-goto-triage");
    if (!sumEl || currentRole !== "admin") return;
    try {
      const st = await api("/ingest/pipeline/status");
      const q = st.queue || {};
      const queued = Number(q.queued || 0);
      const running = Number(q.running || 0);
      const done = Number(q.done || 0);
      const failed = Number(q.failed || 0);
      const today = st.today || {};
      const triageOpen = Number(today.triage_open || 0);
      const active = queued > 0 || running > 0;

      const stageState = active
        ? `🟢 正在后台处理（处理中 ${running} 部 · 排队 ${queued} 部）`
        : "⚪ 当前空闲待命（新片入库后自动启动：刮削封面 → 本地预热 → 补中字 → AI 章节）";
      sumEl.textContent = `${stageState} ｜ 已完成 ${done} 部 · 今日自动刮削 ${today.auto_scraped || 0} 部 · 补字幕 ${today.auto_subtitled || 0} 部${triageOpen > 0 ? ` · 待处理异常 ${triageOpen} 条` : ""}`;

      if (gotoBtn) {
        gotoBtn.classList.toggle("hidden", triageOpen <= 0 && failed <= 0);
        gotoBtn.textContent = `去处理异常（${Math.max(triageOpen, failed)}）`;
      }

      if (recEl) {
        recEl.textContent = "";
        const jobs = (st.recent_jobs || []).slice(0, 8);
        const stageCn = {
          queued: "排队等待",
          stage1_scrape: "第1棒·刮削",
          stage2_warmup: "第2棒·本地预热",
          stage3_subtitle: "第3棒·找字幕",
          stage4_ai: "第4棒·AI补译/章节",
          done: "已完成",
          failed: "待处理",
        };
        for (const j of jobs) {
          const pill = document.createElement("span");
          const isAct = j.status === "running" || j.status === "queued";
          pill.className = `pipeline-job-pill${isAct ? " active" : ""}`;
          const stTxt = stageCn[j.current_stage] || stageCn[j.status] || j.status;
          pill.textContent = `${j.canonical_key || "新片"} · ${stTxt}`;
          if (j.last_error) pill.title = j.last_error;
          recEl.appendChild(pill);
        }
      }

      if (active && !pipelinePollTimer) {
        pipelinePollTimer = setInterval(loadIngestPipelineStatus, 3000);
      } else if (!active && pipelinePollTimer) {
        clearInterval(pipelinePollTimer);
        pipelinePollTimer = null;
      }
    } catch {
      sumEl.textContent = "后台流水线状态暂未就绪。";
    }
  }

  const btnPipeRef = $("btn-pipeline-refresh");
  if (btnPipeRef) btnPipeRef.addEventListener("click", () => loadIngestPipelineStatus());
  const btnPipeGoto = $("btn-pipeline-goto-triage");
  if (btnPipeGoto) {
    btnPipeGoto.addEventListener("click", () => {
      switchTab("scraper");
      loadScraperPanel();
    });
  }

  let catLoadSeq = 0;
  let catPage = 1;
  let catPageSize = 60;
  let catSort = "recent";
  let catFiltersCollapsed = false;
  let catBatchMode = false;
  let selectedBatchIds = new Set();
  let cachedCollections = [];
  let cachedContentTypes = [];
  let activeCollectionId = 0;
  let activeCollectionName = "";
  let activeGroupKey = "";
  let activeGroupObj = null;
  let cachedGroups = [];
  let activeContentTypes = new Set();
  let activeFeatureKeys = new Set();

  function countActiveVisualFilters() {
    let n = activeContentTypes.size + activeFeatureKeys.size;
    if (activeLibraryKey) n += 1;
    return n;
  }

  function updateFilterToggleBtn() {
    const btn = $("btn-cat-filter-toggle");
    const box = $("cat-visual-filters");
    if (!btn || !box) return;
    if (catalogBrowseMode === "creators") {
      box.classList.add("hidden");
      return;
    }
    box.classList.toggle("hidden", catFiltersCollapsed);
    btn.setAttribute("aria-expanded", String(!catFiltersCollapsed));
    const cnt = countActiveVisualFilters();
    btn.textContent = catFiltersCollapsed ? `展开筛选${cnt ? ` (${cnt})` : ""}` : "收起筛选";
  }

  function renderPagination(container, { page, pageSize, total, onPage, onPageSize, unitLabel = "部" }) {
    if (!container) return;
    container.textContent = "";
    const totalNum = Number(total || 0);
    const totalPages = Math.max(1, Math.ceil(totalNum / pageSize));
    if (totalNum <= 0) return;

    const info = document.createElement("span");
    info.className = "dim";
    info.style.fontSize = "12px";
    info.textContent = `共 ${totalNum} ${unitLabel} · 第 ${page} / ${totalPages} 页`;
    container.appendChild(info);

    const pagesWrap = document.createElement("div");
    pagesWrap.className = "pag-pages";

    const makeBtn = (label, targetPage, disabled, active) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `pag-btn${active ? " active" : ""}`;
      b.textContent = label;
      b.disabled = Boolean(disabled);
      b.addEventListener("click", () => onPage(targetPage));
      return b;
    };

    pagesWrap.appendChild(makeBtn("上一页", Math.max(1, page - 1), page <= 1, false));
    const windowPages = new Set([1, totalPages]);
    for (let p = Math.max(1, page - 2); p <= Math.min(totalPages, page + 2); p++) {
      windowPages.add(p);
    }
    const sortedPages = Array.from(windowPages).sort((a, b) => a - b);
    let prev = 0;
    for (const p of sortedPages) {
      if (prev && p - prev > 1) {
        const dots = document.createElement("span");
        dots.className = "dim";
        dots.textContent = "…";
        pagesWrap.appendChild(dots);
      }
      pagesWrap.appendChild(makeBtn(String(p), p, false, p === page));
      prev = p;
    }
    pagesWrap.appendChild(makeBtn("下一页", Math.min(totalPages, page + 1), page >= totalPages, false));

    if (onPageSize) {
      const sel = document.createElement("select");
      sel.className = "glass-select";
      sel.style.cssText = "width:auto;padding:4px 8px;font-size:12px;";
      sel.setAttribute("aria-label", "每页显示条数");
      for (const sz of [40, 60, 100]) {
        const opt = document.createElement("option");
        opt.value = String(sz);
        opt.textContent = `${sz}/页`;
        if (sz === pageSize) opt.selected = true;
        sel.appendChild(opt);
      }
      sel.addEventListener("change", () => onPageSize(Number(sel.value) || 60));
      pagesWrap.appendChild(sel);
    }
    container.appendChild(pagesWrap);
  }

  function updateBatchBarCount() {
    const cnt = $("cat-batch-count");
    if (cnt) cnt.textContent = `已选 ${selectedBatchIds.size} 部`;
  }

  function populateBatchSelectors() {
    const dl = $("batch-creators");
    if (dl) {
      dl.textContent = "";
      for (const c of cachedCreatorsList || []) {
        const opt = document.createElement("option");
        opt.value = c.name || "";
        dl.appendChild(opt);
      }
    }
    const tSel = $("batch-type");
    if (tSel) {
      const prev = tSel.value;
      tSel.textContent = "";
      const types = cachedContentTypes.length
        ? cachedContentTypes
        : [
            { key: "jav", icon: "🇯🇵", label: "JAV" },
            { key: "fc2", icon: "📹", label: "FC2" },
            { key: "anime", icon: "🎨", label: "里番" },
            { key: "cn", icon: "🎬", label: "国产厂牌" },
            { key: "cn_selfie", icon: "🔥", label: "国产自拍/网黄" },
            { key: "western", icon: "🌍", label: "欧美" },
            { key: "comic_3d", icon: "🧊", label: "3D/漫剧" },
            { key: "clip", icon: "📱", label: "小视频" },
          ];
      for (const ct of types) {
        const opt = document.createElement("option");
        opt.value = ct.key;
        opt.textContent = `${ct.icon || ""} ${ct.label}`.trim();
        tSel.appendChild(opt);
      }
      if (prev) tSel.value = prev;
    }
    const gSel = $("batch-group");
    if (gSel) {
      const prev = gSel.value;
      gSel.textContent = "";
      if (!cachedGroups.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = "暂无已保存分组";
        gSel.appendChild(opt);
      } else {
        for (const g of cachedGroups) {
          const opt = document.createElement("option");
          opt.value = g.group_key;
          opt.textContent = `${g.icon || "📁"} ${g.name}`;
          gSel.appendChild(opt);
        }
      }
      if (prev) gSel.value = prev;
    }
    const cSel = $("batch-collection");
    if (cSel) {
      const prev = cSel.value;
      cSel.textContent = "";
      if (!cachedCollections.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = "暂无片单";
        cSel.appendChild(opt);
      } else {
        for (const c of cachedCollections) {
          const opt = document.createElement("option");
          opt.value = String(c.id);
          opt.textContent = c.name;
          cSel.appendChild(opt);
        }
      }
      if (prev) cSel.value = prev;
    }
  }

  function setBatchMode(enabled) {
    catBatchMode = Boolean(enabled);
    if (!catBatchMode) selectedBatchIds.clear();
    const toggleBtn = $("btn-cat-batch-toggle");
    if (toggleBtn) {
      toggleBtn.setAttribute("aria-pressed", String(catBatchMode));
      toggleBtn.classList.toggle("active-coll", catBatchMode);
    }
    const bar = $("cat-batch-bar");
    if (bar) bar.classList.toggle("hidden", !catBatchMode || catalogBrowseMode === "creators");
    if (catBatchMode) {
      if (!cachedCreatorsList.length) {
        api("/creators?creator_kind=creators&limit=200").then((r) => {
          cachedCreatorsList = r.items || [];
          populateBatchSelectors();
        }).catch(() => {});
      }
      populateBatchSelectors();
      updateBatchBarCount();
    }
    const grid = $("cat-grid");
    if (grid && lastCatalogItems.length) {
      grid.textContent = "";
      for (const it of lastCatalogItems) grid.appendChild(renderFilmCard(it));
    }
  }

  const FEATURE_CHIPS = [
    { key: "sub", label: "💬 中字", apply: (f) => { (f.marks = f.marks || []).push("中字"); } },
    { key: "4k", label: "✨ 4K", apply: (f) => { (f.marks = f.marks || []).push("4K"); } },
    { key: "cracked", label: "🔓 破解", apply: (f) => { (f.mosaics = f.mosaics || []).push("CRACKED"); } },
    { key: "uncensored", label: "🚫 无码", apply: (f) => { (f.mosaics = f.mosaics || []).push("UNCENSORED", "LEAKED"); } },
    { key: "fav", label: "❤️ 收藏", apply: (f) => { f.state = "fav"; } },
    { key: "rated", label: "⭐ 4星+", apply: (f) => { f.state = "rated"; } },
    { key: "unwatched", label: "🆕 未看", apply: (f) => { f.state = "unwatched"; } },
    { key: "short", label: "⏱️ 短片", apply: (f) => { f.duration_bucket = "short"; } },
    { key: "nometa", label: "🎞️ 无简介", apply: (f) => { f.has_metadata = false; } },
  ];

  function buildCurrentVisualFilter() {
    const flt = {};
    if (activeContentTypes.size > 0) flt.content_types = Array.from(activeContentTypes);
    if (activeLibraryKey) flt.folder_scopes = [{ library_key: activeLibraryKey, rel_prefix: "" }];
    for (const fc of FEATURE_CHIPS) {
      if (activeFeatureKeys.has(fc.key)) fc.apply(flt);
    }
    const qVal = $("cat-search") ? $("cat-search").value.trim() : "";
    if (qVal) flt.q = qVal;
    if (activeActorFilter) flt.actor = activeActorFilter;
    return flt;
  }

  function hasAnyVisualFilter() {
    const qVal = $("cat-search") ? $("cat-search").value.trim() : "";
    return Boolean(
      activeContentTypes.size > 0 ||
      activeFeatureKeys.size > 0 ||
      activeLibraryKey ||
      activeActorFilter ||
      qVal
    );
  }

  function renderFeatureFilterChips() {
    const wrap = $("vf-features");
    if (!wrap) return;
    wrap.textContent = "";
    for (const fc of FEATURE_CHIPS) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip clickable${activeFeatureKeys.has(fc.key) ? " active-coll" : ""}`;
      btn.textContent = fc.label;
      btn.addEventListener("click", () => {
        if (activeFeatureKeys.has(fc.key)) activeFeatureKeys.delete(fc.key);
        else activeFeatureKeys.add(fc.key);
        activeGroupKey = "";
        activeGroupObj = null;
        catPage = 1;
        renderFeatureFilterChips();
        renderSmartGroupsBar();
        loadCatalog();
      });
      wrap.appendChild(btn);
    }
  }

  async function loadContentTypeChips() {
    const wrap = $("vf-types");
    if (!wrap) return;
    try {
      const res = await api("/catalog/content-types");
      cachedContentTypes = res.items || [];
      populateBatchSelectors();
      wrap.textContent = "";
      for (const ct of cachedContentTypes) {
        const btn = document.createElement("button");
        btn.type = "button";
        const isAct = activeContentTypes.has(ct.key);
        btn.className = `chip clickable${isAct ? " active-coll" : ""}`;
        btn.textContent = `${ct.icon} ${ct.label}${ct.count > 0 ? ` (${ct.count})` : ""}`;
        btn.addEventListener("click", () => {
          if (activeContentTypes.has(ct.key)) activeContentTypes.delete(ct.key);
          else activeContentTypes.add(ct.key);
          activeGroupKey = "";
          activeGroupObj = null;
          catPage = 1;
          loadContentTypeChips();
          renderSmartGroupsBar();
          loadCatalog();
        });
        wrap.appendChild(btn);
      }
      // Dynamically keep the Onboarding Category-First Picker & Hints in sync with built-in 8 + plugin custom types!
      const picker = $("lib-cat-cards");
      if (picker && (res.items || []).length) {
        const curSel = $("lib-default-ctype") ? $("lib-default-ctype").value : "";
        picker.textContent = "";
        const autoBtn = document.createElement("button");
        autoBtn.type = "button";
        autoBtn.className = `cat-pick-btn${curSel === "" ? " active" : ""}`;
        autoBtn.dataset.ctype = "";
        autoBtn.textContent = "✨ 混合自动";
        autoBtn.addEventListener("click", () => selectLibCategoryCard(""));
        picker.appendChild(autoBtn);
        for (const ct of res.items || []) {
          if (ct.hint) CAT_HINTS[ct.key] = `${ct.icon || "✨"} ${ct.label}：${ct.hint}`;
          const b = document.createElement("button");
          b.type = "button";
          b.className = `cat-pick-btn${curSel === ct.key ? " active" : ""}`;
          b.dataset.ctype = ct.key;
          b.textContent = `${ct.icon || "✨"} ${ct.label}${ct.builtin === false ? " · 插件" : ""}`;
          b.addEventListener("click", () => selectLibCategoryCard(ct.key));
          picker.appendChild(b);
        }
      }
    } catch {}
  }

  function renderSmartGroupsBar() {
    const bar = $("cat-groups-bar");
    if (!bar) return;
    bar.textContent = "";

    const allBtn = document.createElement("button");
    allBtn.type = "button";
    const isAll = !activeGroupKey && !hasAnyVisualFilter();
    allBtn.className = `chip clickable${isAll ? " active-coll" : ""}`;
    allBtn.textContent = "🏠 全部";
    allBtn.addEventListener("click", () => {
      activeGroupKey = "";
      activeGroupObj = null;
      activeLibraryKey = "";
      activeLibraryName = "";
      activeContentTypes.clear();
      activeFeatureKeys.clear();
      activeActorFilter = "";
      if ($("cat-search")) $("cat-search").value = "";
      catPage = 1;
      renderSmartGroupsBar();
      renderFeatureFilterChips();
      renderCatalogLibrariesBar(cachedLibraries);
      loadContentTypeChips();
      loadCatalog();
    });
    bar.appendChild(allBtn);

    for (const g of cachedGroups) {
      if (!g.pinned) continue;
      const btn = document.createElement("button");
      btn.type = "button";
      const isAct = activeGroupKey === g.group_key;
      btn.className = `chip clickable${isAct ? " active-coll" : ""}`;
      const visIcon = g.visibility_mode === "private" ? " 🔒" : (g.visibility_mode === "hide_home" ? " 🙈" : "");
      btn.textContent = `${g.icon || "📁"} ${g.name} (${g.item_count || 0})${visIcon}`;
      btn.addEventListener("click", () => {
        activeGroupKey = g.group_key;
        activeGroupObj = g;
        activeLibraryKey = "";
        activeLibraryName = "";
        activeContentTypes.clear();
        activeFeatureKeys.clear();
        catPage = 1;
        renderSmartGroupsBar();
        renderFeatureFilterChips();
        renderCatalogLibrariesBar(cachedLibraries);
        loadContentTypeChips();
        loadCatalog();
      });
      bar.appendChild(btn);
    }

    // Manage drawer list (all groups including unpinned & private)
    const mList = $("grp-manage-list");
    if (mList) {
      mList.textContent = "";
      if (!cachedGroups.length) {
        const d = document.createElement("div");
        d.className = "dim";
        d.style.fontSize = "12px";
        d.textContent = "还没有保存任何分组。点上方「✨ 推荐分组」或任选几个筛选标签点「💾 存为分组」即可秒建。";
        mList.appendChild(d);
      } else {
        for (const g of cachedGroups) {
          const card = document.createElement("div");
          card.className = "library-card";
          const hd = document.createElement("div");
          hd.className = "library-card-head";
          const nm = document.createElement("strong");
          nm.textContent = `${g.icon || "📁"} ${g.name}（${g.item_count || 0} 部）`;
          const pill = document.createElement("span");
          pill.className = "safe-pill";
          pill.textContent =
            g.visibility_mode === "private"
              ? "🔒 完全私密"
              : g.visibility_mode === "hide_home"
                ? "🙈 不上首页"
                : g.pinned ? "📌 已置顶" : "未置顶";
          hd.appendChild(nm);
          hd.appendChild(pill);
          card.appendChild(hd);

          const acts = document.createElement("div");
          acts.className = "library-card-actions";
          const openBtn = document.createElement("button");
          openBtn.className = "glass-btn";
          openBtn.textContent = "进入";
          openBtn.addEventListener("click", () => {
            activeGroupKey = g.group_key;
            activeGroupObj = g;
            $("grp-manage-box").classList.add("hidden");
            renderSmartGroupsBar();
            loadCatalog();
          });
          acts.appendChild(openBtn);

          if (currentRole === "admin") {
            const pinBtn = document.createElement("button");
            pinBtn.className = "glass-btn";
            pinBtn.textContent = g.pinned ? "取消置顶" : "📌 置顶";
            pinBtn.addEventListener("click", async () => {
              await api(`/groups/${encodeURIComponent(g.group_key)}`, {
                method: "PUT",
                body: JSON.stringify({ pinned: !g.pinned }),
              });
              loadSmartGroups();
            });
            acts.appendChild(pinBtn);

            const delBtn = document.createElement("button");
            delBtn.className = "glass-btn danger-ghost";
            delBtn.textContent = "删除";
            delBtn.addEventListener("click", async () => {
              if (!window.confirm(`删除分组「${g.name}」？（绝不影响任何影片和硬盘文件）`)) return;
              await api(`/groups/${encodeURIComponent(g.group_key)}`, { method: "DELETE" });
              if (activeGroupKey === g.group_key) {
                activeGroupKey = "";
                activeGroupObj = null;
              }
              await loadSmartGroups();
              loadCatalog();
            });
            acts.appendChild(delBtn);
          }
          card.appendChild(acts);
          mList.appendChild(card);
        }
      }
    }
  }

  async function loadSmartGroups() {
    try {
      const res = await api("/groups");
      cachedGroups = res.items || [];
      if (activeGroupKey) {
        activeGroupObj = cachedGroups.find((x) => x.group_key === activeGroupKey) || null;
      }
      renderSmartGroupsBar();
      populateBatchSelectors();
    } catch {}
  }

  if ($("btn-grp-manage-toggle")) {
    $("btn-grp-manage-toggle").addEventListener("click", () => {
      $("grp-recommend-box").classList.add("hidden");
      $("grp-manage-box").classList.toggle("hidden");
      loadSmartGroups();
    });
  }
  if ($("btn-grp-close-manage")) {
    $("btn-grp-close-manage").addEventListener("click", () => $("grp-manage-box").classList.add("hidden"));
  }
  if ($("btn-grp-close-recs")) {
    $("btn-grp-close-recs").addEventListener("click", () => $("grp-recommend-box").classList.add("hidden"));
  }
  if ($("btn-grp-recommend")) {
    $("btn-grp-recommend").addEventListener("click", async () => {
      const box = $("grp-recommend-box");
      $("grp-manage-box").classList.add("hidden");
      box.classList.remove("hidden");
      const list = $("grp-recommend-list");
      list.textContent = "正在分析你的片库…";
      try {
        const res = await api("/groups/recommendations");
        const recs = res.items || [];
        list.textContent = "";
        if (!recs.length) {
          list.textContent = "✓ 推荐的常用分组你都已建齐，或当前片库为空。";
          return;
        }
        for (const r of recs) {
          const lbl = document.createElement("label");
          lbl.className = "rec-group-card";
          const top = document.createElement("div");
          top.style.display = "flex";
          top.style.alignItems = "center";
          top.style.gap = "8px";
          const chk = document.createElement("input");
          chk.type = "checkbox";
          chk.value = r.group_key;
          chk.checked = true;
          const nm = document.createElement("strong");
          nm.textContent = `${r.icon || "📁"} ${r.name}（${r.item_count} 部）`;
          top.appendChild(chk);
          top.appendChild(nm);
          lbl.appendChild(top);
          const sub = document.createElement("div");
          sub.className = "dim";
          sub.style.fontSize = "12px";
          sub.textContent = r.reason || "";
          lbl.appendChild(sub);
          list.appendChild(lbl);
        }
      } catch (err) {
        list.textContent = `获取推荐失败：${err.message}`;
      }
    });
  }
  if ($("btn-grp-apply-recs")) {
    $("btn-grp-apply-recs").addEventListener("click", async () => {
      const keys = Array.from(
        document.querySelectorAll('#grp-recommend-list input[type="checkbox"]:checked')
      ).map((c) => c.value);
      if (!keys.length) return;
      await api("/groups/apply-recommendations", {
        method: "POST",
        body: JSON.stringify({ group_keys: keys }),
      });
      $("grp-recommend-box").classList.add("hidden");
      await loadSmartGroups();
      loadCatalog();
    });
  }

  if ($("btn-vf-clear")) {
    $("btn-vf-clear").addEventListener("click", () => {
      activeContentTypes.clear();
      activeFeatureKeys.clear();
      activeLibraryKey = "";
      activeLibraryName = "";
      activeActorFilter = "";
      activeGroupKey = "";
      activeGroupObj = null;
      if ($("cat-search")) $("cat-search").value = "";
      renderFeatureFilterChips();
      renderSmartGroupsBar();
      renderCatalogLibrariesBar(cachedLibraries);
      loadContentTypeChips();
      loadCatalog();
    });
  }

  if ($("btn-vf-save-group")) {
    $("btn-vf-save-group").addEventListener("click", async () => {
      const modal = $("save-group-modal");
      const flt = buildCurrentVisualFilter();
      setStatus("sgrp-msg", "", false);
      // Suggest crisp default group name
      const parts = [];
      const ctNames = { jav: "JAV", fc2: "FC2", anime: "里番", cn: "国产厂牌", cn_selfie: "国产自拍", western: "欧美", comic_3d: "3D漫剧", clip: "小视频" };
      for (const ct of activeContentTypes) parts.push(ctNames[ct] || ct);
      if (activeLibraryName) parts.push(activeLibraryName);
      for (const fc of FEATURE_CHIPS) {
        if (activeFeatureKeys.has(fc.key)) parts.push(fc.label.replace(/^[^\u4e00-\u9fa5A-Za-z0-9]+/, ""));
      }
      if ($("cat-search") && $("cat-search").value.trim()) parts.push($("cat-search").value.trim());
      $("sgrp-name").value = parts.join(" · ") || "我的分组";
      modal.classList.remove("hidden");
      $("sgrp-preview-count").textContent = "正在计算实时匹配数量…";
      const strip = $("sgrp-preview-strip");
      strip.textContent = "";
      try {
        const prev = await api("/groups/preview", {
          method: "POST",
          body: JSON.stringify({ filter: flt }),
        });
        $("sgrp-preview-count").textContent = `实时匹配 ${prev.total || 0} 部（新入库匹配影片将自动同步进来）`;
        for (const u of prev.sample_posters || []) {
          const img = document.createElement("img");
          img.src = u.startsWith("/") ? `.${u}` : u;
          img.alt = "";
          strip.appendChild(img);
        }
      } catch (err) {
        $("sgrp-preview-count").textContent = `预览失败：${err.message}`;
      }
    });
  }
  if ($("btn-sgrp-close")) {
    $("btn-sgrp-close").addEventListener("click", () => $("save-group-modal").classList.add("hidden"));
  }
  if ($("save-group-modal")) {
    $("save-group-modal").addEventListener("click", (e) => {
      if (e.target === $("save-group-modal")) $("save-group-modal").classList.add("hidden");
    });
  }
  if ($("btn-sgrp-confirm")) {
    $("btn-sgrp-confirm").addEventListener("click", async () => {
      const name = $("sgrp-name").value.trim();
      if (!name) {
        setStatus("sgrp-msg", "请填写分组名称。", true);
        return;
      }
      try {
        const res = await api("/groups", {
          method: "POST",
          body: JSON.stringify({
            name,
            icon: $("sgrp-icon").value,
            pinned: $("sgrp-pinned").checked,
            visibility_mode: $("sgrp-visibility").value,
            view_mode: $("sgrp-view-mode").value,
            filter: buildCurrentVisualFilter(),
          }),
        });
        $("save-group-modal").classList.add("hidden");
        activeGroupKey = res.group ? res.group.group_key : "";
        activeGroupObj = res.group || null;
        activeContentTypes.clear();
        activeFeatureKeys.clear();
        activeLibraryKey = "";
        activeLibraryName = "";
        await loadSmartGroups();
        renderFeatureFilterChips();
        renderCatalogLibrariesBar(cachedLibraries);
        loadContentTypeChips();
        loadCatalog();
      } catch (err) {
        setStatus("sgrp-msg", err.message, true);
      }
    });
  }

  if ($("cat-view-mode")) {
    $("cat-view-mode").addEventListener("change", () => applyAdaptiveGridViewMode());
  }

  function applyAdaptiveGridViewMode() {
    const grid = $("cat-grid");
    if (!grid) return;
    const sel = $("cat-view-mode") ? $("cat-view-mode").value : "auto";
    let mode = sel;
    if (mode === "auto") {
      if (activeGroupObj && activeGroupObj.view_mode && activeGroupObj.view_mode !== "auto") {
        mode = activeGroupObj.view_mode;
      } else if (
        activeContentTypes.size === 1 &&
        (activeContentTypes.has("clip") || activeContentTypes.has("cn_selfie"))
      ) {
        mode = "shorts_9x16";
      } else if (
        activeContentTypes.size > 0 &&
        Array.from(activeContentTypes).every((x) => ["anime", "western", "comic_3d", "cn"].includes(x))
      ) {
        mode = "landscape_16x9";
      } else {
        mode = "poster_2x3";
      }
    }
    grid.setAttribute("data-view-mode", mode);
  }

  // --- Category-First Onboarding Picker, Creator Hub & Local Perceptual Dedup Workbench ---

  const CAT_HINTS = {
    "": "✨ 混合自动：入库时自动识别全部 8 大内容类型。",
    jav: "🇯🇵 JAV：启用番号归一、多源刮削、竖版人脸裁图与中字自动匹配。",
    fc2: "📹 FC2：按 FC2 番号与卖家识别，横屏比例展示。",
    anime: "🎨 里番：跳过 JAV 刮削，自动识别 OVA/分集并防不同文件夹 01.mp4 撞车。",
    cn: "🎬 国产厂牌：识别麻豆/糖心/91制片厂/星空等编号，跳过 JAV 刮削。",
    cn_selfie: "🔥 国产自拍/网黄：跳过 JAV 刮削，按网黄别名自动归拢、跳过片头抽封面，支持抗重编码视觉去重。",
    western: "🌍 欧美：识别欧美厂牌与 OF 命名，横屏比例展示不误切封面。",
    comic_3d: "🧊 3D/漫剧：识别 3D/MMD/同人漫剧与作者，支持抗重编码视觉去重。",
    clip: "📱 小视频：竖屏直通入库，不进收件箱、不污染长片统计与每日推荐。",
  };

  function selectLibCategoryCard(ctype) {
    const val = String(ctype || "");
    if ($("lib-default-ctype")) $("lib-default-ctype").value = val;
    document.querySelectorAll("#lib-cat-cards .cat-pick-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.ctype === val);
    });
    if ($("lib-cat-hint")) $("lib-cat-hint").textContent = CAT_HINTS[val] || CAT_HINTS[""];
  }

  document.querySelectorAll("#lib-cat-cards .cat-pick-btn").forEach((btn) => {
    btn.addEventListener("click", () => selectLibCategoryCard(btn.dataset.ctype || ""));
  });

  let catalogBrowseMode = "films"; // "films" | "creators"
  let seriesCollapseManual = null; // null=auto (ON for comic_3d/anime), true/false=manual
  let cachedCreatorsList = [];
  let activeCreatorDetailId = 0;

  function isSeriesCollapseActive() {
    if (seriesCollapseManual !== null) return seriesCollapseManual;
    return activeContentTypes.size > 0 && Array.from(activeContentTypes).every((x) => x === "comic_3d" || x === "anime");
  }

  function updateSeriesCollapseBtn() {
    const b = $("btn-cat-series-collapse");
    if (!b) return;
    const on = isSeriesCollapseActive();
    b.classList.toggle("active-coll", on);
    b.textContent = on ? "📚 系列折叠：开" : "📚 系列折叠";
  }

  if ($("btn-cat-series-collapse")) {
    $("btn-cat-series-collapse").addEventListener("click", () => {
      seriesCollapseManual = !isSeriesCollapseActive();
      updateSeriesCollapseBtn();
      loadCatalog();
    });
  }

  let activeCreatorKind = "creators";
  let activeCreatorSort = "count_desc";
  let creatorPage = 1;
  const creatorPageSize = 48;
  let allMergeCandidates = [];
  let cachedCreatorKindCounts = {};

  const CREATOR_SOURCE_LABELS = {
    local_parser: "本地解析",
    auto_extracted: "自动归集",
    pack: "社区词典",
    manual: "手动维护",
    llm_normalized: "AI 归一",
    stashdb: "StashDB",
    fansdb: "FansDB",
    tpdb: "ThePornDB",
    bangumi: "Bangumi",
    dlsite: "DLsite",
    gfriends: "gfriends",
  };

  const CONTENT_TYPE_LABELS = {
    jav: "JAV",
    fc2: "FC2",
    anime: "里番",
    cn: "国产厂牌",
    cn_studio: "国产厂牌",
    cn_selfie: "国产自拍",
    western: "欧美",
    comic_3d: "3D/漫剧",
    clip: "小视频",
  };

  const CREATOR_KIND_FILTERS = [
    { key: "creators", label: "全部创作者" },
    { key: "cn_selfie", label: "🔥 网黄 / 自拍" },
    { key: "western_star", label: "🌍 欧美演员" },
    { key: "cn_studio", label: "🎬 国产厂牌" },
    { key: "comic_creator", label: "🧊 AI漫剧 / 3D" },
    { key: "fc2_seller", label: "📹 FC2 卖家" },
  ];

  const CREATOR_KIND_LABELS = {
    cn_selfie: "网黄 / 自拍",
    twitter_creator: "网黄 / 自拍",
    western_star: "欧美演员",
    western_performer: "欧美演员",
    cn_studio: "国产厂牌",
    comic_creator: "AI漫剧 / 3D",
    "3d_artist": "AI漫剧 / 3D",
    fc2_seller: "FC2 卖家",
  };

  const PLATFORM_LABELS = {
    onlyfans: "OnlyFans",
    twitter: "Twitter",
    fansly: "Fansly",
    fc2: "FC2",
  };

  function _normalizeEditKind(kind) {
    const k = String(kind || "cn_selfie").toLowerCase();
    if (k === "twitter_creator") return "cn_selfie";
    if (k === "western_performer") return "western_star";
    if (k === "3d_artist") return "comic_creator";
    if (["cn_selfie", "western_star", "cn_studio", "comic_creator", "fc2_seller"].includes(k)) return k;
    return "cn_selfie";
  }

  function jumpToCreatorFilms(name) {
    if (!name) return;
    activeGroupKey = "";
    activeGroupObj = null;
    activeLibraryKey = "";
    activeLibraryName = "";
    activeCollectionId = 0;
    activeCollectionName = "";
    activeContentTypes.clear();
    activeFeatureKeys.clear();
    if ($("cat-search")) $("cat-search").value = "";
    activeActorFilter = name;
    catPage = 1;
    renderSmartGroupsBar();
    renderFeatureFilterChips();
    renderCatalogLibrariesBar(cachedLibraries);
    loadContentTypeChips();
    setCatalogBrowseMode("films");
  }

  function _creatorAvatarEl(url, name, cls) {
    const box = document.createElement("div");
    box.className = cls;
    if (url) {
      const img = document.createElement("img");
      img.src = url.startsWith("/") ? `.${url}` : url;
      img.alt = name || "";
      img.loading = "lazy";
      box.appendChild(img);
    } else {
      box.textContent = String(name || "?").trim().slice(0, 1).toUpperCase();
    }
    return box;
  }

  function renderCreatorKindChips() {
    const wrap = $("creator-kinds");
    if (!wrap) return;
    wrap.textContent = "";
    for (const k of CREATOR_KIND_FILTERS) {
      const b = document.createElement("button");
      b.type = "button";
      const hasCounts = Object.keys(cachedCreatorKindCounts).length > 0;
      const cnt = hasCounts ? Number(cachedCreatorKindCounts[k.key] || 0) : null;
      const isAct = activeCreatorKind === k.key;
      b.className = `chip clickable${isAct ? " active-coll" : ""}${!isAct && cnt === 0 ? " chip-muted" : ""}`;
      b.textContent = cnt !== null ? `${k.label} (${cnt})` : k.label;
      b.addEventListener("click", () => {
        activeCreatorKind = k.key;
        creatorPage = 1;
        renderCreatorKindChips();
        loadCreatorsHub();
      });
      wrap.appendChild(b);
    }
  }

  function setCatalogBrowseMode(mode) {
    catalogBrowseMode = mode === "creators" ? "creators" : "films";
    const isCreators = catalogBrowseMode === "creators";
    document.querySelectorAll("#cat-browse-mode .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.bmode === catalogBrowseMode);
    });
    if (isCreators && catBatchMode) setBatchMode(false);
    const filmOnlyIds = [
      "btn-cat-filter-toggle",
      "cat-sort",
      "btn-cat-series-collapse",
      "cat-view-mode",
      "btn-cat-batch-toggle",
      "cat-batch-bar",
      "cat-more-tools",
      "cat-filter-strip",
      "cat-grid",
      "cat-pagination",
    ];
    for (const id of filmOnlyIds) {
      const el = $(id);
      if (!el) continue;
      if (isCreators) {
        el.classList.add("hidden");
      } else if (id !== "cat-batch-bar" && id !== "cat-filter-strip") {
        el.classList.remove("hidden");
      }
    }
    if ($("cat-visual-filters")) {
      $("cat-visual-filters").classList.toggle("hidden", isCreators || catFiltersCollapsed);
    }
    if ($("creator-hub-wrap")) $("creator-hub-wrap").classList.toggle("hidden", !isCreators);
    if ($("cat-search")) {
      $("cat-search").placeholder = isCreators
        ? "搜创作者名、别名或 @账号…"
        : "搜番号、网黄、系列名、演员或标签…";
    }
    if (isCreators) {
      renderCreatorKindChips();
      loadCreatorsHub();
    } else {
      updateFilterToggleBtn();
      loadCatalog();
    }
  }

  document.querySelectorAll("#cat-browse-mode .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setCatalogBrowseMode(btn.dataset.bmode));
  });

  if ($("creator-sort")) {
    $("creator-sort").addEventListener("change", () => {
      activeCreatorSort = $("creator-sort").value || "count_desc";
      creatorPage = 1;
      loadCreatorsHub();
    });
  }

  async function loadCreatorsHub() {
    const grid = $("creator-grid");
    const sugWrap = $("creator-suggestions-wrap");
    const sugCount = $("creator-suggestions-count");
    const sugList = $("creator-suggestions-list");
    const pagWrap = $("creator-pagination");
    if (!grid) return;
    renderCreatorKindChips();
    const q = $("cat-search") ? $("cat-search").value.trim() : "";
    const offset = (creatorPage - 1) * creatorPageSize;
    try {
      const qs = new URLSearchParams({
        creator_kind: activeCreatorKind,
        sort: activeCreatorSort,
        q,
        limit: String(creatorPageSize),
        offset: String(offset),
      });
      const [cRes, sRes] = await Promise.all([
        api(`/creators?${qs.toString()}`),
        api("/creators/suggestions").catch(() => ({ items: [] })),
      ]);

      // Compact dismissible cold-start suggestions
      if (sugWrap && sugList) {
        const sugs = sRes.items || [];
        sugWrap.classList.toggle("hidden", !sugs.length);
        if (sugCount) sugCount.textContent = `${sugs.length} 项`;
        sugList.textContent = "";
        for (const sg of sugs.slice(0, 8)) {
          const card = document.createElement("div");
          card.className = "sug-compact-card";

          const hd = document.createElement("div");
          hd.className = "sug-compact-head";
          const nm = document.createElement("strong");
          nm.textContent = sg.name;
          const cnt = document.createElement("span");
          cnt.className = "safe-pill";
          cnt.textContent = `${sg.count} 部`;
          hd.appendChild(nm);
          hd.appendChild(cnt);

          const sub = document.createElement("div");
          sub.className = "sug-compact-sample";
          sub.title = (sg.sample_titles || []).join(" / ");
          sub.textContent = (sg.sample_titles || []).slice(0, 2).join(" / ");

          const acts = document.createElement("div");
          acts.className = "sug-compact-actions";

          const claimBtn = document.createElement("button");
          claimBtn.type = "button";
          claimBtn.className = "btn-primary avera-cta-primary";
          claimBtn.textContent = "✓ 建卡归拢";
          claimBtn.addEventListener("click", async () => {
            claimBtn.disabled = true;
            try {
              await api("/creators/claim-suggestion", {
                method: "POST",
                body: JSON.stringify({
                  name: sg.name,
                  item_ids: sg.item_ids,
                  aliases: sg.aliases || [],
                  social_handle: sg.social_handle || "",
                  creator_kind: sg.creator_kind || "cn_selfie",
                }),
              });
              setStatus("cr-msg", `✓ 已创建「${sg.name}」并归拢 ${sg.count} 部作品。`, false);
              loadCreatorsHub();
            } catch (err) {
              setStatus("cr-msg", err.message, true);
              claimBtn.disabled = false;
            }
          });

          const dismissBtn = document.createElement("button");
          dismissBtn.type = "button";
          dismissBtn.className = "glass-btn";
          dismissBtn.textContent = "✕ 忽略";
          dismissBtn.addEventListener("click", async () => {
            dismissBtn.disabled = true;
            try {
              await api("/creators/dismiss-suggestion", {
                method: "POST",
                body: JSON.stringify({ token: sg.suggested_key || sg.name }),
              });
              card.remove();
              const left = sugList.children.length;
              if (sugCount) sugCount.textContent = `${left} 项`;
              if (!left) sugWrap.classList.add("hidden");
              setStatus("cr-msg", `已忽略「${sg.name}」，后续不再推荐。`, false);
            } catch (err) {
              setStatus("cr-msg", err.message, true);
              dismissBtn.disabled = false;
            }
          });

          acts.appendChild(claimBtn);
          acts.appendChild(dismissBtn);
          card.appendChild(hd);
          card.appendChild(sub);
          card.appendChild(acts);
          sugList.appendChild(card);
        }
      }

      grid.textContent = "";
      if (cRes.kind_counts) {
        cachedCreatorKindCounts = cRes.kind_counts;
        renderCreatorKindChips();
      }
      const creators = cRes.items || [];
      cachedCreatorsList = creators;
      populateBatchSelectors();
      if (!creators.length) {
        const em = document.createElement("div");
        em.className = "empty-state";
        em.textContent = q || activeCreatorKind !== "creators"
          ? "当前分类下还没有创作者，可切回「全部创作者」或更换关键词。"
          : "暂无非 JAV 创作者档案：点右上角「✨ 自动整理与补全档案」即可自动归集网黄、欧美演员与工作室。";
        grid.appendChild(em);
        if (pagWrap) pagWrap.textContent = "";
        return;
      }

      for (const cr of creators) {
        const card = document.createElement("div");
        card.className = "creator-card";

        const hd = document.createElement("div");
        hd.className = "library-card-head";
        const left = document.createElement("div");
        left.style.cssText = "display:flex;align-items:center;gap:10px;min-width:0;";
        left.appendChild(_creatorAvatarEl(cr.avatar_url, cr.name, "creator-card-av"));

        const titleWrap = document.createElement("div");
        titleWrap.style.cssText = "min-width:0;display:flex;flex-direction:column;gap:2px;";
        const nm = document.createElement("strong");
        nm.style.cssText = "white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
        nm.textContent = cr.name;
        nm.title = `${cr.name}${cr.social_handle ? ` (${cr.social_handle})` : ""}`;
        titleWrap.appendChild(nm);

        const subLine = document.createElement("div");
        subLine.className = "dim";
        subLine.style.fontSize = "11px";
        const kindTxt = CREATOR_KIND_LABELS[cr.creator_kind] || "";
        const platTxt = PLATFORM_LABELS[String(cr.platform || "").toLowerCase()] || "";
        const srcTxt = CREATOR_SOURCE_LABELS[cr.profile_source] || "";
        subLine.textContent = [kindTxt, platTxt, cr.social_handle || "", srcTxt].filter(Boolean).join(" · ");
        titleWrap.appendChild(subLine);

        left.appendChild(titleWrap);
        const pill = document.createElement("span");
        pill.className = "safe-pill";
        const lockTag = (cr.locked_fields || []).length ? " 🔒" : "";
        const dupTag = Number(cr.open_duplicates || 0) > 0 ? ` · 🔁${cr.open_duplicates}重复` : "";
        pill.textContent = `${cr.item_count} 部${dupTag}${lockTag}`;
        hd.appendChild(left);
        hd.appendChild(pill);
        card.appendChild(hd);

        if ((cr.aliases || []).length) {
          const al = document.createElement("div");
          al.className = "dim";
          al.style.cssText = "font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
          al.textContent = `别名：${cr.aliases.join(" / ")}`;
          al.title = cr.aliases.join(" / ");
          card.appendChild(al);
        }

        if ((cr.preview_posters || []).length) {
          const pv = document.createElement("div");
          pv.className = "creator-previews";
          for (const u of cr.preview_posters.slice(0, 4)) {
            const img = document.createElement("img");
            img.src = u.startsWith("/") ? `.${u}` : u;
            img.loading = "lazy";
            pv.appendChild(img);
          }
          card.appendChild(pv);
        }

        const foot = document.createElement("div");
        foot.className = "creator-card-foot";
        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "glass-btn";
        viewBtn.textContent = "🎬 看作品";
        viewBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          jumpToCreatorFilms(cr.name);
        });
        const detHint = document.createElement("span");
        detHint.className = "dim";
        detHint.style.fontSize = "11px";
        detHint.textContent = "管理档案 →";
        foot.appendChild(viewBtn);
        foot.appendChild(detHint);
        card.appendChild(foot);

        card.addEventListener("click", () => openCreatorDetailModal(cr.id));
        grid.appendChild(card);
      }

      renderPagination(pagWrap, {
        page: creatorPage,
        pageSize: creatorPageSize,
        total: Number(cRes.total || creators.length),
        unitLabel: "位创作者",
        onPage: (p) => {
          creatorPage = p;
          loadCreatorsHub();
          const sec = $("tab-catalog");
          if (sec) sec.scrollIntoView({ behavior: "smooth", block: "start" });
        },
      });
    } catch (err) {
      grid.textContent = `加载创作者列表失败：${err.message}`;
    }
  }

  function renderMergeSelectOptions(filterText) {
    const mSel = $("cr-merge-select");
    if (!mSel) return;
    const kw = String(filterText || "").trim().toLowerCase();
    mSel.textContent = "";
    const ph = document.createElement("option");
    ph.value = "";
    ph.textContent = "选择要合并进来的重复档案…";
    mSel.appendChild(ph);
    const list = allMergeCandidates.length ? allMergeCandidates : cachedCreatorsList;
    for (const other of list) {
      if (Number(other.id) === Number(activeCreatorDetailId)) continue;
      const hay = `${other.name || ""} ${(other.aliases || []).join(" ")} ${other.social_handle || ""}`.toLowerCase();
      if (kw && !hay.includes(kw)) continue;
      const opt = document.createElement("option");
      opt.value = String(other.id);
      const als = (other.aliases || []).slice(0, 2).join("/");
      opt.textContent = `${other.name}${als ? ` (${als})` : ""} · ${other.item_count} 部`;
      mSel.appendChild(opt);
    }
  }

  function renderCreatorDetailAvatar(url, name, bustCache) {
    const wrap = $("cr-det-avatar");
    if (!wrap) return;
    wrap.textContent = "";
    if (url) {
      const img = document.createElement("img");
      const base = url.startsWith("/") ? `.${url}` : url;
      img.src = bustCache ? `${base}${base.includes("?") ? "&" : "?"}_t=${Date.now()}` : base;
      img.alt = name || "";
      wrap.appendChild(img);
    } else {
      wrap.textContent = String(name || "?").trim().slice(0, 1).toUpperCase();
    }
  }

  async function openCreatorDetailModal(creatorId, opts = {}) {
    activeCreatorDetailId = Number(creatorId);
    const modal = $("creator-detail-modal");
    if (!modal) return;
    modal.classList.remove("hidden");
    if (!opts.keepNotice && $("cr-det-msg")) $("cr-det-msg").classList.add("hidden");
    if (!opts.keepDrawer && $("cr-edit-drawer")) {
      $("cr-edit-drawer").classList.add("hidden");
      if ($("btn-cr-edit")) $("btn-cr-edit").setAttribute("aria-expanded", "false");
    }
    try {
      const res = await api(`/creators/${creatorId}`);
      const cr = res.creator || {};
      const works = res.works || [];
      $("cr-det-name").textContent = `${cr.name || ""}${cr.social_handle ? ` (${cr.social_handle})` : ""}`;
      const kindLabel = CREATOR_KIND_LABELS[cr.creator_kind] || "";
      const platLabel = PLATFORM_LABELS[String(cr.platform || "").toLowerCase()] || "";
      const srcLabel = CREATOR_SOURCE_LABELS[cr.profile_source] || "自动识别";
      const lockTxt = (cr.locked_fields || []).length ? " · 已锁定" : "";
      $("cr-det-meta").textContent = [`${cr.item_count || works.length} 部作品`, kindLabel, platLabel, srcLabel + lockTxt]
        .filter(Boolean)
        .join(" · ");
      renderCreatorDetailAvatar(cr.avatar_url, cr.name, Boolean(opts.bustAvatar));

      const alWrap = $("cr-det-aliases");
      if (alWrap) {
        alWrap.textContent = "";
        for (const a of cr.aliases || []) {
          const sp = document.createElement("span");
          sp.className = "chip";
          sp.style.cssText = "padding:2px 8px;font-size:11px;";
          sp.textContent = a;
          alWrap.appendChild(sp);
        }
      }

      if ($("cr-edit-name")) $("cr-edit-name").value = cr.name || "";
      if ($("cr-edit-kind")) $("cr-edit-kind").value = _normalizeEditKind(cr.creator_kind);
      if ($("cr-edit-handle")) $("cr-edit-handle").value = cr.social_handle || "";
      if ($("cr-edit-aliases")) $("cr-edit-aliases").value = (cr.aliases || []).join(", ");
      if ($("cr-edit-bio")) $("cr-edit-bio").value = cr.bio || "";
      if ($("cr-merge-search")) $("cr-merge-search").value = "";

      if (!allMergeCandidates.length) {
        api("/creators?creator_kind=creators&limit=200").then((r) => {
          allMergeCandidates = r.items || [];
          renderMergeSelectOptions($("cr-merge-search") ? $("cr-merge-search").value : "");
        }).catch(() => {});
      }
      renderMergeSelectOptions("");

      if ($("cr-works-heading")) {
        $("cr-works-heading").textContent = `全部作品（${works.length}）`;
      }

      const wWrap = $("cr-det-works");
      if (wWrap) {
        wWrap.textContent = "";
        if (!works.length) {
          const em = document.createElement("div");
          em.className = "dim";
          em.style.fontSize = "12px";
          em.textContent = "暂无已关联作品。";
          wWrap.appendChild(em);
        }
        const isAdmin = currentRole === "admin";
        for (const w of works) {
          const card = document.createElement("div");
          card.className = "cr-work-card";

          const thumb = document.createElement("div");
          thumb.className = "cr-work-thumb";
          if (w.poster) {
            const img = document.createElement("img");
            img.src = w.poster.startsWith("/") ? `.${w.poster}` : w.poster;
            img.alt = w.title || "";
            img.loading = "lazy";
            thumb.appendChild(img);
          } else {
            const ph = document.createElement("div");
            ph.className = "cr-work-thumb-ph";
            ph.textContent = w.title || w.number || w.canonical_key;
            thumb.appendChild(ph);
          }
          const ctLbl = CONTENT_TYPE_LABELS[String(w.content_type || "").toLowerCase()] || "";
          if (ctLbl) {
            const cb = document.createElement("span");
            cb.className = "item-ctype-badge";
            cb.textContent = ctLbl;
            thumb.appendChild(cb);
          }
          const durTxt = _formatRuntimeLabel(w.runtime_sec);
          if (durTxt) {
            const db = document.createElement("span");
            db.className = "item-dur-badge";
            db.textContent = durTxt;
            thumb.appendChild(db);
          }
          card.appendChild(thumb);

          const body = document.createElement("div");
          body.className = "cr-work-body";
          const ttl = document.createElement("div");
          ttl.className = "cr-work-title";
          ttl.textContent = w.title || w.number || w.canonical_key;
          ttl.title = ttl.textContent;
          body.appendChild(ttl);

          const foot = document.createElement("div");
          foot.className = "cr-work-foot";
          const metaSp = document.createElement("span");
          metaSp.textContent = [w.release_date ? String(w.release_date).slice(0, 10) : "", w.studio || ""].filter(Boolean).join(" · ") || "点击查看";
          foot.appendChild(metaSp);

          if (isAdmin) {
            const unlinkBtn = document.createElement("button");
            unlinkBtn.type = "button";
            unlinkBtn.className = "cr-work-unlink";
            unlinkBtn.textContent = "✕ 移出";
            unlinkBtn.title = "仅解除与该创作者的关联，不删除视频文件";
            unlinkBtn.addEventListener("click", async (ev) => {
              ev.stopPropagation();
              unlinkBtn.disabled = true;
              try {
                const uRes = await api(`/creators/${creatorId}/works/${w.id}`, { method: "DELETE" });
                card.remove();
                const rem = uRes.remaining_count !== undefined ? uRes.remaining_count : wWrap.children.length;
                if ($("cr-works-heading")) $("cr-works-heading").textContent = `全部作品（${rem}）`;
                $("cr-det-meta").textContent = [`${rem} 部作品`, kindLabel, srcLabel + lockTxt].filter(Boolean).join(" · ");
                showNotice("cr-det-msg", "已将该作品移出此创作者档案（原视频文件未改动）。", false);
                loadCreatorsHub();
              } catch (err) {
                showNotice("cr-det-msg", err.message, true);
                unlinkBtn.disabled = false;
              }
            });
            foot.appendChild(unlinkBtn);
          }
          body.appendChild(foot);
          card.appendChild(body);
          card.addEventListener("click", () => {
            modal.classList.add("hidden");
            openFilmDetail(w.canonical_key);
          });
          wWrap.appendChild(card);
        }
      }
    } catch (err) {
      showNotice("cr-det-msg", err.message, true);
    }
  }

  if ($("btn-cr-edit")) {
    $("btn-cr-edit").addEventListener("click", () => {
      const dr = $("cr-edit-drawer");
      if (!dr) return;
      const nowOpen = dr.classList.toggle("hidden") === false;
      $("btn-cr-edit").setAttribute("aria-expanded", String(nowOpen));
    });
  }
  if ($("cr-merge-search")) {
    $("cr-merge-search").addEventListener("input", () => renderMergeSelectOptions($("cr-merge-search").value));
  }
  if ($("btn-cr-crop")) {
    $("btn-cr-crop").addEventListener("click", async () => {
      if (!activeCreatorDetailId) return;
      const btn = $("btn-cr-crop");
      btn.disabled = true;
      showNotice("cr-det-msg", "正在从本地作品中自动检测人脸并重裁 400×400 头像…", false);
      try {
        const res = await api(`/creators/${activeCreatorDetailId}/crop-avatar`, { method: "POST" });
        showNotice("cr-det-msg", res.ok ? "✓ 人脸头像已重新裁剪并更新。" : (res.message || "未检测到清晰正脸，保留现有头像。"), !res.ok);
        await openCreatorDetailModal(activeCreatorDetailId, { keepNotice: true, bustAvatar: true });
        loadCreatorsHub();
      } catch (err) {
        showNotice("cr-det-msg", err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  if ($("btn-cr-det-close")) {
    $("btn-cr-det-close").addEventListener("click", () => $("creator-detail-modal").classList.add("hidden"));
  }
  if ($("btn-cr-det-filter")) {
    $("btn-cr-det-filter").addEventListener("click", () => {
      const nm = $("cr-edit-name") ? $("cr-edit-name").value.trim() : "";
      $("creator-detail-modal").classList.add("hidden");
      jumpToCreatorFilms(nm);
    });
  }
  if ($("btn-cr-det-dedup")) {
    $("btn-cr-det-dedup").addEventListener("click", async () => {
      if (!activeCreatorDetailId) return;
      const btn = $("btn-cr-det-dedup");
      btn.disabled = true;
      showNotice("cr-det-msg", "正在对该创作者本地视频建立视觉指纹并查重（自动跳过网盘源）…", false);
      try {
        const idxRes = await api("/dedup/index", {
          method: "POST",
          body: JSON.stringify({ creator_id: activeCreatorDetailId, limit: 200 }),
        });
        const scanRes = await api("/dedup/scan", {
          method: "POST",
          body: JSON.stringify({ creator_id: activeCreatorDetailId }),
        });
        const found = Number(scanRes.open_candidates || 0);
        const newFound = Number(scanRes.new_candidates || 0);
        showNotice(
          "cr-det-msg",
          `✓ 视觉查重完成：新提取指纹 ${idxRes.indexed || 0} 部、已比对 ${scanRes.compared_sources || 0} 部、发现待处理重复 ${found} 组（本轮新增 ${newFound} 组）。${found > 0 ? "可切到「洗版与整理」并排对比一键合并。" : "暂未发现重复搬运版本。"}`,
          false
        );
        loadCreatorsHub();
        if (found > 0 && typeof loadDedupCandidates === "function") loadDedupCandidates();
      } catch (err) {
        showNotice("cr-det-msg", err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }
  if ($("btn-cr-dedup-run")) {
    $("btn-cr-dedup-run").addEventListener("click", async () => {
      const btn = $("btn-cr-dedup-run");
      btn.disabled = true;
      setStatus("cr-msg", "正在对本地网黄/自拍/欧美视频建立视觉指纹并扫描重复（网盘严格跳过）…", false);
      try {
        const idxRes = await api("/dedup/index", {
          method: "POST",
          body: JSON.stringify({ limit: 300 }),
        });
        const scanRes = await api("/dedup/scan", {
          method: "POST",
          body: JSON.stringify({}),
        });
        const found = Number(scanRes.open_candidates || 0);
        setStatus(
          "cr-msg",
          `✓ 视觉查重完成：新建指纹 ${idxRes.indexed || 0} 部、比对 ${scanRes.compared_sources || 0} 部、当前待处理重复 ${found} 组${found > 0 ? "（已准备 4 帧对比，正在打开洗版与整理工作台…）" : "。"}`,
          false
        );
        loadCreatorsHub();
        if (found > 0) {
          if (typeof loadDedupCandidates === "function") await loadDedupCandidates();
          switchTab("quality");
        }
      } catch (err) {
        setStatus("cr-msg", err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }
  if ($("btn-cr-det-follow")) {
    $("btn-cr-det-follow").addEventListener("click", async () => {
      const nm = $("cr-edit-name") ? $("cr-edit-name").value.trim() : "";
      if (!nm) return;
      try {
        await api("/radar/follows", { method: "POST", body: JSON.stringify({ actor_key: nm }) });
        showNotice("cr-det-msg", `✓ 已将「${nm}」加入追更雷达，后续自动追踪最新发片！`, false);
      } catch (err) {
        showNotice("cr-det-msg", err.message, true);
      }
    });
  }
  if ($("btn-cr-det-enrich")) {
    $("btn-cr-det-enrich").addEventListener("click", async () => {
      if (!activeCreatorDetailId) return;
      showNotice("cr-det-msg", "正在查询 StashDB / FansDB / ThePornDB 与本地人脸头像…", false);
      try {
        const res = await api(`/creators/${activeCreatorDetailId}/enrich`, { method: "POST" });
        showNotice(
          "cr-det-msg",
          res.matched
            ? `✓ 已从 ${res.provider} 补全资料（已锁定字段保持不变）。`
            : "外部库暂未查到该创作者，已自动尝试从本地视频截取清晰人脸头像。",
          false
        );
        await openCreatorDetailModal(activeCreatorDetailId);
        loadCreatorsHub();
      } catch (err) {
        showNotice("cr-det-msg", err.message, true);
      }
    });
  }
  if ($("btn-cr-edit-save")) {
    $("btn-cr-edit-save").addEventListener("click", async () => {
      if (!activeCreatorDetailId) return;
      const aliases = ($("cr-edit-aliases").value || "").split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      try {
        const res = await api(`/creators/${activeCreatorDetailId}`, {
          method: "PATCH",
          body: JSON.stringify({
            name: $("cr-edit-name").value.trim(),
            creator_kind: $("cr-edit-kind") ? $("cr-edit-kind").value : undefined,
            social_handle: $("cr-edit-handle").value.trim(),
            aliases,
            bio: $("cr-edit-bio").value.trim(),
            retroactive_claim: true,
          }),
        });
        showNotice("cr-det-msg", `✓ 已保存并永久锁定修改（新认领 ${res.claimed_count || 0} 部作品）。`, false);
        await openCreatorDetailModal(activeCreatorDetailId);
        loadCreatorsHub();
      } catch (err) {
        showNotice("cr-det-msg", err.message, true);
      }
    });
  }
  if ($("btn-cr-merge-run")) {
    $("btn-cr-merge-run").addEventListener("click", async () => {
      const mid = Number($("cr-merge-select") ? $("cr-merge-select").value : 0);
      if (!activeCreatorDetailId || !mid) return;
      try {
        const res = await api(`/creators/${activeCreatorDetailId}/merge`, {
          method: "POST",
          body: JSON.stringify({ merge_ids: [mid] }),
        });
        showNotice("cr-det-msg", `✓ 已合并 ${res.merged || 1} 位重复创作者并永久保留全部别名！`, false);
        await openCreatorDetailModal(activeCreatorDetailId);
        loadCreatorsHub();
      } catch (err) {
        showNotice("cr-det-msg", err.message, true);
      }
    });
  }
  if ($("btn-cr-det-dismiss")) {
    $("btn-cr-det-dismiss").addEventListener("click", async () => {
      if (!activeCreatorDetailId) return;
      if (!window.confirm("确定删除该误识别创作者并永久拉黑该词（不会删除任何视频文件）？")) return;
      try {
        await api(`/creators/${activeCreatorDetailId}/dismiss`, { method: "POST" });
        $("creator-detail-modal").classList.add("hidden");
        setStatus("cr-msg", "✓ 已移除并永久屏蔽该噪声词，后续扫盘绝不再出现。", false);
        loadCreatorsHub();
      } catch (err) {
        showNotice("cr-det-msg", err.message, true);
      }
    });
  }
  if ($("btn-cr-auto-bootstrap")) {
    $("btn-cr-auto-bootstrap").addEventListener("click", async () => {
      const btn = $("btn-cr-auto-bootstrap");
      btn.disabled = true;
      setStatus("cr-msg", "正在自动归集创作者、联网补全开放元数据并截取本地人脸头像…", false);
      try {
        const res = await api("/creators/auto-bootstrap", { method: "POST", body: JSON.stringify({}) });
        setStatus(
          "cr-msg",
          `✓ 自动整理完成：补全作品 ${res.enriched_items || 0} 部 · 自动建卡 ${res.auto_created_creators || 0} 位 · AI 合并 ${res.llm_merged || 0} · 生成人脸头像 ${res.avatars_extracted || 0} 张！`,
          false
        );
        loadCreatorsHub();
      } catch (err) {
        setStatus("cr-msg", err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  if ($("btn-cr-create")) {
    $("btn-cr-create").addEventListener("click", async () => {
      const name = $("cr-new-name").value.trim();
      const aliases = ($("cr-new-aliases").value || "").split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      const kind = $("cr-new-kind").value;
      if (!name) {
        setStatus("cr-msg", "请填写创作者名称（如 XYHH）。", true);
        return;
      }
      try {
        const res = await api("/creators", {
          method: "POST",
          body: JSON.stringify({ name, aliases, creator_kind: kind, retroactive_claim: true }),
        });
        $("cr-new-name").value = "";
        $("cr-new-aliases").value = "";
        setStatus("cr-msg", `✓ 已创建「${res.name}」，自动认领现有影片 ${res.claimed_count || 0} 部！`, false);
        loadCreatorsHub();
      } catch (err) {
        setStatus("cr-msg", err.message, true);
      }
    });
  }

  async function loadDedupCandidates() {
    const wrap = $("dedup-cand-list");
    if (!wrap) return;
    try {
      const res = await api("/dedup/candidates?status=open");
      const items = res.items || [];
      wrap.textContent = "";
      if (!items.length) {
        const em = document.createElement("div");
        em.className = "dim";
        em.style.fontSize = "12px";
        em.textContent = "暂无待确认的视觉重复候选。点右上角「🔍 扫描视觉指纹并查重」即可对本地国产自拍/里番/小视频做抗重编码查重。";
        wrap.appendChild(em);
        return;
      }
      for (const c of items) {
        const card = document.createElement("div");
        card.className = "dedup-pair-card";
        const hd = document.createElement("div");
        hd.className = "library-card-head";
        const badge = document.createElement("strong");
        badge.textContent = `${c.match_label} · 视觉相似度 ${c.confidence}%`;
        const rec = document.createElement("span");
        rec.className = "safe-pill";
        rec.textContent = `⭐ 推荐保留 ${c.recommended_keep === "a" ? "版本 A" : "版本 B"}`;
        hd.appendChild(badge);
        hd.appendChild(rec);
        card.appendChild(hd);

        const sides = document.createElement("div");
        sides.className = "dedup-sides";
        for (const [label, sideKey, sideObj] of [["版本 A", "a", c.side_a], ["版本 B", "b", c.side_b]]) {
          const sb = document.createElement("div");
          sb.className = `dedup-side-box${c.recommended_keep === sideKey ? " recommended" : ""}`;
          const st = document.createElement("strong");
          st.textContent = `${label}：${sideObj.file_name || sideObj.title || ""}`;
          const sm = document.createElement("div");
          sm.className = "dim";
          sm.style.fontSize = "12px";
          sm.textContent = `${sideObj.quality_label || ""} · 时长 ${sideObj.duration_sec || 0}s · ${fmtSize(sideObj.file_size || 0)}`;
          sb.appendChild(st);
          sb.appendChild(sm);
          if ((sideObj.preview_frames || []).length) {
            const fr = document.createElement("div");
            fr.className = "dedup-frames";
            for (const u of sideObj.preview_frames.slice(0, 4)) {
              const img = document.createElement("img");
              img.src = u.startsWith("/") ? `.${u}` : u;
              img.loading = "lazy";
              fr.appendChild(img);
            }
            sb.appendChild(fr);
          }
          sides.appendChild(sb);
        }
        card.appendChild(sides);

        const acts = document.createElement("div");
        acts.className = "row-actions tight";
        acts.style.marginTop = "2px";
        const keepA = document.createElement("button");
        keepA.className = c.recommended_keep === "a" ? "btn-primary avera-cta-primary" : "glass-btn";
        keepA.textContent = "保留 A 并合并多版本";
        keepA.addEventListener("click", async () => {
          await api(`/dedup/candidates/${c.id}/resolve`, {
            method: "POST",
            body: JSON.stringify({ action: "merge_fold", keep_side: "a" }),
          });
          showNotice("dedup-msg", "✓ 已将版本 B 折叠合并到版本 A 名下（收藏与记录无损合并）。", false);
          loadDedupCandidates();
        });
        const keepB = document.createElement("button");
        keepB.className = c.recommended_keep === "b" ? "btn-primary avera-cta-primary" : "glass-btn";
        keepB.textContent = "保留 B 并合并多版本";
        keepB.addEventListener("click", async () => {
          await api(`/dedup/candidates/${c.id}/resolve`, {
            method: "POST",
            body: JSON.stringify({ action: "merge_fold", keep_side: "b" }),
          });
          showNotice("dedup-msg", "✓ 已将版本 A 折叠合并到版本 B 名下（收藏与记录无损合并）。", false);
          loadDedupCandidates();
        });
        const dism = document.createElement("button");
        dism.className = "glass-btn";
        dism.textContent = "不是同一段（不再提示）";
        dism.addEventListener("click", async () => {
          await api(`/dedup/candidates/${c.id}/resolve`, {
            method: "POST",
            body: JSON.stringify({ action: "dismiss" }),
          });
          loadDedupCandidates();
        });
        acts.appendChild(keepA);
        acts.appendChild(keepB);
        acts.appendChild(dism);
        card.appendChild(acts);
        wrap.appendChild(card);
      }
    } catch {}
  }

  if ($("btn-dedup-run")) {
    $("btn-dedup-run").addEventListener("click", async () => {
      const btn = $("btn-dedup-run");
      btn.disabled = true;
      showNotice("dedup-msg", "正在为本地国产自拍/里番/小视频计算视觉指纹并查重（网盘自动跳过）…", false);
      try {
        const idx = await api("/dedup/index", { method: "POST", body: JSON.stringify({ limit: 100 }) });
        const scn = await api("/dedup/scan", { method: "POST", body: JSON.stringify({}) });
        showNotice(
          "dedup-msg",
          `✓ 查重完成：新算视觉指纹 ${idx.indexed || 0} 部（跳过网盘 ${idx.skipped_cloud || 0} 部 · 复用已有 ${idx.skipped_existing || 0} 部），当前待确认重复 ${scn.open_candidates || 0} 组。`,
          false
        );
        await loadDedupCandidates();
      } catch (err) {
        showNotice("dedup-msg", `查重失败：${err.message}`, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  if ($("btn-reclassify-all")) {
    $("btn-reclassify-all").addEventListener("click", async () => {
      const btn = $("btn-reclassify-all");
      btn.disabled = true;
      setStatus("lib-msg", "正在按内容特征与目录自动归类全部存量影片（约 2 秒）…", false);
      try {
        const res = await api("/catalog/reclassify-auto", { method: "POST" });
        const summary = Object.entries(res.by_content_type || {})
          .map(([k, v]) => `${k}:${v}`)
          .join(" · ");
        setStatus("lib-msg", `✓ 已自动归类 ${res.updated_items || 0} 部影片（${summary}），并刷新全部分组。`, false);
        loadContentTypeChips();
        loadSmartGroups();
        loadCatalog();
      } catch (err) {
        setStatus("lib-msg", err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  async function loadCollections() {
    const bar = $("cat-collections-bar");
    if (!bar) return;
    try {
      const res = await api("/collections");
      const items = res.items || [];
      cachedCollections = items;
      populateBatchSelectors();
      bar.textContent = "";

      const allChip = document.createElement("button");
      allChip.type = "button";
      allChip.className = `chip clickable${activeCollectionId === 0 ? " active-coll" : ""}`;
      allChip.textContent = "全部作品档案";
      allChip.addEventListener("click", () => {
        activeCollectionId = 0;
        activeCollectionName = "";
        catPage = 1;
        loadCollections();
        loadCatalog();
      });
      bar.appendChild(allChip);

      for (const c of items) {
        const cid = Number(c.id || 0);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `chip clickable${activeCollectionId === cid ? " active-coll" : ""}`;
        btn.textContent = `${c.name}（${c.count || 0}）`;
        btn.addEventListener("click", () => {
          activeCollectionId = cid;
          activeCollectionName = c.name || "";
          catPage = 1;
          loadCollections();
          loadCatalog();
        });
        bar.appendChild(btn);
      }
    } catch {}
  }

  const btnCollCreate = $("btn-coll-create");
  if (btnCollCreate) {
    btnCollCreate.addEventListener("click", async () => {
      const inp = $("coll-new-name");
      const name = inp ? inp.value.trim() : "";
      if (!name) return;
      try {
        await api("/collections", { method: "POST", body: JSON.stringify({ name }) });
        if (inp) inp.value = "";
        await loadCollections();
      } catch (err) {
        showNotice("live-scrape-msg", `新建片单失败：${err.message}`, true);
      }
    });
  }

  const btnCatGotoVlib = $("btn-cat-goto-vlib");
  if (btnCatGotoVlib) {
    btnCatGotoVlib.addEventListener("click", () => {
      switchTab("libraries");
      openVirtualLibEditor(null);
    });
  }
  const btnCatGotoLibs = $("btn-cat-goto-libs");
  if (btnCatGotoLibs) btnCatGotoLibs.addEventListener("click", () => switchTab("libraries"));
  const btnCatRefresh = $("btn-cat-refresh");
  if (btnCatRefresh) {
    btnCatRefresh.addEventListener("click", () => {
      loadLibraries();
      loadCollections();
      loadCatalog();
    });
  }

  async function loadCatalog() {
    const seq = ++catLoadSeq;
    const grid = $("cat-grid");
    const pagWrap = $("cat-pagination");
    const qs = new URLSearchParams();
    qs.set("limit", String(catPageSize));
    qs.set("offset", String((catPage - 1) * catPageSize));
    qs.set("sort", catSort || "recent");
    const qRaw = $("cat-search") ? $("cat-search").value.trim() : "";
    if (qRaw) qs.set("q", qRaw);
    if (activeGroupKey) {
      qs.set("group_key", activeGroupKey);
    } else {
      if (activeActorFilter) qs.set("actor", activeActorFilter);
      if (activeCollectionId > 0) qs.set("collection_id", String(activeCollectionId));
      if (activeLibraryKey) qs.set("library_key", activeLibraryKey);
      if (activeContentTypes.size > 0) qs.set("content_types", Array.from(activeContentTypes).join(","));
      const flt = buildCurrentVisualFilter();
      if (flt.marks && flt.marks.length) qs.set("marks", flt.marks.join(","));
      if (flt.mosaics && flt.mosaics.length) qs.set("mosaic", flt.mosaics.join(","));
      if (flt.state) qs.set("state", flt.state);
      if (flt.duration_bucket) qs.set("duration_bucket", flt.duration_bucket);
      if (flt.has_metadata === false) qs.set("has_metadata", "0");
    }

    if (isSeriesCollapseActive()) qs.set("series_collapse", "1");
    updateSeriesCollapseBtn();
    updateFilterToggleBtn();
    applyAdaptiveGridViewMode();

    const saveBar = $("vf-save-bar");
    if (saveBar) saveBar.classList.toggle("hidden", Boolean(activeGroupKey) || !hasAnyVisualFilter());

    const fStrip = $("cat-filter-strip");
    fStrip.textContent = "";
    const hasFilter = Boolean(activeActorFilter || activeCollectionId > 0 || activeGroupKey);
    fStrip.classList.toggle("hidden", !hasFilter || catalogBrowseMode === "creators");
    if (activeGroupKey && activeGroupObj) {
      const chG = document.createElement("span");
      chG.className = "chip clickable active-coll";
      chG.textContent = `当前分组：${activeGroupObj.icon || "📁"} ${activeGroupObj.name}  ✕`;
      chG.addEventListener("click", () => {
        activeGroupKey = "";
        activeGroupObj = null;
        catPage = 1;
        renderSmartGroupsBar();
        loadCatalog();
      });
      fStrip.appendChild(chG);
    }
    if (activeActorFilter) {
      const ch = document.createElement("span");
      ch.className = "chip clickable";
      ch.textContent = `当前筛选创作者/演员：${activeActorFilter}  ✕`;
      ch.addEventListener("click", () => {
        activeActorFilter = "";
        catPage = 1;
        loadCatalog();
      });
      fStrip.appendChild(ch);
    }
    if (activeCollectionId > 0) {
      const ch2 = document.createElement("span");
      ch2.className = "chip clickable";
      ch2.textContent = `当前片单：${activeCollectionName || `#${activeCollectionId}`}  ✕`;
      ch2.addEventListener("click", () => {
        activeCollectionId = 0;
        activeCollectionName = "";
        catPage = 1;
        loadCollections();
        loadCatalog();
      });
      fStrip.appendChild(ch2);
    }
    try {
      const res = await api(`/catalog/items?${qs.toString()}`);
      if (seq !== catLoadSeq) return;
      const total = Number(res.total || 0);
      if ($("vf-match-summary")) {
        $("vf-match-summary").textContent = `当前匹配 ${total} 部`;
      }
      grid.textContent = "";
      lastCatalogItems = res.items || [];
      renderTitleTemplateEditor();
      for (const it of lastCatalogItems) {
        grid.appendChild(renderFilmCard(it));
      }
      if (!lastCatalogItems.length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        empty.textContent = activeGroupKey
          ? "这个分组里暂时还没有匹配的影片。"
          : qRaw || hasAnyVisualFilter()
            ? "没有找到匹配影片，换个筛选条件试试。"
            : "片库暂时是空的：切到「接入」挂载目录，或切到「搬家」一键导入。";
        grid.appendChild(empty);
      }
      renderPagination(pagWrap, {
        page: catPage,
        pageSize: catPageSize,
        total,
        unitLabel: "部",
        onPage: (p) => {
          catPage = p;
          loadCatalog();
          const sec = $("tab-catalog");
          if (sec) sec.scrollIntoView({ behavior: "smooth", block: "start" });
        },
        onPageSize: (sz) => {
          catPageSize = sz;
          catPage = 1;
          loadCatalog();
        },
      });
    } catch (err) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = `加载片库失败：${err.message}`;
      grid.appendChild(empty);
      if (pagWrap) pagWrap.textContent = "";
    }
  }

  if ($("btn-cat-filter-toggle")) {
    $("btn-cat-filter-toggle").addEventListener("click", () => {
      catFiltersCollapsed = !catFiltersCollapsed;
      updateFilterToggleBtn();
    });
  }
  if ($("cat-sort")) {
    $("cat-sort").addEventListener("change", () => {
      catSort = $("cat-sort").value || "recent";
      catPage = 1;
      loadCatalog();
    });
  }
  if ($("btn-cat-batch-toggle")) {
    $("btn-cat-batch-toggle").addEventListener("click", () => setBatchMode(!catBatchMode));
  }
  if ($("cat-batch-done")) {
    $("cat-batch-done").addEventListener("click", () => setBatchMode(false));
  }
  if ($("cat-select-page")) {
    $("cat-select-page").addEventListener("click", () => {
      for (const it of lastCatalogItems) selectedBatchIds.add(Number(it.id));
      updateBatchBarCount();
      const grid = $("cat-grid");
      if (grid) {
        grid.textContent = "";
        for (const it of lastCatalogItems) grid.appendChild(renderFilmCard(it));
      }
    });
  }
  if ($("cat-clear-selection")) {
    $("cat-clear-selection").addEventListener("click", () => {
      selectedBatchIds.clear();
      updateBatchBarCount();
      const grid = $("cat-grid");
      if (grid) {
        grid.textContent = "";
        for (const it of lastCatalogItems) grid.appendChild(renderFilmCard(it));
      }
    });
  }
  document.querySelectorAll("#cat-batch-bar button[data-action]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const ids = Array.from(selectedBatchIds);
      if (!ids.length) {
        setStatus("cat-batch-msg", "请先勾选至少 1 部影片。", true);
        return;
      }
      const action = btn.dataset.action;
      const body = { item_ids: ids, action };
      if (action === "assign_creator") {
        const name = $("batch-creator") ? $("batch-creator").value.trim() : "";
        if (!name) {
          setStatus("cat-batch-msg", "请输入或选择创作者名称。", true);
          return;
        }
        const match = (cachedCreatorsList || []).find((c) => String(c.name || "").toLowerCase() === name.toLowerCase());
        if (match) body.creator_id = Number(match.id);
        body.creator_name = name;
      } else if (action === "set_content_type") {
        body.content_type = $("batch-type") ? $("batch-type").value : "";
      } else if (action === "pin_to_group") {
        body.group_key = $("batch-group") ? $("batch-group").value : "";
        if (!body.group_key) {
          setStatus("cat-batch-msg", "请先保存至少一个分组。", true);
          return;
        }
      } else if (action === "add_to_collection") {
        body.collection_id = Number($("batch-collection") ? $("batch-collection").value : 0);
        if (!body.collection_id) {
          setStatus("cat-batch-msg", "请先在「更多工具」里新建一个片单。", true);
          return;
        }
      }
      btn.disabled = true;
      try {
        const res = await api("/catalog/items/batch", { method: "POST", body: JSON.stringify(body) });
        setStatus("cat-batch-msg", `✓ 批量操作完成（处理 ${res.affected || 0} 部）。`, false);
        selectedBatchIds.clear();
        updateBatchBarCount();
        await Promise.all([loadCatalog(), loadContentTypeChips(), loadCollections(), loadSmartGroups()]);
      } catch (err) {
        setStatus("cat-batch-msg", err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  });

  $("btn-lib-add").addEventListener("click", async () => {
    const name = $("lib-name").value.trim();
    const root = $("lib-root").value.trim();
    const meta = PROVIDER_META[selectedProvider] || PROVIDER_META.local;
    const apiKey = $("lib-apikey").value.trim();
    const username = $("lib-username").value.trim();
    const syncMode = $("lib-emby-sync-mode") ? $("lib-emby-sync-mode").value : "full";
    const onlyJav = $("lib-emby-jav-only") ? $("lib-emby-jav-only").checked : true;
    const pickedViews = getSelectedEmbyViewIds($("lib-emby-views-wrap"));
    if (!name || !root) {
      setStatus("lib-msg", "请填写媒体库名称与路径/服务地址。", true);
      return;
    }
    if (!editingLibraryKey && meta.needsEmby && !apiKey) {
      setStatus("lib-msg", "添加 Emby / Jellyfin 媒体库需要填写 API 密钥。", true);
      return;
    }
    const showAsMedia = $("lib-show-as-media") ? $("lib-show-as-media").checked : true;
    const defaultCtype = $("lib-default-ctype") ? $("lib-default-ctype").value : "";
    const config = meta.needsEmby
      ? {
          base_url: root,
          ...(apiKey ? { api_key: apiKey } : {}),
          username,
          sync_mode: syncMode,
          only_jav_pattern: onlyJav,
          show_as_media_library: showAsMedia,
          ...(defaultCtype ? { default_content_type: defaultCtype } : {}),
          ...(pickedViews.length ? { selected_view_ids: pickedViews } : {}),
        }
      : {
          show_as_media_library: showAsMedia,
          default_content_type: defaultCtype,
        };
    try {
      if (editingLibraryKey) {
        await api(`/libraries/${encodeURIComponent(editingLibraryKey)}`, {
          method: "PUT",
          body: JSON.stringify({
            name,
            root_path: root,
            config,
          }),
        });
        setStatus("lib-msg", `✓ 已更新媒体库「${name}」配置。`, false);
        editingLibraryKey = "";
      } else {
        const slug = `${selectedProvider}-${Date.now().toString(36)}`;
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
        setStatus("lib-msg", `✓ 已添加只读媒体库「${name}」，点击卡片上的扫描按钮即可入库。`, false);
      }
      $("lib-admin-box").classList.add("hidden");
      $("lib-name").value = "";
      $("lib-root").value = "";
      $("lib-apikey").value = "";
      $("lib-username").value = "";
      await loadLibraries();
    } catch (err) {
      setStatus("lib-msg", err.message, true);
    }
  });

  $("btn-lib-refresh").addEventListener("click", () => {
    if (catalogBrowseMode === "creators") loadCreatorsHub();
    else loadCatalog();
  });
  $("btn-cat-search").addEventListener("click", () => {
    if (catalogBrowseMode === "creators") {
      creatorPage = 1;
      loadCreatorsHub();
    } else {
      catPage = 1;
      loadCatalog();
    }
  });
  if ($("cat-search")) {
    $("cat-search").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        if (catalogBrowseMode === "creators") {
          creatorPage = 1;
          loadCreatorsHub();
        } else {
          catPage = 1;
          loadCatalog();
        }
      }
    });
  }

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

  if ($("btn-pm-auto")) {
    $("btn-pm-auto").addEventListener("click", async () => {
      setStatus("pm-msg", "正在扫描已挂载目录并抽检影片样本…", false);
      try {
        const res = await api("/path-mappings/auto-detect", {
          method: "POST",
          body: JSON.stringify({ apply: true }),
        });
        const cnt = (res.suggestions || []).length;
        if (cnt > 0) {
          const remapped = (res.applied && res.applied.remapped_sources) || 0;
          setStatus("pm-msg", `✓ 已自动找回并接通 ${cnt} 个片库路径（刷新 ${remapped} 条片源），可立即播放。`, false);
          loadPathMappings();
          loadLibraries();
        } else {
          const unm = (res.libraries || []).filter((x) => x.status === "unmounted").length;
          setStatus(
            "pm-msg",
            unm === 0
              ? "✓ 当前所有片库路径均已直通，无需额外映射。"
              : `未在默认挂载根目录下发现 ${unm} 个离线片库，请确认影片盘已挂载到容器内。`,
            unm > 0
          );
        }
      } catch (err) {
        setStatus("pm-msg", `自动探测失败：${err.message}`, true);
      }
    });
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

  // --- Tab 4: Real Backup List + Download/Upload Restore + Rollback + 4-Block Storage & Lossless Slimmer ---

  function formatStorageMb(mb) {
    const val = Math.max(0, Number(mb || 0));
    if (val >= 1024) return `${(val / 1024).toFixed(2)} GB`;
    if (val >= 10) return `${val.toFixed(1)} MB`;
    return `${val.toFixed(2)} MB`;
  }

  let slimPollTimer = null;

  function renderSlimProgress(prog) {
    const box = $("slim-progress-box");
    const fill = $("slim-progress-fill");
    const lbl = $("slim-progress-label");
    const meta = $("slim-progress-meta");
    const det = $("slim-progress-detail");
    const bStart = $("btn-slim-start");
    const bCancel = $("btn-slim-cancel");
    if (!box || !prog) return;
    if (prog.status === "idle" && !prog.running) {
      box.classList.add("hidden");
      if (bStart) bStart.disabled = false;
      if (bCancel) bCancel.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const pct = Math.max(0, Math.min(100, Number(prog.percent || 0)));
    if (fill) fill.style.width = `${pct}%`;
    if (lbl) lbl.textContent = prog.phase_label || "正在瘦身…";
    if (meta) meta.textContent = `${pct}% · 已耗时 ${formatDurationShort(prog.elapsed_sec)}`;
    if (det) det.textContent = prog.detail || "";
    if (bStart) {
      bStart.disabled = Boolean(prog.running);
      bStart.textContent = prog.status === "cancelled" || prog.status === "interrupted" ? "继续无损瘦身" : "开始无损瘦身";
    }
    if (bCancel) bCancel.classList.toggle("hidden", !prog.running);
  }

  function startSlimPolling() {
    if (slimPollTimer) clearInterval(slimPollTimer);
    const tick = async () => {
      try {
        const res = await api("/storage/slim/progress");
        const prog = res && res.progress;
        if (!prog) return;
        renderSlimProgress(prog);
        if (!prog.running) {
          clearInterval(slimPollTimer);
          slimPollTimer = null;
          if (prog.status === "completed") {
            showNotice("hk-msg", `✓ ${prog.detail || "无损瘦身已完成！"}`, false);
            loadStorageReport();
          } else if (prog.status === "failed") {
            showNotice("hk-msg", `无损瘦身出错：${prog.error || "未知错误"}`, true);
          }
        }
      } catch {}
    };
    tick();
    slimPollTimer = setInterval(tick, 600);
  }

  async function restoreSlimProgressOnLoad() {
    try {
      const res = await api("/storage/slim/progress");
      const prog = res && res.progress;
      if (!prog || prog.status === "idle") return;
      renderSlimProgress(prog);
      if (prog.running) startSlimPolling();
    } catch {}
  }

  function renderStorageReport(rep) {
    const sumEl = $("storage-summary");
    const listEl = $("storage-kinds-list");
    const estPill = $("slim-est-pill");
    if (!sumEl || !listEl || !rep) return;

    const groups = rep.groups || [];
    const mediaGrp = groups.find((g) => g.key === "media_art");
    const tempGrp = groups.find((g) => g.key === "temp_cache");
    const estSave = Number(rep.est_slim_save_mb || 0);
    if (estPill) {
      estPill.textContent = estSave >= 20 ? `预计可无损省出约 ${formatStorageMb(estSave)}` : "当前图库空间已很精简";
    }

    renderStatCards(sumEl, [
      { label: "AVera 总占用", value: formatStorageMb(rep.total_mb) },
      { label: "封面与剧照库", value: formatStorageMb(mediaGrp ? mediaGrp.used_mb : 0) },
      { label: "可清临时缓存", value: formatStorageMb(tempGrp ? tempGrp.used_mb : 0) },
      { label: "当前磁盘剩余", value: formatStorageMb(rep.free_mb) },
    ]);

    listEl.textContent = "";
    for (const g of groups) {
      const card = document.createElement("div");
      card.className = "storage-kind-card";

      const head = document.createElement("div");
      head.className = "storage-kind-head";

      const titleWrap = document.createElement("div");
      titleWrap.className = "storage-kind-title";
      const nm = document.createElement("strong");
      nm.textContent = `${g.icon || ""} ${g.label}`;
      const sz = document.createElement("span");
      sz.className = "storage-kind-size";
      sz.textContent = `${formatStorageMb(g.used_mb)} · ${(g.files || 0).toLocaleString()} 份`;
      const pill = document.createElement("span");
      pill.className = "safe-pill";
      pill.textContent =
        g.risk_level === "safe"
          ? "🟢 随时可清（无损）"
          : g.risk_level === "low"
            ? "🟡 按需清理"
            : "🔒 永久受保护";
      titleWrap.appendChild(nm);
      titleWrap.appendChild(sz);
      titleWrap.appendChild(pill);
      head.appendChild(titleWrap);

      if (g.action === "clean_temp" || g.action === "clean_backup") {
        const cleanKey = g.action === "clean_temp" ? "temp_cache" : "backup";
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "glass-btn";
        btn.textContent = g.action_label || "清理";
        btn.disabled = Number(g.files || 0) === 0;
        btn.addEventListener("click", async () => {
          const ok = window.confirm(
            `确认清理「${g.label}」（当前占用 ${formatStorageMb(g.used_mb)}）？\n\n${g.consequence}`
          );
          if (!ok) return;
          btn.disabled = true;
          showNotice("hk-msg", `正在清理「${g.label}」…`, false);
          try {
            const res = await api("/storage/clean", {
              method: "POST",
              body: JSON.stringify({ key: cleanKey }),
            });
            showNotice(
              "hk-msg",
              `✓ 清理完成：已移除 ${(res.removed || 0).toLocaleString()} 份文件，释放 ${formatStorageMb(res.freed_mb)}。`,
              false
            );
            if (res.report) renderStorageReport(res.report);
          } catch (err) {
            showNotice("hk-msg", `清理失败：${err.message}`, true);
          } finally {
            btn.disabled = false;
          }
        });
        head.appendChild(btn);
      }
      card.appendChild(head);

      const descEl = document.createElement("div");
      descEl.className = "storage-kind-meta";
      descEl.textContent = g.desc || "";
      card.appendChild(descEl);

      const cons = document.createElement("div");
      cons.className = "storage-kind-consequence";
      cons.textContent = `说明：${g.consequence || ""}`;
      card.appendChild(cons);

      // Secondary drill-down view for curious / power users (hidden by default to keep top level ultra-clean!)
      const subs = g.sub_items || [];
      if (subs.length > 0) {
        const det = document.createElement("details");
        det.className = "adv-box";
        det.style.marginTop = "6px";
        const sm = document.createElement("summary");
        sm.textContent = `查看细项分布（共 ${subs.length} 项）`;
        det.appendChild(sm);
        const subWrap = document.createElement("div");
        subWrap.className = "storage-sub-list";
        for (const sub of subs) {
          const row = document.createElement("div");
          row.className = "storage-sub-row";
          const info = document.createElement("div");
          const sTitle = document.createElement("strong");
          sTitle.textContent = `${sub.label || sub.key}（${formatStorageMb(sub.used_mb)} · ${(sub.files || 0).toLocaleString()} 份）`;
          const sOrig = document.createElement("div");
          sOrig.className = "dim";
          sOrig.textContent = `${sub.origin || sub.desc || ""}`;
          info.appendChild(sTitle);
          info.appendChild(sOrig);
          row.appendChild(info);

          if (sub.cleanable && g.key === "temp_cache") {
            const sb = document.createElement("button");
            sb.type = "button";
            sb.className = "glass-btn";
            sb.textContent = sub.clean_label || "单独清理";
            sb.disabled = Number(sub.files || 0) === 0;
            sb.addEventListener("click", async () => {
              const ok = window.confirm(
                `确认单独清理「${sub.label}」（${formatStorageMb(sub.used_mb)}）？\n\n${sub.clean_consequence || sub.desc}`
              );
              if (!ok) return;
              sb.disabled = true;
              try {
                const res = await api("/storage/clean", {
                  method: "POST",
                  body: JSON.stringify({ key: sub.key }),
                });
                showNotice(
                  "hk-msg",
                  `✓ 已单独清理「${sub.label}」：移除 ${(res.removed || 0).toLocaleString()} 份，释放 ${formatStorageMb(res.freed_mb)}。`,
                  false
                );
                if (res.report) renderStorageReport(res.report);
              } catch (err) {
                showNotice("hk-msg", `清理失败：${err.message}`, true);
              } finally {
                sb.disabled = false;
              }
            });
            row.appendChild(sb);
          }
          subWrap.appendChild(row);
        }
        det.appendChild(subWrap);
        card.appendChild(det);
      }

      listEl.appendChild(card);
    }
  }

  async function loadStorageReport() {
    try {
      const rep = await api("/storage");
      renderStorageReport(rep);
    } catch {}
    restoreSlimProgressOnLoad();
  }

  const btnSlimStart = $("btn-slim-start");
  if (btnSlimStart) {
    btnSlimStart.addEventListener("click", async () => {
      const ok = window.confirm(
        "开始「一键无损瘦身」？\n\n• 会保留全部影片海报、横图与每一部片的全部唯一剧照（不限量）\n• 只清理无人引用的历史孤图与多站重复副本，并将旧 JPEG 原地转为高清 WebP\n• 后台持续运行，刷新页面不中断，不影响剧照向量化与离线秒开"
      );
      if (!ok) return;
      btnSlimStart.disabled = true;
      showNotice("hk-msg", "", false);
      try {
        const res = await api("/storage/slim/start", { method: "POST" });
        if (res && res.progress) renderSlimProgress(res.progress);
        startSlimPolling();
      } catch (err) {
        btnSlimStart.disabled = false;
        showNotice("hk-msg", `启动瘦身失败：${err.message}`, true);
      }
    });
  }

  const btnSlimCancel = $("btn-slim-cancel");
  if (btnSlimCancel) {
    btnSlimCancel.addEventListener("click", async () => {
      btnSlimCancel.disabled = true;
      try {
        await api("/storage/slim/cancel", { method: "POST" });
      } finally {
        btnSlimCancel.disabled = false;
      }
    });
  }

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
    loadStorageReport();
  }

  const btnStorageRefresh = $("btn-storage-refresh");
  if (btnStorageRefresh) {
    btnStorageRefresh.addEventListener("click", async () => {
      btnStorageRefresh.disabled = true;
      try {
        await loadStorageReport();
      } finally {
        btnStorageRefresh.disabled = false;
      }
    });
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
          ...parsed,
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
    showNotice("hk-msg", "正在执行例行维护清理…", false);
    try {
      const res = await api("/housekeeping/run", { method: "POST" });
      const th = res.thumbs || {};
      const freedKb = ((th.freed_bytes || 0) / 1024).toFixed(1);
      showNotice(
        "hk-msg",
        `✓ 例行维护完成：清除旧版缩略图 ${th.stale_versions_purged || 0} 张、超限缓存 ${th.evicted_files || 0} 张（释放 ${freedKb} KB），数据库空间已整理。`,
        false
      );
      loadStorageReport();
    } catch (err) {
      showNotice("hk-msg", `清理失败：${err.message}`, true);
    }
  });

  // --- Tab 5: Scraper Health, Triage Inbox & Hot-Reload Rules (M2) ---

  async function loadScraperPanel() {
    try {
      const [hRes, tRes, cRes, aRes] = await Promise.all([
        api("/scraper/sources/health"),
        api("/triage/inbox?status=open"),
        api("/triage/clusters").catch(() => ({ clusters: [] })),
        api("/scraper/affixes"),
      ]);
      $("rule-pack-pill").textContent = `规则包 v${hRes.rule_pack_version || "内置"}`;
      loadMetadataProvidersAndPacks();

      // Render Smart Pattern Clusters above individual triage items (Anti-Inbox-Flood!)
      const cWrap = $("triage-clusters-wrap");
      if (cWrap) {
        cWrap.textContent = "";
        const clusters = (cRes && cRes.clusters) || [];
        cWrap.classList.toggle("hidden", !clusters.length);
        for (const cl of clusters) {
          const card = document.createElement("div");
          card.className = "cluster-card";
          const title = document.createElement("strong");
          title.textContent = `${cl.title} · ${cl.count} 个文件`;
          const samples = document.createElement("div");
          samples.className = "dim";
          samples.style.fontSize = "12px";
          samples.textContent = `示例：${(cl.sample_files || []).slice(0, 3).join(" / ")}`;
          card.appendChild(title);
          card.appendChild(samples);

          const row = document.createElement("div");
          row.className = "row-actions tight";
          row.style.marginTop = "4px";
          if (cl.cluster_type === "prefix") {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "btn-primary avera-cta-primary";
            btn.textContent = `记住「${cl.cluster_key}」并批量重刮`;
            btn.addEventListener("click", async () => {
              btn.disabled = true;
              const r = await api("/triage/cluster-resolve", {
                method: "POST",
                body: JSON.stringify({
                  cluster_type: "prefix",
                  cluster_key: cl.cluster_key,
                  action: "learn_prefix_and_rescrape",
                  triage_ids: cl.triage_ids,
                }),
              });
              showNotice("triage-msg", `✓ 已记住广告前缀并批量处理 ${r.succeeded || 0}/${r.processed || 0} 个文件。`, false);
              await loadScraperPanel();
              loadCatalog();
            });
            row.appendChild(btn);
          } else {
            const sel = document.createElement("select");
            sel.className = "glass-select";
            sel.style.width = "130px";
            sel.style.padding = "5px 8px";
            for (const [k, lb] of [["anime", "🎨 里番"], ["clip", "📱 小视频"], ["cn", "🇨🇳 国产"], ["comic_3d", "🧊 3D/漫剧"], ["western", "🌍 欧美"]]) {
              const op = document.createElement("option");
              op.value = k;
              op.textContent = lb;
              sel.appendChild(op);
            }
            const chkLbl = document.createElement("label");
            chkLbl.className = "inline-check";
            chkLbl.style.fontSize = "12px";
            const chk = document.createElement("input");
            chk.type = "checkbox";
            chk.checked = true;
            chkLbl.appendChild(chk);
            chkLbl.appendChild(document.createTextNode("记住此目录"));
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "btn-primary avera-cta-primary";
            btn.textContent = "一键整批归类移出";
            btn.addEventListener("click", async () => {
              btn.disabled = true;
              const r = await api("/triage/cluster-resolve", {
                method: "POST",
                body: JSON.stringify({
                  cluster_type: "folder",
                  cluster_key: cl.cluster_key,
                  action: "reclassify",
                  content_type: sel.value,
                  set_dir_default: chk.checked,
                  triage_ids: cl.triage_ids,
                }),
              });
              showNotice("triage-msg", `✓ 已整批归类 ${r.succeeded || 0} 个文件并移出收件箱。`, false);
              await loadScraperPanel();
              loadContentTypeChips();
              loadSmartGroups();
              loadCatalog();
            });
            row.appendChild(sel);
            row.appendChild(chkLbl);
            row.appendChild(btn);
          }
          card.appendChild(row);
          cWrap.appendChild(card);
        }
      }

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
      const selectedTriageIds = new Set();
      const batchBar = $("triage-batch-bar");
      const selAllChk = $("triage-select-all");
      const selCntEl = $("triage-selected-count");
      const bRetry = $("btn-triage-batch-retry");
      const bNonStd = $("btn-triage-batch-nonstd");
      const bIgnore = $("btn-triage-batch-ignore");

      const updateBatchBar = () => {
        const n = selectedTriageIds.size;
        if (selCntEl) selCntEl.textContent = `已选 ${n} 项`;
        if (bRetry) bRetry.disabled = n === 0;
        if (bNonStd) bNonStd.disabled = n === 0;
        if (bIgnore) bIgnore.disabled = n === 0;
        if (selAllChk) selAllChk.checked = items.length > 0 && n === items.length;
      };

      if (batchBar) batchBar.classList.toggle("hidden", items.length === 0);
      if (selAllChk) {
        selAllChk.checked = false;
        selAllChk.onchange = () => {
          selectedTriageIds.clear();
          tWrap.querySelectorAll("input.triage-row-chk").forEach((el) => {
            el.checked = selAllChk.checked;
            if (selAllChk.checked) selectedTriageIds.add(Number(el.dataset.tid));
          });
          updateBatchBar();
        };
      }
      const runBatch = async (action, label) => {
        const ids = Array.from(selectedTriageIds);
        if (!ids.length) return;
        showNotice("triage-msg", `正在批量执行「${label}」（${ids.length} 项）…`, false);
        try {
          const bres = await api("/triage/batch", {
            method: "POST",
            body: JSON.stringify({ ids, action }),
          });
          showNotice(
            "triage-msg",
            `✓ 批量「${label}」完成：成功 ${bres.succeeded || 0} 项${bres.failed ? ` · 未命中 ${bres.failed} 项` : ""}。`,
            false
          );
          await loadScraperPanel();
          await loadCatalog();
        } catch (err) {
          showNotice("triage-msg", `批量操作失败：${err.message}`, true);
        }
      };
      if (bRetry) bRetry.onclick = () => runBatch("retry", "重新刮削");
      if (bNonStd) bNonStd.onclick = () => runBatch("non_standard", "标为私藏");
      if (bIgnore) bIgnore.onclick = () => runBatch("ignore", "忽略");

      const bPurgeSidecars = $("btn-triage-purge-sidecars");
      if (bPurgeSidecars) {
        bPurgeSidecars.onclick = async () => {
          showNotice("triage-msg", "正在清理误扫的附属花絮与预告短片（绝不碰任何正片）…", false);
          try {
            const pres = await api("/triage/batch", {
              method: "POST",
              body: JSON.stringify({ ids: [], action: "purge_sidecars" }),
            });
            showNotice(
              "triage-msg",
              `✓ 清理完成：收件箱移除 ${pres.purged_inbox || 0} 条，片库移除误扫假条目 ${pres.purged_catalog_items || 0} 部（${pres.purged_catalog_sources || 0} 个附属短片源）。`,
              false
            );
            await loadScraperPanel();
            await loadCatalog();
          } catch (err) {
            showNotice("triage-msg", `清理失败：${err.message}`, true);
          }
        };
      }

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
        const leftWrap = document.createElement("label");
        leftWrap.className = "chk-inline";
        const rowChk = document.createElement("input");
        rowChk.type = "checkbox";
        rowChk.className = "triage-row-chk";
        rowChk.dataset.tid = String(it.id);
        rowChk.addEventListener("change", () => {
          if (rowChk.checked) selectedTriageIds.add(Number(it.id));
          else selectedTriageIds.delete(Number(it.id));
          updateBatchBar();
        });
        const fname = document.createElement("strong");
        fname.textContent = it.file_path.split(/[\\/]/).pop() || it.file_path;
        leftWrap.appendChild(rowChk);
        leftWrap.appendChild(fname);
        const badge = document.createElement("span");
        badge.className = "safe-pill";
        badge.textContent = it.status === "red" ? "待人工纠偏" : "备源暂代";
        head.appendChild(leftWrap);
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
            const learnMsg = learnedN ? `，并自动记住 ${learnedN} 条广告前后缀规则` : "";
            const failDetail = fres.reason_human || `线上源暂未收录 ${val}（请核对番号是否存在，或先标为无番号私藏）`;
            showNotice(
              "triage-msg",
              fres.ok
                ? `✓ 已纠偏入库（${val}）${learnMsg}。`
                : `${learnedN ? `已记住 ${learnedN} 条前后缀，但` : ""}${failDetail}`,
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
      loadDedupCandidates();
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

  // --- Tab 7: Library Caretaker & SLA Watchdog (M3) ---

  async function loadCaretakerPanel() {
    try {
      const res = await api("/caretaker/digest");
      $("ct-headline").textContent = res.headline || "自治管家就绪";
      renderStatCards($("ct-stats"), [
        { label: "健康任务", value: `${res.healthy_jobs} / ${res.total_jobs}` },
        { label: "SLA 告警", value: `${res.open_incidents_count} 项` },
        { label: "刮削待确认", value: `${res.open_triage_count} 项` },
      ]);

      const grid = $("ct-jobs-grid");
      grid.textContent = "";
      for (const j of res.jobs || []) {
        const card = document.createElement("div");
        card.className = "channel-card";
        const hd = document.createElement("div");
        hd.className = "channel-head";
        const ttl = document.createElement("div");
        ttl.innerHTML = `<div class="label-strong">${j.name}</div><div class="field-hint">${j.description || ""}</div>`;
        const pill = document.createElement("span");
        pill.className = "safe-pill";
        pill.textContent = j.state === "healthy" ? "✓ 健康" : j.state === "stalled" ? "⚠ 超时停滞" : "⚡ 待关注";
        hd.appendChild(ttl);
        hd.appendChild(pill);
        card.appendChild(hd);

        const sum = document.createElement("div");
        sum.className = "dim";
        sum.style.fontSize = "12px";
        sum.textContent = j.last_summary || "尚未运行过（点下方按钮可立即巡检一次）";
        card.appendChild(sum);

        const row = document.createElement("div");
        row.className = "row-actions tight";
        const sched = document.createElement("select");
        sched.className = "glass-select";
        sched.style.width = "135px";
        for (const [val, label] of [["night_only", "仅夜间闲时"], ["immediate", "新入库即运行"], ["manual", "手动触发"]]) {
          const o = document.createElement("option");
          o.value = val;
          o.textContent = label;
          if (j.schedule_mode === val) o.selected = true;
          sched.appendChild(o);
        }
        sched.addEventListener("change", async () => {
          await api(`/caretaker/jobs/${encodeURIComponent(j.job_id)}`, {
            method: "PUT",
            body: JSON.stringify({ schedule_mode: sched.value }),
          });
          showNotice("ct-msg", `✓ 已将「${j.name}」时机设为 ${sched.options[sched.selectedIndex].textContent}。`, false);
        });
        row.appendChild(sched);

        if (j.category === "builtin") {
          const runBtn = document.createElement("button");
          runBtn.className = "glass-btn";
          runBtn.textContent = "▶ 立即巡检";
          runBtn.addEventListener("click", async () => {
            runBtn.textContent = "巡检中…";
            try {
              const r = await api(`/caretaker/jobs/${encodeURIComponent(j.job_id)}/run`, { method: "POST" });
              showNotice("ct-msg", `✓ ${j.name}：${r.summary}`, false);
              loadCaretakerPanel();
            } catch (err) {
              showNotice("ct-msg", err.message, true);
              runBtn.textContent = "▶ 立即巡检";
            }
          });
          row.appendChild(runBtn);
        }
        card.appendChild(row);
        grid.appendChild(card);
      }

      const incWrap = $("ct-incidents-list");
      incWrap.textContent = "";
      const incs = res.open_incidents || [];
      if (!incs.length) {
        const em = document.createElement("div");
        em.className = "empty-state";
        em.textContent = "✓ 全部内置自治任务与外部脚本心跳均在 SLA 周期内正常运行，暂无故障告警。";
        incWrap.appendChild(em);
      }
      for (const inc of incs) {
        const box = document.createElement("div");
        box.className = "triage-item";
        const hd = document.createElement("div");
        hd.className = "triage-head";
        hd.innerHTML = `<strong>${inc.title}</strong><span class="safe-pill">${inc.severity}</span>`;
        const desc = document.createElement("div");
        desc.className = "dim";
        desc.textContent = `${inc.reason_human} ｜ ${inc.impact_scope}`;
        const actRow = document.createElement("div");
        actRow.className = "row-actions tight";
        const mcpBtn = document.createElement("button");
        mcpBtn.className = "btn-primary avera-cta-primary";
        mcpBtn.textContent = "复制脱敏诊断包 / 交由 MCP AI 排查";
        mcpBtn.addEventListener("click", async () => {
          const bundle = await api(`/caretaker/incidents/${inc.id}/diagnostics`);
          try {
            await navigator.clipboard.writeText(JSON.stringify(bundle, null, 2));
            showNotice("ct-msg", "✓ 脱敏诊断包已复制（不含密钥/Cookie），可直接粘贴给连接了 AVera MCP 的 AI 助手。", false);
          } catch {
            showNotice("ct-msg", `脱敏诊断包已就绪（incident #${inc.id}）。`, false);
          }
        });
        actRow.appendChild(mcpBtn);
        box.appendChild(hd);
        box.appendChild(desc);
        box.appendChild(actRow);
        incWrap.appendChild(box);
      }
      await loadOrganizerPanel();
    } catch {}
  }

  let cachedOrganizerPolicies = [];

  function syncOrgFormFromSelected() {
    const key = $("org-lib-select")?.value || "";
    const pol = cachedOrganizerPolicies.find((p) => p.library_key === key);
    if (!pol) return;
    $("org-preset-select").value = pol.preset || "flat_number";
    $("org-mode-select").value = pol.mode || "move";
    $("org-enabled").checked = !!pol.enabled;
    $("org-write-nfo").checked = !!pol.write_nfo;
    $("org-write-img").checked = !!pol.write_images;
    $("btn-org-execute").classList.add("hidden");
  }

  async function loadOrganizerPanel() {
    if (!$("org-lib-select")) return;
    try {
      const [pRes, lRes] = await Promise.all([api("/organizer/policies"), api("/organizer/ledger")]);
      cachedOrganizerPolicies = pRes.items || [];
      const sel = $("org-lib-select");
      const prev = sel.value;
      sel.textContent = "";
      for (const pol of cachedOrganizerPolicies) {
        const o = document.createElement("option");
        o.value = pol.library_key;
        const badge = pol.eligible ? (pol.enabled ? "已开启整理" : "默认只读关闭") : `${pol.provider}（不支持整理）`;
        o.textContent = `${pol.library_name} — ${badge}`;
        sel.appendChild(o);
      }
      if (prev && cachedOrganizerPolicies.some((p) => p.library_key === prev)) sel.value = prev;
      syncOrgFormFromSelected();

      const led = $("org-ledger-list");
      led.textContent = "";
      const batches = lRes.items || [];
      if (!batches.length) {
        const em = document.createElement("div");
        em.className = "empty-state";
        em.textContent = "暂无已执行整理批次（所有本地整理均需先干跑预览并确认才会执行）。";
        led.appendChild(em);
      }
      for (const b of batches) {
        const row = document.createElement("div");
        row.className = "triage-item";
        const hd = document.createElement("div");
        hd.className = "triage-head";
        hd.innerHTML = `<strong>批次 ${b.batch_id}</strong><span class="safe-pill">${b.mode} · 成功 ${b.applied_n} / 已撤销 ${b.rolled_back_n}</span>`;
        row.appendChild(hd);
        if (b.applied_n > 0) {
          const act = document.createElement("div");
          act.className = "row-actions tight";
          const rb = document.createElement("button");
          rb.className = "glass-btn";
          rb.textContent = "↶ 一键撤销整批搬迁";
          rb.addEventListener("click", async () => {
            try {
              const r = await api(`/organizer/batches/${encodeURIComponent(b.batch_id)}/rollback`, { method: "POST" });
              showNotice("org-msg", `✓ 已撤销批次 ${b.batch_id}，还原 ${r.restored} 部影片路径与数据库记录。`, false);
              loadOrganizerPanel();
            } catch (err) {
              showNotice("org-msg", err.message, true);
            }
          });
          act.appendChild(rb);
          row.appendChild(act);
        }
        led.appendChild(row);
      }
    } catch {}
  }

  $("org-lib-select")?.addEventListener("change", syncOrgFormFromSelected);

  $("btn-org-save")?.addEventListener("click", async () => {
    const key = $("org-lib-select").value;
    if (!key) return;
    try {
      await api(`/organizer/policies/${encodeURIComponent(key)}`, {
        method: "PUT",
        body: JSON.stringify({
          enabled: $("org-enabled").checked,
          preset: $("org-preset-select").value,
          mode: $("org-mode-select").value,
          write_nfo: $("org-write-nfo").checked,
          write_images: $("org-write-img").checked,
        }),
      });
      showNotice("org-msg", "✓ 已保存媒体库整理策略（执行前仍须先干跑预览）。", false);
      await loadOrganizerPanel();
    } catch (err) {
      showNotice("org-msg", err.message, true);
    }
  });

  $("btn-org-preview")?.addEventListener("click", async () => {
    const key = $("org-lib-select").value;
    if (!key) return;
    try {
      const res = await api("/organizer/preview", {
        method: "POST",
        body: JSON.stringify({ library_key: key, limit: 100 }),
      });
      const sum = res.summary || {};
      const warn = (res.block_reasons || []).length ? `（拦截提示：${res.block_reasons.join("；")}）` : "";
      showNotice(
        "org-msg",
        `干跑预览完成：待整理 ${sum.ready || 0} 部 · 伴生字幕 ${sum.sidecars || 0} 条 · 已规范免搬 ${sum.already_organized || 0} 部 · 冲突跳过 ${sum.conflict || 0} 部${warn}`,
        !res.can_execute,
      );
      if (res.can_execute && (sum.ready || 0) > 0) {
        $("btn-org-execute").classList.remove("hidden");
      } else {
        $("btn-org-execute").classList.add("hidden");
      }
      const list = $("org-preview-list");
      list.textContent = "";
      for (const it of (res.items || []).slice(0, 12)) {
        const box = document.createElement("div");
        box.className = "triage-item";
        box.innerHTML = `<div class="triage-head"><strong>${it.canonical_key}</strong><span class="safe-pill">${it.action} · 伴生 ${(it.sidecars || []).length}</span></div>` +
          `<div class="dim" style="font-size:12px;">原：${it.src_path || "无"}<br/>新：${it.dst_path || it.reason}</div>`;
        list.appendChild(box);
      }
    } catch (err) {
      showNotice("org-msg", err.message, true);
    }
  });

  $("btn-org-execute")?.addEventListener("click", async () => {
    const key = $("org-lib-select").value;
    if (!key) return;
    try {
      const res = await api("/organizer/execute", {
        method: "POST",
        body: JSON.stringify({ library_key: key, limit: 100 }),
      });
      showNotice(
        "org-msg",
        `✓ 批次 ${res.batch_id} 整理完成：移动/落地 ${res.executed} 部、伴生字幕 ${res.sidecars_moved} 条、清理空壳目录 ${res.cleaned_dirs} 个（可随时在下方一键撤销）。`,
        false,
      );
      $("btn-org-execute").classList.add("hidden");
      await loadOrganizerPanel();
    } catch (err) {
      showNotice("org-msg", err.message, true);
    }
  });

  $("btn-ct-refresh").addEventListener("click", loadCaretakerPanel);

  // --- Tab 8: Subscription Pool & Swipe Triage Deck (M3) ---

  let currentSwipeItem = null;

  async function decideSwipe(itemId, decision) {
    try {
      await api(`/pool/items/${itemId}/decide`, {
        method: "POST",
        body: JSON.stringify({ decision }),
      });
      const lbl = decision === "want" ? "已加入想看清单" : decision === "tombstone" ? "已写入永久墓碑不再推送" : "已暂缓";
      showNotice("pool-msg", `✓ ${lbl}。`, false);
      loadPoolPanel();
    } catch (err) {
      showNotice("pool-msg", err.message, true);
    }
  }

  async function loadPoolPanel() {
    try {
      const [pRes, tRes] = await Promise.all([api("/pool/items?limit=60"), api("/pool/tombstones")]);
      const items = pRes.items || [];
      const counts = pRes.counts_by_state || {};

      const statsEl = $("pool-stats");
      statsEl.textContent = "";
      for (const [k, cn] of [["new", "新片候选"], ["upgrade_available", "可洗版升级"], ["wanted", "已想看"], ["fulfilled", "已入库转正"]]) {
        const ch = document.createElement("span");
        ch.className = "chip";
        ch.textContent = `${cn}：${counts[k] || 0}`;
        statsEl.appendChild(ch);
      }

      // Swipe Deck top candidate (new or upgrade_available)
      const deckWrap = $("swipe-deck-box");
      deckWrap.textContent = "";
      const swipeQueue = items.filter((x) => x.state === "new" || x.state === "upgrade_available");
      currentSwipeItem = swipeQueue[0] || null;
      if (!currentSwipeItem) {
        const em = document.createElement("div");
        em.className = "dim";
        em.textContent = "✓ 当前没有待滑卡审阅的新片或洗版候选——可在上方粘贴推荐帖或用油猴一键导入。";
        deckWrap.appendChild(em);
      } else {
        const it = currentSwipeItem;
        const cmp = (it.payload && it.payload.compare) || null;
        const top = document.createElement("div");
        top.className = "triage-head";
        top.innerHTML = `<strong style="font-size:16px;">${it.canonical_key}</strong><span class="safe-pill">${it.state === "upgrade_available" ? "⚡ 可洗版升级" : "新片候选"} · ${it.source_channel}</span>`;
        const ttl = document.createElement("div");
        ttl.textContent = it.title || it.canonical_key;
        deckWrap.appendChild(top);
        deckWrap.appendChild(ttl);
        if (cmp && cmp.current_label) {
          const bar = document.createElement("div");
          bar.className = "inline-notice";
          bar.style.margin = "4px 0";
          bar.textContent = `版本对比：本地「${cmp.current_label}」 → 池中新版本「${cmp.incoming_label}」`;
          deckWrap.appendChild(bar);
        }
        if (it.ingest_note) {
          const note = document.createElement("div");
          note.className = "dim";
          note.style.fontSize = "12px";
          note.textContent = `来源评注：${it.ingest_note}`;
          deckWrap.appendChild(note);
        }
        const btns = document.createElement("div");
        btns.className = "row-actions tight";
        const bY = document.createElement("button");
        bY.className = "btn-primary avera-cta-primary";
        bY.textContent = "👍 要 (Y · 想看/洗版)";
        bY.addEventListener("click", () => decideSwipe(it.id, "want"));
        const bN = document.createElement("button");
        bN.className = "glass-btn";
        bN.textContent = "✕ 不要 (N · 进墓碑)";
        bN.addEventListener("click", () => decideSwipe(it.id, "tombstone"));
        const bS = document.createElement("button");
        bS.className = "glass-btn";
        bS.textContent = "⏸ 暂缓 (S)";
        bS.addEventListener("click", () => decideSwipe(it.id, "defer"));
        const bSniff = document.createElement("button");
        bSniff.className = "glass-btn";
        bSniff.textContent = "🔍 主动嗅探磁力";
        bSniff.addEventListener("click", async () => {
          bSniff.textContent = "嗅探中…";
          try {
            const sr = await api(`/ingest/sniff/${encodeURIComponent(it.canonical_key)}/active`, { method: "POST" });
            showNotice(
              "pool-msg",
              sr.skipped_unreleased
                ? `ℹ ${it.canonical_key} 尚未发售，已按防空跑策略跳过嗅探。`
                : `✓ 已为 ${it.canonical_key} 主动嗅探完成，保存可用资源 ${sr.saved || 0} 条。`,
              false,
            );
          } catch (err) {
            showNotice("pool-msg", err.message, true);
          } finally {
            bSniff.textContent = "🔍 主动嗅探磁力";
          }
        });
        btns.appendChild(bY);
        btns.appendChild(bN);
        btns.appendChild(bS);
        btns.appendChild(bSniff);
        deckWrap.appendChild(btns);
      }

      const listWrap = $("pool-list");
      listWrap.textContent = "";
      for (const it of items.slice(0, 12)) {
        const row = document.createElement("div");
        row.className = "triage-head";
        row.style.padding = "6px 0";
        row.style.borderBottom = "1px solid var(--stroke)";
        const left = document.createElement("span");
        left.textContent = `${it.canonical_key} · ${(it.title || "").slice(0, 26)}`;
        const right = document.createElement("span");
        right.className = "safe-pill";
        right.textContent = it.state;
        row.appendChild(left);
        row.appendChild(right);
        listWrap.appendChild(row);
      }
      if (!items.length) {
        const em = document.createElement("div");
        em.className = "dim";
        em.textContent = "订阅池暂时为空。";
        listWrap.appendChild(em);
      }

      const tWrap = $("tombstone-list");
      tWrap.textContent = "";
      for (const tb of tRes.items || []) {
        const ch = document.createElement("span");
        ch.className = "chip clickable";
        ch.textContent = `${tb.canonical_key}（点此恢复）`;
        ch.addEventListener("click", async () => {
          await api(`/pool/tombstones/${encodeURIComponent(tb.canonical_key)}/restore`, { method: "POST" });
          showNotice("pool-msg", `✓ 已从墓碑恢复 ${tb.canonical_key}。`, false);
          loadPoolPanel();
        });
        tWrap.appendChild(ch);
      }
      if (!(tRes.items || []).length) {
        const em = document.createElement("span");
        em.className = "dim";
        em.textContent = "墓碑台账为空。";
        tWrap.appendChild(em);
      }
    } catch {}
  }

  $("btn-pool-refresh").addEventListener("click", loadPoolPanel);
  $("btn-pool-ingest").addEventListener("click", async () => {
    const raw = $("pool-quick-input").value.trim();
    if (!raw) {
      showNotice("pool-msg", "请粘贴包含番号的文本、推荐帖或磁力/ED2K 链接。", true);
      return;
    }
    try {
      const res = await api("/pool/import-batch", {
        method: "POST",
        body: JSON.stringify({
          source_channel: $("pool-quick-channel").value,
          items: [{ title: raw.slice(0, 80), body: raw }],
        }),
      });
      showNotice(
        "pool-msg",
        `✓ 自动拆号完成：新增候选 ${res.inserted_new} · 可洗版 ${res.upgrade_available} · 跳过已有 ${res.skipped_owned} · 命中墓碑 ${res.skipped_tombstone}。`,
        false
      );
      $("pool-quick-input").value = "";
      loadPoolPanel();
    } catch (err) {
      showNotice("pool-msg", err.message, true);
    }
  });

  document.addEventListener("keydown", (e) => {
    const poolPanel = $("tab-pool");
    if (!poolPanel || poolPanel.classList.contains("hidden") || !currentSwipeItem) return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes((document.activeElement || {}).tagName)) return;
    const k = e.key.toLowerCase();
    if (k === "y") decideSwipe(currentSwipeItem.id, "want");
    else if (k === "n") decideSwipe(currentSwipeItem.id, "tombstone");
    else if (k === "s") decideSwipe(currentSwipeItem.id, "defer");
  });

  // --- Tab 9: Full-Scenario AI Curation & 3D Smart Search (M3) ---

  let blindboxFlipped = false;

  async function runSmartSearch() {
    const q = $("ai-search-input").value.trim();
    const wrap = $("ai-search-results");
    wrap.textContent = "";
    try {
      const res = await api(`/search/smart?q=${encodeURIComponent(q)}&limit=12`);
      const qp = res.query || {};
      $("ai-search-meta").textContent = `命中 ${res.total} 部 ｜ 解析条件：年份≥${qp.min_year || "不限"} · 氛围=${qp.mood || "不限"} · 标记=${(qp.required_marks || []).join("/") || "不限"}`;
      for (const it of res.films || []) {
        const box = document.createElement("div");
        box.className = "triage-item";
        box.style.cursor = "pointer";
        box.addEventListener("click", () => openFilmDetail(it.canonical_key));
        const hd = document.createElement("div");
        hd.className = "triage-head";
        hd.innerHTML = `<strong>${formatDisplayTitle(it, titleTemplate)}</strong><span class="safe-pill">${it.mood} · RRF ${it.rrf_score}</span>`;
        box.appendChild(hd);
        if (it.matched_chapter) {
          const ch = document.createElement("div");
          ch.className = "dim";
          ch.textContent = `命中剧情章节：${it.matched_chapter.title}（${Math.round((it.matched_chapter.jump_ms || 0) / 1000)}s）`;
          box.appendChild(ch);
        }
        wrap.appendChild(box);
      }
      if (!(res.films || []).length) {
        const em = document.createElement("div");
        em.className = "dim";
        em.textContent = "未匹配到符合全部条件的影片，请放宽条件重试。";
        wrap.appendChild(em);
      }
    } catch {}
  }

  async function loadAiPanel() {
    try {
      const [chRes, bbRes, tRes, rRes] = await Promise.all([
        api("/ai/visual-channels"),
        api("/ai/contrast-blindbox?limit=8"),
        api("/ai/taste"),
        api("/radar"),
      ]);

      const chBar = $("ai-channels-bar");
      chBar.textContent = "";
      for (const ch of (chRes.items || []).slice(0, 14)) {
        const pill = document.createElement("span");
        pill.className = "chip clickable";
        pill.textContent = ch.name;
        pill.addEventListener("click", async () => {
          const qres = await api(`/ai/visual-channels/query?q=${encodeURIComponent(ch.name)}&limit=8`);
          const resWrap = $("ai-channel-results");
          resWrap.textContent = "";
          for (const it of qres.items || []) {
            const d = document.createElement("div");
            d.className = "triage-head";
            d.style.cursor = "pointer";
            d.addEventListener("click", () => openFilmDetail(it.canonical_key));
            d.innerHTML = `<span>${it.canonical_key} · ${(it.title || "").slice(0, 32)}</span><span class="safe-pill">${ch.name} · 匹配 ${it.match_score}</span>`;
            resWrap.appendChild(d);
          }
          if (!(qres.items || []).length) {
            resWrap.textContent = `「${ch.name}」频道暂未匹配到库内影片。`;
          }
        });
        chBar.appendChild(pill);
      }

      const bbGrid = $("ai-blindbox-grid");
      bbGrid.textContent = "";
      for (const p of bbRes.items || []) {
        const card = document.createElement("div");
        card.className = `blindbox-card${blindboxFlipped ? " flipped" : ""}`;
        card.dataset.front = p.front.url || "";
        card.dataset.back = p.back.url || p.front.url || "";
        const img = document.createElement("img");
        img.src = blindboxFlipped ? card.dataset.back : card.dataset.front;
        img.alt = p.canonical_key;
        img.loading = "lazy";
        const cap = document.createElement("div");
        cap.className = "blindbox-cap";
        cap.textContent = `${p.canonical_key} · ${p.actor || "反差卡"}`;
        card.appendChild(img);
        card.appendChild(cap);
        card.addEventListener("click", () => openFilmDetail(p.canonical_key));
        bbGrid.appendChild(card);
      }

      const tasteWrap = $("ai-taste-box");
      tasteWrap.textContent = "";
      for (const a of ((tRes.visual_axis && tRes.visual_axis.top_actors) || []).slice(0, 5)) {
        const ch = document.createElement("span");
        ch.className = "chip";
        ch.textContent = `偏爱演员：${a.name}`;
        tasteWrap.appendChild(ch);
      }
      for (const m of ((tRes.visual_axis && tRes.visual_axis.top_moods) || []).slice(0, 3)) {
        const ch = document.createElement("span");
        ch.className = "chip";
        ch.textContent = `偏好氛围：${m.mood}`;
        tasteWrap.appendChild(ch);
      }

      const radarWrap = $("radar-box");
      radarWrap.textContent = "";
      const flw = rRes.follows || [];
      const flwRow = document.createElement("div");
      flwRow.className = "dim";
      flwRow.style.fontSize = "12px";
      flwRow.textContent = flw.length
        ? `已关注雷达（${flw.length} 位）：${flw.join(" / ")} ｜ 已自动折叠合集/预告噪音 ${rRes.folded_count || 0} 部`
        : "尚未关注雷达演员/欧美网黄，可在上方输入名字开始追更。";
      radarWrap.appendChild(flwRow);
      for (const it of (rRes.regular_items || []).slice(0, 12)) {
        const row = document.createElement("div");
        row.className = "triage-item";
        const info = document.createElement("div");
        const stTxt = it.studio ? `[${it.studio}] ` : "";
        const dtTxt = it.release_date ? `${it.release_date} · ` : "";
        info.innerHTML = `<strong>${stTxt}${it.title}</strong><div class="dim" style="font-size:12px;">${dtTxt}${it.actor_key}${it.owned ? " · ✓ 已在库" : " · 未入库"}</div>`;
        row.appendChild(info);
        if (it.search_query && !it.owned) {
          const cpBtn = document.createElement("button");
          cpBtn.type = "button";
          cpBtn.className = "glass-btn";
          cpBtn.textContent = "📋 复制搜词";
          cpBtn.addEventListener("click", () => {
            navigator.clipboard && navigator.clipboard.writeText(it.search_query);
            cpBtn.textContent = "✓ 已复制";
          });
          row.appendChild(cpBtn);
        }
        radarWrap.appendChild(row);
      }
    } catch {}
  }

  async function loadMetadataProvidersAndPacks() {
    if (currentRole !== "admin") return;
    try {
      const [pRes, cRes] = await Promise.all([
        api("/metadata/providers").catch(() => null),
        api("/metadata/creator-packs").catch(() => ({ items: [] })),
      ]);
      const cfg = (pRes && pRes.config) || {};
      if ($("mp-stashdb-key") && cfg.has_stashdb_api_key) $("mp-stashdb-key").placeholder = "✓ 已保存 StashDB 密钥（留空保持不变）";
      if ($("mp-fansdb-key") && cfg.has_fansdb_api_key) $("mp-fansdb-key").placeholder = "✓ 已保存 FansDB 密钥（留空保持不变）";
      if ($("mp-tpdb-key") && cfg.has_tpdb_api_key) $("mp-tpdb-key").placeholder = "✓ 已保存 ThePornDB 密钥（留空保持不变）";
      if ($("mp-custom-sb-url")) $("mp-custom-sb-url").value = cfg.custom_stashbox_url || "";
      if ($("mp-bgm-on")) $("mp-bgm-on").checked = cfg.bangumi_enabled !== false;
      if ($("mp-dlsite-on")) $("mp-dlsite-on").checked = cfg.dlsite_enabled !== false;
      if ($("mp-gfriends-on")) $("mp-gfriends-on").checked = cfg.gfriends_enabled !== false;
      if ($("mp-auto-boot")) $("mp-auto-boot").checked = cfg.auto_bootstrap_creators !== false;
      if ($("mp-auto-avatar")) $("mp-auto-avatar").checked = cfg.auto_yunet_avatar !== false;

      const list = $("cp-list");
      if (list) {
        list.textContent = "";
        for (const pk of (cRes && cRes.items) || []) {
          const row = document.createElement("div");
          row.className = "triage-item";
          row.innerHTML = `<div><strong>${pk.name}</strong><div class="dim" style="font-size:12px;">格式 ${pk.pack_format} · ${pk.entry_count || 0} 条词条</div></div>`;
          const del = document.createElement("button");
          del.type = "button";
          del.className = "glass-btn danger-ghost";
          del.textContent = "移除";
          del.addEventListener("click", async () => {
            await api(`/metadata/creator-packs/${encodeURIComponent(pk.pack_id)}`, { method: "DELETE" });
            loadMetadataProvidersAndPacks();
          });
          row.appendChild(del);
          list.appendChild(row);
        }
      }
    } catch {}
  }

  if ($("btn-mp-save")) {
    $("btn-mp-save").addEventListener("click", async () => {
      try {
        await api("/metadata/providers", {
          method: "PUT",
          body: JSON.stringify({
            stashdb_api_key: $("mp-stashdb-key").value.trim(),
            fansdb_api_key: $("mp-fansdb-key").value.trim(),
            tpdb_api_key: $("mp-tpdb-key").value.trim(),
            custom_stashbox_url: $("mp-custom-sb-url").value.trim(),
            bangumi_enabled: $("mp-bgm-on").checked,
            dlsite_enabled: $("mp-dlsite-on").checked,
            gfriends_enabled: $("mp-gfriends-on") ? $("mp-gfriends-on").checked : true,
            auto_bootstrap_creators: $("mp-auto-boot").checked,
            auto_yunet_avatar: $("mp-auto-avatar").checked,
          }),
        });
        $("mp-stashdb-key").value = "";
        $("mp-fansdb-key").value = "";
        $("mp-tpdb-key").value = "";
        setStatus("mp-msg", "✓ 已安全保存开放元数据源配置（密钥绝不回显）。", false);
        loadMetadataProvidersAndPacks();
      } catch (err) {
        setStatus("mp-msg", err.message, true);
      }
    });
  }

  async function runMetadataProviderTest(providerKey, triggerBtn) {
    const outWrap = $("mp-test-results");
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn._origText = triggerBtn.textContent;
      triggerBtn.textContent = "测试中…";
    }
    setStatus("mp-msg", "正在通过代理通道实时连通性测试，请稍候…", false);
    try {
      const res = await api("/metadata/providers/test", {
        method: "POST",
        body: JSON.stringify({
          provider: providerKey || "all",
          stashdb_api_key: $("mp-stashdb-key") ? $("mp-stashdb-key").value.trim() : "",
          fansdb_api_key: $("mp-fansdb-key") ? $("mp-fansdb-key").value.trim() : "",
          tpdb_api_key: $("mp-tpdb-key") ? $("mp-tpdb-key").value.trim() : "",
          custom_stashbox_url: $("mp-custom-sb-url") ? $("mp-custom-sb-url").value.trim() : "",
        }),
      });
      const results = (res && res.results) || [];
      if (outWrap) {
        outWrap.textContent = "";
        outWrap.classList.toggle("hidden", !results.length);
        for (const r of results) {
          const row = document.createElement("div");
          row.className = "triage-item";
          const icon = r.ok ? "✅" : r.configured === false ? "⚪" : "❌";
          row.innerHTML = `<div><strong>${icon} ${r.label || r.provider}</strong><div class="dim" style="font-size:12px;">${r.message || ""}</div></div>`;
          outWrap.appendChild(row);
        }
      }
      const okN = results.filter((x) => x.ok).length;
      setStatus(
        "mp-msg",
        results.length === 1
          ? `${results[0].ok ? "✓" : "✕"} ${results[0].label}：${results[0].message}`
          : `测试完成：${okN} / ${results.length} 个通道已连通（明细见下方）。`,
        results.length === 1 ? !results[0].ok : okN === 0
      );
    } catch (err) {
      setStatus("mp-msg", `测试失败：${err.message}`, true);
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = triggerBtn._origText || "🔌 测试";
      }
    }
  }

  document.querySelectorAll(".btn-mp-test-one").forEach((btn) => {
    btn.addEventListener("click", () => runMetadataProviderTest(btn.dataset.provider || "all", btn));
  });
  if ($("btn-mp-test-all")) {
    $("btn-mp-test-all").addEventListener("click", () => runMetadataProviderTest("all", $("btn-mp-test-all")));
  }

  if ($("btn-quick-alias-save")) {
    $("btn-quick-alias-save").addEventListener("click", async () => {
      const name = ($("quick-alias-name") ? $("quick-alias-name").value : "").trim();
      const rawAliases = ($("quick-alias-list") ? $("quick-alias-list").value : "").trim();
      if (!name) {
        setStatus("cp-msg", "请填写创作者主名。", true);
        return;
      }
      const tokens = rawAliases.split(/[,，、;；|]+/).map((s) => s.trim()).filter(Boolean);
      const social = tokens.find((t) => t.startsWith("@")) || "";
      const aliases = tokens.filter((t) => t !== social && t.toLowerCase() !== name.toLowerCase());
      try {
        const res = await api("/creators", {
          method: "POST",
          body: JSON.stringify({
            name,
            creator_kind: "cn_selfie",
            aliases,
            social_handle: social,
            auto_match_enabled: true,
            retroactive_claim: true,
          }),
        });
        if ($("quick-alias-name")) $("quick-alias-name").value = "";
        if ($("quick-alias-list")) $("quick-alias-list").value = "";
        setStatus("cp-msg", `✓ 已保存「${name}」并自动归并了 ${res.claimed_count || 0} 部匹配影片！`, false);
      } catch (err) {
        setStatus("cp-msg", `保存失败：${err.message}`, true);
      }
    });
  }

  if ($("btn-cp-file-trigger") && $("cp-file-input")) {
    $("btn-cp-file-trigger").addEventListener("click", () => $("cp-file-input").click());
    $("cp-file-input").addEventListener("change", async (ev) => {
      const file = ev.target.files && ev.target.files[0];
      if (!file) return;
      setStatus("cp-msg", `正在自动识别「${file.name}」并导入匹配…`, false);
      try {
        const txt = await file.text();
        const nm = file.name.replace(/\.[^.]+$/, "") || "本地导入名单";
        const res = await api("/metadata/creator-packs", {
          method: "POST",
          body: JSON.stringify({
            name: nm,
            pack_format: "auto",
            raw_text: txt,
            retroactive_claim: true,
          }),
        });
        setStatus("cp-msg", `✓ 已导入「${nm}」：自动识别 ${res.entries_parsed || 0} 条 · 补全 ${res.applied || 0} 位 · 认领 ${res.claimed_items || 0} 部影片！`, false);
        loadMetadataProvidersAndPacks();
      } catch (err) {
        setStatus("cp-msg", `导入失败：${err.message}`, true);
      } finally {
        $("cp-file-input").value = "";
      }
    });
  }

  if ($("btn-cp-import")) {
    $("btn-cp-import").addEventListener("click", async () => {
      const name = ($("cp-name").value || "").trim() || "手动导入名单";
      const source_url = $("cp-url").value.trim();
      const raw_text = $("cp-raw").value.trim();
      if (!source_url && !raw_text) {
        setStatus("cp-msg", "请填写远程订阅链接，或直接粘贴名单内容。", true);
        return;
      }
      try {
        const res = await api("/metadata/creator-packs", {
          method: "POST",
          body: JSON.stringify({ name, pack_format: "auto", source_url, raw_text, retroactive_claim: true }),
        });
        $("cp-raw").value = "";
        setStatus("cp-msg", `✓ 已导入「${name}」：自动识别 ${res.entries_parsed || 0} 条 · 补全 ${res.applied || 0} 位 · 认领 ${res.claimed_items || 0} 部影片！`, false);
        loadMetadataProvidersAndPacks();
      } catch (err) {
        setStatus("cp-msg", err.message, true);
      }
    });
  }

  if ($("btn-radar-poll")) {
    $("btn-radar-poll").addEventListener("click", async () => {
      const btn = $("btn-radar-poll");
      btn.disabled = true;
      btn.textContent = "巡检中…";
      try {
        await api("/caretaker/jobs/actor_radar/run", { method: "POST" });
        await loadAiPanel();
      } catch {}
      btn.disabled = false;
      btn.textContent = "🔄 立即巡检新片";
    });
  }

  $("btn-ai-refresh").addEventListener("click", loadAiPanel);
  $("btn-ai-search").addEventListener("click", runSmartSearch);
  $("btn-blindbox-flip").addEventListener("click", () => {
    blindboxFlipped = !blindboxFlipped;
    document.querySelectorAll("#ai-blindbox-grid .blindbox-card").forEach((card) => {
      card.classList.toggle("flipped", blindboxFlipped);
      const img = card.querySelector("img");
      if (img) img.src = blindboxFlipped ? card.dataset.back : card.dataset.front;
    });
  });
  $("btn-radar-follow").addEventListener("click", async () => {
    const nm = $("radar-follow-input").value.trim();
    if (!nm) return;
    const kind = $("radar-sub-kind") ? $("radar-sub-kind").value : "actor";
    const mode = $("radar-sub-mode") ? $("radar-sub-mode").value : "new_only";
    const noise_preset_enabled = $("radar-noise-preset") ? $("radar-noise-preset").checked : true;
    await api("/radar/subscriptions", {
      method: "POST",
      body: JSON.stringify({ kind, target_value: nm, mode, noise_preset_enabled, fetch_avwiki: kind === "actor" }),
    });
    $("radar-follow-input").value = "";
    loadAiPanel();
  });

  // --- Tab 10: 6-Slot Plugins & Native MCP Server (M3) ---

  async function loadEcosystemPanel() {
    try {
      const pRes = await api("/plugins");
      const wrap = $("plugins-list");
      wrap.textContent = "";
      for (const p of pRes.items || []) {
        const card = document.createElement("div");
        card.className = "channel-card";
        const hd = document.createElement("div");
        hd.className = "channel-head";
        hd.innerHTML = `<div><div class="label-strong">${p.name}</div><div class="field-hint">插槽：${p.slot} · v${p.version} · ${p.source_type}</div></div><span class="safe-pill">${p.status === "loaded" ? "✓ 已加载" : p.status}</span>`;
        const desc = document.createElement("div");
        desc.className = "dim";
        desc.style.fontSize = "12px";
        desc.textContent = p.last_error ? `错误隔离：${p.last_error}` : (p.manifest && p.manifest.description) || "";

        // Dynamic config_schema form rendering (P0-3)
        const schemaProps = (p.manifest && p.manifest.config_schema && p.manifest.config_schema.properties) || {};
        const propKeys = Object.keys(schemaProps);
        const cfgInputs = {};
        const cfgForm = document.createElement("div");
        cfgForm.className = "plugin-config-form";
        cfgForm.style.marginTop = "10px";
        cfgForm.style.display = propKeys.length ? "grid" : "none";
        cfgForm.style.gap = "8px";
        for (const key of propKeys) {
          const spec = schemaProps[key] || {};
          const curVal = p.config && p.config[key] !== undefined ? p.config[key] : spec.default;
          const label = document.createElement("label");
          label.style.fontSize = "12px";
          if (spec.type === "boolean") {
            label.className = "toggle-chip";
            const cb = document.createElement("input");
            cb.type = "checkbox";
            cb.checked = !!curVal;
            cfgInputs[key] = { el: cb, type: "boolean" };
            label.appendChild(cb);
            label.appendChild(document.createTextNode(spec.title || key));
          } else if (Array.isArray(spec.enum) && spec.enum.length) {
            label.textContent = spec.title || key;
            const sel = document.createElement("select");
            sel.className = "glass-select";
            for (const opt of spec.enum) {
              const o = document.createElement("option");
              o.value = String(opt);
              o.textContent = String(opt);
              if (String(curVal) === String(opt)) o.selected = true;
              sel.appendChild(o);
            }
            cfgInputs[key] = { el: sel, type: "string" };
            label.appendChild(sel);
          } else {
            label.textContent = spec.title || key;
            const inp = document.createElement("input");
            inp.type = spec.format === "password" ? "password" : (spec.type === "integer" || spec.type === "number") ? "number" : "text";
            inp.value = curVal !== undefined && curVal !== null ? String(curVal) : "";
            if (spec.format === "password" && p.config && p.config[`_has_${key}`]) {
              inp.placeholder = "已保存密钥（留空保持不变）";
            }
            cfgInputs[key] = { el: inp, type: spec.type || "string" };
            label.appendChild(inp);
          }
          cfgForm.appendChild(label);
        }

        const row = document.createElement("div");
        row.className = "row-actions tight";
        const toggleBtn = document.createElement("button");
        toggleBtn.className = "glass-btn";
        toggleBtn.textContent = p.enabled ? "停用插件" : "启用插件";
        toggleBtn.addEventListener("click", async () => {
          await api(`/plugins/${encodeURIComponent(p.plugin_id)}`, {
            method: "PUT",
            body: JSON.stringify({ enabled: !p.enabled }),
          });
          showNotice("eco-msg", `✓ 已${p.enabled ? "停用" : "启用"}插件「${p.name}」并完成热重载。`, false);
          loadEcosystemPanel();
          loadContentTypeChips();
        });
        row.appendChild(toggleBtn);
        if (propKeys.length) {
          const saveCfgBtn = document.createElement("button");
          saveCfgBtn.className = "btn-primary avera-cta-primary";
          saveCfgBtn.textContent = "保存插件配置";
          saveCfgBtn.addEventListener("click", async () => {
            const nextCfg = {};
            for (const [k, meta] of Object.entries(cfgInputs)) {
              if (meta.type === "boolean") nextCfg[k] = !!meta.el.checked;
              else if (meta.type === "integer") nextCfg[k] = parseInt(meta.el.value || "0", 10);
              else if (meta.type === "number") nextCfg[k] = parseFloat(meta.el.value || "0");
              else nextCfg[k] = meta.el.value.trim();
            }
            try {
              await api(`/plugins/${encodeURIComponent(p.plugin_id)}`, {
                method: "PUT",
                body: JSON.stringify({ config: nextCfg }),
              });
              showNotice("eco-msg", `✓ 已保存插件「${p.name}」配置并热重载生效。`, false);
              loadEcosystemPanel();
            } catch (err) {
              showNotice("eco-msg", err.message, true);
            }
          });
          row.appendChild(saveCfgBtn);
        }
        card.appendChild(hd);
        card.appendChild(desc);
        if (propKeys.length) card.appendChild(cfgForm);
        card.appendChild(row);
        wrap.appendChild(card);
      }

      const origin = window.location.origin;
      let onboarding = null;
      try {
        onboarding = await api("/mcp/onboarding");
      } catch {}
      const claudeCfg = (onboarding && onboarding.clients && onboarding.clients.claude_desktop && onboarding.clients.claude_desktop.config) || {
        mcpServers: { avera: { url: `${origin}/mcp`, headers: { Authorization: "Bearer <在此填入上方生成的作用域令牌>" } } },
      };
      const cursorCfg = (onboarding && onboarding.clients && onboarding.clients.cursor && onboarding.clients.cursor.config) || claudeCfg;
      $("mcp-snippet").textContent = JSON.stringify(claudeCfg, null, 2);
      if ($("btn-mcp-copy-claude")) {
        $("btn-mcp-copy-claude").onclick = () => {
          navigator.clipboard && navigator.clipboard.writeText(JSON.stringify(claudeCfg, null, 2));
          showNotice("eco-msg", "✓ 已复制 Claude Desktop / Antigravity MCP 配置 JSON。", false);
        };
      }
      if ($("btn-mcp-copy-cursor")) {
        $("btn-mcp-copy-cursor").onclick = () => {
          navigator.clipboard && navigator.clipboard.writeText(JSON.stringify(cursorCfg, null, 2));
          showNotice("eco-msg", "✓ 已复制 Cursor / Codex MCP 配置 JSON。", false);
        };
      }
      const pWrap = $("mcp-prompt-cards");
      if (pWrap && onboarding && onboarding.prompt_cards) {
        pWrap.textContent = "";
        for (const pc of onboarding.prompt_cards) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "chip";
          btn.textContent = `✨ ${pc.title}`;
          btn.title = pc.prompt;
          btn.addEventListener("click", () => {
            navigator.clipboard && navigator.clipboard.writeText(pc.prompt);
            showNotice("eco-msg", `✓ 已复制提示词「${pc.title}」，直接粘贴给你的外部 AI 助手即可遥控本屏！`, false);
          });
          pWrap.appendChild(btn);
        }
      }
    } catch {}
  }

  // --- Jvedio 1-Click SQLite Importer ---
  let pendingJvedioFile = null;
  if ($("btn-jvedio-pick") && $("jvedio-file-input")) {
    $("btn-jvedio-pick").addEventListener("click", () => $("jvedio-file-input").click());
    $("jvedio-file-input").addEventListener("change", async (ev) => {
      const f = ev.target.files && ev.target.files[0];
      if (!f) return;
      pendingJvedioFile = f;
      setStatus("jvedio-msg", `正在只读解析「${f.name}」…`, false);
      try {
        const fd = new FormData();
        fd.append("file", f);
        const resp = await fetch("/api/v1/migration/jvedio/upload?dry_run=true", {
          method: "POST",
          body: fd,
          credentials: "same-origin",
          headers: csrfToken ? { "X-AVera-CSRF": csrfToken } : {},
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "解析失败");
        const pv = $("jvedio-preview");
        if (pv) {
          pv.classList.remove("hidden");
          pv.textContent = data.hint || `已识别 ${data.total_records} 条记录`;
        }
        if ($("btn-jvedio-run")) $("btn-jvedio-run").classList.remove("hidden");
        setStatus("jvedio-msg", `✓ 预检完成：${data.total_records} 条（命中片库 ${data.matched_in_catalog} · 留档 ${data.ghost_records}）。`, false);
      } catch (err) {
        setStatus("jvedio-msg", `解析失败：${err.message}`, true);
      } finally {
        $("jvedio-file-input").value = "";
      }
    });
  }
  if ($("btn-jvedio-run")) {
    $("btn-jvedio-run").addEventListener("click", async () => {
      if (!pendingJvedioFile) return;
      const btn = $("btn-jvedio-run");
      btn.disabled = true;
      setStatus("jvedio-msg", "正在无损迁入收藏、评分、标签与笔记…", false);
      try {
        const fd = new FormData();
        fd.append("file", pendingJvedioFile);
        const resp = await fetch("/api/v1/migration/jvedio/upload?dry_run=false", {
          method: "POST",
          body: fd,
          credentials: "same-origin",
          headers: csrfToken ? { "X-AVera-CSRF": csrfToken } : {},
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "迁入失败");
        setStatus("jvedio-msg", `✓ ${data.hint}`, false);
        btn.classList.add("hidden");
      } catch (err) {
        setStatus("jvedio-msg", `迁入失败：${err.message}`, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  // --- Mirror Pool 1-Click Concurrent Speed-Test & Auto-Switch ---
  if ($("btn-mirror-speedtest")) {
    $("btn-mirror-speedtest").addEventListener("click", async () => {
      const btn = $("btn-mirror-speedtest");
      btn.disabled = true;
      setStatus("rules-msg", "正在并发测速全部刮削镜像并自动切至最快可用源…", false);
      try {
        const res = await api("/scraper/mirrors/speed-test", {
          method: "POST",
          body: JSON.stringify({ source: "all", auto_switch: true }),
        });
        const wrap = $("mirror-results");
        if (wrap) {
          wrap.textContent = "";
          wrap.classList.remove("hidden");
          for (const [src, lst] of Object.entries(res.results || {})) {
            const best = (lst || [])[0];
            const row = document.createElement("div");
            row.className = "triage-item";
            row.innerHTML = `<div><strong>${best && best.ok ? "✅" : "⚠️"} ${src}</strong><div class="dim" style="font-size:12px;">当前优选：${(res.active && res.active[src]) || "无"} · ${(lst || []).map((x) => `${x.url} (${x.message})`).join(" | ")}</div></div>`;
            wrap.appendChild(row);
          }
        }
        const swN = Object.keys(res.switched || {}).length;
        setStatus("rules-msg", swN > 0 ? `✓ 测速完成并已自动切换 ${swN} 个更快镜像源。` : "✓ 测速完成，当前镜像已是优选。", false);
      } catch (err) {
        setStatus("rules-msg", `测速失败：${err.message}`, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  // --- Empty Dir & Orphan NFO/Image Cleanup (Dry-Run Preview -> Same-Volume Recycle Bin) ---
  let pendingHkPaths = [];
  if ($("btn-hk-preview")) {
    $("btn-hk-preview").addEventListener("click", async () => {
      const btn = $("btn-hk-preview");
      btn.disabled = true;
      setStatus("hk-msg", "正在扫描本地媒体库空目录与孤儿残留…", false);
      try {
        const res = await api("/housekeeping/preview");
        const items = [...(res.empty_dirs || []), ...(res.orphan_files || [])];
        pendingHkPaths = items.map((x) => x.path);
        const wrap = $("hk-list");
        if (wrap) {
          wrap.textContent = "";
          for (const it of items.slice(0, 60)) {
            const row = document.createElement("div");
            row.className = "triage-item";
            row.innerHTML = `<div><strong>${it.kind === "empty_dir" ? "📂 空目录" : "📄 孤儿文件"}</strong> · ${it.path}<div class="dim" style="font-size:12px;">${it.library_name} · ${it.reason}</div></div>`;
            wrap.appendChild(row);
          }
        }
        if ($("btn-hk-exec")) $("btn-hk-exec").classList.toggle("hidden", !items.length);
        setStatus("hk-msg", items.length ? `发现 ${res.empty_dir_count} 个空目录与 ${res.orphan_file_count} 个孤儿残留（点击右侧按钮安全移入同卷回收站）。` : "✓ 本地媒体库很干净，没有空目录或孤儿残留！", false);
      } catch (err) {
        setStatus("hk-msg", `扫描失败：${err.message}`, true);
      } finally {
        btn.disabled = false;
      }
    });
  }
  if ($("btn-hk-exec")) {
    $("btn-hk-exec").addEventListener("click", async () => {
      if (!pendingHkPaths.length) return;
      const btn = $("btn-hk-exec");
      btn.disabled = true;
      try {
        const res = await api("/housekeeping/execute", {
          method: "POST",
          body: JSON.stringify({ paths: pendingHkPaths, dry_run: false }),
        });
        if (res.read_only) {
          setStatus("hk-msg", res.read_only_hint || "只读盘已拦截硬删。", true);
        } else {
          setStatus("hk-msg", `✓ 已安全移入同卷回收站 ${res.moved_count || 0} 项（可随时还原）。`, false);
          pendingHkPaths = [];
          btn.classList.add("hidden");
          if ($("hk-list")) $("hk-list").textContent = "";
        }
      } catch (err) {
        setStatus("hk-msg", `清理失败：${err.message}`, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  // --- Multi-Source Federated Discovery Search ---
  if ($("btn-fed-search")) {
    $("btn-fed-search").addEventListener("click", async () => {
      const q = ($("fed-search-input") ? $("fed-search-input").value : "").trim();
      if (!q) return;
      const wrap = $("fed-search-results");
      if (wrap) wrap.innerHTML = '<div class="dim">正在多源并发聚合搜索…</div>';
      try {
        const res = await api(`/discover/federated?q=${encodeURIComponent(q)}`);
        if (!wrap) return;
        wrap.textContent = "";
        const items = res.items || [];
        if (!items.length) {
          wrap.innerHTML = '<div class="dim">暂未匹配到相关条目。</div>';
          return;
        }
        for (const it of items.slice(0, 20)) {
          const row = document.createElement("div");
          row.className = "triage-item";
          const ltxHint = it.can_upgrade_ltx ? " · ⬆️ 可升 LTX/无码" : "";
          row.innerHTML = `<div><strong>${it.canonical_key}</strong> ${it.title || ""}<div class="dim" style="font-size:12px;">状态：${it.status_label}${ltxHint} · 来源：${(it.sources || []).join(", ")}</div></div>`;
          wrap.appendChild(row);
        }
      } catch (err) {
        if (wrap) wrap.textContent = `搜索失败：${err.message}`;
      }
    });
  }

  // --- Detail Modal: On-Demand AI Subtitle Translate, 720p HD GIF Export & `[交给我的 AI 助手 ↗]` ---
  async function triggerAiSubTranslate(mode) {
    if (!currentDetailItem) return;
    setStatus("det-msg", mode === "bilingual" ? "正在调用 AI 精译中日双语字幕（首次按片长需数十秒，译后永久缓存）…" : "正在调用 AI 精译中文字幕（译后永久缓存）…", false);
    try {
      const res = await api("/subtitles/translate", {
        method: "POST",
        body: JSON.stringify({ canonical_key: currentDetailItem.canonical_key, mode }),
      });
      setStatus("det-msg", `✓ ${res.hint || "字幕精译完成"}`, false);
    } catch (err) {
      setStatus("det-msg", `精译失败：${err.message}`, true);
    }
  }
  if ($("btn-det-sub-zh")) $("btn-det-sub-zh").addEventListener("click", () => triggerAiSubTranslate("zh"));
  if ($("btn-det-sub-bi")) $("btn-det-sub-bi").addEventListener("click", () => triggerAiSubTranslate("bilingual"));

  ["btn-det-gif-3", "btn-det-gif-5", "btn-det-gif-8"].forEach((bid) => {
    const b = $(bid);
    if (!b) return;
    b.addEventListener("click", async () => {
      if (!currentDetailItem) return;
      const dur = Number(b.dataset.gifSec || 5);
      const vid = $("player-video");
      const ss = vid && !Number.isNaN(vid.currentTime) ? vid.currentTime : 0;
      setStatus("det-msg", `正在从 ${Math.floor(ss)}s 截取 ${dur}s 720p 高清 GIF…`, false);
      try {
        const res = await api(`/items/${currentDetailItem.id}/gif`, {
          method: "POST",
          body: JSON.stringify({ start_sec: ss, duration_sec: dur }),
        });
        setStatus("det-msg", `✓ 已生成 ${dur}s 720p GIF（${Math.round((res.size_bytes || 0) / 1024)} KB），正在下载…`, false);
        if (res.download_url) window.open(res.download_url, "_blank");
      } catch (err) {
        setStatus("det-msg", `截取 GIF 失败：${err.message}`, true);
      }
    });
  });

  if ($("btn-det-handoff-ai")) {
    $("btn-det-handoff-ai").addEventListener("click", async () => {
      if (!currentDetailItem) return;
      const vid = $("player-video");
      const ms = vid && !Number.isNaN(vid.currentTime) ? Math.floor(vid.currentTime * 1000) : 0;
      try {
        await api("/client-context", {
          method: "PUT",
          body: JSON.stringify({
            page: "detail",
            item_id: currentDetailItem.id,
            canonical_key: currentDetailItem.canonical_key,
            title: currentDetailItem.title || "",
            playback_ms: ms,
            device: "web",
          }),
        });
        const promptTxt = `我正在 AVera 看「${currentDetailItem.canonical_key} ${currentDetailItem.title || ""}」（已同步上下文），帮我看看字幕/演员/类似风格推荐，并直接推到我屏幕上。`;
        navigator.clipboard && navigator.clipboard.writeText(promptTxt);
        setStatus("det-msg", "✓ 已把当前影片焦点同步给外部 AI 助手并复制提示词！切去 Claude / Antigravity 粘贴即可直接联动本屏。", false);
      } catch (err) {
        setStatus("det-msg", `同步上下文失败：${err.message}`, true);
      }
    });
  }

  // --- Live SSE Remote Canvas Receiver (`GET /api/v1/events/stream`) ---
  function renderAiStageModal(stage) {
    const modal = $("ai-stage-modal");
    if (!modal || !stage) return;
    if ($("ai-stage-title")) $("ai-stage-title").textContent = `✨ ${stage.title || "AI 实时画布"}`;
    if ($("ai-stage-badge")) $("ai-stage-badge").textContent = `${stage.view_type || "stage"} · ${stage.stage_id || ""}`;
    const body = $("ai-stage-body");
    if (body) {
      body.textContent = "";
      const pl = stage.payload || {};
      const pre = document.createElement("pre");
      pre.className = "output-box";
      pre.textContent = JSON.stringify(pl, null, 2);
      body.appendChild(pre);
    }
    modal.classList.remove("hidden");
  }
  if ($("btn-ai-stage-close")) {
    $("btn-ai-stage-close").addEventListener("click", () => $("ai-stage-modal") && $("ai-stage-modal").classList.add("hidden"));
  }
  if ($("mcp-live-canvas-toggle")) {
    $("mcp-live-canvas-toggle").addEventListener("change", async (ev) => {
      try {
        await api("/events/live-canvas", { method: "PUT", body: JSON.stringify({ enabled: !!ev.target.checked }) });
      } catch {}
    });
  }
  function connectAiCanvasSse() {
    if (typeof EventSource === "undefined") return;
    try {
      const es = new EventSource("/api/v1/events/stream?device_id=web");
      es.addEventListener("ready", () => {
        if ($("mcp-sse-status")) $("mcp-sse-status").textContent = "🟢 SSE 实时画布已连线";
      });
      es.addEventListener("ai_present", (ev) => {
        try {
          const st = JSON.parse(ev.data);
          renderAiStageModal(st);
        } catch {}
      });
      es.onerror = () => {
        if ($("mcp-sse-status")) $("mcp-sse-status").textContent = "⚪ SSE 重连中…";
      };
    } catch {}
  }
  // Check URL `?ai_stage=<id>` deep-link fallback on page load
  const _urlStage = new URLSearchParams(window.location.search).get("ai_stage");
  if (_urlStage) {
    api(`/ai-stage/${encodeURIComponent(_urlStage)}`).then((r) => r && r.stage && renderAiStageModal(r.stage)).catch(() => {});
  }
  setTimeout(connectAiCanvasSse, 1500);

  $("btn-plugins-reload").addEventListener("click", async () => {
    const res = await api("/plugins/reload", { method: "POST" });
    showNotice("eco-msg", `✓ 插件热重载完成：已加载 ${res.loaded} · 已停用 ${res.disabled} · 错误隔离 ${res.failed}。`, false);
    loadEcosystemPanel();
    loadContentTypeChips();
  });

  $("btn-mcp-issue").addEventListener("click", async () => {
    try {
      const res = await api("/auth/tokens", {
        method: "POST",
        body: JSON.stringify({
          name: $("mcp-tok-name").value.trim() || "AVera Client",
          scope: $("mcp-tok-scope").value,
        }),
      });
      const out = $("mcp-token-out");
      out.classList.remove("hidden");
      out.textContent = `权限作用域：${res.scope}\n一次性明文令牌（请立即复制，刷新后不再显示）：\n${res.token}`;
      showNotice("eco-msg", `✓ 已签发 ${res.scope} 作用域令牌，可用于油猴伴侣或 MCP 客户端连接。`, false);
    } catch (err) {
      showNotice("eco-msg", err.message, true);
    }
  });

  init();
})();
