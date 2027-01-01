import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Archive,
  ArrowRight,
  Check,
  ChevronDown,
  FileText,
  FolderOpen,
  FolderSync,
  RotateCcw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  fetchOrganizerLedger,
  fetchOrganizerPolicies,
  rollbackOrganizerBatch,
  saveOrganizerPolicy,
} from '@/api/averaV1';

type Options = {
  library_key: string;
  library_name: string;
  root_path: string;
  eligible: boolean;
  enabled: boolean;
  mode: string;
  target_root: string;
  metadata_dir: string;
  preset: string;
  template: string;
  update_mode: string;
  conflict_policy: string;
  auto_on_tier0: boolean;
  cleanup_empty_dirs: boolean;
  write_nfo: boolean;
  write_images: boolean;
  thumb: boolean;
  stills: boolean;
  avatars: boolean;
  subtitle_copy: boolean;
  updated_at: string;
  cloud?: boolean;
};

type Row = {
  source_id: number;
  canonical_key: string;
  action: string;
  src_path: string;
  dst_path: string;
  reason: string;
  files: Array<{ path: string; kind: string; replace: boolean }>;
};

type Plan = {
  token: string;
  can_execute: boolean;
  block_reasons: string[];
  summary: Record<string, number>;
  items: Row[];
  more: boolean;
  offset: number;
};

type Outcome = {
  ok: boolean;
  executed: number;
  failed: number;
  remaining: number;
  results: Array<{ source_id: number; status: string; reason?: string; note?: string }>;
};

const ACTIONS: Record<string, string> = {
  keep: '保持原样',
  rename: '仅重命名',
  move: '移动归档',
  hardlink: '同盘硬链接',
  copy: '复制归档',
  symlink: '软链接',
  metadata: '仅补资料',
  already_organized: '已整理好',
  conflict: '有冲突',
  skipped: '跳过',
};

const PRESET_EXAMPLES: Record<string, { label: string; before: string; after: string }> = {
  actor_hierarchy: {
    label: '按演员分目录（推荐）',
    before: 'downloads/sone123-C.mp4',
    after: '三上悠亚/SONE-123/SONE-123.mp4',
  },
  flat_number: {
    label: '按番号建文件夹',
    before: 'downloads/sone123-C.mp4',
    after: 'SONE-123/SONE-123.mp4',
  },
  studio_year: {
    label: '按厂牌 / 年份归档',
    before: 'downloads/sone123-C.mp4',
    after: 'S1/2025/SONE-123 片名/SONE-123.mp4',
  },
  by_month: {
    label: '按年份 / 月份归档',
    before: 'downloads/sone123-C.mp4',
    after: '2025/06/SONE-123 演员 片名.mp4',
  },
  custom: {
    label: '自定义模板',
    before: 'downloads/sone123-C.mp4',
    after: '按下方模板实时生成',
  },
};

const ATTACHMENT_FIELDS = [
  ['write_nfo', 'NFO 影片资料'],
  ['write_images', '海报与封面图'],
  ['thumb', '缩略图'],
  ['stills', '剧照'],
  ['avatars', '演员头像'],
  ['subtitle_copy', '附带字幕副本'],
] as const;

const INPUT_CLS =
  'min-w-0 w-full rounded-xl px-3 py-2 bg-[var(--bg-root)] text-sm text-[var(--text-primary)] border border-[var(--stroke)] focus:outline-none focus:border-[var(--accent)]';
const BTN_CLS =
  'rounded-full px-4 py-2 border border-[var(--stroke)] text-sm cursor-pointer hover:bg-[var(--soft)] disabled:opacity-45 disabled:cursor-not-allowed transition-colors';
const PRIMARY_CLS =
  'rounded-full px-5 py-2 text-sm bg-[var(--accent)] text-[var(--on-accent)] font-semibold cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed shadow-[0_6px_20px_rgba(var(--accent-rgb),0.28)]';
const CARD_CLS = 'glass-card rounded-2xl p-4 sm:p-5 space-y-4 min-w-0';
const MUTED_CLS = 'text-xs text-[var(--text-dim)] leading-relaxed';
const PAGE = 30;
const LOCAL_ORGANIZE_MODES = ['move', 'rename', 'hardlink', 'copy'] as const;
const CLOUD_ORGANIZE_MODES = ['move', 'rename'] as const;

const isCloudModeAllowed = (mode: string) => mode === 'keep' || mode === 'rename' || mode === 'move';

const selectable = (row: Row) => row.files.length > 0;

function displayPath(raw: string, root: string) {
  const path = raw.replaceAll('\\', '/');
  const prefix = root.replaceAll('\\', '/').replace(/\/$/, '') + '/';
  return path.startsWith(prefix) ? path.slice(prefix.length) : raw;
}

/**
 * 本地文件整理（三步向导版）：
 * 第 1 步：选目录 & 二选一目标（只补资料不动视频 / 重命名并归档视频）
 * 第 2 步：一键模拟预览（零改动先核对原路径 -> 新路径）
 * 第 3 步：勾选确认执行（支持按批次一键撤销）
 */
export function FileOrganizer({ work = '', exportOnly = false }: { work?: string; exportOnly?: boolean }) {
  const [libs, setLibs] = useState<Options[]>([]);
  const [draft, setDraft] = useState<Options>();
  const [dirty, setDirty] = useState(false);
  const [only, setOnly] = useState(exportOnly);
  const [key, setKey] = useState(work);
  const [folder, setFolder] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [plan, setPlan] = useState<Plan>();
  const [checked, setChecked] = useState<number[]>([]);
  const [tab, setTab] = useState('all');
  const [ledger, setLedger] = useState<Array<Record<string, unknown>>>([]);

  const reset = () => {
    setPlan(undefined);
    setChecked([]);
    setTab('all');
  };

  const choose = (lib: Options) => {
    const base = lib.updated_at ? lib : { ...lib, mode: 'keep' };
    const next = base.cloud ? {
      ...base, mode: isCloudModeAllowed(base.mode) ? base.mode : 'keep',
      auto_on_tier0: false, cleanup_empty_dirs: false, subtitle_copy: false, update_mode: 'missing',
    } : base;
    setDraft(next);
    setOnly(exportOnly || next.mode === 'keep');
    setDirty(false);
    reset();
    setNotice('');
    setFolder('');
  };

  const load = useCallback(async () => {
    setBusy(true);
    try {
      const [policies, batches] = await Promise.all([fetchOrganizerPolicies(), fetchOrganizerLedger()]);
      const rows = policies.filter((p) => p.provider === 'local') as Options[];
      setLibs(rows);
      setLedger(batches);
      if (rows.length) choose(rows.find((r) => r.eligible) ?? rows[0]);
      else setNotice('当前还没有可整理的本地片库，请先到「片源目录」添加本地文件夹。');
    } catch (e) {
      setNotice(e instanceof Error ? e.message : '读取失败，请稍后重试。');
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const patch = (values: Partial<Options>) => {
    if (!draft) return;
    setDraft({ ...draft, ...values });
    setDirty(true);
    setNotice('');
    reset();
  };

  const isMetadataGoal = useMemo(() => only || draft?.mode === 'keep', [only, draft?.mode]);

  const selectGoal = (goal: 'metadata' | 'organize') => {
    if (!draft) return;
    if (goal === 'metadata') {
      setOnly(true);
      patch(draft.cloud ? { mode: 'keep' } : { mode: 'keep', write_nfo: true, write_images: true });
    } else {
      setOnly(false);
      const nextMode =
        draft.mode === 'keep' || (draft.cloud && !isCloudModeAllowed(draft.mode)) ? 'move' : draft.mode;
      patch({ mode: nextMode });
    }
  };

  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setNotice('');
    try {
      await action();
    } catch (e) {
      reset();
      setNotice((e instanceof Error ? e.message : '操作未完成。') + ' 请核对下方历史批次后重新预览。');
      try {
        setLedger(await fetchOrganizerLedger());
      } catch {
        setNotice((old) => old + ' 暂时无法刷新历史记录。');
      }
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!draft) return;
    const payload =
      draft.cloud && !isCloudModeAllowed(draft.mode) ? { ...draft, mode: 'keep' } : draft;
    if (
      payload.auto_on_tier0 &&
      payload.enabled &&
      !window.confirm(
        payload.cloud
          ? '允许新入库影片刮削达标后按此规则自动整理？仅作用于新入库，不会自动全量整理存量，且受网盘高级权限约束。'
          : '允许新片刮削达标后按此规则自动整理？已有资料不会被自动覆盖。',
      )
    ) {
      return;
    }
    const res = await saveOrganizerPolicy(payload.library_key, payload);
    const savedRaw = { ...payload, ...(res.policy as Partial<Options>) };
    const saved =
      savedRaw.cloud && !isCloudModeAllowed(savedRaw.mode)
        ? { ...savedRaw, mode: 'keep' }
        : savedRaw;
    setLibs((rows) => rows.map((l) => (l.library_key === payload.library_key ? saved : l)));
    setDraft(saved);
    setDirty(false);
    reset();
    setNotice('规则已保存。现在点击「模拟预览改动」核对清单即可。');
  };

  const args = (offset: number) => ({
    library_key: draft?.library_key,
    limit: PAGE,
    offset,
    canonical_keys: key.trim() ? [key.trim()] : [],
    folder: folder.trim(),
    metadata_only: isMetadataGoal,
  });

  const preview = async (offset: number) => {
    reset();
    const res = await transport.request<Plan>('/api/v1/organizer/preview', {
      method: 'POST',
      body: JSON.stringify({
        ...args(offset),
        draft: dirty || !draft?.updated_at ? draft : undefined,
      }),
    });
    setPlan({ ...res, offset });
    // 默认自动勾选本页可执行项，减少手动点选负担
    const readyIds = (res.items || []).filter(selectable).map((r) => r.source_id);
    if (res.can_execute && readyIds.length > 0) {
      setChecked(readyIds);
    }
  };

  const selected = plan?.items.filter((r) => checked.includes(r.source_id)) ?? [];
  const replaceCount = selected.flatMap((r) => r.files).filter((f) => f.replace).length;

  const execute = async () => {
    if (!plan || !draft || !selected.length) return;
    if (dirty && draft.eligible) {
      await save();
    }
    if (
      !window.confirm(
        `确认执行已勾选的 ${selected.length} 项？${
          replaceCount ? `其中 ${replaceCount} 份旧资料会先自动备份再更新。` : '所有操作都会记录在历史批次，支持撤销。'
        }`,
      )
    ) {
      return;
    }
    const force = draft.update_mode === 'force' && replaceCount > 0;
    if (force && !window.confirm('当前设为「强制重新生成」，将替换旧资料（含手工编辑字段）。确定继续？')) return;
    const data = { ...args(plan.offset), token: plan.token, source_ids: checked, confirm_replace: force };
    reset();
    const out = await transport.request<Outcome>('/api/v1/organizer/execute', {
      method: 'POST',
      timeoutMs: 120000,
      body: JSON.stringify(data),
    });
    setNotice(
      [
        out.ok
          ? `已完成 ${out.executed} 项整理。`
          : `已完成 ${out.executed} 项，失败 ${out.failed} 项，另有 ${out.remaining} 项未处理。`,
        ...new Set(out.results.map((r) => r.reason || r.note).filter(Boolean)),
      ].join(' '),
    );
    setLedger(await fetchOrganizerLedger());
  };

  const undo = async (id: string) => {
    if (!window.confirm('确定按批次恢复原文件位置和旧资料？若文件后来被手动修改过会自动跳过。')) return;
    reset();
    const res = await rollbackOrganizerBatch(id);
    setLedger(await fetchOrganizerLedger());
    setNotice(`已恢复 ${String(res.restored)} 项。`);
  };

  const filtered =
    plan?.items.filter(
      (r) =>
        tab === 'all' ||
        (tab === 'ready'
          ? selectable(r)
          : tab === 'missing'
            ? r.files.some((f) => !f.replace && ['image', 'nfo'].includes(f.kind))
            : r.action === tab),
    ) ?? [];

  const toggle = (id: number) => setChecked((old) => (old.includes(id) ? old.filter((i) => i !== id) : [...old, id]));
  const presetSample = PRESET_EXAMPLES[draft?.preset || 'actor_hierarchy'] ?? PRESET_EXAMPLES.actor_hierarchy;

  return (
    <div className="space-y-4 min-w-0 text-[var(--text-primary)]" aria-busy={busy}>
      {/* 顶部标题 + 安全说明 */}
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold flex items-center gap-2">
            <Archive className="w-5 h-5 text-[var(--ink)]" /> 本地文件整理
          </h2>
          <p className={MUTED_CLS}>
            三步安全操作：选方式 → 模拟预览 → 勾选执行。默认不覆盖已有手工资料，且支持按批次一键撤销。
          </p>
        </div>
        <Link
          to="/admin?tab=sources"
          className="inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium bg-[var(--soft)] text-[var(--ink)] border border-[rgba(var(--ink-rgb),0.35)] hover:brightness-110"
        >
          <ShieldCheck className="w-3.5 h-3.5" /> 管理片源目录与写回权限 →
        </Link>
      </header>

      {!draft && !busy && (
        <button className={BTN_CLS} onClick={() => void load()}>
          重新读取本地片库
        </button>
      )}

      {draft && (
        <fieldset disabled={busy} className="min-w-0 space-y-4">
          {/* 第 1 步：选片库 + 二选一整理方式 */}
          <section className={CARD_CLS}>
            <div className="flex items-center gap-2">
              <span className="w-6 h-6 rounded-full bg-[var(--soft)] text-[var(--ink)] text-xs font-bold flex items-center justify-center shrink-0">
                1
              </span>
              <h3 className="font-semibold text-base">选择要整理的本地片库与方式</h3>
            </div>

            <div className="grid gap-3 md:grid-cols-3">
              <label className="min-w-0 space-y-1">
                <span className={MUTED_CLS}>目标本地片库</span>
                <select
                  className={INPUT_CLS}
                  value={draft.library_key}
                  onChange={(e) => choose(libs.find((l) => l.library_key === e.target.value)!)}
                >
                  {libs.map((l) => (
                    <option key={l.library_key} value={l.library_key}>
                      {l.library_name}
                      {l.cloud ? '（网盘挂载）' : ''}
                      {!l.eligible ? (l.cloud ? '（未授权写入）' : '（当前只读，仅可预览）') : ''}
                    </option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className={MUTED_CLS}>只整理某个子文件夹（可选）</span>
                <input
                  className={INPUT_CLS}
                  value={folder}
                  placeholder="留空 = 整个片库"
                  onChange={(e) => {
                    setFolder(e.target.value);
                    reset();
                  }}
                />
              </label>
              <label className="space-y-1">
                <span className={MUTED_CLS}>只试整理某一部番号（可选）</span>
                <input
                  className={INPUT_CLS}
                  value={key}
                  placeholder="如 SONE-123，留空为全部"
                  onChange={(e) => {
                    setKey(e.target.value);
                    reset();
                  }}
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-white/[0.03] border border-[var(--stroke)] px-3 py-2 text-xs">
              <span className="text-[var(--text-dim)] break-all">目录路径：{draft.root_path}</span>
              {!draft.eligible ? (
                <Link to="/admin?tab=sources" className="text-amber-300 font-medium hover:underline shrink-0">
                  当前为只读（仅可模拟预览）· 去片源目录开启写回 →
                </Link>
              ) : draft.cloud ? (
                <span className="text-[var(--ink)] font-medium shrink-0">
                  ✓ 已开启写回许可（实际写回受网盘高级权限约束）
                </span>
              ) : (
                <span className="text-emerald-300 font-medium shrink-0">✓ 已开启写回权限，可预览并执行</span>
              )}
            </div>

            {draft.cloud ? (
              <div className="rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] px-3 py-2 text-xs text-[var(--gold)] leading-relaxed break-words">
                当前为网盘挂载片库，所有整理与写回均受「片源目录 → 网盘高级权限」约束：仅允许保持原样、仅重命名或移动归档，不支持本地完整复制、同盘硬链接及自动全量整理；自动整理仅针对新入库影片生效。
              </div>
            ) : null}

            {/* 二选一核心目标卡片 */}
            <div className="grid gap-3 md:grid-cols-2">
              <button
                type="button"
                onClick={() => selectGoal('metadata')}
                className={[
                  'text-left rounded-2xl p-4 border transition-all cursor-pointer space-y-1.5',
                  isMetadataGoal
                    ? 'bg-[var(--soft)] border-[var(--accent)] ring-1 ring-[var(--accent)]/40'
                    : 'bg-[var(--bg-root)]/70 border-[var(--stroke)] hover:border-[var(--stroke-hi)]',
                ].join(' ')}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-sm flex items-center gap-2">
                    <FileText className="w-4 h-4 text-[var(--ink)]" /> 只补资料（绝不改视频位置和文件名）
                  </span>
                  {isMetadataGoal && <span className="text-[11px] font-bold text-[var(--ink)]">当前选择</span>}
                </div>
                <p className={MUTED_CLS}>
                  {draft.cloud
                    ? '只在原视频旁边补齐 NFO、海报、剧照等文件，不动视频位置与文件名；实际写回受网盘高级权限约束。'
                    : '只在原视频旁边补齐 NFO、海报、剧照等文件，最安全，不影响正在做种或已有目录结构。'}
                </p>
              </button>

              <button
                type="button"
                onClick={() => selectGoal('organize')}
                className={[
                  'text-left rounded-2xl p-4 border transition-all cursor-pointer space-y-1.5',
                  !isMetadataGoal
                    ? 'bg-[var(--soft)] border-[var(--accent)] ring-1 ring-[var(--accent)]/40'
                    : 'bg-[var(--bg-root)]/70 border-[var(--stroke)] hover:border-[var(--stroke-hi)]',
                ].join(' ')}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-sm flex items-center gap-2">
                    <FolderSync className="w-4 h-4 text-[var(--ink)]" /> 整理并重命名视频文件
                  </span>
                  {!isMetadataGoal && <span className="text-[11px] font-bold text-[var(--ink)]">当前选择</span>}
                </div>
                <p className={MUTED_CLS}>
                  {draft.cloud
                    ? '按演员/番号/年份规则整理目录并重命名视频（同步处理同名字幕），网盘挂载仅支持移动归档或仅重命名，且受网盘高级权限约束。'
                    : '按演员/番号/年份规则整理目录并重命名视频（同步处理同名字幕），可选移动、硬链接或复制。'}
                </p>
              </button>
            </div>

            {/* 按所选目标只展示真正相关的清晰选项 */}
            {!isMetadataGoal ? (
              <div className="rounded-xl bg-[var(--bg-root)]/75 border border-[var(--stroke)] p-4 space-y-3">
                <div className="space-y-1.5">
                  <div className="text-xs font-medium text-[var(--text-dim)]">文件处理方式</div>
                  <div className="flex flex-wrap gap-2">
                    {(draft.cloud ? CLOUD_ORGANIZE_MODES : LOCAL_ORGANIZE_MODES).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        aria-pressed={draft.mode === mode}
                        className={
                          BTN_CLS +
                          ' !py-1.5 !px-3.5 text-xs aria-pressed:bg-[var(--soft)] aria-pressed:text-[var(--ink)] aria-pressed:border-[var(--accent)]'
                        }
                        onClick={() => patch({ mode })}
                      >
                        {ACTIONS[mode]}
                      </button>
                    ))}
                  </div>
                  <p className={MUTED_CLS}>
                    {draft.cloud
                      ? draft.mode === 'rename'
                        ? '仅重命名：留在原文件夹规范视频和同名字幕名称。网盘挂载不支持本地完整复制或同盘硬链接，且受网盘高级权限约束。'
                        : '移动归档：直接整理到规范目录结构并带走同名字幕。网盘挂载不支持本地完整复制或同盘硬链接，且受网盘高级权限约束。'
                      : draft.mode === 'hardlink'
                        ? '同盘硬链接：原路径保留（不影响保种），新目录同时出现整理好的文件，零额外空间。'
                        : draft.mode === 'copy'
                          ? '复制归档：保留原件，会额外占用一倍磁盘空间。'
                          : draft.mode === 'rename'
                            ? '仅重命名：留在原文件夹，只规范视频和同名字幕的文件名。'
                            : '移动归档：直接整理到规范目录结构，同时带走同名字幕。'}
                  </p>
                </div>

                <div className="grid gap-3 md:grid-cols-2">
                  <label className="space-y-1">
                    <span className={MUTED_CLS}>目录与命名模板</span>
                    <select
                      className={INPUT_CLS}
                      value={draft.preset}
                      onChange={(e) => patch({ preset: e.target.value })}
                    >
                      {Object.entries(PRESET_EXAMPLES).map(([k, v]) => (
                        <option key={k} value={k}>
                          {v.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  {draft.mode !== 'rename' && (
                    <label className="space-y-1">
                      <span className={MUTED_CLS}>归档到库内子目录（留空则放在片库根目录）</span>
                      <input
                        className={INPUT_CLS}
                        value={draft.target_root}
                        placeholder="留空 = 片库根目录"
                        onChange={(e) => patch({ target_root: e.target.value })}
                      />
                    </label>
                  )}
                </div>

                {/* 直观改前 -> 改后示例 */}
                <div className="rounded-xl bg-white/[0.03] border border-[var(--stroke)] px-3 py-2.5 text-xs space-y-1">
                  <div className="text-[var(--text-faint)]">效果示意</div>
                  <div className="flex flex-wrap items-center gap-2 font-mono">
                    <span className="text-[var(--text-dim)]">{presetSample.before}</span>
                    <ArrowRight className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                    <span className="text-[var(--ink)]">{presetSample.after}</span>
                  </div>
                </div>

                {draft.preset === 'custom' && (
                  <div className="space-y-2">
                    <input
                      aria-label="命名模板"
                      value={draft.template}
                      onChange={(e) => patch({ template: e.target.value })}
                      className={INPUT_CLS}
                    />
                    <div className="flex flex-wrap gap-1.5">
                      {Object.entries({
                        number: '番号',
                        title: '片名',
                        actor_dir: '演员',
                        studio: '厂牌',
                        year: '年',
                        month: '月',
                        release_date: '发行日',
                        version_suffix: '版本',
                        disc_part: '分集',
                      }).map(([field, label]) => (
                        <button
                          type="button"
                          className="px-2.5 py-1 text-xs rounded-lg bg-[var(--soft)] text-[var(--ink)] cursor-pointer"
                          key={field}
                          onClick={() => patch({ template: `${draft.template}{${field}}` })}
                        >
                          + {label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ) : null}

            {/* 随片写入的资料勾选 */}
            <div className="rounded-xl bg-[var(--bg-root)]/75 border border-[var(--stroke)] p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-[var(--text-primary)]">顺手保存哪些资料文件</span>
                <span className={MUTED_CLS}>
                  {draft.cloud
                    ? '实际写入受网盘高级权限中对应 NFO 与图片开关约束'
                    : 'Emby / Jellyfin / Kodi 可直接识别'}
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                {ATTACHMENT_FIELDS.filter(([k]) => !draft.cloud || k !== 'subtitle_copy').map(([k, label]) => (
                  <label key={k} className="flex gap-2 text-sm items-center cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft[k]}
                      onChange={(e) => patch({ [k]: e.target.checked })}
                    />
                    {label}
                  </label>
                ))}
              </div>
            </div>

            {/* 低频高级选项默认折叠 */}
            <details className="rounded-xl border border-[var(--stroke)] bg-[var(--bg-root)]/50 px-3.5 py-2.5 space-y-3">
              <summary className="flex items-center gap-2 cursor-pointer text-xs font-medium text-[var(--text-dim)]">
                <ChevronDown size={15} /> 高级选项（覆盖策略、重名冲突、新片自动整理）
              </summary>
              <div className="grid gap-3 md:grid-cols-2 pt-2">
                <label className="space-y-1">
                  <span className={MUTED_CLS}>遇到已有资料时</span>
                  <select
                    disabled={draft.cloud}
                    value={draft.update_mode}
                    className={INPUT_CLS}
                    onChange={(e) => patch({ update_mode: e.target.value })}
                  >
                    <option value="missing">只补缺失，绝不碰已有文件（推荐）</option>
                    <option value="managed">仅更新 AVera 之前生成的未改动资料</option>
                    <option value="merge">合并 NFO，仅补缺失字段</option>
                    <option value="force">强制全部重建（需二次确认）</option>
                  </select>
                </label>
                <label className="space-y-1">
                  <span className={MUTED_CLS}>遇到重名文件时</span>
                  <select
                    aria-label="重名处理"
                    className={INPUT_CLS}
                    value={draft.conflict_policy}
                    onChange={(e) => patch({ conflict_policy: e.target.value })}
                  >
                    <option value="skip">跳过，不动原文件（推荐）</option>
                    <option value="dedupe_suffix">自动追加防重名后缀</option>
                    <option value="quality_compare">保留并提示比较画质</option>
                  </select>
                </label>
              </div>
              <label className="block space-y-1">
                <span className={MUTED_CLS}>资料单独存放目录（留空则直接放在视频旁）</span>
                <input
                  value={draft.metadata_dir}
                  className={INPUT_CLS}
                  placeholder="留空放在视频旁边"
                  onChange={(e) => patch({ metadata_dir: e.target.value })}
                />
              </label>
              <div className="space-y-2 pt-1 text-sm">
                {draft.cloud ? (
                  <label className="flex items-start gap-2 cursor-pointer">
                    <input type="checkbox" disabled={!draft.eligible} checked={draft.enabled}
                      onChange={(e) => patch({ enabled: e.target.checked, auto_on_tier0: false })} />
                    <span>启用本库的整理规则。手动执行需先预览确认，洗版后的自动整理请在「网盘高级权限」中单独开启。已有资料会保留。</span>
                  </label>
                ) : (
                  <>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draft.cleanup_empty_dirs}
                    onChange={(e) => patch({ cleanup_empty_dirs: e.target.checked })}
                  />
                  移动文件后清理留下的空目录
                </label>
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draft.enabled && draft.auto_on_tier0}
                    disabled={!draft.eligible}
                    onChange={(e) => patch({ enabled: e.target.checked, auto_on_tier0: e.target.checked })}
                  />
                  <span>
                    {draft.cloud
                      ? '新入库影片刮削达标后自动按本页规则整理（仅作用于新入库，不会自动全量整理存量，且受网盘高级权限约束）'
                      : '新片刮削达标后自动按本页规则整理（不会自动覆盖旧资料）'}
                  </span>
                </label>
                  </>
                )}
              </div>
            </details>
          </section>

          {/* 第 2 步：模拟预览按钮栏 */}
          <section className={CARD_CLS}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <span className="w-6 h-6 rounded-full bg-[var(--soft)] text-[var(--ink)] text-xs font-bold flex items-center justify-center shrink-0">
                  2
                </span>
                <div>
                  <h3 className="font-semibold text-base">先模拟预览，确认无误再动文件</h3>
                  <p className={MUTED_CLS}>模拟预览绝对不会改动磁盘上的任何文件。</p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2.5">
                {dirty && (
                  <button type="button" className={BTN_CLS} onClick={() => void run(save)}>
                    仅保存规则
                  </button>
                )}
                <button type="button" className={PRIMARY_CLS} onClick={() => void run(() => preview(0))}>
                  <Sparkles className="w-4 h-4 inline mr-1.5" /> 模拟预览改动
                </button>
              </div>
            </div>

            {plan && (
              <div className="space-y-3 pt-3 border-t border-[var(--stroke)]">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="w-6 h-6 rounded-full bg-[var(--accent)] text-[var(--on-accent)] text-xs font-bold flex items-center justify-center shrink-0">
                      3
                    </span>
                    <h4 className="font-semibold text-sm">
                      核对清单并执行（本页 {plan.items.length} 项 · 已勾选 {selected.length} 项）
                    </h4>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      className={BTN_CLS + ' !py-1.5 !px-3 text-xs'}
                      disabled={!plan.can_execute}
                      onClick={() => setChecked(filtered.filter(selectable).map((r) => r.source_id))}
                    >
                      全选可执行项
                    </button>
                    <button
                      type="button"
                      className={PRIMARY_CLS + ' !py-1.5 !px-4 text-xs'}
                      disabled={!selected.length || !plan.can_execute}
                      onClick={() => void run(execute)}
                    >
                      <Check size={14} className="inline mr-1" /> 确认执行 {selected.length} 项
                    </button>
                  </div>
                </div>

                {plan.block_reasons.map((t) => (
                  <p key={t} className="text-xs text-amber-300 bg-amber-500/10 border border-amber-400/30 rounded-xl px-3 py-2">
                    {t}
                  </p>
                ))}

                <div className="flex flex-wrap gap-1.5">
                  {Object.entries({
                    all: '全部',
                    ready: '可执行',
                    missing: '待补资料',
                    conflict: '有冲突',
                    already_organized: '已整理好',
                    skipped: '跳过',
                  }).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={tab === id}
                      className={
                        BTN_CLS +
                        ' !py-1 !px-3 text-xs aria-pressed:bg-[var(--soft)] aria-pressed:text-[var(--ink)] aria-pressed:border-[var(--accent)]'
                      }
                      onClick={() => {
                        setTab(id);
                        setChecked([]);
                      }}
                    >
                      {label} {plan.summary[id] ?? ''}
                    </button>
                  ))}
                </div>

                {filtered.length === 0 ? (
                  <p className={MUTED_CLS}>当前筛选下没有需要变动的影片。</p>
                ) : (
                  <div className="divide-y divide-[var(--stroke)]">
                    {filtered.map((row) => (
                      <article key={row.source_id} className="py-3 space-y-1 text-sm break-all">
                        <label className="flex flex-wrap items-center gap-2 font-medium cursor-pointer">
                          <input
                            type="checkbox"
                            disabled={!plan.can_execute || !selectable(row)}
                            checked={checked.includes(row.source_id)}
                            onChange={() => toggle(row.source_id)}
                          />
                          <span>{row.canonical_key}</span>
                          <span className="text-xs px-2 py-0.5 rounded-full bg-[var(--soft)] text-[var(--ink)]">
                            {ACTIONS[row.action] || row.action}
                          </span>
                        </label>
                        <p className={MUTED_CLS} title={row.src_path}>
                          原位置：{displayPath(row.src_path, draft.root_path)}
                        </p>
                        {row.dst_path && row.dst_path !== row.src_path && (
                          <p className="text-xs text-[var(--ink)]" title={row.dst_path}>
                            <ArrowRight size={13} className="inline mr-1" />
                            新位置：{displayPath(row.dst_path, draft.root_path)}
                          </p>
                        )}
                        {row.files
                          .filter((f) => f.kind !== 'video')
                          .map((f) => (
                            <p key={f.path} title={f.path} className="text-xs text-[var(--text-dim)]">
                              <span className="text-[var(--ink)]">
                                {f.replace ? '备份后更新' : f.kind === 'subtitle' ? '字幕' : '新增资料'}
                              </span>{' '}
                              · {displayPath(f.path, draft.root_path)}
                            </p>
                          ))}
                        {row.reason && <p className={MUTED_CLS}>{row.reason}</p>}
                      </article>
                    ))}
                  </div>
                )}

                {(plan.offset > 0 || plan.more) && (
                  <div className="flex items-center gap-2 pt-2">
                    {plan.offset > 0 && (
                      <button type="button" className={BTN_CLS} onClick={() => void run(() => preview(plan.offset - PAGE))}>
                        上一页
                      </button>
                    )}
                    {plan.more && (
                      <button type="button" className={BTN_CLS} onClick={() => void run(() => preview(plan.offset + PAGE))}>
                        下一页
                      </button>
                    )}
                  </div>
                )}
              </div>
            )}
          </section>
        </fieldset>
      )}

      {notice || busy ? (
        <div role="status" className="text-sm break-words text-[var(--ink)] px-1">
          {busy ? '正在核对目录与整理清单，请稍候…' : notice}
        </div>
      ) : null}

      {/* 最近整理历史（随时可按批次撤销） */}
      <section className={CARD_CLS}>
        <h3 className="font-semibold text-sm flex items-center gap-2">
          <FolderOpen size={16} className="text-[var(--ink)]" /> 最近整理批次（支持按批撤销）
        </h3>
        {!ledger.length ? (
          <p className={MUTED_CLS}>还没有执行过整理。执行后可在这里查看结果并随时一键恢复原位。</p>
        ) : (
          <div className="divide-y divide-[var(--stroke)]">
            {ledger.map((row) => (
              <div
                key={String(row.batch_id)}
                className="flex flex-wrap justify-between gap-2 text-xs items-center py-2.5"
              >
                <span className="break-all text-[var(--text-dim)]">
                  {String(row.library_key)} · {new Date(String(row.executed_at)).toLocaleString()} · 成功{' '}
                  {Number(row.applied_n)} · 失败 {Number(row.failed_n)} · 已撤销 {Number(row.rolled_back_n)}
                </span>
                {(Number(row.pending_n) > 0 || Number(row.applied_n) > 0) && (
                  <button
                    type="button"
                    disabled={busy}
                    className={BTN_CLS + ' !py-1 !px-3 text-xs'}
                    onClick={() => void run(() => undo(String(row.batch_id)))}
                  >
                    <RotateCcw size={13} className="inline mr-1" />
                    {Number(row.pending_n) > 0 ? '恢复中断批次' : '一键撤销本批'}
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
