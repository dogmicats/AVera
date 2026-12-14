import React, { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowRightLeft,
  Check,
  ChevronRight,
  ChevronUp,
  Cloud,
  Folder,
  FolderPlus,
  HardDrive,
  RefreshCw,
  Server,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react';
import {
  browseMountedDirsV1,
  createV1Library,
  deleteV1Library,
  fetchContentTypesV1,
  previewEmbyViewsV1,
  scanV1Library,
  updateV1Library,
  type AveraLibrary,
  type MountEntryV1,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { GlassCapsule, PrimaryCta } from '@/components/ui/GlassKit';

interface CategorySlot {
  id: string;
  title: string;
  primaryType: string;
  matchTypes: string[];
  isCustom?: boolean;
}

const DEFAULT_CATEGORIES: CategorySlot[] = [
  { id: 'jav', title: '日本影片（JAV）', primaryType: 'jav', matchTypes: ['jav'] },
  { id: 'fc2', title: 'FC2', primaryType: 'fc2', matchTypes: ['fc2'] },
  { id: 'cn_selfie', title: '国产自拍 / 网黄', primaryType: 'cn_selfie', matchTypes: ['cn_selfie'] },
  { id: 'cn', title: '国产厂牌（麻豆 / 糖心等）', primaryType: 'cn', matchTypes: ['cn', 'cn_studio'] },
  { id: 'western', title: '欧美影片', primaryType: 'western', matchTypes: ['western'] },
  { id: 'anime', title: '里番动漫', primaryType: 'anime', matchTypes: ['anime'] },
  { id: 'comic_3d', title: 'AI 漫剧 / 3D', primaryType: 'comic_3d', matchTypes: ['comic_3d'] },
  { id: 'mixed', title: '小视频 / 其他混合', primaryType: '', matchTypes: ['', 'clip'] },
];

const SCAN_INTERVAL_OPTIONS: Array<{ value: number; label: string }> = [
  { value: 0, label: '仅手动扫描' },
  { value: 600, label: '每 10 分钟' },
  { value: 3600, label: '每 1 小时' },
  { value: 86400, label: '每天一次' },
];

function inferCategoryId(lib: AveraLibrary, customIds: Set<string>): string {
  const cfgType = String(lib.config?.default_content_type || '').trim().toLowerCase();
  if (cfgType) {
    if (customIds.has(cfgType)) return cfgType;
    const hit = DEFAULT_CATEGORIES.find((c) => c.matchTypes.includes(cfgType));
    if (hit) return hit.id;
  }
  const hay = `${lib.name || ''} ${lib.root_path || ''}`.toLowerCase();
  if (/(漫剧|ai短剧|3d|mmd|sfm|vam|comic_3d|dlsite)/.test(hay)) return 'comic_3d';
  if (/(里番|anime|hentai|ova)/.test(hay)) return 'anime';
  if (/(fc2)/.test(hay)) return 'fc2';
  if (/(欧美|western|onlyfans|brazzers|vixen|blacked)/.test(hay)) return 'western';
  if (/(国产厂牌|麻豆|糖心|星空|天美|精东|91制片|cn_studio)/.test(hay)) return 'cn';
  if (/(网黄|自拍|国产|推特|twitter|cn_selfie)/.test(hay)) return 'cn_selfie';
  if (/(jav|破解|无码|流出|giga|有码|归档)/.test(hay)) return 'jav';
  return 'mixed';
}

function makeLibraryKey(catId: string, dirPath: string, existingKeys: Set<string>): string {
  const baseName =
    dirPath
      .replace(/\\/g, '/')
      .replace(/\/+$/, '')
      .split('/')
      .pop() || 'dir';
  const ascii = baseName
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 20);
  const hash = Array.from(dirPath).reduce((acc, ch) => ((acc * 31 + ch.charCodeAt(0)) >>> 0), 0).toString(36).slice(0, 5);
  let cand = `${catId || 'dir'}_${ascii || 'folder'}_${hash}`;
  let idx = 2;
  while (existingKeys.has(cand)) {
    cand = `${catId || 'dir'}_${ascii || 'folder'}_${hash}_${idx++}`;
  }
  return cand;
}

function folderBaseName(dirPath: string): string {
  const norm = dirPath.replace(/\\/g, '/').replace(/\/+$/, '');
  return norm.split('/').pop() || norm || '新文件夹';
}

interface FolderDraft {
  name: string;
  root_path: string;
  is_cloud_mount: boolean;
  read_only: boolean;
  writeback_enabled: boolean;
  auto_scan_interval_sec: number;
  default_content_type: string;
  local_placeholders: boolean;
  accept_local_copies: boolean;
}

export const CategorySourceConfigPanel: React.FC<{
  libs: AveraLibrary[];
  refetchLibs: () => Promise<unknown>;
  onOpenMigration?: () => void;
}> = ({ libs, refetchLibs, onOpenMigration }) => {
  const { pushToast } = useApp();
  const queryClient = useQueryClient();
  const { data: contentTypes = [] } = useQuery({
    queryKey: ['v1-content-types'],
    queryFn: fetchContentTypesV1,
    staleTime: 60_000,
  });

  // Picker state: which category currently has its "+ 添加文件夹" dropdown open
  const [pickerCatId, setPickerCatId] = useState<string | null>(null);
  const [browsePath, setBrowsePath] = useState('');
  const [manualPath, setManualPath] = useState('');
  const [addingPath, setAddingPath] = useState('');

  // Secondary folder config card state
  const [selectedLibKey, setSelectedLibKey] = useState<string | null>(null);
  const [draft, setDraft] = useState<FolderDraft | null>(null);
  const [editPathPickerOpen, setEditPathPickerOpen] = useState(false);
  const [savingKey, setSavingKey] = useState('');
  const [scanningKey, setScanningKey] = useState('');

  // Lightweight Emby / Jellyfin modal state
  const [embyOpen, setEmbyOpen] = useState(false);
  const [embyProvider, setEmbyProvider] = useState<'emby' | 'jellyfin'>('emby');
  const [embyUrl, setEmbyUrl] = useState('');
  const [embyApiKey, setEmbyApiKey] = useState('');
  const [embyUsername, setEmbyUsername] = useState('');
  const [embyViews, setEmbyViews] = useState<Array<{ id: string; name: string; item_count?: number }>>([]);
  const [embySelectedViewIds, setEmbySelectedViewIds] = useState<string[]>([]);
  const [embyBusy, setEmbyBusy] = useState(false);

  const { data: mountsResp, isFetching: mountsLoading } = useQuery({
    queryKey: ['v1-browse-mounts', browsePath],
    queryFn: () => browseMountedDirsV1(browsePath),
    enabled: pickerCatId !== null || editPathPickerOpen,
  });

  const categories = useMemo<CategorySlot[]>(() => {
    const extras: CategorySlot[] = contentTypes
      .filter((ct) => ct.builtin === false)
      .map((ct) => ({
        id: ct.key,
        title: ct.label,
        primaryType: ct.key,
        matchTypes: [ct.key],
        isCustom: true,
      }));
    return [...DEFAULT_CATEGORIES, ...extras];
  }, [contentTypes]);

  const customIds = useMemo(() => new Set(categories.filter((c) => c.isCustom).map((c) => c.id)), [categories]);

  const folderLibs = useMemo(
    () => libs.filter((l) => l.provider === 'local' || l.provider === 'strm'),
    [libs],
  );
  const bridgeLibs = useMemo(
    () => libs.filter((l) => l.provider === 'emby' || l.provider === 'jellyfin'),
    [libs],
  );

  const libsByCat = useMemo(() => {
    const map: Record<string, AveraLibrary[]> = {};
    for (const c of categories) map[c.id] = [];
    for (const l of folderLibs) {
      const cid = inferCategoryId(l, customIds);
      (map[cid] ??= []).push(l);
    }
    return map;
  }, [categories, folderLibs, customIds]);

  const addedPaths = useMemo(
    () => new Set(folderLibs.map((l) => (l.root_path || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase())),
    [folderLibs],
  );
  const existingKeys = useMemo(() => new Set(libs.map((l) => l.library_key)), [libs]);

  const openFolderConfig = (lib: AveraLibrary) => {
    if (selectedLibKey === lib.library_key) {
      setSelectedLibKey(null);
      setDraft(null);
      setEditPathPickerOpen(false);
      return;
    }
    setSelectedLibKey(lib.library_key);
    setEditPathPickerOpen(false);
    const isCloud = Boolean(lib.is_cloud_mount);
    const isReadOnly = Boolean(lib.read_only);
    const isMountRo = Boolean(lib.mount_read_only);
    setDraft({
      name: lib.name || folderBaseName(lib.root_path),
      root_path: lib.root_path || '',
      is_cloud_mount: isCloud,
      read_only: isReadOnly,
      writeback_enabled: Boolean(lib.writeback_enabled) && !isReadOnly,
      auto_scan_interval_sec: Number(lib.config?.auto_scan_interval_sec ?? (isCloud ? 0 : 600)),
      default_content_type: String(lib.config?.default_content_type ?? inferCategoryId(lib, customIds)),
      local_placeholders: lib.provider === 'strm' && !isCloud && lib.config?.local_placeholders === true,
      accept_local_copies:
        lib.provider === 'local' &&
        !isCloud &&
        !isReadOnly &&
        !isMountRo &&
        lib.config?.accept_local_copies === true,
    });
  };

  const updateDraftRootPath = (lib: AveraLibrary, nextPath: string) => {
    setDraft((prev) => {
      if (!prev || nextPath === prev.root_path) return prev;
      return {
        ...prev,
        root_path: nextPath,
        ...(lib.provider === 'strm'
          ? { is_cloud_mount: true, local_placeholders: false }
          : { local_placeholders: false }),
        accept_local_copies: false,
      };
    });
  };

  const handleQuickAddFolder = async (cat: CategorySlot, entry: { path: string; name?: string; is_cloud_hint?: boolean }) => {
    const cleanPath = entry.path.trim();
    if (!cleanPath) return;
    const normLow = cleanPath.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
    if (addedPaths.has(normLow)) {
      pushToast('这个文件夹已经添加过了', 'info');
      return;
    }
    setAddingPath(cleanPath);
    try {
      const key = makeLibraryKey(cat.id, cleanPath, existingKeys);
      const name = (entry.name || folderBaseName(cleanPath)).trim();
      const isCloud = Boolean(entry.is_cloud_hint);
      const shouldInitialScan = !isCloud;
      const created = await createV1Library({
        library_key: key,
        name,
        provider: 'local',
        root_path: cleanPath,
        read_only: true,
        writeback_enabled: false,
        is_cloud_mount: isCloud,
        ...(shouldInitialScan ? { initial_scan: true } : {}),
        config: {
          default_content_type: cat.primaryType,
          auto_scan_interval_sec: isCloud ? 0 : 600,
        },
      });
      const initialScanStarted = shouldInitialScan && Boolean(created?.initial_scan_started);
      await refetchLibs();
      void queryClient.invalidateQueries({ queryKey: ['browse'] });
      setManualPath('');
      pushToast(
        initialScanStarted
          ? `已添加「${name}」到${cat.title}，正在后台发现影片，可直接进入片库查看`
          : `已添加「${name}」到${cat.title}`,
        'accent',
      );
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '添加失败', 'danger');
    } finally {
      setAddingPath('');
    }
  };

  const handleSaveFolder = async (lib: AveraLibrary) => {
    if (!draft) return;
    setSavingKey(lib.library_key);
    try {
      const canAcceptCopies =
        lib.provider === 'local' &&
        !draft.is_cloud_mount &&
        !draft.read_only &&
        !Boolean(lib.mount_read_only);
      const nextConfig: Record<string, unknown> = {
        default_content_type: draft.default_content_type === 'mixed' ? '' : draft.default_content_type,
      };
      if (lib.provider === 'strm') {
        nextConfig.local_placeholders = !draft.is_cloud_mount && draft.local_placeholders;
        nextConfig.accept_local_copies = false;
      } else if (lib.provider === 'local') {
        nextConfig.accept_local_copies = canAcceptCopies ? draft.accept_local_copies : false;
        nextConfig.local_placeholders = false;
      }
      await updateV1Library(lib.library_key, {
        name: draft.name.trim() || lib.name,
        root_path: draft.root_path.trim() || lib.root_path,
        is_cloud_mount: draft.is_cloud_mount,
        read_only: draft.read_only,
        writeback_enabled: draft.read_only ? false : draft.writeback_enabled,
        auto_scan_interval_sec: draft.auto_scan_interval_sec,
        config: nextConfig,
      });
      setEditPathPickerOpen(false);
      await refetchLibs();
      void queryClient.invalidateQueries({ queryKey: ['local-copies'] });
      pushToast(`已保存「${draft.name.trim() || lib.name}」配置`, 'accent');
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '保存失败', 'danger');
    } finally {
      setSavingKey('');
    }
  };

  const handleScanFolder = async (lib: AveraLibrary) => {
    setScanningKey(lib.library_key);
    try {
      const r = await scanV1Library(lib.library_key);
      const res = (r || {}) as Record<string, unknown>;
      const scanned = Number(res.scanned ?? 0);
      const isOffline = res.root_online === false || res.monitor_status === 'offline';
      const isFailed = res.ok === false || res.monitor_status === 'error';
      const isPartial = Boolean(res.partial) || res.monitor_status === 'partial';
      if (isOffline || isFailed) {
        pushToast('无法读取片库，请检查挂载和目录读取权限后重试。', 'danger');
      } else if (isPartial) {
        pushToast('部分文件夹无法读取，已保留可用影片。请检查目录权限后重试。', 'info');
      } else {
        pushToast(`「${lib.name}」扫描完成：识别 ${scanned} 个文件`, 'accent');
      }
      await refetchLibs();
      if (!isOffline && !isFailed && (scanned > 0 || !isPartial)) {
        void queryClient.invalidateQueries({ queryKey: ['browse'] });
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : '';
      pushToast(msg || '扫描失败', 'danger');
    } finally {
      setScanningKey('');
    }
  };

  const handleRemoveFolder = async (lib: AveraLibrary) => {
    if (!window.confirm(`确定从 AVera 移除「${lib.name}」？\n仅移除记录，绝不删除你的硬盘文件与观看记忆。`)) {
      return;
    }
    setSavingKey(lib.library_key);
    try {
      await deleteV1Library(lib.library_key, true);
      if (selectedLibKey === lib.library_key) {
        setSelectedLibKey(null);
        setDraft(null);
      }
      await refetchLibs();
      void queryClient.invalidateQueries({ queryKey: ['local-copies'] });
      pushToast(`已安全移除「${lib.name}」`, 'info');
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '移除失败', 'danger');
    } finally {
      setSavingKey('');
    }
  };

  const mountEntries: MountEntryV1[] = mountsResp?.entries ?? [];

  return (
    <section className="glass-card p-6 space-y-5">
      {/* 顶部一句醒目短提示（严禁冗余长文） */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-bold text-white tracking-tight">
          只需把文件夹添加到对应大类，其余全部自动完成
        </h2>
        <span className="px-2.5 py-0.5 rounded-full text-xs bg-[var(--soft)] text-[var(--ink)] tabular-nums">
          已接入 {folderLibs.length} 个文件夹
        </span>
      </div>

      {/* 按大类平铺卡片 */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
        {categories.map((cat) => {
          const catLibs = libsByCat[cat.id] || [];
          const catCount = catLibs.reduce((sum, l) => sum + Number(l.item_count || 0), 0);
          const pickerOpen = pickerCatId === cat.id;
          const activeLibInCat = catLibs.find((l) => l.library_key === selectedLibKey) || null;

          return (
            <div
              key={cat.id}
              className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="text-sm font-bold text-white truncate">{cat.title}</span>
                  {catCount > 0 ? (
                    <span className="px-2 py-0.5 rounded-full text-[11px] bg-[var(--soft)] text-[var(--ink)] tabular-nums shrink-0">
                      {catCount.toLocaleString()} 部
                    </span>
                  ) : null}
                </div>
                <GlassCapsule
                  size="sm"
                  active={pickerOpen}
                  onClick={() => {
                    if (pickerOpen) {
                      setPickerCatId(null);
                    } else {
                      setPickerCatId(cat.id);
                      setBrowsePath('');
                    }
                  }}
                >
                  {pickerOpen ? <X className="w-3.5 h-3.5" /> : <FolderPlus className="w-3.5 h-3.5 text-[var(--ink)]" />}
                  {pickerOpen ? '收起' : '+ 添加文件夹'}
                </GlassCapsule>
              </div>

              {/* 挂载目录浏览下拉选择器 */}
              {pickerOpen ? (
                <div className="p-3 rounded-xl bg-black/40 border border-[var(--stroke-hi)] space-y-2.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] text-[var(--text-dim)] truncate">
                      {browsePath ? `当前目录：${browsePath}` : '选择已挂载目录'}
                    </span>
                    {browsePath ? (
                      <button
                        type="button"
                        onClick={() => setBrowsePath(mountsResp?.parent_path || '')}
                        className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer shrink-0"
                      >
                        返回上级
                      </button>
                    ) : null}
                  </div>

                  {mountsLoading ? (
                    <div className="py-3 text-center text-[var(--text-faint)]">读取目录中…</div>
                  ) : mountEntries.length > 0 ? (
                    <div className="max-h-52 overflow-y-auto space-y-1 pr-1">
                      {mountEntries.map((ent) => {
                        const normLow = ent.path.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
                        const already = addedPaths.has(normLow);
                        const busy = addingPath === ent.path;
                        return (
                          <div
                            key={ent.path}
                            className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-white/[0.04] hover:bg-white/[0.08] transition-colors"
                          >
                            <button
                              type="button"
                              disabled={already || busy}
                              onClick={() => void handleQuickAddFolder(cat, ent)}
                              className="flex items-center gap-2 min-w-0 flex-1 text-left cursor-pointer disabled:opacity-60 disabled:cursor-default"
                            >
                              {ent.is_cloud_hint ? (
                                <Cloud className="w-3.5 h-3.5 text-sky-300 shrink-0" />
                              ) : (
                                <HardDrive className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                              )}
                              <span className="text-white font-medium truncate">{ent.name}</span>
                              <span className="text-[10px] text-[var(--text-faint)] font-mono truncate hidden sm:inline">
                                {ent.path}
                              </span>
                            </button>
                            <div className="flex items-center gap-1 shrink-0">
                              {already ? (
                                <span className="inline-flex items-center gap-0.5 text-[10px] text-emerald-300 px-1.5 py-0.5">
                                  <Check className="w-3 h-3" /> 已添
                                </span>
                              ) : (
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => void handleQuickAddFolder(cat, ent)}
                                  className="px-2 py-0.5 rounded-md bg-[var(--accent)] text-[var(--on-accent)] text-[11px] font-semibold cursor-pointer"
                                >
                                  {busy ? '…' : '添加'}
                                </button>
                              )}
                              <button
                                type="button"
                                title="查看子文件夹"
                                onClick={() => setBrowsePath(ent.path)}
                                className="p-1 rounded-md text-[var(--text-dim)] hover:text-white hover:bg-white/[0.08] cursor-pointer"
                              >
                                <ChevronRight className="w-3.5 h-3.5" />
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ) : (
                    <div className="text-[11px] text-[var(--text-faint)] py-1">
                      未发现更多子目录，可在下方直接输入路径。
                    </div>
                  )}

                  {/* 手动路径兜底 */}
                  <div className="flex items-center gap-1.5 pt-1 border-t border-white/[0.06]">
                    <input
                      value={manualPath}
                      onChange={(e) => setManualPath(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && manualPath.trim()) {
                          void handleQuickAddFolder(cat, { path: manualPath.trim() });
                        }
                      }}
                      placeholder="或手动输入目录路径，如 /media/JAV"
                      className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white text-[11px]"
                    />
                    <PrimaryCta
                      size="sm"
                      disabled={!manualPath.trim() || Boolean(addingPath)}
                      onClick={() => void handleQuickAddFolder(cat, { path: manualPath.trim() })}
                    >
                      添加
                    </PrimaryCta>
                  </div>
                </div>
              ) : null}

              {/* 已添加的文件夹胶囊 */}
              {catLibs.length === 0 ? (
                <div className="text-[11px] text-[var(--text-faint)] py-1">暂未添加文件夹</div>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {catLibs.map((lib) => {
                    const isSelected = selectedLibKey === lib.library_key;
                    const isCloud = Boolean(lib.is_cloud_mount);
                    return (
                      <button
                        key={lib.library_key}
                        type="button"
                        onClick={() => openFolderConfig(lib)}
                        title={`${lib.root_path}（点击展开配置）`}
                        className={[
                          'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs border transition-all cursor-pointer',
                          isSelected
                            ? 'bg-[var(--soft)] border-[var(--accent)] text-white'
                            : 'bg-white/[0.05] border-[var(--stroke)] text-white/90 hover:border-[var(--stroke-hi)]',
                        ].join(' ')}
                      >
                        {isCloud ? (
                          <Cloud className="w-3.5 h-3.5 text-sky-300 shrink-0" />
                        ) : (
                          <HardDrive className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                        )}
                        <span className="font-medium max-w-[140px] truncate">{lib.name}</span>
                        <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                          {Number(lib.item_count || 0)}
                        </span>
                        {lib.last_error && <span className="text-[var(--gold)]">需检查</span>}
                        {isSelected ? <ChevronUp className="w-3 h-3 text-[var(--ink)]" /> : null}
                      </button>
                    );
                  })}
                </div>
              )}

              {/* 点击文件夹胶囊后展开的次级配置卡片 */}
              {activeLibInCat && draft ? (
                <div className="p-3.5 rounded-xl bg-black/35 border border-[var(--stroke-hi)] space-y-3 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-semibold text-white truncate">{activeLibInCat.name}</div>
                      <div className="font-mono text-[11px] text-[var(--text-faint)] truncate">
                        {activeLibInCat.root_path}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedLibKey(null);
                        setDraft(null);
                      }}
                      className="p-1 text-[var(--text-dim)] hover:text-white cursor-pointer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  <div className="space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] text-[var(--text-dim)]">文件夹路径</span>
                      <button
                        type="button"
                        onClick={() => {
                          setEditPathPickerOpen((v) => !v);
                          setBrowsePath('');
                        }}
                        className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                      >
                        {editPathPickerOpen ? '收起目录选择' : '浏览选择路径'}
                      </button>
                    </div>
                    <input
                      value={draft.root_path}
                      onChange={(e) => updateDraftRootPath(activeLibInCat, e.target.value)}
                      placeholder="/media/..."
                      className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white font-mono text-[11px]"
                    />
                    {editPathPickerOpen ? (
                      <div className="p-2.5 rounded-lg bg-black/50 border border-[var(--stroke)] space-y-1.5 max-h-44 overflow-y-auto">
                        <div className="flex items-center justify-between text-[10px] text-[var(--text-faint)]">
                          <span className="truncate">{browsePath || '已挂载目录'}</span>
                          {browsePath ? (
                            <button
                              type="button"
                              onClick={() => setBrowsePath(mountsResp?.parent_path || '')}
                              className="text-[var(--ink)] hover:underline cursor-pointer shrink-0"
                            >
                              返回上级
                            </button>
                          ) : null}
                        </div>
                        {mountsLoading ? (
                          <div className="text-[11px] text-[var(--text-faint)] py-1">读取目录中…</div>
                        ) : (
                          mountEntries.map((ent) => (
                            <div
                              key={ent.path}
                              className="flex items-center justify-between gap-2 px-2 py-1 rounded bg-white/[0.04] hover:bg-white/[0.08]"
                            >
                              <button
                                type="button"
                                onClick={() => {
                                  updateDraftRootPath(activeLibInCat, ent.path);
                                  setEditPathPickerOpen(false);
                                }}
                                className="flex items-center gap-1.5 min-w-0 flex-1 text-left text-[11px] text-white cursor-pointer"
                              >
                                <Folder className="w-3 h-3 text-[var(--ink)] shrink-0" />
                                <span className="truncate font-mono">{ent.path}</span>
                              </button>
                              <button
                                type="button"
                                title="进入子目录"
                                onClick={() => setBrowsePath(ent.path)}
                                className="p-0.5 text-[var(--text-dim)] hover:text-white cursor-pointer"
                              >
                                <ChevronRight className="w-3 h-3" />
                              </button>
                            </div>
                          ))
                        )}
                      </div>
                    ) : null}
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    <label className="space-y-1">
                      <span className="text-[11px] text-[var(--text-dim)]">显示名称</span>
                      <input
                        value={draft.name}
                        onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                        className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white"
                      />
                    </label>
                    <label className="space-y-1">
                      <span className="text-[11px] text-[var(--text-dim)]">归属大类</span>
                      <select
                        value={draft.default_content_type}
                        onChange={(e) => setDraft({ ...draft, default_content_type: e.target.value })}
                        className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white"
                      >
                        {categories.map((opt) => (
                          <option key={opt.id} value={opt.primaryType || 'mixed'} className="bg-[#161215]">
                            {opt.title}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="space-y-1">
                      <span className="text-[11px] text-[var(--text-dim)]">盘符模式</span>
                      {activeLibInCat.provider === 'strm' ? (
                        <select
                          value={draft.local_placeholders && !draft.is_cloud_mount ? 'local' : 'cloud'}
                          onChange={(e) => {
                            const pickedLocal = e.target.value === 'local';
                            setDraft({
                              ...draft,
                              is_cloud_mount: !pickedLocal,
                              local_placeholders: pickedLocal,
                              accept_local_copies: false,
                            });
                          }}
                          className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white"
                        >
                          <option value="cloud" className="bg-black text-white">网盘 / 真实挂载（不高频扫）</option>
                          <option value="local" className="bg-black text-white">本地硬盘（仅读占位和资料）</option>
                        </select>
                      ) : (
                        <select
                          value={draft.is_cloud_mount ? 'cloud' : 'local'}
                          onChange={(e) => {
                            const nextCloud = e.target.value === 'cloud';
                            setDraft({
                              ...draft,
                              is_cloud_mount: nextCloud,
                              accept_local_copies: nextCloud ? false : draft.accept_local_copies,
                            });
                          }}
                          className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white"
                        >
                          <option value="local" className="bg-black text-white">本地磁盘（支持快速扫帧）</option>
                          <option value="cloud" className="bg-black text-white">网盘防风控（零探针）</option>
                        </select>
                      )}
                    </label>
                    <label className="space-y-1">
                      <span className="text-[11px] text-[var(--text-dim)]">自动扫描间隔</span>
                      <select
                        value={draft.auto_scan_interval_sec}
                        onChange={(e) => setDraft({ ...draft, auto_scan_interval_sec: Number(e.target.value) })}
                        className="w-full px-2.5 py-1.5 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white"
                      >
                        {SCAN_INTERVAL_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value} className="bg-[#161215]">
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>

                  {activeLibInCat.provider === 'strm' ? (
                    <p className="text-[11px] text-[var(--text-faint)] leading-relaxed">
                      {draft.local_placeholders && !draft.is_cloud_mount
                        ? '本地硬盘 STRM 仅读取本地 .strm 占位文件与旁挂资料，不探测远端视频流；更换根目录后需重新确认。'
                        : '真实挂载 / 网盘模式不会高频扫描目录，以防触发风控；若 .strm 占位文件位于本地硬盘，请明确选择「本地硬盘」。'}
                    </p>
                  ) : draft.is_cloud_mount ? (
                    <p className="text-[11px] text-[var(--text-faint)] leading-relaxed">
                      真实挂载 / 网盘模式不会高频扫描目录，以降低风控与接口压力。
                    </p>
                  ) : null}

                  <div className="flex flex-wrap items-center gap-4 pt-1">
                    <label className="inline-flex items-center gap-1.5 text-[var(--text-dim)] cursor-pointer">
                      <input
                        type="checkbox"
                        checked={draft.read_only}
                        onChange={(e) => {
                          const nextRo = e.target.checked;
                          setDraft({
                            ...draft,
                            read_only: nextRo,
                            writeback_enabled: nextRo ? false : draft.writeback_enabled,
                            accept_local_copies: nextRo ? false : draft.accept_local_copies,
                          });
                        }}
                        className="accent-[var(--accent)]"
                      />
                      <ShieldCheck className="w-3.5 h-3.5 text-emerald-300" /> 只读保护
                    </label>
                    <label
                      className={`inline-flex items-center gap-1.5 cursor-pointer ${
                        draft.read_only ? 'opacity-45' : 'text-[var(--text-dim)]'
                      }`}
                    >
                      <input
                        type="checkbox"
                        disabled={draft.read_only}
                        checked={!draft.read_only && draft.writeback_enabled}
                        onChange={(e) => setDraft({ ...draft, writeback_enabled: e.target.checked })}
                        className="accent-[var(--accent)]"
                      />
                      允许整理重命名写回
                    </label>
                  </div>

                  {activeLibInCat.provider === 'local' &&
                  !draft.is_cloud_mount &&
                  !draft.read_only &&
                  !activeLibInCat.mount_read_only ? (
                    <div className="p-2.5 rounded-xl bg-white/[0.03] border border-[var(--stroke)] space-y-1">
                      <label className="inline-flex items-center gap-1.5 text-white cursor-pointer">
                        <input
                          type="checkbox"
                          checked={draft.accept_local_copies}
                          onChange={(e) => setDraft({ ...draft, accept_local_copies: e.target.checked })}
                          className="accent-[var(--accent)]"
                        />
                        <HardDrive className="w-3.5 h-3.5 text-[var(--ink)]" /> 接收手动保存的副本
                      </label>
                      <p className="text-[11px] text-[var(--text-faint)] leading-relaxed">
                        只将用户明确选中的版本新增副本到此目录，绝不处理原件；与「允许整理重命名写回」相互独立。
                      </p>
                    </div>
                  ) : activeLibInCat.provider === 'local' &&
                    !draft.is_cloud_mount &&
                    draft.read_only &&
                    !activeLibInCat.mount_read_only ? (
                    <p className="text-[11px] text-[var(--text-faint)] leading-relaxed">
                      如需允许此目录接收手动保存的副本，请先手动取消上方「只读保护」后再单独开启。
                    </p>
                  ) : null}

                  {activeLibInCat.last_error && (
                    <p role="status" className="text-[var(--gold)]">
                      {activeLibInCat.last_error}。{activeLibInCat.fix_hint}。
                    </p>
                  )}
                  {activeLibInCat.mount_read_only ? (
                    <div className="px-3 py-2 rounded-lg bg-amber-500/10 border border-amber-400/30 text-[11px] text-amber-200 leading-relaxed">
                      Docker 容器当前以<strong>只读 (:ro)</strong> 挂载了此目录——即使取消上方「只读保护」，容器内也无法移动或清理文件。如需直接在 AVera 内洗版/整理，请先将 Docker 挂载配置中的 <code className="px-1 rounded bg-black/40">:ro</code> 改为读写并重启容器。
                    </div>
                  ) : null}

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-white/[0.06]">
                    <div className="flex items-center gap-1.5">
                      <PrimaryCta
                        size="sm"
                        disabled={savingKey === activeLibInCat.library_key}
                        onClick={() => void handleSaveFolder(activeLibInCat)}
                      >
                        {savingKey === activeLibInCat.library_key ? '保存中…' : '保存设置'}
                      </PrimaryCta>
                      <GlassCapsule
                        size="sm"
                        disabled={scanningKey === activeLibInCat.library_key}
                        onClick={() => void handleScanFolder(activeLibInCat)}
                      >
                        <RefreshCw
                          className={`w-3.5 h-3.5 ${scanningKey === activeLibInCat.library_key ? 'animate-spin' : ''}`}
                        />
                        立即扫描
                      </GlassCapsule>
                    </div>
                    <GlassCapsule
                      size="sm"
                      className="text-rose-300"
                      disabled={savingKey === activeLibInCat.library_key}
                      onClick={() => void handleRemoveFolder(activeLibInCat)}
                    >
                      <Trash2 className="w-3.5 h-3.5" /> 安全移除
                    </GlassCapsule>
                  </div>
                </div>
              ) : null}
            </div>
          );
        })}
      </div>

      {/* 底部轻量次级入口：Emby/Jellyfin 桥接 & 旧版搬家 */}
      <div className="pt-3 border-t border-[var(--stroke)] flex flex-wrap items-center justify-between gap-3 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <GlassCapsule size="sm" active={embyOpen} onClick={() => setEmbyOpen((v) => !v)}>
            <Server className="w-3.5 h-3.5 text-[var(--ink)]" /> 接入 Emby / Jellyfin
            {bridgeLibs.length > 0 ? (
              <span className="ml-1 px-1.5 rounded-full text-[10px] bg-[var(--soft)] text-[var(--ink)] tabular-nums">
                {bridgeLibs.length}
              </span>
            ) : null}
          </GlassCapsule>
          {onOpenMigration ? (
            <GlassCapsule size="sm" onClick={onOpenMigration}>
              <ArrowRightLeft className="w-3.5 h-3.5 text-[var(--ink)]" /> 从旧版 Amane / Jvedio 搬家
            </GlassCapsule>
          ) : null}
        </div>
        {bridgeLibs.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            {bridgeLibs.map((b) => (
              <span
                key={b.library_key}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/[0.04] border border-[var(--stroke)] text-[11px] text-[var(--text-dim)]"
              >
                <Folder className="w-3 h-3 text-[var(--ink)]" />
                {b.name}
                <button
                  type="button"
                  title="扫描"
                  onClick={() => void handleScanFolder(b)}
                  className="hover:text-white cursor-pointer"
                >
                  <RefreshCw className={`w-3 h-3 ${scanningKey === b.library_key ? 'animate-spin' : ''}`} />
                </button>
                <button
                  type="button"
                  title="安全移除"
                  onClick={() => void handleRemoveFolder(b)}
                  className="hover:text-rose-300 cursor-pointer"
                >
                  <X className="w-3 h-3" />
                </button>
              </span>
            ))}
          </div>
        ) : null}
      </div>

      {/* 折叠的 Emby / Jellyfin 精准挑库卡片 */}
      {embyOpen ? (
        <div className="p-4 rounded-2xl bg-black/35 border border-[var(--stroke-hi)] space-y-3 text-xs">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <GlassCapsule size="sm" active={embyProvider === 'emby'} onClick={() => setEmbyProvider('emby')}>
                Emby
              </GlassCapsule>
              <GlassCapsule size="sm" active={embyProvider === 'jellyfin'} onClick={() => setEmbyProvider('jellyfin')}>
                Jellyfin
              </GlassCapsule>
            </div>
            <button type="button" onClick={() => setEmbyOpen(false)} className="text-[var(--text-dim)] hover:text-white cursor-pointer">
              <X className="w-4 h-4" />
            </button>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
            <input
              value={embyUrl}
              onChange={(e) => setEmbyUrl(e.target.value)}
              placeholder="服务地址，如 http://192.168.1.10:8096"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <input
              value={embyApiKey}
              onChange={(e) => setEmbyApiKey(e.target.value)}
              type="password"
              placeholder="API Key"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <input
              value={embyUsername}
              onChange={(e) => setEmbyUsername(e.target.value)}
              placeholder="用户名（可选）"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <GlassCapsule
              size="sm"
              disabled={!embyUrl.trim() || !embyApiKey.trim() || embyBusy}
              onClick={async () => {
                setEmbyBusy(true);
                try {
                  const res = await previewEmbyViewsV1({
                    base_url: embyUrl.trim(),
                    api_key: embyApiKey.trim(),
                    username: embyUsername.trim(),
                  });
                  const views = res.views || [];
                  setEmbyViews(views);
                  setEmbySelectedViewIds([]);
                  pushToast(`已读取 ${views.length} 个媒体库，请勾选要导入的库`, 'accent');
                } catch (e) {
                  pushToast(e instanceof Error ? e.message : '连接失败', 'danger');
                } finally {
                  setEmbyBusy(false);
                }
              }}
            >
              读取媒体库列表
            </GlassCapsule>
            <PrimaryCta
              size="sm"
              disabled={!embyUrl.trim() || !embyApiKey.trim() || embyBusy}
              onClick={async () => {
                setEmbyBusy(true);
                try {
                  const key = makeLibraryKey(embyProvider, embyUrl.trim(), existingKeys);
                  await createV1Library({
                    library_key: key,
                    name: embyProvider === 'emby' ? 'Emby 媒体库' : 'Jellyfin 媒体库',
                    provider: embyProvider,
                    root_path: embyUrl.trim(),
                    read_only: true,
                    config: {
                      base_url: embyUrl.trim(),
                      api_key: embyApiKey.trim(),
                      username: embyUsername.trim(),
                      selected_view_ids: embySelectedViewIds,
                    },
                  });
                  setEmbyUrl('');
                  setEmbyApiKey('');
                  setEmbyViews([]);
                  setEmbyOpen(false);
                  await refetchLibs();
                  pushToast('已接入，可点击上方刷新图标开始同步', 'accent');
                } catch (e) {
                  pushToast(e instanceof Error ? e.message : '接入失败', 'danger');
                } finally {
                  setEmbyBusy(false);
                }
              }}
            >
              确认接入
            </PrimaryCta>
          </div>
          {embyViews.length > 0 ? (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {embyViews.map((v) => {
                const picked = embySelectedViewIds.includes(v.id);
                return (
                  <GlassCapsule
                    key={v.id}
                    size="sm"
                    active={picked}
                    onClick={() =>
                      setEmbySelectedViewIds((prev) =>
                        prev.includes(v.id) ? prev.filter((x) => x !== v.id) : [...prev, v.id],
                      )
                    }
                  >
                    {v.name} {v.item_count !== undefined ? `(${v.item_count})` : ''}
                  </GlassCapsule>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
};
