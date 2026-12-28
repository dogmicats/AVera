import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  ArrowRight,
  ArrowRightLeft,
  CheckCircle2,
  ChevronDown,
  Database,
  FolderOpen,
  Layers,
  PauseCircle,
  Play,
  Puzzle,
  RefreshCw,
  Server,
  ShieldCheck,
  Upload,
} from 'lucide-react';
import {
  cancelMigrationJob,
  createV1Library,
  fetchMigrationAutoDetect,
  fetchMigrationProgress,
  previewEmbyViewsV1,
  repairMigrationPosters,
  resumeMigrationJob,
  runMigrationDryRun,
  runMigrationExecute,
  runMigrationIncremental,
  scanV1Library,
  uploadJvedioDb,
  type MigrationProgressState,
  type MigrationResult,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import {
  classifyCreateReceipt,
  CloudWaitingGuide,
  getCloudWaitingGuideScope,
  hasSeenCloudWaitingGuide,
  resolveLocalAddPolicy,
  SourceLocation,
  type StorageLocationMode,
} from './SourceLocation';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';
import { MediaSlimmerCard } from '@/components/admin/MigrationAndCaretakerPanels';
import {
  getServerEnvironment,
  isWindowsDriveRoot,
  normalizeLocalDirPath,
  ServerDirBrowser,
  ServerPathGuide,
  validateLocalDirPath,
} from '@/components/admin/ServerPathGuide';

const TABLE_LABELS: Record<string, string> = {
  catalog_items: '影片档案',
  catalog_sources: '视频文件记录',
  actors: '演员档案',
  favorites: '收藏影片',
  history: '观看进度',
  play_progress: '断点续播记录',
  watch_later: '稍后再看',
  user_ratings: '个人评分',
  user_comments: '我的影评',
  annotations: '时间轴亮点',
  collections: '自建片单',
  collection_items: '片单关联条目',
  meta_override: '手改锁定记录',
  subtitle_owned: '外挂字幕文件',
  subtitle_item: '字幕匹配缓存',
  subtitle_choice: '字幕默认偏好',
  stream_choice: '清晰度偏好',
  media_palettes: '动态氛围色卡',
  media_chapters: 'AI 剧情章节',
  media_plot_tags: '剧情标签关联',
  plot_tags: '剧情标签词库',
  plot_tag_aliases: '剧情词别名',
  story_scripts: '轻小说脚本',
  pending_pick: '待选与忽略清单',
  translations_backfill: '中文翻译缓存',
  amane_facet_favorites: '收藏导演与片商',
  amane_actor_favorites: '收藏演员',
  actor_favorites: '收藏演员',
  actor_gallery: '演员个人写真',
  facet_hidden: '隐藏标签/维度',
  facet_rating: '维度评分',
  temp_cover: '自定义封面',
  banner_ok: '首页精选横图',
  visual_channels: '视觉频道',
  still_attrs: '剧照视觉标签',
  still_embeddings: '剧照向量索引',
  still_likes: '红心剧照',
  frame_picks: '手动精选截帧',
  img_dims: '图片尺寸缓存',
  name_pinyin: '演员拼音索引',
  name_variant: '演员曾用名映射',
  search_history: '搜索历史',
  tier_snapshot: '个人榜单快照',
  stats_meta: '观影统计摘要',
  ingest_queue: '旧版入库队列',
};

const JVEDIO_LABELS: Record<string, string> = {
  total_videos: '识别影片',
  matched_items: '已匹配片库',
  favorites: '收藏记录',
  ratings: '评分记录',
  tags: '标签记录',
  notes: '笔记记录',
  imported: '本次迁入',
  skipped: '已存在跳过',
};

const hasPathLikeText = (text: string): boolean =>
  /(?:[a-zA-Z]:[\\/]|\\\\|(?:^|[\s:'"(])\/[a-zA-Z0-9._-]+(?:\/[^\s'")]*)?)/.test(text);

const sanitizeUserError = (err: unknown, fallback: string): string => {
  if (!(err instanceof Error)) return fallback;
  const msg = err.message.trim();
  if (!/[\u4e00-\u9fff]/.test(msg) || msg.length > 120 || hasPathLikeText(msg) || /https?:|api[_-]?key|token/i.test(msg)) return fallback;
  return msg;
};

type ManualScanFeedback = {
  tone: 'accent' | 'info' | 'danger';
  message: string;
};

const evaluateManualScanResult = (
  res: Record<string, unknown> | null | undefined,
  opts: { createdPrefix: string; actionWord: '扫描' | '同步' },
): ManualScanFeedback => {
  const data = res && typeof res === 'object' ? res : {};
  const ok = data.ok;
  const isOffline = data.root_online === false || data.mount_status === 'unavailable';

  if (isOffline) {
    return {
      tone: 'danger',
      message: `${opts.createdPrefix}，但当前片源未在线，本次${opts.actionWord}未查完，请确认恢复在线后前往「管理片源」手动重扫`,
    };
  }

  const isHardError = ok === false || Boolean(data.error);
  if (isHardError) {
    return {
      tone: 'danger',
      message: `${opts.createdPrefix}，但本次${opts.actionWord}未完成，请前往「管理片源」查看状态并手动重试`,
    };
  }

  const isIncomplete =
    ok !== true || data.partial === true || data.mount_status === 'partial' ||
    data.truncated === true || data.incomplete === true ||
    (Array.isArray(data.errors) && data.errors.length > 0);
  if (isIncomplete) {
    return {
      tone: 'info',
      message: `${opts.createdPrefix}，但本次${opts.actionWord}尚未查完，请稍后前往「管理片源」查看状态并手动续扫`,
    };
  }

  return {
    tone: 'accent',
    message: `${opts.createdPrefix}并完成首次${opts.actionWord}，可在片库查看`,
  };
};

type MigrationPersona =
  | 'amane_harmony'
  | 'amane_upstream'
  | 'emby'
  | 'local_nfo'
  | 'jvedio'
  | 'other_tools';

export const MigrationWizardPanel: React.FC<{ onGoLibrary?: () => void }> = ({ onGoLibrary }) => {
  const qc = useQueryClient();
  const appState = useApp();
  const { capabilities, pushToast, captureSession, bossMode } = appState;
  const { authUser, transportCfg } = appState;
  const accountKey = JSON.stringify([transportCfg.mode, transportCfg.serverBase, authUser?.id ?? authUser?.user_id, authUser?.username]);
  const guideScopeId = useMemo(() => getCloudWaitingGuideScope(authUser, transportCfg), [authUser, transportCfg]);
  const prevAccountKeyRef = useRef(accountKey);
  const bossModeRef = useRef(Boolean(bossMode));
  bossModeRef.current = Boolean(bossMode);
  const serverEnv = getServerEnvironment(capabilities);
  const [persona, setPersona] = useState<MigrationPersona>('amane_harmony');

  // --- Amane (Harmony / 原版共用后台断点进度引擎) ---
  const [legacyDir, setLegacyDir] = useState(capabilities?.storage?.default_legacy_dir || '');
  const [legacyUserDir, setLegacyUserDir] = useState(capabilities?.storage?.default_legacy_user_dir || '');
  const [legacyResDir, setLegacyResDir] = useState('');
  const [translationsDb, setTranslationsDb] = useState('');
  const [linkMode, setLinkMode] = useState<'copy' | 'hardlink'>('copy');
  const [showAdvPath, setShowAdvPath] = useState(false);
  const [showReconDetails, setShowReconDetails] = useState(false);
  const [smartWebp, setSmartWebp] = useState(true);
  const [busy, setBusy] = useState(false);
  const [errMsg, setErrMsg] = useState('');
  const [autoInfo, setAutoInfo] = useState<{
    ready: boolean;
    has_amane_db?: boolean;
    has_user_db?: boolean;
    has_resources?: boolean;
  } | null>(null);
  const [prog, setProg] = useState<MigrationProgressState | null>(null);
  const [result, setResult] = useState<MigrationResult | null>(null);

  // --- Emby / Jellyfin 只读导入（含混合模式 + 精准选库） ---
  const [embyProvider, setEmbyProvider] = useState<'emby' | 'jellyfin'>('emby');
  const [embyName, setEmbyName] = useState('我的 Emby 媒体库');
  const [embyUrl, setEmbyUrl] = useState('');
  const [embyKey, setEmbyKey] = useState('');
  const [embyUser, setEmbyUser] = useState('');
  const [embySyncMode, setEmbySyncMode] = useState<'memory_only' | 'full'>('memory_only');
  const [embyJavOnly, setEmbyJavOnly] = useState(true);
  const [embyViews, setEmbyViews] = useState<
    Array<{
      id: string;
      name: string;
      collection_type?: string;
      item_count?: number;
      suggested_nsfw?: boolean;
      category_hint?: string;
    }>
  >([]);
  const [embySelectedIds, setEmbySelectedIds] = useState<string[]>([]);
  const [embyPreview, setEmbyPreview] = useState<{
    selectedUser: string;
    selectedUserId: string;
    selectedServerId: string;
  } | null>(null);
  const [embyBusy, setEmbyBusy] = useState(false);
  const embyReqSeqRef = useRef(0);
  const embySubmitLockRef = useRef(false);
  const isEmbyImporting = embyBusy && embyPreview !== null;

  // --- 本地目录 / NFO (MDCx / JavSP / Kodi) ---
  const [nfoProvider, setNfoProvider] = useState<'local' | 'strm'>('local');
  const [nfoLocationMode, setNfoLocationMode] = useState<StorageLocationMode>('auto');
  const [nfoStrmOnLocalSsd, setNfoStrmOnLocalSsd] = useState(false);
  const [nfoName, setNfoName] = useState('');
  const [nfoPath, setNfoPath] = useState('');
  const [nfoBrowseOpen, setNfoBrowseOpen] = useState(false);
  const [nfoPathError, setNfoPathError] = useState('');
  const [nfoBusy, setNfoBusy] = useState(false);
  const [cloudGuideOwner, setCloudGuideOwner] = useState<string | null>(null);
  const nfoSubmitLockRef = useRef(false);

  const invalidateEmbyPreview = () => {
    embyReqSeqRef.current += 1;
    setEmbyPreview(null);
    setEmbyViews([]);
    setEmbySelectedIds([]);
    setEmbyBusy(false);
  };

  const resetNfoChoiceState = () => {
    setNfoLocationMode('auto');
    setNfoStrmOnLocalSsd(false);
    setNfoBrowseOpen(false);
    setNfoPathError('');
  };

  const selectPersona = (next: MigrationPersona) => {
    if (next !== persona) {
      resetNfoChoiceState();
      invalidateEmbyPreview();
      if (persona === 'emby') setEmbyKey('');
    }
    setPersona(next);
  };

  useEffect(() => {
    if (prevAccountKeyRef.current === accountKey) return;
    prevAccountKeyRef.current = accountKey;
    setNfoProvider('local');
    setNfoName('');
    setNfoPath('');
    setCloudGuideOwner(null);
    resetNfoChoiceState();
    invalidateEmbyPreview();
    setEmbyKey('');
  }, [accountKey]);

  useEffect(() => () => {
    embyReqSeqRef.current += 1;
  }, []);

  useEffect(() => {
    if (bossMode) setCloudGuideOwner(null);
  }, [bossMode]);

  // --- Jvedio .sqlite 上传预检导入 ---
  const jvInputRef = useRef<HTMLInputElement | null>(null);
  const [jvFile, setJvFile] = useState<File | null>(null);
  const [jvBusy, setJvBusy] = useState(false);
  const [jvPreview, setJvPreview] = useState<Record<string, unknown> | null>(null);

  const pollProgress = async () => {
    try {
      const p = await fetchMigrationProgress();
      setProg(p);
      setResult(!p.running && p.result ? p.result : null);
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
        if (det.legacy_resources_dir && !legacyResDir) setLegacyResDir(det.legacy_resources_dir);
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

  const isAmane = persona === 'amane_harmony' || persona === 'amane_upstream';

  const startAmaneJob = async (kind: 'dry' | 'run' | 'inc') => {
    setBusy(true);
    setErrMsg('');
    try {
      const payload = {
        legacy_dir: normalizeLocalDirPath(legacyDir),
        legacy_user_dir: persona === 'amane_upstream' ? '' : normalizeLocalDirPath(legacyUserDir),
        legacy_resources_dir: normalizeLocalDirPath(legacyResDir),
        translations_db_path: normalizeLocalDirPath(translationsDb),
        link_mode: linkMode,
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
      if (res.progress) setProg(res.progress);
      else await pollProgress();
      setResult(res.accepted ? null : res);
      pushToast(
        kind === 'dry'
          ? '后台体检已启动（只读零写入，刷新页面不会中断）'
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
    if (embyBusy || embySubmitLockRef.current) return;
    const trimmedUrl = embyUrl.trim();
    const trimmedKey = embyKey.trim();
    if (!trimmedUrl || !trimmedKey) {
      pushToast('请填写 Emby / Jellyfin 服务器地址与 API 密钥', 'danger');
      return;
    }
    const seq = ++embyReqSeqRef.current;
    const isSameSession = captureSession();
    const startAccountKey = accountKey;
    setEmbyPreview(null);
    setEmbyViews([]);
    setEmbySelectedIds([]);
    setEmbyBusy(true);
    try {
      const res = (await previewEmbyViewsV1({
        base_url: trimmedUrl,
        api_key: trimmedKey,
        username: embyUser.trim() || undefined,
      })) as {
        ok?: boolean;
        views?: Array<{
          id: string;
          name: string;
          collection_type?: string;
          item_count?: number;
          suggested_nsfw?: boolean;
          category_hint?: string;
        }>;
        selected_user?: string;
        selected_server_id?: string;
        selected_user_id?: string;
      };
      if (embyReqSeqRef.current !== seq || !isSameSession() || prevAccountKeyRef.current !== startAccountKey) return;
      const selectedUser = typeof res.selected_user === 'string' ? res.selected_user.trim() : '';
      const selectedUserId = typeof res.selected_user_id === 'string' ? res.selected_user_id.trim() : '';
      const selectedServerId = typeof res.selected_server_id === 'string' ? res.selected_server_id.trim() : '';
      if (res.ok === false || !selectedUser || !selectedUserId || !selectedServerId) {
        invalidateEmbyPreview();
        pushToast('未能核实远端账号或服务器 ID，请检查配置后重试', 'danger');
        return;
      }
      const views = res.views || [];
      setEmbyPreview({ selectedUser, selectedUserId, selectedServerId });
      setEmbyViews(views);
      setEmbySelectedIds([]);
      pushToast(
        views.length > 0
          ? `连接成功，已核实账号「${selectedUser}」，发现 ${views.length} 个媒体库，请勾选要导入的成人库`
          : `连接成功，已核实账号「${selectedUser}」，当前无可导入媒体库`,
        views.length > 0 ? 'accent' : 'info',
      );
    } catch (e) {
      if (embyReqSeqRef.current !== seq || !isSameSession() || prevAccountKeyRef.current !== startAccountKey) return;
      invalidateEmbyPreview();
      pushToast(e instanceof Error ? e.message : '连接 Emby / Jellyfin 失败', 'danger');
    } finally {
      if (embyReqSeqRef.current === seq) setEmbyBusy(false);
    }
  };

  const handleEmbyImport = async () => {
    if (embyBusy || embySubmitLockRef.current) return;
    if (!embyPreview) {
      pushToast('请先连接并核实远端账号与媒体库', 'danger');
      return;
    }
    const validSelectedIds = embySelectedIds.filter((id) => embyViews.some((v) => v.id === id));
    if (validSelectedIds.length === 0) {
      pushToast('请至少勾选 1 个要导入的媒体库', 'danger');
      return;
    }
    const trimmedUrl = embyUrl.trim();
    const trimmedKey = embyKey.trim();
    if (!trimmedUrl || !trimmedKey) {
      pushToast('请填写 Emby / Jellyfin 服务器地址与 API 密钥', 'danger');
      return;
    }
    const seq = ++embyReqSeqRef.current;
    const isSameSession = captureSession();
    const startAccountKey = accountKey;
    embySubmitLockRef.current = true;
    setEmbyBusy(true);
    try {
      const libKey = `${embyProvider}_${Date.now().toString(36)}`;
      await createV1Library({
        library_key: libKey,
        name: embyName.trim() || (embySyncMode === 'memory_only' ? 'Emby 观影记忆同步' : 'Emby 媒体库'),
        provider: embyProvider,
        root_path: trimmedUrl,
        read_only: true,
        config: {
          base_url: trimmedUrl,
          api_key: trimmedKey,
          username: embyPreview.selectedUser,
          remote_user_id: embyPreview.selectedUserId,
          remote_server_id: embyPreview.selectedServerId,
          selected_view_ids: validSelectedIds,
          view_selection_explicit: true,
          sync_mode: embySyncMode,
          only_jav_pattern: embyJavOnly,
        },
      });
      void qc.invalidateQueries({ queryKey: ['v1-libs'] });
      if (!isSameSession() || prevAccountKeyRef.current !== startAccountKey || embyReqSeqRef.current !== seq) return;
      try {
        const scanRes = await scanV1Library(libKey);
        if (!isSameSession() || prevAccountKeyRef.current !== startAccountKey || embyReqSeqRef.current !== seq) return;
        const feedback = evaluateManualScanResult(scanRes, {
          createdPrefix: '已创建只读接入',
          actionWord: '同步',
        });
        pushToast(feedback.message, feedback.tone);
      } catch (scanErr) {
        if (!isSameSession() || prevAccountKeyRef.current !== startAccountKey || embyReqSeqRef.current !== seq) return;
        const scanDetail = sanitizeUserError(scanErr, '');
        pushToast(
          scanDetail
            ? `已创建只读接入，但本次同步未完成：${scanDetail}`
            : '已创建只读接入，但本次同步未能完成，请前往「管理片源」手动重试',
          'danger',
        );
      }
      if (embyReqSeqRef.current === seq) {
        invalidateEmbyPreview();
        setEmbyKey('');
      }
    } catch (e) {
      if (embyReqSeqRef.current !== seq || !isSameSession() || prevAccountKeyRef.current !== startAccountKey) return;
      invalidateEmbyPreview();
      pushToast(sanitizeUserError(e, 'Emby 导入失败'), 'danger');
    } finally {
      embySubmitLockRef.current = false;
      if (embyReqSeqRef.current === seq) setEmbyBusy(false);
    }
  };

  const handleNfoConnect = async () => {
    if (nfoSubmitLockRef.current) return;
    const check = validateLocalDirPath(nfoPath, serverEnv);
    if (!check.ok) {
      const msg = check.error || '请填写正确的文件夹路径';
      setNfoPathError(msg);
      pushToast(msg, 'danger');
      return;
    }
    setNfoPathError('');
    const cleanPath = check.path;
    const attachWord = serverEnv === 'docker' ? '只读挂载' : '只读接入';
    nfoSubmitLockRef.current = true;
    setNfoBusy(true);
    const isSameSession = captureSession();
    const startGuideScope = guideScopeId;
    try {
      const cleanName = nfoName.trim() || cleanPath.replace(/\\/g, '/').split('/').filter(Boolean).pop() || '本地片库';
      const libKey = `nfo_${Date.now().toString(36)}`;
      const isStrmProvider = nfoProvider === 'strm';
      const isStrmLocalSsd = isStrmProvider && nfoStrmOnLocalSsd;
      const isExclusiveCloudStrm = isStrmProvider && !isStrmLocalSsd;
      const policy = isStrmProvider
        ? { is_cloud_mount: isExclusiveCloudStrm, initial_scan: isStrmLocalSsd }
        : resolveLocalAddPolicy(nfoLocationMode);
      const created = await createV1Library({
        library_key: libKey,
        name: cleanName,
        provider: nfoProvider,
        root_path: cleanPath,
        read_only: true,
        ...policy,
        ...(isStrmLocalSsd ? { config: { local_placeholders: true } } : {}),
      });
      if (!isSameSession() || prevAccountKeyRef.current !== accountKey) return;
      setNfoName('');
      setNfoPath('');
      resetNfoChoiceState();
      void qc.invalidateQueries({ queryKey: ['v1-libs'] });
      void qc.invalidateQueries({ queryKey: ['browse'] });

      if (isExclusiveCloudStrm) {
        try {
          const scanRes = await scanV1Library(libKey);
          const feedback = evaluateManualScanResult(scanRes, {
            createdPrefix: `已${attachWord}「${cleanName}」`,
            actionWord: '扫描',
          });
          pushToast(feedback.message, feedback.tone);
        } catch {
          pushToast(`已${attachWord}「${cleanName}」，但本次扫描未能完成，请前往「管理片源」手动重新扫描`, 'danger');
        }
        return;
      }

      const outcome = classifyCreateReceipt(created, policy.is_cloud_mount);
      if (outcome === 'discovering') {
        pushToast(
          isStrmLocalSsd
            ? `已${attachWord}本地 .strm 目录「${cleanName}」，正在后台发现影片，翻看片库不会连接远端正片`
            : `已${attachWord}「${cleanName}」，正在后台发现影片并读取 .nfo 与封面，现在即可去片库查看`,
          'accent',
        );
      } else if (outcome === 'cloud_waiting') {
        if (!bossModeRef.current && startGuideScope && !hasSeenCloudWaitingGuide(startGuideScope)) {
          setCloudGuideOwner(startGuideScope);
        }
        pushToast(
          `已按网盘映射${attachWord}「${cleanName}」，暂未扫描。到「片源」点开文件夹可修改位置或立即扫描`,
          'info',
        );
      } else {
        pushToast(
          `已${attachWord}「${cleanName}」，暂未扫描。到「片源」点开文件夹可立即扫描`,
          'info',
        );
      }
    } catch (e) {
      pushToast(sanitizeUserError(e, '接入目录失败'), 'danger');
    } finally {
      nfoSubmitLockRef.current = false;
      setNfoBusy(false);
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

  // 构建 4 卡人话汇总 + 全中文明细（杜绝出现任何裸英文表名）
  const stageStatusLabels: Record<string, string> = { interrupted: '已暂停', pending: '等待中', running: '进行中', skipped: '已跳过', done: '已完成', error: '已出错' };
  const effectiveResult = prog?.running ? null : (result || (prog?.result ?? null));
  const rawMissingStages = effectiveResult?.missing_receipt_stages;
  const missingStages = new Set(Array.isArray(rawMissingStages) ? rawMissingStages.filter((s): s is string => typeof s === 'string') : []);
  const missingUserDb = missingStages.has('user_db');
  const hasMissingReceipt = missingUserDb || missingStages.has('translations');
  const numericMap: Record<string, number> = {};
  const reconObj = (effectiveResult?.reconciliation || {}) as Record<string, { migrated?: number; legacy?: number }>;
  const rawTables = (effectiveResult?.tables || effectiveResult?.summary || {}) as Record<string, unknown>;
  if (Object.keys(reconObj).length > 0) {
    for (const [k, v] of Object.entries(reconObj)) {
      const n = Number(v.migrated ?? v.legacy ?? 0);
      if (n > 0) numericMap[k] = n;
    }
  } else {
    for (const [k, v] of Object.entries(rawTables)) {
      const n = Number(v ?? 0);
      if (!Number.isNaN(n) && n > 0) numericMap[k] = n;
    }
  }
  const sumKeys = (keys: string[]) => keys.reduce((s, k) => s + (numericMap[k] || 0), 0);
  const fourSummaryCards: Array<{ title: string; value: number; sub: string; display?: string }> = [
    {
      title: '影片与演员档案',
      value: Number(effectiveResult?.catalog_items || numericMap.catalog_items || 0),
      sub: numericMap.actors ? `含 ${numericMap.actors.toLocaleString()} 位演员` : '主库元数据与封面',
    },
    {
      title: '观影记忆与收藏',
      value: sumKeys([
        'favorites', 'history', 'play_progress', 'watch_later', 'user_ratings',
        'user_comments', 'annotations', 'collections', 'collection_items',
        'meta_override', 'amane_facet_favorites', 'amane_actor_favorites', 'actor_favorites',
      ]),
      sub: '收藏 / 进度 / 评分 / 片单 / 手改',
      ...(missingUserDb ? { display: '已保留' } : {}),
    },
    {
      title: '字幕与 AI 成果',
      value: sumKeys(['subtitle_owned', 'subtitle_item', 'media_chapters', 'story_scripts', 'visual_channels', 'media_palettes']),
      sub: '外挂字幕 / 剧情章节 / 色卡 / 轻小说',
      ...(missingUserDb ? { display: '已保留' } : {}),
    },
    {
      title: '翻译与加速缓存',
      value: sumKeys(['translations_backfill', 'img_dims', 'name_pinyin', 'name_variant', 'temp_cover', 'banner_ok', 'still_attrs']),
      sub: '中文译文 / 图片尺寸 / 拼音与别名',
      ...(hasMissingReceipt ? { display: '明细不全' } : {}),
    },
  ];
  const hasRecon = Object.keys(numericMap).length > 0 || Number(effectiveResult?.catalog_items || 0) > 0 || hasMissingReceipt;
  const knownDetailEntries = Object.entries(numericMap)
    .filter(([k]) => Boolean(TABLE_LABELS[k]))
    .sort((a, b) => b[1] - a[1]);

  const pct = Math.max(0, Math.min(100, Number(prog?.percent || 0)));

  const personaCards: Array<{ id: MigrationPersona; icon: React.ComponentType<{ className?: string }>; title: string; sub: string }> = [
    { id: 'amane_harmony', icon: ArrowRightLeft, title: 'Amane-Harmony', sub: '片库 + 观影记忆 + 字幕 / AI / 图库（边搬边省空间）' },
    { id: 'amane_upstream', icon: Layers, title: '原版 Amane', sub: '仅迁移主片库、演员资料与本地封面' },
    { id: 'emby', icon: Server, title: 'Emby / Jellyfin', sub: '精准勾选成人库 · 可仅同步多年收藏与进度' },
    { id: 'local_nfo', icon: FolderOpen, title: '本地目录 / NFO', sub: '直读 MDCx / JavSP / Kodi 或裸视频文件夹' },
    { id: 'jvedio', icon: Database, title: 'Jvedio 老库迁入', sub: '只读导入收藏、评分、标签与笔记' },
    { id: 'other_tools', icon: Puzzle, title: 'JavBoss / Stash / 其它', sub: '本地目录直连 + Emby 观影记忆互补指引' },
  ];

  return (
    <div className="space-y-5">
      <div className="text-xs text-[var(--text-dim)] flex flex-wrap items-center justify-between gap-2">
        <span>选你现在正在用的工具，全程只读绝不改动原文件，用不习惯随时退回原软件。</span>
        {prog?.running ? (
          <span className="px-2.5 py-0.5 rounded-full bg-[rgba(var(--accent-rgb),0.2)] text-[var(--ink)] font-semibold tabular-nums">
            后台任务进行中 {pct.toFixed(0)}%
          </span>
        ) : null}
      </div>

      {/* 6 大用户身份选择卡片（完整覆盖生态） */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
        {personaCards.map((card) => {
          const Icon = card.icon;
          const active = persona === card.id;
          return (
            <button
              key={card.id}
              type="button"
              onClick={() => selectPersona(card.id)}
              className={[
                'p-3.5 rounded-2xl border text-left transition-all cursor-pointer space-y-1',
                active
                  ? 'bg-[rgba(var(--accent-rgb),0.16)] border-[rgba(var(--ink-rgb),0.55)]'
                  : 'bg-white/[0.03] border-[var(--stroke)] hover:border-white/25',
              ].join(' ')}
            >
              <div className="flex items-center gap-2 text-xs font-bold text-white">
                <Icon className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                <span>{card.title}</span>
              </div>
              <div className="text-[11px] text-[var(--text-dim)] leading-relaxed">{card.sub}</div>
            </button>
          );
        })}
      </div>

      {/* ==================== 1 & 2. Amane-Harmony / 原版 Amane ==================== */}
      {isAmane ? (
        <div className="space-y-4">
          <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex items-center gap-2">
                <span className={`w-2 h-2 rounded-full ${autoInfo?.ready ? 'bg-emerald-400' : 'bg-amber-400'}`} />
                <span className="text-white font-semibold">
                  {persona === 'amane_upstream'
                    ? autoInfo?.ready
                      ? '已识别原版 Amane 主库目录（仅迁移主片库、演员与封面）'
                      : serverEnv === 'windows'
                        ? '请填写运行服务的 Windows 上原版 Amane 数据目录（含 amane.db）'
                        : serverEnv === 'docker'
                          ? '请填写容器内原版 Amane 数据目录（含 amane.db）'
                          : '请填写原版 Amane 数据目录（含 amane.db）'
                    : autoInfo?.ready
                      ? `已自动识别旧版目录（${autoInfo.has_user_db ? '主库 + 个人观影记忆 + 字幕与 AI 完整就绪' : '主库就绪'}）`
                      : serverEnv === 'windows'
                        ? '未检测到默认旧版数据目录，请填写下方 Windows 文件夹路径'
                        : serverEnv === 'docker'
                          ? '未检测到默认挂载目录，请填写下方容器内路径'
                          : '未检测到默认旧版数据目录，请填写下方路径'}
                </span>
              </div>
              <button
                type="button"
                onClick={() => setShowAdvPath((v) => !v)}
                className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
              >
                {showAdvPath ? '收起高级设置' : '高级设置'}
              </button>
            </div>

            {showAdvPath || !autoInfo?.ready ? (
              <div className="space-y-2.5 pt-1">
                <ServerPathGuide variant="migration_amane" env={serverEnv} compact />
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-xs">
                  <input
                    value={legacyDir}
                    onChange={(e) => setLegacyDir(e.target.value)}
                    placeholder={
                      serverEnv === 'windows'
                        ? '① 旧版 Amane 主库目录（含 amane.db，如 D:\\Amane\\data）'
                        : serverEnv === 'docker'
                          ? '① 旧版 Amane 主库目录（容器内路径，如 /legacy/amane-data，已映射默认位置可留空）'
                          : '① 旧版 Amane 主库目录（含 amane.db，留空尝试自动识别）'
                    }
                    className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white min-w-0"
                  />
                  {persona === 'amane_harmony' ? (
                    <input
                      value={legacyUserDir}
                      onChange={(e) => setLegacyUserDir(e.target.value)}
                      placeholder={
                        serverEnv === 'windows'
                          ? '② 旧版 amane-user 观影数据目录（如 D:\\Amane\\user，留空自动识别）'
                          : serverEnv === 'docker'
                            ? '② 旧版 amane-user 观影数据目录（容器内路径，留空自动识别）'
                            : '② 旧版 amane-user 观影数据目录（留空自动识别）'
                      }
                      className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white min-w-0"
                    />
                  ) : null}
                  <input
                    value={legacyResDir}
                    onChange={(e) => setLegacyResDir(e.target.value)}
                    placeholder="③ 独立缩略图/资源目录 amane-resources（可选）"
                    className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white min-w-0"
                  />
                  <input
                    value={translationsDb}
                    onChange={(e) => setTranslationsDb(e.target.value)}
                    placeholder="④ 翻译缓存 translations.db（可选，留空自动查找）"
                    className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white min-w-0"
                  />
                  <div className="md:col-span-2 flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)]">
                    <span>图片与字幕搬运方式：</span>
                    <GlassCapsule size="sm" active={linkMode === 'copy'} onClick={() => setLinkMode('copy')}>
                      复制一份（稳妥通用）
                    </GlassCapsule>
                    <GlassCapsule size="sm" active={linkMode === 'hardlink'} onClick={() => setLinkMode('hardlink')}>
                      同盘硬链接（零额外占空间）
                    </GlassCapsule>
                  </div>
                </div>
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
                          setResult(r.progress && !r.progress.running && r.progress.result ? r.progress.result : null);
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
                    <ArrowRightLeft className="w-3.5 h-3.5" /> ② 一键无损搬家
                  </PrimaryCta>
                  {persona === 'amane_harmony' ? (
                    <GlassCapsule size="sm" disabled={busy} onClick={() => void startAmaneJob('inc')}>
                      <RefreshCw className="w-3.5 h-3.5" /> ③ 增量追平最新记录
                    </GlassCapsule>
                  ) : null}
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
                      className="min-w-0 px-3 py-2 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex flex-col items-start gap-1"
                    >
                      <span className="text-white/90 min-w-0 w-full leading-snug whitespace-normal break-words [overflow-wrap:anywhere]">{st.label}</span>
                      <span
                        className={[
                          'text-[10px] font-semibold min-w-0 w-full leading-snug whitespace-normal break-words [overflow-wrap:anywhere]',
                          st.status === 'done'
                            ? 'text-emerald-300'
                            : st.status === 'running'
                              ? 'text-[var(--ink)]'
                              : st.status === 'error'
                                ? 'text-[var(--danger)]'
                                : 'text-[var(--text-faint)]',
                        ].join(' ')}
                      >
                        {st.detail || stageStatusLabels[st.status] || '状态未知'}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}
              {prog.error ? <div className="text-[var(--danger)]">{prog.error}</div> : null}
            </div>
          ) : null}

          {/* 4 卡极简人话对账单（想细看再展开全中文分项） */}
          {hasRecon ? (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between text-xs">
                <span className="font-semibold text-[var(--ink)]">
                  {effectiveResult?.mode === 'dry_run' || (effectiveResult?.mode !== 'full' && effectiveResult?.mode !== 'incremental' && effectiveResult?.dry_run === true) ? '体检对账汇总（尚未写入）' : '搬家对账汇总'}
                </span>
                {knownDetailEntries.length > 0 ? (
                  <button
                    type="button"
                    onClick={() => setShowReconDetails((v) => !v)}
                    className="inline-flex items-center gap-1 text-[11px] text-[var(--text-dim)] hover:text-white cursor-pointer"
                  >
                    {showReconDetails ? '收起详细分项' : `查看 ${knownDetailEntries.length} 项明细`}
                    <ChevronDown className={`w-3.5 h-3.5 transition-transform ${showReconDetails ? 'rotate-180' : ''}`} />
                  </button>
                ) : null}
              </div>
              {hasMissingReceipt ? (
                <div className="px-2.5 py-1.5 rounded-lg bg-white/[0.04] border border-[var(--stroke)] text-[11px] text-[var(--text-dim)] leading-relaxed">
                  旧任务未留下完整计数，可从片库和我的核对。
                </div>
              ) : null}
              <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5">
                {fourSummaryCards.map((c) => (
                  <div key={c.title} className="p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)]">
                    <div className="text-[11px] text-[var(--text-dim)]">{c.title}</div>
                    <div className={`font-bold text-white mt-0.5 ${c.display ? 'text-base sm:text-lg leading-7' : 'text-xl tabular-nums'}`}>{c.display ?? c.value.toLocaleString()}</div>
                    <div className="text-[10px] text-[var(--text-faint)] mt-0.5 truncate">{c.sub}</div>
                  </div>
                ))}
              </div>
              {showReconDetails && knownDetailEntries.length > 0 ? (
                <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-5 gap-2 pt-1">
                  {knownDetailEntries.map(([k, v]) => (
                    <div key={k} className="px-3 py-2 rounded-xl bg-black/25 border border-[var(--stroke)]">
                      <div className="text-[10px] text-[var(--text-faint)] truncate">{TABLE_LABELS[k]}</div>
                      <div className="text-sm font-bold text-white mt-0.5 tabular-nums">{v.toLocaleString()}</div>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ==================== 3. Emby / Jellyfin（含本地刮削+Emby 混用最佳指引） ==================== */}
      {persona === 'emby' ? (
        <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3.5 text-xs">
          <div className="p-3 rounded-xl bg-[rgba(var(--accent-rgb),0.08)] border border-[rgba(var(--ink-rgb),0.25)] text-[11px] text-[var(--text-dim)] leading-relaxed">
            <strong className="text-white">为什么与本地目录天生互补不冲突？</strong>
            AVera 采用「视频文件挂在作品档案下」的结构：接 Emby 专门用来无损接管你多年积累的<strong>收藏、已看、评分与观看进度</strong>；本地硬盘/网盘目录则提供直连播放、外挂字幕与洗版对比——两者自动归拢到同一部作品下，<strong>本地刮削 + Emby 播片的老用户选下面「仅同步多年观影记忆」最稳妥、零重复！</strong>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            <label className="space-y-1">
              <span className="text-[11px] text-[var(--text-faint)]">服务器类型</span>
              <select
                value={embyProvider}
                disabled={isEmbyImporting}
                onChange={(e) => {
                  setEmbyProvider(e.target.value as 'emby' | 'jellyfin');
                  invalidateEmbyPreview();
                }}
                className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-50"
              >
                <option value="emby" className="bg-[#16131c]">Emby 服务器</option>
                <option value="jellyfin" className="bg-[#16131c]">Jellyfin 服务器</option>
              </select>
            </label>
            <label className="space-y-1">
              <span className="text-[11px] text-[var(--text-faint)]">同步方式（防止与本地片库重复）</span>
              <select
                value={embySyncMode}
                disabled={isEmbyImporting}
                onChange={(e) => setEmbySyncMode(e.target.value as 'memory_only' | 'full')}
                className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-50"
              >
                <option value="memory_only" className="bg-[#16131c]">仅同步多年收藏/已看/进度（推荐：本地已有目录零重复）</option>
                <option value="full" className="bg-[#16131c]">接入所选成人库并同步观影记忆（同片自动去重）</option>
              </select>
            </label>
            <input
              value={embyUrl}
              disabled={isEmbyImporting}
              onChange={(e) => {
                setEmbyUrl(e.target.value);
                invalidateEmbyPreview();
              }}
              placeholder="服务器地址（如 http://192.168.1.10:8096）"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-50"
            />
            <input
              type="password"
              autoComplete="new-password"
              value={embyKey}
              disabled={isEmbyImporting}
              onChange={(e) => {
                setEmbyKey(e.target.value);
                invalidateEmbyPreview();
              }}
              placeholder="API 密钥（在 Emby 后台「API 密钥」新建，只写不回显）"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-50"
            />
            <input
              value={embyUser}
              disabled={isEmbyImporting}
              onChange={(e) => {
                setEmbyUser(e.target.value);
                invalidateEmbyPreview();
              }}
              placeholder="用户名（可选，留空同步首位用户进度与收藏）"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-50"
            />
            <input
              value={embyName}
              disabled={isEmbyImporting}
              onChange={(e) => setEmbyName(e.target.value)}
              placeholder="显示名称（如 Emby 私人精选）"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white disabled:opacity-50"
            />
          </div>

          <label className="inline-flex items-center gap-2 text-[11px] text-[var(--text-dim)] cursor-pointer">
            <input
              type="checkbox"
              disabled={isEmbyImporting}
              checked={embyJavOnly}
              onChange={(e) => setEmbyJavOnly(e.target.checked)}
              className="accent-[var(--accent)]"
            />
            <span>混合库额外保护：仅导入带标准番号或 MetaTube / JAV 标签的影片（自动跳过正经电影剧集）</span>
          </label>

          <div className="flex flex-wrap items-center gap-2">
            <PrimaryCta size="sm" disabled={embyBusy} onClick={() => void handleEmbyConnect()}>
              <Server className="w-3.5 h-3.5" /> {embyBusy && !embyPreview ? '连接中…' : '① 连接并精准勾选要导入的媒体库'}
            </PrimaryCta>
            {embyPreview && embyViews.length > 0 ? (
              <PrimaryCta size="sm" disabled={embyBusy || embySelectedIds.length === 0} onClick={() => void handleEmbyImport()}>
                <CheckCircle2 className="w-3.5 h-3.5" /> {isEmbyImporting ? '同步中…' : `② 确认只读同步（已选 ${embySelectedIds.length} 个库）`}
              </PrimaryCta>
            ) : null}
          </div>

          {embyPreview ? (
            <div className="px-3 py-2 rounded-xl bg-white/[0.04] border border-[var(--stroke)] space-y-1 text-[11px]">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-white">
                <span>已核实账号：{embyPreview.selectedUser}</span>
                <span className="font-mono text-[var(--text-dim)] break-all">
                  用户 ID：{embyPreview.selectedUserId}
                </span>
                <span className="font-mono text-[var(--text-dim)] break-all">
                  服务器 ID：{embyPreview.selectedServerId}
                </span>
              </div>
              {embyViews.length === 0 ? (
                <div className="text-[var(--gold)]">当前核实账号下暂无可选媒体库，无法创建同步。</div>
              ) : embySelectedIds.length === 0 ? (
                <div className="text-[var(--gold)]">请核对账号并至少勾选 1 个媒体库后再确认同步。</div>
              ) : null}
            </div>
          ) : null}

          {embyPreview && embyViews.length > 0 ? (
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
                    <span className="inline-flex items-center gap-2 min-w-0">
                      <input
                        type="checkbox"
                        disabled={isEmbyImporting}
                        checked={checked}
                        onChange={() =>
                          setEmbySelectedIds((prev) =>
                            prev.includes(v.id) ? prev.filter((x) => x !== v.id) : [...prev, v.id],
                          )
                        }
                        className="accent-[var(--accent)] shrink-0"
                      />
                      <span className="truncate">{v.name}</span>
                      {v.suggested_nsfw ? (
                        <span className="px-1.5 py-0.5 rounded bg-[var(--soft)] text-[10px] text-[var(--ink)] shrink-0">
                          推荐
                        </span>
                      ) : null}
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

      {/* ==================== 4. 本地目录 / NFO (MDCx / JavSP / Kodi) ==================== */}
      {persona === 'local_nfo' ? (
        <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3 text-xs">
          <div className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">
            AVera 原生秒读影片旁的 <code className="text-white">.nfo</code>、<code className="text-white">-poster.jpg</code>、<code className="text-white">-fanart.jpg</code> 与 <code className="text-white">extrafanart/</code>，零重复刮削、零改动原盘文件，并自动跳过花絮短片。如果平时同时用 Emby 播这些片，接入目录后切去上方「Emby / Jellyfin」选「仅同步多年观影记忆」即可无缝合并历史记录。
          </div>
          <ServerPathGuide variant="migration_local" env={serverEnv} compact />
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
            <select
              value={nfoProvider}
              disabled={nfoBusy}
              onChange={(e) => {
                const next = e.target.value as 'local' | 'strm';
                setNfoProvider(next);
                setNfoLocationMode('auto');
                if (next !== 'strm') setNfoStrmOnLocalSsd(false);
              }}
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white min-w-0 disabled:opacity-50"
            >
              <option value="local" className="bg-[var(--card)] text-white">
                {serverEnv === 'windows'
                  ? '普通目录（本机 / 共享 / 混合 .strm）'
                  : serverEnv === 'docker'
                    ? '普通目录（容器已映射 / 混合 .strm）'
                    : '普通目录（本地 / NAS / 混合 .strm）'}
              </option>
              <option value="strm" className="bg-[var(--card)] text-white">专属 .strm 目录（纯占位文件）</option>
            </select>
            <input
              value={nfoName}
              disabled={nfoBusy}
              onChange={(e) => setNfoName(e.target.value)}
              placeholder={
                serverEnv === 'windows'
                  ? '显示名称（如：本机主片库）'
                  : serverEnv === 'docker'
                    ? '显示名称（如：NAS 主片库）'
                    : '显示名称（如：主片库）'
              }
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white min-w-0 disabled:opacity-50"
            />
            <input
              value={nfoPath}
              disabled={nfoBusy}
              onChange={(e) => {
                setNfoPath(e.target.value);
                if (nfoPathError) setNfoPathError('');
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.nativeEvent.isComposing && !e.repeat) {
                  e.preventDefault();
                  if (nfoPath.trim() && !nfoBusy) {
                    void handleNfoConnect();
                  }
                }
              }}
              placeholder={
                serverEnv === 'windows'
                  ? '文件夹路径（如 D:\\影片 或 \\\\NAS\\影片）'
                  : serverEnv === 'docker'
                    ? '容器内路径（如 /media/影片）'
                    : '文件夹路径（如 /media/影片 或 D:\\影片）'
              }
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white font-mono min-w-0 disabled:opacity-50"
            />
          </div>
          {nfoPathError ? (
            <p role="alert" className="text-[11px] text-[var(--danger)] leading-relaxed break-words">
              {nfoPathError}
            </p>
          ) : serverEnv === 'windows' && nfoPath.trim() && isWindowsDriveRoot(nfoPath) ? (
            <p className="text-[11px] text-[var(--gold)] leading-relaxed break-words">
              建议选择盘内的具体影片文件夹（如 D:\影片），避免直接扫描整个磁盘。
            </p>
          ) : null}
          {nfoBrowseOpen ? (
            <ServerDirBrowser
              env={serverEnv}
              selectLabel="选用"
              onSelect={(picked) => {
                if (nfoBusy) return;
                setNfoPath(picked);
                setNfoPathError('');
                setNfoBrowseOpen(false);
              }}
            />
          ) : null}
          {nfoProvider === 'local' ? (
            <SourceLocation mode={nfoLocationMode} onChange={setNfoLocationMode} disabled={nfoBusy} />
          ) : (
            <div className="p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] space-y-1.5 text-[11px] text-[var(--text-dim)] leading-relaxed">
              <label className="inline-flex items-center gap-2 text-white cursor-pointer select-none">
                <input
                  type="checkbox"
                  disabled={nfoBusy}
                  checked={nfoStrmOnLocalSsd}
                  onChange={(e) => setNfoStrmOnLocalSsd(e.target.checked)}
                  className="accent-[var(--accent)]"
                />
                <span>这些 .strm 小文件放在本机或 NAS 本地硬盘上</span>
              </label>
              <div className="break-words">
                {nfoStrmOnLocalSsd
                  ? '按本地硬盘接入，及时发现 .strm 变化，翻看片库不会连接远端正片。若目录同时有实体视频与 .strm，也可直接选上方「普通目录」。'
                  : '默认按网盘映射保护，不自动高频扫描；若确认 .strm 小文件实际存在本地硬盘再勾选。'}
              </div>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <PrimaryCta size="sm" disabled={nfoBusy || !nfoPath.trim()} onClick={() => void handleNfoConnect()}>
              <FolderOpen className="w-3.5 h-3.5" />{' '}
              {nfoBusy
                ? '接入中…'
                : nfoProvider === 'strm' && !nfoStrmOnLocalSsd
                  ? '只读接入并扫描一次'
                  : nfoProvider === 'local' && nfoLocationMode === 'cloud'
                    ? '只读接入（暂不扫描）'
                    : '只读接入目录'}
            </PrimaryCta>
            <GlassCapsule
              size="sm"
              disabled={nfoBusy}
              active={nfoBrowseOpen}
              onClick={() => setNfoBrowseOpen((v) => !v)}
            >
              <FolderOpen className="w-3.5 h-3.5" /> {nfoBrowseOpen ? '收起目录浏览' : '浏览目录'}
            </GlassCapsule>
            {onGoLibrary ? (
              <GlassCapsule
                size="sm"
                onClick={() => {
                  resetNfoChoiceState();
                  onGoLibrary();
                }}
              >
                {serverEnv === 'windows'
                  ? '去片源页按大类添加文件夹'
                  : serverEnv === 'docker'
                    ? '去片源页按大类勾选已挂载目录'
                    : '去片源页按大类添加目录'}{' '}
                <ArrowRight className="w-3.5 h-3.5" />
              </GlassCapsule>
            ) : null}
            <GlassCapsule size="sm" onClick={() => selectPersona('emby')}>
              再去叠加同步 Emby 观影记忆 →
            </GlassCapsule>
          </div>
          {cloudGuideOwner && cloudGuideOwner === guideScopeId && !bossMode ? (
            <CloudWaitingGuide
              scopeId={cloudGuideOwner}
              showSourcesEntry
              onGoSources={onGoLibrary}
              onDismiss={() => setCloudGuideOwner(null)}
            />
          ) : null}
        </div>
      ) : null}

      {/* ==================== 5. Jvedio ==================== */}
      {persona === 'jvedio' ? (
        <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3 text-xs">
          <div className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">
            支持 Jvedio v4（<code className="text-white">info.sqlite</code>）与 v5（<code className="text-white">app_databases.sqlite</code>）。直接上传本地数据库即可先干跑预览再无损导入收藏、评分、自定义标签与笔记；尚未扫入的影片会按番号留档，之后扫入自动挂钩。
          </div>
          <ServerPathGuide variant="migration_jvedio" env={serverEnv} compact />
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
                .filter(([k, val]) => (typeof val === 'number' || typeof val === 'string') && k !== 'ok' && k !== 'dry_run')
                .slice(0, 8)
                .map(([k, val]) => (
                  <span key={k}>
                    <span className="text-[var(--text-faint)]">{JVEDIO_LABELS[k] || k}：</span>
                    <strong>{String(val)}</strong>
                  </span>
                ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ==================== 6. JavBoss / Stash / NasTools / MoviePilot / 其它工具 ==================== */}
      {persona === 'other_tools' ? (
        <div className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3 text-xs">
          <div className="font-semibold text-white">JavBoss / Stash / NasTools / MoviePilot / 其它整理工具零风险迁入指引</div>
          <ul className="space-y-2 text-[11px] text-[var(--text-dim)] leading-relaxed list-disc pl-4">
            <li>
              <strong className="text-white">第 1 步 · 只读接管已有文件夹</strong>：无论之前用 MDCx、JavSP、JavBoss 还是 MoviePilot 整理过硬盘或网盘，{serverEnv === 'windows' ? '直接只读接入文件夹' : serverEnv === 'docker' ? '先只读映射到容器并接入目录' : '直接只读接入目录'}，已有 <code className="text-white">.nfo</code> 与海报封面会秒级吸收，没有 NFO 的裸视频自动进入多源刮削流水线。
            </li>
            <li>
              <strong className="text-white">第 2 步 · 合并 Emby / Jellyfin 多年观影记忆</strong>：如果你同时用 Emby/Jellyfin 播片攒了好几年收藏与已看进度，接入目录后再切去「Emby / Jellyfin」选「仅同步多年观影记忆」，自动按番号合并、零重复库。
            </li>
            <li>
              <strong className="text-white">第 3 步 · 导入想看清单</strong>：在 JavDB / JavBus 存了大量想看列表的用户，可在「系统 → 插件生态」启用油猴伴侣脚本，一键温和批量导入 AVera 订阅池。
            </li>
          </ul>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            {onGoLibrary ? (
              <PrimaryCta size="sm" onClick={onGoLibrary}>
                {serverEnv === 'windows'
                  ? '去片源页按大类添加我的文件夹'
                  : serverEnv === 'docker'
                    ? '去片源页按大类挂载我的目录'
                    : '去片源页按大类接入我的目录'}{' '}
                <ArrowRight className="w-3.5 h-3.5" />
              </PrimaryCta>
            ) : (
              <PrimaryCta size="sm" onClick={() => selectPersona('local_nfo')}>
                填写本地目录立即接入 →
              </PrimaryCta>
            )}
            <GlassCapsule size="sm" onClick={() => selectPersona('emby')}>
              去同步 Emby 多年观影记忆 →
            </GlassCapsule>
          </div>
        </div>
      ) : null}

      {/* 底部：剧照与缓存无损瘦身进度卡 */}
      <MediaSlimmerCard />
    </div>
  );
};
