import React, { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Activity,
  AlertTriangle,
  ArrowRightLeft,
  CheckCircle2,
  ClipboardCopy,
  Database,
  HardDrive,
  PauseCircle,
  Play,
  RefreshCw,
  Server,
  ShieldCheck,
  Sparkles,
  Upload,
  Users,
} from 'lucide-react';
import {
  cancelMediaSlim,
  cancelMigrationJob,
  createV1Library,
  fetchCaretakerDigest,
  fetchIncidentDiagnostics,
  fetchMediaSlimProgress,
  fetchMigrationAutoDetect,
  fetchMigrationProgress,
  mergeCaretakerActors,
  previewEmbyViewsV1,
  repairMigrationPosters,
  resumeMigrationJob,
  runCaretakerJob,
  runMigrationDryRun,
  runMigrationExecute,
  runMigrationIncremental,
  scanV1Library,
  startMediaSlim,
  updateCaretakerJob,
  uploadJvedioDb,
  type MediaSlimProgress,
  type MigrationProgressState,
  type MigrationResult,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

const TABLE_LABELS: Record<string, string> = {
  favorites: '收藏影片',
  history: '观看进度',
  watch_later: '稍后再看',
  user_ratings: '个人评分',
  user_comments: '我的影评',
  annotations: '时间轴亮点',
  collections: '自建片单',
  collection_items: '片单关联',
  meta_override: '手改锁定',
  subtitle_owned: '外挂字幕',
  media_palettes: '氛围色卡',
  media_chapters: 'AI 章节',
  story_scripts: '轻小说',
  pending_pick: '待选清单',
  translations_backfill: '翻译缓存',
  amane_facet_favorites: '维度收藏',
  amane_actor_favorites: '演员收藏',
  img_dims: '图片尺寸缓存',
  name_pinyin: '拼音索引',
  still_attrs: '剧照标签',
  still_embeddings: '剧照向量',
};

/* =========================================================================
 * 可复用组件：图库无损瘦身进度卡（刷新不断线，可在搬家向导与片库页共用）
 * ========================================================================= */
export const MediaSlimmerCard: React.FC = () => {
  const { pushToast } = useApp();
  const [prog, setProg] = useState<MediaSlimProgress | null>(null);
  const [busy, setBusy] = useState(false);

  const poll = async () => {
    try {
      const p = await fetchMediaSlimProgress();
      setProg(p);
      return p;
    } catch {
      return null;
    }
  };

  useEffect(() => {
    void poll();
  }, []);

  useEffect(() => {
    if (!prog?.running) return;
    const id = window.setInterval(() => {
      void poll();
    }, 1800);
    return () => window.clearInterval(id);
  }, [prog?.running]);

  const pct = Math.max(0, Math.min(100, Number(prog?.percent || 0)));
  const savedGb =
    typeof prog?.saved_gb === 'number'
      ? prog.saved_gb
      : typeof prog?.saved_bytes === 'number'
        ? prog.saved_bytes / (1024 * 1024 * 1024)
        : 0;

  return (
    <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-xs font-semibold text-white flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 text-[var(--ink)]" /> 剧照与缓存无损瘦身（WebP 轻量压缩）
          </div>
          <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
            清理孤儿/重复图并将老旧大体积 JPG 转为高清 WebP，不影响全部剧照与向量检索
          </div>
        </div>
        <div className="flex items-center gap-2">
          {prog?.running ? (
            <GlassCapsule
              size="sm"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await cancelMediaSlim();
                  pushToast('已发送安全暂停信号，正在收尾当前文件', 'info');
                  await poll();
                } finally {
                  setBusy(false);
                }
              }}
            >
              <PauseCircle className="w-3.5 h-3.5" /> 安全暂停
            </GlassCapsule>
          ) : (
            <PrimaryCta
              size="sm"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await startMediaSlim();
                  if (r.progress) setProg(r.progress);
                  else await poll();
                  pushToast('后台无损瘦身已启动（刷新页面不会中断）', 'accent');
                } catch (e) {
                  pushToast(e instanceof Error ? e.message : '启动瘦身失败', 'danger');
                } finally {
                  setBusy(false);
                }
              }}
            >
              <HardDrive className="w-3.5 h-3.5" /> 开始无损瘦身
            </PrimaryCta>
          )}
        </div>
      </div>

      {prog && (prog.running || prog.status === 'done' || prog.status === 'cancelled' || (prog.converted || 0) > 0) ? (
        <div className="space-y-1.5 text-[11px]">
          <div className="flex items-center justify-between text-[var(--text-dim)]">
            <span>{prog.phase_label || (prog.running ? '正在压缩剧照…' : prog.status === 'done' ? '瘦身已完成' : '已安全暂停')}</span>
            <span className="tabular-nums text-white font-semibold">
              {pct.toFixed(0)}% · 已省 {savedGb.toFixed(2)} GB
            </span>
          </div>
          <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
            <div
              className="h-full rounded-full bg-gradient-to-r from-[var(--accent)] to-[var(--ink)] transition-all duration-300"
              style={{ width: `${pct}%` }}
            />
          </div>
          <div className="text-[10px] text-[var(--text-faint)] flex flex-wrap gap-3 tabular-nums">
            <span>已扫：{prog.scanned ?? 0}{prog.total ? ` / ${prog.total}` : ''}</span>
            <span>转 WebP：{prog.converted ?? 0} 张</span>
            <span>清孤儿/重复：{prog.removed_orphans ?? 0} 张</span>
          </div>
        </div>
      ) : null}
    </div>
  );
};

type MigrationPlatform = 'amane' | 'emby' | 'jvedio';

export const MigrationWizardPanel: React.FC = () => {
  const qc = useQueryClient();
  const { capabilities, pushToast } = useApp();
  const [platform, setPlatform] = useState<MigrationPlatform>('amane');

  // --- Amane 搬家（自动识别 + 刷新不丢进度 + 断点续传 + 边搬边省空间）---
  const [legacyDir, setLegacyDir] = useState(capabilities?.storage?.default_legacy_dir || '');
  const [legacyUserDir, setLegacyUserDir] = useState(capabilities?.storage?.default_legacy_user_dir || '');
  const [translationsDb, setTranslationsDb] = useState('');
  const [showAdvPath, setShowAdvPath] = useState(false);
  const [smartWebp, setSmartWebp] = useState(true);
  const [busy, setBusy] = useState(false);
  const [errMsg, setErrMsg] = useState('');
  const [autoInfo, setAutoInfo] = useState<{ ready: boolean; variant?: string; has_amane_db?: boolean; has_user_db?: boolean; has_resources?: boolean } | null>(null);
  const [prog, setProg] = useState<MigrationProgressState | null>(null);
  const [result, setResult] = useState<MigrationResult | null>(null);

  // --- Emby / Jellyfin 只读导入 ---
  const [embyUrl, setEmbyUrl] = useState('');
  const [embyKey, setEmbyKey] = useState('');
  const [embyUser, setEmbyUser] = useState('');
  const [embyMemoryOnly, setEmbyMemoryOnly] = useState(true);
  const [embyViews, setEmbyViews] = useState<Array<{ id: string; name: string; item_count?: number; recommended_nsfw?: boolean }>>([]);
  const [embySelectedIds, setEmbySelectedIds] = useState<string[]>([]);
  const [embyBusy, setEmbyBusy] = useState(false);

  // --- Jvedio .sqlite 上传预检导入 ---
  const jvInputRef = useRef<HTMLInputElement | null>(null);
  const [jvFile, setJvFile] = useState<File | null>(null);
  const [jvBusy, setJvBusy] = useState(false);
  const [jvPreview, setJvPreview] = useState<Record<string, unknown> | null>(null);

  const pollProgress = async () => {
    try {
      const p = await fetchMigrationProgress();
      setProg(p);
      if (p.result && !p.running) {
        setResult(p.result);
      }
      return p;
    } catch {
      return null;
    }
  };

  useEffect(() => {
    void (async () => {
      try {
        const det = await fetchMigrationAutoDetect();
        setAutoInfo(det);
        if (det.legacy_dir && !legacyDir) setLegacyDir(det.legacy_dir);
        if (det.legacy_user_dir && !legacyUserDir) setLegacyUserDir(det.legacy_user_dir);
      } catch {
        // ignore
      }
      await pollProgress();
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!prog?.running) return;
    const id = window.setInterval(() => {
      void pollProgress();
    }, 1500);
    return () => window.clearInterval(id);
  }, [prog?.running]);

  const startAmaneJob = async (kind: 'dry' | 'run' | 'inc') => {
    setBusy(true);
    setErrMsg('');
    try {
      const payload = {
        legacy_dir: legacyDir.trim(),
        legacy_user_dir: legacyUserDir.trim(),
        translations_db_path: translationsDb.trim(),
        link_mode: 'copy',
        include_resources: true,
        resources_mode: smartWebp ? 'smart_webp' : 'referenced_only',
        async_mode: true,
      };
      const res =
        kind === 'dry'
          ? await runMigrationDryRun(payload)
          : kind === 'run'
            ? await runMigrationExecute(payload)
            : await runMigrationIncremental(payload);
      if (res.progress) {
        setProg(res.progress);
      } else {
        await pollProgress();
      }
      if (!res.accepted) setResult(res);
      pushToast(
        kind === 'dry'
          ? '后台干跑体检已启动（刷新页面不会中断）'
          : kind === 'run'
            ? '后台无损搬家已启动，刷新页面可随时回来查看进度'
            : '增量追平已启动',
        'accent',
      );
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : '启动搬家失败');
    } finally {
      setBusy(false);
    }
  };

  const handleEmbyConnect = async () => {
    if (!embyUrl.trim() || !embyKey.trim()) {
      pushToast('请填写 Emby / Jellyfin 服务器地址与 API Key', 'danger');
      return;
    }
    setEmbyBusy(true);
    try {
      const res = await previewEmbyViewsV1({
        base_url: embyUrl.trim(),
        api_key: embyKey.trim(),
        username: embyUser.trim() || undefined,
      });
      const views = (res.views || []) as Array<{ id: string; name: string; item_count?: number; recommended_nsfw?: boolean }>;
      setEmbyViews(views);
      setEmbySelectedIds(views.filter((v) => v.recommended_nsfw).map((v) => v.id));
      pushToast(`已连接，发现 ${views.length} 个媒体库，请勾选要导入的库`, 'accent');
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '连接 Emby / Jellyfin 失败', 'danger');
    } finally {
      setEmbyBusy(false);
    }
  };

  const handleEmbyImport = async () => {
    if (embySelectedIds.length === 0) {
      pushToast('请至少勾选 1 个要导入的媒体库', 'danger');
      return;
    }
    setEmbyBusy(true);
    try {
      const libKey = `emby_${Date.now().toString(36)}`;
      await createV1Library({
        library_key: libKey,
        name: embyMemoryOnly ? 'Emby 观影记忆同步' : 'Emby 媒体库',
        provider: 'emby',
        root_path: embyUrl.trim(),
        read_only: true,
        config: {
          base_url: embyUrl.trim(),
          api_key: embyKey.trim(),
          username: embyUser.trim(),
          included_view_ids: embySelectedIds,
          memory_only: embyMemoryOnly,
        },
      });
      await scanV1Library(libKey);
      pushToast('已创建 Emby 只读接入并开始同步', 'accent');
      void qc.invalidateQueries({ queryKey: ['v1-libs'] });
    } catch (e) {
      pushToast(e instanceof Error ? e.message : 'Emby 导入失败', 'danger');
    } finally {
      setEmbyBusy(false);
    }
  };

  const handleJvedio = async (dryRun: boolean) => {
    if (!jvFile) {
      pushToast('请先选择 Jvedio 的 .sqlite 数据库文件', 'danger');
      return;
    }
    setJvBusy(true);
    try {
      const res = await uploadJvedioDb(jvFile, dryRun);
      setJvPreview(res);
      pushToast(dryRun ? 'Jvedio 预检完成，核对无误后点击「确认无损迁入」' : 'Jvedio 数据已无损迁入 AVera！', 'accent');
      if (!dryRun) void qc.invalidateQueries({ queryKey: ['v1-libs'] });
    } catch (e) {
      pushToast(e instanceof Error ? e.message : 'Jvedio 解析失败', 'danger');
    } finally {
      setJvBusy(false);
    }
  };

  const effectiveResult = result || (prog?.result ?? null);
  const rawCounts = (effectiveResult?.tables || effectiveResult?.summary || {}) as Record<string, unknown>;
  const reconEntries = Object.entries((effectiveResult?.reconciliation || {}) as Record<string, { migrated?: number; legacy?: number }>);
  const displayCounts: Array<[string, string]> =
    reconEntries.length > 0
      ? reconEntries
          .filter(([, v]) => (v.migrated || 0) > 0 || (v.legacy || 0) > 0)
          .map(([k, v]) => [k, `${v.migrated ?? v.legacy ?? 0}`])
      : Object.entries(rawCounts).map(([k, v]) => [k, String(v)]);

  const pct = Math.max(0, Math.min(100, Number(prog?.percent || 0)));

  return (
    <div className="space-y-5">
      <div className="text-xs text-[var(--text-dim)] flex flex-wrap items-center justify-between gap-2">
        <span>全程只读原库、绝不破坏原文件；用不习惯随时回原软件继续用。</span>
        {prog?.running ? (
          <span className="px-2.5 py-0.5 rounded-full bg-[rgba(var(--accent-rgb),0.2)] text-[var(--ink)] font-semibold">
            后台任务进行中 {pct.toFixed(0)}%
          </span>
        ) : null}
      </div>

      {/* 平台身份选择卡片 */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {[
          {
            id: 'amane' as MigrationPlatform,
            icon: ArrowRightLeft,
            title: '我是 Amane 用户',
            desc: '支持上游 Amane 与 Amane-Harmony，完整搬运影片、收藏、字幕、AI 章节与翻译缓存',
          },
          {
            id: 'emby' as MigrationPlatform,
            icon: Server,
            title: '我是 Emby / Jellyfin 用户',
            desc: '精准勾选指定媒体库（屏蔽正经电影剧集），只读导入多年观影记忆与评分',
          },
          {
            id: 'jvedio' as MigrationPlatform,
            icon: Database,
            title: '我是 Jvedio 用户',
            desc: '直接上传本地 .sqlite 库文件，自动迁入番号元数据、收藏与个人标签',
          },
        ].map((card) => {
          const Icon = card.icon;
          const active = platform === card.id;
          return (
            <button
              key={card.id}
              type="button"
              onClick={() => setPlatform(card.id)}
              className={[
                'p-4 rounded-2xl border text-left transition-all cursor-pointer space-y-1.5',
                active
                  ? 'bg-[rgba(var(--accent-rgb),0.16)] border-[rgba(var(--ink-rgb),0.55)] edge-light edge-light-accent'
                  : 'bg-white/[0.03] border-[var(--stroke)] hover:border-white/25',
              ].join(' ')}
            >
              <div className="flex items-center gap-2 text-xs font-bold text-white">
                <Icon className="w-4 h-4 text-[var(--ink)]" />
                {card.title}
              </div>
              <div className="text-[11px] text-[var(--text-dim)] leading-relaxed">{card.desc}</div>
            </button>
          );
        })}
      </div>

      {/* ==================== 1. Amane 搬家面板 ==================== */}
      {platform === 'amane' ? (
        <div className="space-y-4">
          <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex items-center gap-2">
                <span className={`w-2 h-2 rounded-full ${autoInfo?.ready ? 'bg-emerald-400' : 'bg-amber-400'}`} />
                <span className="text-white font-semibold">
                  {autoInfo?.ready
                    ? `已自动识别旧版目录${autoInfo.has_user_db ? '（Amane-Harmony 完整版）' : '（上游 Amane）'}`
                    : '未检测到默认挂载目录，请展开下方填写路径'}
                </span>
              </div>
              <button
                type="button"
                onClick={() => setShowAdvPath((v) => !v)}
                className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
              >
                {showAdvPath ? '收起路径' : '高级路径设置'}
              </button>
            </div>

            {showAdvPath || !autoInfo?.ready ? (
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 text-xs pt-1">
                <input
                  value={legacyDir}
                  onChange={(e) => setLegacyDir(e.target.value)}
                  placeholder="旧版 amane 数据目录（含 amane.db）"
                  className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                />
                <input
                  value={legacyUserDir}
                  onChange={(e) => setLegacyUserDir(e.target.value)}
                  placeholder="旧版 amane-user 目录（留空自动识别）"
                  className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                />
                <input
                  value={translationsDb}
                  onChange={(e) => setTranslationsDb(e.target.value)}
                  placeholder="可选 translations.db（留空自动查找）"
                  className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                />
              </div>
            ) : null}

            <label className="inline-flex items-center gap-2 text-xs text-[var(--text-dim)] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={smartWebp}
                onChange={(e) => setSmartWebp(e.target.checked)}
                className="accent-[var(--accent)]"
              />
              <span>边搬边无损省空间（自动去重并转为高清 WebP，跳过未引用垃圾图 · 推荐）</span>
            </label>

            {errMsg ? (
              <div className="p-3 rounded-xl bg-[rgba(255,90,90,0.12)] border border-[rgba(255,90,90,0.3)] text-xs text-[var(--danger)]">
                {errMsg}
              </div>
            ) : null}

            <div className="flex flex-wrap items-center gap-2">
              {prog?.running ? (
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    await cancelMigrationJob();
                    pushToast('已请求安全暂停，当前阶段收尾后停止（已完成进度自动保留）', 'info');
                    await pollProgress();
                  }}
                >
                  <PauseCircle className="w-3.5 h-3.5" /> 安全暂停
                </GlassCapsule>
              ) : (
                <>
                  {prog?.can_resume ? (
                    <PrimaryCta
                      size="sm"
                      disabled={busy}
                      onClick={async () => {
                        setBusy(true);
                        try {
                          const r = await resumeMigrationJob();
                          if (r.progress) setProg(r.progress);
                          else await pollProgress();
                          pushToast('已从断点续传（已完成阶段直接跳过）', 'accent');
                        } catch (e) {
                          setErrMsg(e instanceof Error ? e.message : '断点续传失败');
                        } finally {
                          setBusy(false);
                        }
                      }}
                    >
                      <Play className="w-3.5 h-3.5" /> 继续上次搬家（跳过已完成）
                    </PrimaryCta>
                  ) : null}
                  <GlassCapsule size="sm" disabled={busy} onClick={() => void startAmaneJob('dry')}>
                    <ShieldCheck className="w-3.5 h-3.5" /> ① 干跑体检（零写入）
                  </GlassCapsule>
                  <PrimaryCta size="sm" disabled={busy} onClick={() => void startAmaneJob('run')}>
                    <ArrowRightLeft className="w-3.5 h-3.5" /> ② 开始无损搬家
                  </PrimaryCta>
                  <GlassCapsule size="sm" disabled={busy} onClick={() => void startAmaneJob('inc')}>
                    <RefreshCw className="w-3.5 h-3.5" /> ③ 增量追平最新记录
                  </GlassCapsule>
                  <GlassCapsule
                    size="sm"
                    disabled={busy}
                    onClick={async () => {
                      setBusy(true);
                      try {
                        const r = await repairMigrationPosters();
                        pushToast(`旧版封面补齐完成（修复 ${String((r as { repaired?: number }).repaired ?? 0)} 部）`, 'accent');
                      } catch (e) {
                        pushToast(e instanceof Error ? e.message : '补齐失败', 'danger');
                      } finally {
                        setBusy(false);
                      }
                    }}
                  >
                    补齐旧版封面
                  </GlassCapsule>
                </>
              )}
            </div>
          </div>

          {/* 后台持久进度条（刷新页面自动恢复） */}
          {prog && (prog.running || (prog.stages && prog.stages.length > 0) || prog.phase_label) ? (
            <div className="p-4 rounded-2xl bg-black/30 border border-[var(--stroke)] space-y-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="text-white font-semibold">{prog.phase_label || '搬家进度'}</span>
                <span className="text-[var(--ink)] font-bold tabular-nums">{pct.toFixed(0)}%</span>
              </div>
              <div className="h-2 rounded-full bg-white/10 overflow-hidden">
                <div
                  className="h-full rounded-full bg-gradient-to-r from-[var(--accent)] to-[var(--ink)] transition-all duration-300"
                  style={{ width: `${pct}%` }}
                />
              </div>
              {Array.isArray(prog.stages) && prog.stages.length > 0 ? (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 pt-1">
                  {prog.stages.map((st) => (
                    <div
                      key={st.key}
                      className="px-3 py-2 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2"
                    >
                      <span className="text-white/90 truncate">{st.label}</span>
                      <span
                        className={[
                          'text-[10px] shrink-0 font-semibold',
                          st.status === 'done'
                            ? 'text-emerald-300'
                            : st.status === 'running'
                              ? 'text-[var(--ink)]'
                              : st.status === 'error'
                                ? 'text-[var(--danger)]'
                                : 'text-[var(--text-faint)]',
                        ].join(' ')}
                      >
                        {st.detail || st.status}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}
              {prog.error ? <div className="text-[var(--danger)]">{prog.error}</div> : null}
            </div>
          ) : null}

          {displayCounts.length > 0 ? (
            <div className="space-y-2">
              <div className="text-xs font-semibold text-[var(--ink)]">
                {effectiveResult?.dry_run ? '干跑体检对账单（未写入）' : '搬家结果对账单'}
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-5 gap-2">
                {displayCounts.map(([k, v]) => (
                  <div key={k} className="p-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[10px] text-[var(--text-faint)] truncate">{TABLE_LABELS[k] || k}</div>
                    <div className="text-base font-bold text-white mt-0.5 tabular-nums">{v}</div>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ==================== 2. Emby / Jellyfin 搬家面板 ==================== */}
      {platform === 'emby' ? (
        <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3 text-xs">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
            <input
              value={embyUrl}
              onChange={(e) => setEmbyUrl(e.target.value)}
              placeholder="服务器地址（如 http://192.168.x.x:8096）"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <input
              value={embyKey}
              onChange={(e) => setEmbyKey(e.target.value)}
              placeholder="Emby / Jellyfin API Key"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <input
              value={embyUser}
              onChange={(e) => setEmbyUser(e.target.value)}
              placeholder="用户名（可选，同步个人进度与收藏）"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
          </div>
          <label className="inline-flex items-center gap-2 text-[var(--text-dim)] cursor-pointer">
            <input
              type="checkbox"
              checked={embyMemoryOnly}
              onChange={(e) => setEmbyMemoryOnly(e.target.checked)}
              className="accent-[var(--accent)]"
            />
            <span>仅同步收藏/评分/观看进度（已添加本地文件夹时强烈推荐，避免重复建片）</span>
          </label>
          <div className="flex flex-wrap items-center gap-2">
            <PrimaryCta size="sm" disabled={embyBusy} onClick={() => void handleEmbyConnect()}>
              <Server className="w-3.5 h-3.5" /> {embyBusy ? '连接中…' : '① 连接并选择媒体库'}
            </PrimaryCta>
            {embyViews.length > 0 ? (
              <PrimaryCta size="sm" disabled={embyBusy || embySelectedIds.length === 0} onClick={() => void handleEmbyImport()}>
                <CheckCircle2 className="w-3.5 h-3.5" /> ② 导入所选 {embySelectedIds.length} 个媒体库
              </PrimaryCta>
            ) : null}
          </div>
          {embyViews.length > 0 ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2 pt-2 border-t border-[var(--stroke)]">
              {embyViews.map((v) => {
                const checked = embySelectedIds.includes(v.id);
                return (
                  <label
                    key={v.id}
                    className={[
                      'px-3 py-2 rounded-xl border flex items-center justify-between gap-2 cursor-pointer',
                      checked
                        ? 'bg-[rgba(var(--accent-rgb),0.15)] border-[var(--ink)] text-white'
                        : 'bg-white/[0.03] border-[var(--stroke)] text-[var(--text-dim)]',
                    ].join(' ')}
                  >
                    <span className="inline-flex items-center gap-2 truncate">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() =>
                          setEmbySelectedIds((prev) =>
                            prev.includes(v.id) ? prev.filter((x) => x !== v.id) : [...prev, v.id],
                          )
                        }
                        className="accent-[var(--accent)]"
                      />
                      <span className="truncate">{v.name}</span>
                    </span>
                    <span className="text-[10px] shrink-0 text-[var(--text-faint)] tabular-nums">
                      {typeof v.item_count === 'number' ? `${v.item_count} 部` : ''}
                    </span>
                  </label>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ==================== 3. Jvedio 搬家面板 ==================== */}
      {platform === 'jvedio' ? (
        <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3 text-xs">
          <input
            ref={jvInputRef}
            type="file"
            accept=".sqlite,.db,.sqlite3"
            className="hidden"
            onChange={(e) => {
              setJvFile(e.target.files?.[0] || null);
              setJvPreview(null);
            }}
          />
          <div className="flex flex-wrap items-center gap-2">
            <GlassCapsule size="sm" onClick={() => jvInputRef.current?.click()}>
              <Upload className="w-3.5 h-3.5" /> {jvFile ? `已选：${jvFile.name}` : '选择 Jvedio .sqlite 文件'}
            </GlassCapsule>
            <GlassCapsule size="sm" disabled={!jvFile || jvBusy} onClick={() => void handleJvedio(true)}>
              ① 干跑预检
            </GlassCapsule>
            <PrimaryCta size="sm" disabled={!jvFile || jvBusy} onClick={() => void handleJvedio(false)}>
              ② 确认无损迁入
            </PrimaryCta>
          </div>
          {jvPreview ? (
            <div className="p-3 rounded-xl bg-black/30 border border-[var(--stroke)] text-[11px] text-white/90 flex flex-wrap gap-4 tabular-nums">
              {Object.entries(jvPreview)
                .filter(([, val]) => typeof val === 'number' || typeof val === 'string')
                .slice(0, 8)
                .map(([k, val]) => (
                  <span key={k}>
                    <span className="text-[var(--text-faint)]">{k}：</span>
                    <strong>{String(val)}</strong>
                  </span>
                ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* 搬后无损瘦身卡片 */}
      <MediaSlimmerCard />
    </div>
  );
};

export const CaretakerPanel: React.FC = () => {
  const qc = useQueryClient();
  const { pushToast } = useApp();
  const [runningJob, setRunningJob] = useState('');
  const [diagModal, setDiagModal] = useState<{ title: string; json: string } | null>(null);
  const [mergeSrc, setMergeSrc] = useState('');
  const [mergeDst, setMergeDst] = useState('');

  const { data: digest, refetch, isLoading } = useQuery({
    queryKey: ['v1-caretaker-digest'],
    queryFn: fetchCaretakerDigest,
  });

  const handleRun = async (jobId: string, name: string) => {
    setRunningJob(jobId);
    try {
      const res = await runCaretakerJob(jobId);
      pushToast(`管家任务「${name}」已完成：${String(res.summary || '成功')}`, 'accent');
      await refetch();
    } catch (e) {
      pushToast(e instanceof Error ? e.message : `任务 ${name} 执行失败`, 'danger');
    } finally {
      setRunningJob('');
    }
  };

  const openDiagnostics = async (id: number, title: string) => {
    try {
      const d = await fetchIncidentDiagnostics(id);
      setDiagModal({ title, json: JSON.stringify(d, null, 2) });
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '拉取脱敏诊断包失败', 'danger');
    }
  };

  const jobs = digest?.jobs ?? [];
  const incidents = digest?.open_incidents ?? [];

  return (
    <div className="space-y-6">
      {/* 一级战报卡 */}
      <div className="glass-card p-6 flex flex-wrap items-center justify-between gap-4 border-[var(--stroke-hi)]">
        <div className="space-y-1">
          <div className="inline-flex items-center gap-2 text-xs font-semibold text-[var(--ink)]">
            <Activity className="w-4 h-4" /> 片库自治管家 · 实时健康战报
          </div>
          <div className="text-lg font-bold text-white">
            {isLoading ? '正在拉取管家战报…' : digest?.headline || '系统运行平稳，全部定时任务正常'}
          </div>
          <div className="text-xs text-[var(--text-dim)]">
            已纳管 {jobs.length} 项自治任务 · 当前待处理异常 {incidents.length} 条
          </div>
        </div>
        <GlassCapsule size="sm" onClick={() => void refetch()}>
          <RefreshCw className="w-3.5 h-3.5" /> 刷新战报
        </GlassCapsule>
      </div>

      {/* 异常事件四元组（人话原因 + 影响范围 + 一键解法 + 脱敏 MCP 诊断交接） */}
      {incidents.length > 0 ? (
        <div className="glass-card p-6 space-y-4 border-amber-400/35">
          <SectionHeader
            title="待处理异常与 SLA 看门狗告警"
            badge={`${incidents.length} 条`}
            subtitle="遵循可行动异常原则：每条均附人话原因、影响范围、一键解法与脱敏 MCP 交接包"
          />
          <div className="space-y-3">
            {incidents.map((inc) => (
              <div key={inc.id} className="p-4 rounded-2xl bg-[rgba(255,90,90,0.08)] border border-[rgba(255,90,90,0.28)] space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-sm font-bold text-white">
                    <AlertTriangle className="w-4 h-4 text-[var(--danger)]" />
                    <span>{inc.title}</span>
                    <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/10 text-[var(--text-dim)]">
                      {inc.job_id}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <GlassCapsule size="sm" onClick={() => void handleRun(inc.job_id, inc.title)}>
                      <Play className="w-3 h-3" /> 立即重试
                    </GlassCapsule>
                    <GlassCapsule size="sm" onClick={() => void openDiagnostics(inc.id, inc.title)}>
                      <ClipboardCopy className="w-3 h-3" /> 脱敏 MCP 诊断包
                    </GlassCapsule>
                  </div>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2 text-xs">
                  <div className="p-2.5 rounded-xl bg-black/30">
                    <div className="text-[10px] text-[var(--text-faint)]">人话原因</div>
                    <div className="text-white/90 mt-0.5">{inc.reason || '任务超时或上游不可达'}</div>
                  </div>
                  <div className="p-2.5 rounded-xl bg-black/30">
                    <div className="text-[10px] text-[var(--text-faint)]">影响范围</div>
                    <div className="text-white/90 mt-0.5">{inc.impact || '仅影响该后台例行维护，不影响正常观影'}</div>
                  </div>
                  <div className="p-2.5 rounded-xl bg-black/30">
                    <div className="text-[10px] text-[var(--text-faint)]">推荐解法</div>
                    <div className="text-[var(--ink)] mt-0.5">{inc.fix_hint || '检查代理通道或点击右侧「立即重试」'}</div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* 7 大内置真执行自治任务 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader title="自治管家任务队列" subtitle="支持独立启停、查看上次执行摘要与手动一键触发" />
        {jobs.length === 0 ? (
          <EmptyGlassState title="暂无自治任务记录" />
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {jobs.map((j) => {
              const on = Boolean(j.enabled);
              const isRed = j.status === 'red' || j.status === 'error' || j.status === 'overdue';
              return (
                <div key={j.job_id} className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <span
                          className={`w-2 h-2 rounded-full ${
                            isRed ? 'bg-[var(--danger)]' : on ? 'bg-emerald-400' : 'bg-zinc-500'
                          }`}
                        />
                        <span className="text-sm font-semibold text-white">{j.name}</span>
                      </div>
                      <div className="text-[11px] text-[var(--text-faint)] mt-0.5">
                        SLA: {j.sla_minutes} 分钟 · 调度：{j.schedule_mode}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <GlassCapsule
                        size="sm"
                        active={on}
                        onClick={async () => {
                          await updateCaretakerJob(j.job_id, { enabled: !on });
                          pushToast(`${j.name} 已${on ? '暂停' : '启用'}`, 'accent');
                          void qc.invalidateQueries({ queryKey: ['v1-caretaker-digest'] });
                        }}
                      >
                        {on ? '已启用' : '已停用'}
                      </GlassCapsule>
                      <PrimaryCta
                        size="sm"
                        disabled={runningJob === j.job_id}
                        onClick={() => void handleRun(j.job_id, j.name)}
                      >
                        <Play className="w-3 h-3 fill-current" /> {runningJob === j.job_id ? '运行中' : '立即执行'}
                      </PrimaryCta>
                    </div>
                  </div>
                  {j.last_summary ? (
                    <div className="text-xs text-[var(--text-dim)] bg-black/25 px-3 py-2 rounded-xl">
                      {j.last_summary}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 异名演员无损归并 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="异名演员无损归并"
          subtitle="将曾用名/日汉异名演员全部作品、收藏与关系无损归并到规范主名"
        />
        <div className="flex flex-wrap items-center gap-2.5 text-xs">
          <input
            value={mergeSrc}
            onChange={(e) => setMergeSrc(e.target.value)}
            placeholder="源异名（如：河北彩花）"
            className="px-3.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-56"
          />
          <span className="text-[var(--text-faint)]">→ 归并至 →</span>
          <input
            value={mergeDst}
            onChange={(e) => setMergeDst(e.target.value)}
            placeholder="目标主名（如：河北彩伽）"
            className="px-3.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-56"
          />
          <PrimaryCta
            size="sm"
            disabled={!mergeSrc.trim() || !mergeDst.trim()}
            onClick={async () => {
              try {
                const res = await mergeCaretakerActors(mergeSrc.trim(), mergeDst.trim());
                pushToast(`归并完成：更新 ${String(res.updated_items ?? 0)} 部作品`, 'accent');
                setMergeSrc('');
                setMergeDst('');
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '演员归并失败', 'danger');
              }
            }}
          >
            <Users className="w-3.5 h-3.5" /> 执行无损归并
          </PrimaryCta>
        </div>
      </div>

      {diagModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setDiagModal(null)}
        >
          <div
            className="w-full max-w-2xl rounded-3xl glass-bar edge-light p-6 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div className="text-sm font-bold text-white">脱敏 MCP 诊断交接包 · {diagModal.title}</div>
              <GlassCapsule
                size="sm"
                onClick={() => {
                  void navigator.clipboard?.writeText(diagModal.json);
                  pushToast('已复制脱敏诊断包，可直接粘贴给 AI 助手排障', 'accent');
                }}
              >
                <ClipboardCopy className="w-3.5 h-3.5" /> 复制 JSON
              </GlassCapsule>
            </div>
            <pre className="p-4 rounded-xl bg-black/50 text-[11px] text-[var(--text-dim)] max-h-[55vh] overflow-auto">
              {diagModal.json}
            </pre>
          </div>
        </div>
      ) : null}
    </div>
  );
};
