import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Folder,
  FolderPlus,
  Loader2,
  Plus,
  RefreshCw,
  Save,
  SlidersHorizontal,
  Trash2,
  X,
} from 'lucide-react';
import { listDownloadFolders, readPlaces, updatePlaces } from '@/api/downloads';
import type {
  Destination,
  DownloadProvider,
  FolderPreferences,
  FolderRule,
} from '@/api/downloads';
import { getAccountSessionKey, useApp } from '@/state/appStore';

export interface FolderRulesProps {
  provider: DownloadProvider;
  disabled?: boolean;
  onDestinationsChanged: (
    providerId: string,
    destinations: DownloadProvider['destinations'],
  ) => void;
}

const MAX_RULES = 25;

interface AddFolderDialogState {
  stack: Destination[];
  items: Destination[];
  selectedFolder: Destination | null;
  label: string;
  loading: boolean;
  saving: boolean;
  error: string;
}

interface RuleIssue {
  blocking: boolean;
  message: string;
}

interface PreviewSample {
  source: string;
  decision: string;
  purpose: string;
  marks: string[];
}

function isConflictError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const record = err as Record<string, unknown>;
  if (record.status === 409 || record.statusCode === 409) return true;
  if (typeof record.code === 'string' && /conflict|revision/i.test(record.code)) return true;
  return false;
}

function normalizeRule(rule: FolderRule): FolderRule {
  const source = rule.source?.trim() || undefined;
  const decision = rule.decision?.trim() || undefined;
  const purpose = rule.purpose?.trim() || undefined;
  const marks = Array.from(new Set(rule.marks.map((m) => m.trim()).filter(Boolean)));
  return {
    key: rule.key.trim(),
    ...(source ? { source } : {}),
    ...(decision ? { decision } : {}),
    ...(purpose ? { purpose } : {}),
    marks,
  };
}

function serializeRules(rules: FolderRule[]): string {
  return JSON.stringify(
    rules.map((r) => {
      const n = normalizeRule(r);
      return [n.key, n.source ?? '', n.decision ?? '', n.purpose ?? '', [...n.marks].sort()];
    }),
  );
}

function hasContradictoryMarks(marks: string[]): boolean {
  if (marks.length < 2) return false;
  const cleaned = marks.map((m) => m.trim()).filter(Boolean);
  for (let i = 0; i < cleaned.length; i += 1) {
    for (let j = i + 1; j < cleaned.length; j += 1) {
      const a = cleaned[i];
      const b = cleaned[j];
      const la = a.toLowerCase();
      const lb = b.toLowerCase();
      // Generic Chinese negation contradiction: "无X" vs "有X" or "无X" vs "X"
      if (a.startsWith('无') && a.length > 1) {
        const stem = a.slice(1);
        if (b === stem || b === `有${stem}`) return true;
      }
      if (b.startsWith('无') && b.length > 1) {
        const stem = b.slice(1);
        if (a === stem || a === `有${stem}`) return true;
      }
      // Subtitle / uncensored explicit pairs (checking two distinct marks)
      const aNoSub = /^(无字幕|无中字|no[_-]?sub(title)?s?)$/i.test(la);
      const bNoSub = /^(无字幕|无中字|no[_-]?sub(title)?s?)$/i.test(lb);
      const aHasSub =
        !aNoSub && !a.startsWith('无') && /(字幕|中字|^sub(titled)?$|^cn[_-]?sub$)/i.test(la);
      const bHasSub =
        !bNoSub && !b.startsWith('无') && /(字幕|中字|^sub(titled)?$|^cn[_-]?sub$)/i.test(lb);
      if ((aNoSub && bHasSub) || (bNoSub && aHasSub)) return true;

      const aUncensored = /^(无码|uncensored)$/i.test(la);
      const bUncensored = /^(无码|uncensored)$/i.test(lb);
      const aCensored = /^(有码|censored)$/i.test(la);
      const bCensored = /^(有码|censored)$/i.test(lb);
      if ((aUncensored && bCensored) || (bUncensored && aCensored)) return true;
    }
  }
  return false;
}

function isRuleSubsumedBy(earlier: FolderRule, later: FolderRule): boolean {
  if (earlier.source && earlier.source !== later.source) return false;
  if (earlier.decision && earlier.decision !== later.decision) return false;
  if (earlier.purpose && earlier.purpose !== later.purpose) return false;
  const laterMarks = new Set(later.marks);
  for (const mark of earlier.marks) {
    if (!laterMarks.has(mark)) return false;
  }
  return true;
}

function isExactSameCondition(a: FolderRule, b: FolderRule): boolean {
  if ((a.source ?? '') !== (b.source ?? '')) return false;
  if ((a.decision ?? '') !== (b.decision ?? '')) return false;
  if ((a.purpose ?? '') !== (b.purpose ?? '')) return false;
  if (a.marks.length !== b.marks.length) return false;
  const setB = new Set(b.marks);
  return a.marks.every((m) => setB.has(m));
}

function analyzeRules(
  rules: FolderRule[],
  prefs: FolderPreferences,
): Map<number, RuleIssue[]> {
  const map = new Map<number, RuleIssue[]>();
  const boundKeys = new Set(
    prefs.destinations.filter((d) => Boolean(d.name?.trim())).map((d) => d.key),
  );
  const validSources = new Set(Object.keys(prefs.options.source ?? {}));
  const validDecisions = new Set(Object.keys(prefs.options.decision ?? {}));
  const validPurposes = new Set(Object.keys(prefs.options.purpose ?? {}));
  const validMarks = new Set(Array.isArray(prefs.options.marks) ? prefs.options.marks : []);
  const normalized = rules.map(normalizeRule);

  const pushIssue = (idx: number, issue: RuleIssue) => {
    const list = map.get(idx) ?? [];
    list.push(issue);
    map.set(idx, list);
  };

  for (let i = 0; i < normalized.length; i += 1) {
    const r = normalized[i];
    if (!r.key || !boundKeys.has(r.key)) {
      pushIssue(i, { blocking: true, message: '请选择一个已选好文件夹的目标目录。' });
    }
    const hasCondition = Boolean(r.source || r.decision || r.purpose || r.marks.length > 0);
    if (!hasCondition) {
      pushIssue(i, {
        blocking: true,
        message: '无条件规则会拦截后续所有规则，请至少设置一项条件。',
      });
    }
    if (
      (r.source && !validSources.has(r.source)) ||
      (r.decision && !validDecisions.has(r.decision)) ||
      (r.purpose && !validPurposes.has(r.purpose)) ||
      r.marks.some((m) => !validMarks.has(m))
    ) {
      pushIssue(i, {
        blocking: true,
        message: '包含当前不再支持的条件选项，请重新选择。',
      });
    }
    if (hasContradictoryMarks(r.marks)) {
      pushIssue(i, {
        blocking: true,
        message: '所选版本属性存在互斥，同一文件无法同时满足。',
      });
    }
    if (!hasCondition) continue;

    for (let prev = 0; prev < i; prev += 1) {
      const p = normalized[prev];
      const prevHasCond = Boolean(p.source || p.decision || p.purpose || p.marks.length > 0);
      if (!prevHasCond) continue;
      if (isExactSameCondition(p, r)) {
        pushIssue(i, {
          blocking: true,
          message:
            p.key === r.key
              ? `与第 ${prev + 1} 条规则完全重复，请删去其中一条。`
              : `与第 ${prev + 1} 条规则条件相同但目标冲突，系统只会命中靠前的第 ${prev + 1} 条。`,
        });
        break;
      }
      if (isRuleSubsumedBy(p, r)) {
        pushIssue(i, {
          blocking: false,
          message: `已被第 ${prev + 1} 条更宽泛的规则覆盖，排在后面将无法生效；如需优先请上移。`,
        });
        break;
      }
    }
  }
  return map;
}

function describeRuleCondition(rule: FolderRule, options: FolderPreferences['options']): string {
  const parts: string[] = [];
  if (rule.source) {
    parts.push(`来源为「${options.source[rule.source] ?? '已失效来源'}」`);
  }
  if (rule.decision) {
    parts.push(`决策为「${options.decision[rule.decision] ?? '已失效决策'}」`);
  }
  if (rule.purpose) {
    parts.push(`目的为「${options.purpose[rule.purpose] ?? '已失效目的'}」`);
  }
  if (rule.marks.length > 0) {
    const validSet = new Set(Array.isArray(options.marks) ? options.marks : []);
    const labels = rule.marks.map((m) => (validSet.has(m) ? m : '已失效属性'));
    parts.push(`同时具备「${labels.join(' + ')}」`);
  }
  return parts.length > 0 ? parts.join(' 且 ') : '未设置条件';
}

export function FolderRules({
  provider,
  disabled = false,
  onDestinationsChanged,
}: FolderRulesProps) {
  const { authUser, transportCfg, captureSession, bossMode, pushToast } = useApp();
  const isBossMode = Boolean(bossMode);

  const sessionKey = useMemo(() => {
    const accountKey = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
    return `${accountKey}|${transportCfg.serverBase}`;
  }, [authUser, transportCfg]);

  const [open, setOpen] = useState(false);
  const [prefs, setPrefs] = useState<FolderPreferences | null>(null);
  const [draftRules, setDraftRules] = useState<FolderRule[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [conflict, setConflict] = useState(false);
  const [savingRules, setSavingRules] = useState(false);

  const [addDialog, setAddDialog] = useState<AddFolderDialogState | null>(null);
  const [confirmRemove, setConfirmRemove] = useState<{ key: string; label: string } | null>(null);
  const [removingKey, setRemovingKey] = useState<string | null>(null);
  const [sample, setSample] = useState<PreviewSample>({
    source: '',
    decision: '',
    purpose: '',
    marks: [],
  });

  const mountedRef = useRef(true);
  const readSeqRef = useRef(0);
  const folderSeqRef = useRef(0);
  const actionLockRef = useRef(false);
  const prevSessionRef = useRef(sessionKey);
  const bossRef = useRef(isBossMode);
  bossRef.current = isBossMode;

  const clearLocalState = useCallback((collapse: boolean) => {
    readSeqRef.current += 1;
    folderSeqRef.current += 1;
    setAddDialog(null);
    setConfirmRemove(null);
    setError('');
    setConflict(false);
    setSample({ source: '', decision: '', purpose: '', marks: [] });
    if (collapse) {
      setOpen(false);
      setPrefs(null);
      setDraftRules([]);
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    const onPageHide = () => clearLocalState(true);
    const onVisibility = () => {
      if (document.hidden) clearLocalState(true);
    };
    window.addEventListener('pagehide', onPageHide);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      mountedRef.current = false;
      window.removeEventListener('pagehide', onPageHide);
      document.removeEventListener('visibilitychange', onVisibility);
      readSeqRef.current += 1;
      folderSeqRef.current += 1;
    };
  }, [clearLocalState]);

  useEffect(() => {
    if (isBossMode || !authUser) {
      clearLocalState(true);
    }
    if (prevSessionRef.current !== sessionKey) {
      prevSessionRef.current = sessionKey;
      clearLocalState(true);
    }
  }, [isBossMode, authUser, sessionKey, clearLocalState]);

  useEffect(() => {
    if (!addDialog && !confirmRemove) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (addDialog && !addDialog.saving) {
        folderSeqRef.current += 1;
        setAddDialog(null);
      } else if (confirmRemove && !removingKey) {
        setConfirmRemove(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [addDialog, confirmRemove, removingKey]);

  const loadPlaces = useCallback(async () => {
    if (!authUser || bossRef.current || document.hidden) return;
    const isSameSession = captureSession();
    const seq = ++readSeqRef.current;
    setLoading(true);
    setError('');
    setConflict(false);
    try {
      const res = await readPlaces(provider.id);
      if (!mountedRef.current || !isSameSession() || seq !== readSeqRef.current || bossRef.current) {
        return;
      }
      setPrefs(res);
      setDraftRules(Array.isArray(res.rules) ? res.rules.map(normalizeRule) : []);
    } catch {
      if (!mountedRef.current || !isSameSession() || seq !== readSeqRef.current) return;
      setError('读取保存位置与规则失败，请稍后点击刷新重试。');
    } finally {
      if (mountedRef.current && seq === readSeqRef.current) setLoading(false);
    }
  }, [authUser, captureSession, provider.id]);

  const handleToggleOpen = () => {
    if (disabled || isBossMode) return;
    if (open) {
      clearLocalState(true);
      return;
    }
    setOpen(true);
    void loadPlaces();
  };

  // Browse non-root folders for adding a custom destination.
  const loadFolders = useCallback(
    async (parentId: string, nextStack: Destination[]) => {
      const isSameSession = captureSession();
      const seq = ++folderSeqRef.current;
      setAddDialog((prev) =>
        prev
          ? { ...prev, stack: nextStack, items: [], selectedFolder: null, loading: true, error: '' }
          : prev,
      );
      try {
        const res = await listDownloadFolders(provider.id, parentId);
        if (!mountedRef.current || seq !== folderSeqRef.current) return;
        if (!isSameSession() || bossRef.current || document.hidden) {
          clearLocalState(true);
          return;
        }
        const list = Array.isArray(res.items) ? res.items : [];
        setAddDialog((prev) => (prev ? { ...prev, stack: nextStack, items: list, loading: false } : prev));
      } catch {
        if (!mountedRef.current || seq !== folderSeqRef.current || !isSameSession()) return;
        setAddDialog((prev) =>
          prev
            ? { ...prev, loading: false, error: '读取文件夹列表失败，请确认服务已连接后重试。' }
            : prev,
        );
      }
    },
    [provider.id, captureSession, clearLocalState],
  );

  const handleOpenAddFolder = () => {
    if (!prefs || !prefs.connected || disabled || isBossMode || actionLockRef.current) return;
    folderSeqRef.current += 1;
    setAddDialog({
      stack: [],
      items: [],
      selectedFolder: null,
      label: '',
      loading: true,
      saving: false,
      error: '',
    });
    void loadFolders('', []);
  };

  const handleConfirmAddFolder = async () => {
    if (!prefs || !addDialog || !addDialog.selectedFolder || actionLockRef.current || isBossMode) {
      return;
    }
    const folder = addDialog.selectedFolder;
    const label = addDialog.label.trim();
    if (!folder.id.trim() || folder.id.trim() === '0' || folder.id.trim() === '/') {
      setAddDialog((prev) => (prev ? { ...prev, error: '请选择根目录以外的具体文件夹。' } : prev));
      return;
    }
    if (!label) {
      setAddDialog((prev) => (prev ? { ...prev, error: '请给常用目录起一个清晰的名称。' } : prev));
      return;
    }
    const duplicateLabel = prefs.destinations.some(
      (d) => d.label.trim().toLowerCase() === label.toLowerCase(),
    );
    if (duplicateLabel) {
      setAddDialog((prev) =>
        prev ? { ...prev, error: '该名称与已有目录重复，请换一个名称。' } : prev,
      );
      return;
    }

    const isSameSession = captureSession();
    const seq = ++folderSeqRef.current;
    actionLockRef.current = true;
    setAddDialog((prev) => (prev ? { ...prev, saving: true, error: '' } : prev));
    try {
      const updated = await updatePlaces(provider.id, {
        revision: prefs.revision,
        action: 'add',
        folder_id: folder.id,
        label,
      });
      if (!mountedRef.current || seq !== folderSeqRef.current) return;
      if (!isSameSession() || bossRef.current || document.hidden) {
        clearLocalState(true);
        return;
      }
      const hadUnsavedRules = serializeRules(draftRules) !== serializeRules(prefs.rules);
      setPrefs(updated);
      if (!hadUnsavedRules) {
        setDraftRules(Array.isArray(updated.rules) ? updated.rules.map(normalizeRule) : []);
      }
      onDestinationsChanged(provider.id, updated.destinations);
      setAddDialog(null);
      setConflict(false);
      pushToast(`已添加常用目录「${label}」`, 'accent');
    } catch (err: unknown) {
      if (!mountedRef.current || seq !== folderSeqRef.current || !isSameSession()) return;
      const isConflict = isConflictError(err);
      setAddDialog((prev) =>
        prev
          ? {
              ...prev,
              saving: false,
              error: isConflict
                ? '目录设置已变化或名称重复，请关闭并刷新核验后再添加。'
                : '添加常用目录失败，请确认目录可用后重试。',
            }
          : prev,
      );
      if (isConflict) setConflict(true);
    } finally {
      actionLockRef.current = false;
    }
  };

  const handleConfirmRemoveCustom = async () => {
    if (!prefs || !confirmRemove || actionLockRef.current || isBossMode) return;
    const target = confirmRemove;
    const isSameSession = captureSession();
    actionLockRef.current = true;
    setRemovingKey(target.key);
    try {
      const updated = await updatePlaces(provider.id, {
        revision: prefs.revision,
        action: 'remove',
        key: target.key,
      });
      if (!mountedRef.current || !isSameSession() || bossRef.current) return;
      const hadUnsavedRules = serializeRules(draftRules) !== serializeRules(prefs.rules);
      setPrefs(updated);
      if (!hadUnsavedRules) {
        setDraftRules(Array.isArray(updated.rules) ? updated.rules.map(normalizeRule) : []);
      }
      onDestinationsChanged(provider.id, updated.destinations);
      setConfirmRemove(null);
      setConflict(false);
      pushToast(`已移除常用目录「${target.label}」`, 'info');
    } catch (err: unknown) {
      if (!mountedRef.current || !isSameSession()) return;
      const isConflict = isConflictError(err);
      setConfirmRemove(null);
      if (isConflict) {
        setConflict(true);
        setError('无法移除该目录：可能仍有规则正在使用或配置已更新，请先刷新核验。');
        pushToast('目录仍在使用或配置已更新，请刷新核验', 'danger');
      } else {
        setError('移除常用目录失败：请确认没有规则正在使用该目录，并刷新后重试。');
        pushToast('移除常用目录失败', 'danger');
      }
    } finally {
      actionLockRef.current = false;
      if (mountedRef.current) setRemovingKey(null);
    }
  };

  const handleSaveRules = async () => {
    if (!prefs || !prefs.connected || actionLockRef.current || isBossMode || disabled) return;
    const cleaned = draftRules.map(normalizeRule);
    if (cleaned.length > MAX_RULES) {
      setError(`最多只能保存 ${MAX_RULES} 条目录规则。`);
      return;
    }
    const issues = analyzeRules(cleaned, prefs);
    for (const list of issues.values()) {
      if (list.some((it) => it.blocking)) {
        setError('请先修正下方标红的规则问题后再保存。');
        return;
      }
    }

    const isSameSession = captureSession();
    actionLockRef.current = true;
    setSavingRules(true);
    setError('');
    setConflict(false);
    try {
      const updated = await updatePlaces(provider.id, {
        revision: prefs.revision,
        action: 'rules',
        rules: cleaned,
      });
      if (!mountedRef.current || !isSameSession() || bossRef.current) return;
      setPrefs(updated);
      setDraftRules(Array.isArray(updated.rules) ? updated.rules.map(normalizeRule) : []);
      onDestinationsChanged(provider.id, updated.destinations);
      pushToast('保存位置规则已更新', 'accent');
    } catch (err: unknown) {
      if (!mountedRef.current || !isSameSession()) return;
      const isConflict = isConflictError(err);
      if (isConflict) {
        setConflict(true);
        setError('配置已在其他位置更新（版本冲突），请点击刷新核验最新规则后再保存。');
        pushToast('规则版本已变化，请刷新核验', 'danger');
      } else {
        setError('保存目录规则失败，请核对条件与目录后重试。');
        pushToast('保存目录规则失败', 'danger');
      }
    } finally {
      actionLockRef.current = false;
      if (mountedRef.current) setSavingRules(false);
    }
  };

  const updateRuleAt = (index: number, patch: Partial<FolderRule>) => {
    setDraftRules((prev) => prev.map((r, i) => (i === index ? { ...r, ...patch } : r)));
    setError('');
  };

  const moveRule = (index: number, delta: -1 | 1) => {
    setDraftRules((prev) => {
      const nextIndex = index + delta;
      if (nextIndex < 0 || nextIndex >= prev.length) return prev;
      const copy = [...prev];
      const [item] = copy.splice(index, 1);
      copy.splice(nextIndex, 0, item);
      return copy;
    });
    setError('');
  };

  const removeRuleAt = (index: number) => {
    setDraftRules((prev) => prev.filter((_, i) => i !== index));
    setError('');
  };

  const addEmptyRule = () => {
    if (draftRules.length >= MAX_RULES) return;
    setDraftRules((prev) => [...prev, { key: '', marks: [] }]);
    setError('');
  };

  const toggleRuleMark = (index: number, mark: string) => {
    setDraftRules((prev) =>
      prev.map((r, i) => {
        if (i !== index) return r;
        const exists = r.marks.includes(mark);
        return {
          ...r,
          marks: exists ? r.marks.filter((m) => m !== mark) : [...r.marks, mark],
        };
      }),
    );
    setError('');
  };

  const destMap = useMemo(() => {
    const map = new Map<string, FolderPreferences['destinations'][number]>();
    if (prefs?.destinations) {
      for (const d of prefs.destinations) map.set(d.key, d);
    }
    return map;
  }, [prefs]);

  const boundDestinations = useMemo(
    () => (prefs?.destinations ?? []).filter((d) => Boolean(d.name?.trim())),
    [prefs],
  );
  const customDestinations = useMemo(
    () => (prefs?.destinations ?? []).filter((d) => Boolean(d.custom)),
    [prefs],
  );

  const ruleIssues = useMemo(
    () => (prefs ? analyzeRules(draftRules, prefs) : new Map<number, RuleIssue[]>()),
    [draftRules, prefs],
  );
  const hasBlockingIssue = useMemo(() => {
    for (const list of ruleIssues.values()) {
      if (list.some((it) => it.blocking)) return true;
    }
    return false;
  }, [ruleIssues]);

  const isDirty = useMemo(
    () => Boolean(prefs && serializeRules(draftRules) !== serializeRules(prefs.rules)),
    [prefs, draftRules],
  );

  // Local read-only match simulation in exact priority order.
  const matchedPreview = useMemo(() => {
    if (!prefs) return null;
    const hasSample = Boolean(
      sample.source || sample.decision || sample.purpose || sample.marks.length > 0,
    );
    if (!hasSample) return null;
    const sampleMarkSet = new Set(sample.marks);
    for (let i = 0; i < draftRules.length; i += 1) {
      const r = normalizeRule(draftRules[i]);
      if (!r.source && !r.decision && !r.purpose && r.marks.length === 0) continue;
      if (r.source && r.source !== sample.source) continue;
      if (r.decision && r.decision !== sample.decision) continue;
      if (r.purpose && r.purpose !== sample.purpose) continue;
      if (r.marks.some((m) => !sampleMarkSet.has(m))) continue;
      const dest = destMap.get(r.key);
      return {
        index: i,
        destLabel: dest ? dest.label || '未命名目录' : '未选目标目录',
        folderName: dest?.name || '',
      };
    }
    return { index: -1, destLabel: '对应的默认目录', folderName: '' };
  }, [prefs, sample, draftRules, destMap]);

  if (isBossMode) return null;

  const sourceOptions = Object.entries(prefs?.options.source ?? {});
  const decisionOptions = Object.entries(prefs?.options.decision ?? {});
  const purposeOptions = Object.entries(prefs?.options.purpose ?? {});
  const markOptions = Array.isArray(prefs?.options.marks) ? prefs.options.marks : [];
  const currentParent =
    addDialog && addDialog.stack.length > 0 ? addDialog.stack[addDialog.stack.length - 1] : null;
  const anyBusy = disabled || loading || savingRules || Boolean(removingKey);

  return (
    <div className="border-t border-[var(--stroke)] pt-2.5">
      <button
        type="button"
        aria-expanded={open}
        disabled={disabled}
        onClick={handleToggleOpen}
        className="flex w-full items-center justify-between gap-2 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-2 text-left text-xs disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
      >
        <span className="inline-flex min-w-0 items-center gap-1.5 font-medium text-[var(--ink)]">
          <SlidersHorizontal className="h-3.5 w-3.5 shrink-0 text-[var(--gold)]" />
          <span className="truncate">保存位置与规则</span>
          {prefs && (
            <span className="shrink-0 rounded-full border border-[var(--stroke)] bg-[var(--soft)] px-1.5 py-0.5 text-[11px] font-normal text-[var(--text-dim)] tabular-nums">
              {prefs.rules.length} 条
            </span>
          )}
        </span>
        <span className="inline-flex shrink-0 items-center gap-1 text-[11px] text-[var(--text-dim)]">
          <span>{open ? '收起' : '展开'}</span>
          {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
        </span>
      </button>

      {open && (
        <div className="mt-2.5 space-y-3 rounded-xl border border-[var(--stroke)] bg-[var(--card)] p-3 text-xs">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <p className="min-w-0 flex-1 text-[11px] leading-relaxed text-[var(--text-dim)]">
              本次指定优先，再按顺序匹配，最后用对应的默认目录。不会改动已加入的任务。
            </p>
            <button
              type="button"
              disabled={loading || savingRules || Boolean(removingKey)}
              onClick={() => void loadPlaces()}
              className="inline-flex min-h-[30px] shrink-0 items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-[11px] text-[var(--text-primary)] disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
              <span>刷新</span>
            </button>
          </div>

          {loading && !prefs ? (
            <div className="flex items-center justify-center gap-2 py-6 text-[var(--text-dim)]">
              <Loader2 className="h-4 w-4 animate-spin text-[var(--gold)]" />
              <span>正在读取保存位置与规则…</span>
            </div>
          ) : error && !prefs ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-[var(--danger)]"
              style={{
                borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
              }}
            >
              <span>{error}</span>
              <button type="button" onClick={() => void loadPlaces()} className="underline">
                重试
              </button>
            </div>
          ) : prefs ? (
            <>
              {!prefs.connected && (
                <p
                  className="rounded-lg border px-3 py-2 text-[11px] text-[var(--gold)]"
                  style={{
                    borderColor: 'color-mix(in srgb, var(--gold) 38%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                  }}
                >
                  当前服务尚未确认连接，暂不可新增目录或保存规则。
                </p>
              )}

              {prefs.needs_review && (
                <p
                  className="rounded-lg border px-3 py-2 text-[11px] text-[var(--gold)]"
                  style={{
                    borderColor: 'color-mix(in srgb, var(--gold) 38%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                  }}
                >
                  部分已有规则或目标目录需要核对，请检查后重新保存。
                </p>
              )}

              {error && (
                <div
                  role="alert"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-[11px] text-[var(--danger)]"
                  style={{
                    borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                  }}
                >
                  <span className="break-words">{error}</span>
                  {conflict && (
                    <button
                      type="button"
                      onClick={() => void loadPlaces()}
                      className="shrink-0 font-medium underline"
                    >
                      立即刷新核验
                    </button>
                  )}
                </div>
              )}

              {/* Custom destinations */}
              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium text-[var(--ink)]">常用目录</span>
                  <button
                    type="button"
                    disabled={anyBusy || !prefs.connected}
                    onClick={handleOpenAddFolder}
                    className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium text-[var(--gold)] disabled:opacity-45"
                    style={{
                      borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                      backgroundColor: 'color-mix(in srgb, var(--gold) 10%, transparent)',
                    }}
                  >
                    <FolderPlus className="h-3.5 w-3.5" />
                    <span>新增常用目录</span>
                  </button>
                </div>

                {customDestinations.length === 0 ? (
                  <p className="text-[11px] text-[var(--text-dim)]">
                    尚未添加额外常用目录；可浏览云端非根目录并命名，用于规则分流或临时指定。
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {customDestinations.map((dest) => (
                      <div
                        key={dest.key}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-2"
                      >
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="font-medium text-[var(--ink)] break-words">
                            {dest.label || '未命名目录'}
                          </div>
                          <div className="flex items-center gap-1 text-[11px] text-[var(--text-dim)]">
                            <Folder className="h-3 w-3 shrink-0" />
                            <span className="truncate">{dest.name || '未绑定文件夹'}</span>
                          </div>
                        </div>
                        <button
                          type="button"
                          disabled={anyBusy || !prefs.connected}
                          onClick={() =>
                            setConfirmRemove({
                              key: dest.key,
                              label: dest.label || '未命名目录',
                            })
                          }
                          className="inline-flex min-h-[30px] shrink-0 items-center gap-1 rounded-lg border px-2 py-1 text-[11px] text-[var(--danger)] disabled:opacity-45"
                          style={{
                            borderColor: 'color-mix(in srgb, var(--danger) 38%, transparent)',
                            backgroundColor: 'color-mix(in srgb, var(--danger) 8%, transparent)',
                          }}
                        >
                          <Trash2 className="h-3 w-3" />
                          <span>移除</span>
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Ordered rules */}
              <div className="space-y-2 border-t border-[var(--stroke)] pt-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <span className="font-medium text-[var(--ink)]">按顺序匹配的规则</span>
                    <span className="text-[11px] text-[var(--text-dim)] tabular-nums">
                      {draftRules.length} / {MAX_RULES}
                    </span>
                  </div>
                  <button
                    type="button"
                    disabled={anyBusy || !prefs.connected || draftRules.length >= MAX_RULES}
                    onClick={addEmptyRule}
                    className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-2.5 py-1 text-[11px] font-medium text-[var(--text-primary)] disabled:opacity-45"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>添加规则</span>
                  </button>
                </div>

                {draftRules.length === 0 ? (
                  <p className="text-[11px] text-[var(--text-dim)]">
                    当前没有自定义规则，所有新任务将直接使用对应的默认目录。
                  </p>
                ) : (
                  <div className="space-y-2.5">
                    {draftRules.map((rule, idx) => {
                      const issues = ruleIssues.get(idx) ?? [];
                      const targetDest = destMap.get(rule.key);
                      const hasBlocking = issues.some((it) => it.blocking);

                      return (
                        <div
                          key={idx}
                          className="space-y-2 rounded-xl border bg-[var(--soft)] p-2.5"
                          style={
                            hasBlocking
                              ? { borderColor: 'color-mix(in srgb, var(--danger) 45%, transparent)' }
                              : { borderColor: 'var(--stroke)' }
                          }
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-[11px] font-semibold text-[var(--ink)]">
                              规则 #{idx + 1}
                            </span>
                            <div className="flex items-center gap-1">
                              <button
                                type="button"
                                aria-label={`上移规则 ${idx + 1}`}
                                disabled={anyBusy || idx === 0}
                                onClick={() => moveRule(idx, -1)}
                                className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-[var(--stroke)] bg-[var(--card)] text-[var(--text-primary)] disabled:opacity-35"
                              >
                                <ArrowUp className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                aria-label={`下移规则 ${idx + 1}`}
                                disabled={anyBusy || idx === draftRules.length - 1}
                                onClick={() => moveRule(idx, 1)}
                                className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-[var(--stroke)] bg-[var(--card)] text-[var(--text-primary)] disabled:opacity-35"
                              >
                                <ArrowDown className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                aria-label={`删除规则 ${idx + 1}`}
                                disabled={anyBusy}
                                onClick={() => removeRuleAt(idx)}
                                className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-[var(--stroke)] bg-[var(--card)] text-[var(--danger)] disabled:opacity-35"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </div>

                          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                            {sourceOptions.length > 0 && (
                              <label className="block space-y-1 text-[11px] text-[var(--text-dim)]">
                                <span>来源（可选）</span>
                                <select
                                  disabled={anyBusy}
                                  value={rule.source ?? ''}
                                  onChange={(e) =>
                                    updateRuleAt(idx, { source: e.target.value || undefined })
                                  }
                                  className="min-h-[32px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-xs text-[var(--text-primary)]"
                                >
                                  <option value="">不限</option>
                                  {rule.source && !(rule.source in prefs.options.source) && (
                                    <option value={rule.source}>已失效选项（请重选）</option>
                                  )}
                                  {sourceOptions.map(([val, label]) => (
                                    <option key={val} value={val}>
                                      {label}
                                    </option>
                                  ))}
                                </select>
                              </label>
                            )}

                            {decisionOptions.length > 0 && (
                              <label className="block space-y-1 text-[11px] text-[var(--text-dim)]">
                                <span>决策（可选）</span>
                                <select
                                  disabled={anyBusy}
                                  value={rule.decision ?? ''}
                                  onChange={(e) =>
                                    updateRuleAt(idx, { decision: e.target.value || undefined })
                                  }
                                  className="min-h-[32px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-xs text-[var(--text-primary)]"
                                >
                                  <option value="">不限</option>
                                  {rule.decision && !(rule.decision in prefs.options.decision) && (
                                    <option value={rule.decision}>已失效选项（请重选）</option>
                                  )}
                                  {decisionOptions.map(([val, label]) => (
                                    <option key={val} value={val}>
                                      {label}
                                    </option>
                                  ))}
                                </select>
                              </label>
                            )}

                            {purposeOptions.length > 0 && (
                              <label className="block space-y-1 text-[11px] text-[var(--text-dim)]">
                                <span>目的（可选）</span>
                                <select
                                  disabled={anyBusy}
                                  value={rule.purpose ?? ''}
                                  onChange={(e) =>
                                    updateRuleAt(idx, { purpose: e.target.value || undefined })
                                  }
                                  className="min-h-[32px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-xs text-[var(--text-primary)]"
                                >
                                  <option value="">不限</option>
                                  {rule.purpose && !(rule.purpose in prefs.options.purpose) && (
                                    <option value={rule.purpose}>已失效选项（请重选）</option>
                                  )}
                                  {purposeOptions.map(([val, label]) => (
                                    <option key={val} value={val}>
                                      {label}
                                    </option>
                                  ))}
                                </select>
                              </label>
                            )}

                            <label className="block space-y-1 text-[11px] text-[var(--text-dim)]">
                              <span>保存到目标目录</span>
                              <select
                                disabled={anyBusy}
                                value={rule.key}
                                onChange={(e) => updateRuleAt(idx, { key: e.target.value })}
                                className="min-h-[32px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-xs text-[var(--text-primary)]"
                              >
                                <option value="">请选择已选目录</option>
                                {rule.key && !boundDestinations.some((d) => d.key === rule.key) && (
                                  <option value={rule.key}>已失效或未绑定目录（请重选）</option>
                                )}
                                {boundDestinations.map((d) => (
                                  <option key={d.key} value={d.key}>
                                    {d.label || '未命名目录'}（{d.name}）
                                  </option>
                                ))}
                              </select>
                            </label>
                          </div>

                          {(markOptions.length > 0 || rule.marks.length > 0) && (
                            <div className="space-y-1">
                              <span className="text-[11px] text-[var(--text-dim)]">
                                版本属性（多选时需同一文件同时满足）
                              </span>
                              <div className="flex flex-wrap gap-1.5">
                                {markOptions.map((mark) => {
                                  const active = rule.marks.includes(mark);
                                  return (
                                    <button
                                      key={mark}
                                      type="button"
                                      disabled={anyBusy}
                                      aria-pressed={active}
                                      onClick={() => toggleRuleMark(idx, mark)}
                                      className="inline-flex min-h-[28px] items-center rounded-full border px-2.5 py-0.5 text-[11px] transition-colors disabled:opacity-45"
                                      style={
                                        active
                                          ? {
                                              color: 'var(--gold)',
                                              borderColor: 'var(--gold)',
                                              backgroundColor:
                                                'color-mix(in srgb, var(--gold) 14%, transparent)',
                                            }
                                          : {
                                              color: 'var(--text-primary)',
                                              borderColor: 'var(--stroke)',
                                              backgroundColor: 'var(--card)',
                                            }
                                      }
                                    >
                                      {mark}
                                    </button>
                                  );
                                })}
                                {rule.marks.some((m) => !markOptions.includes(m)) && (
                                  <button
                                    type="button"
                                    disabled={anyBusy}
                                    onClick={() =>
                                      updateRuleAt(idx, {
                                        marks: rule.marks.filter((m) => markOptions.includes(m)),
                                      })
                                    }
                                    className="inline-flex min-h-[28px] items-center rounded-full border px-2.5 py-0.5 text-[11px] text-[var(--danger)] disabled:opacity-45"
                                    style={{
                                      borderColor:
                                        'color-mix(in srgb, var(--danger) 42%, transparent)',
                                      backgroundColor:
                                        'color-mix(in srgb, var(--danger) 8%, transparent)',
                                    }}
                                  >
                                    清除已失效属性
                                  </button>
                                )}
                              </div>
                            </div>
                          )}

                          {/* Readable single-rule summary */}
                          <p className="text-[11px] text-[var(--text-dim)] break-words">
                            规则说明：{describeRuleCondition(rule, prefs.options)} →{' '}
                            <span className="text-[var(--ink)]">
                              {targetDest
                                ? `${targetDest.label || '未命名目录'}${targetDest.name ? `（${targetDest.name}）` : ''}`
                                : '未选目标目录'}
                            </span>
                          </p>

                          {issues.length > 0 && (
                            <div className="space-y-1">
                              {issues.map((it, iIdx) => (
                                <p
                                  key={iIdx}
                                  className="flex items-start gap-1 text-[11px]"
                                  style={{ color: it.blocking ? 'var(--danger)' : 'var(--gold)' }}
                                >
                                  <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                                  <span>{it.message}</span>
                                </p>
                              ))}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}

                {/* Readable match simulator */}
                {draftRules.length > 0 && (
                  <div className="space-y-2 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-[11px] font-medium text-[var(--ink)]">匹配预览</span>
                      {(sample.source ||
                        sample.decision ||
                        sample.purpose ||
                        sample.marks.length > 0) && (
                        <button
                          type="button"
                          onClick={() =>
                            setSample({ source: '', decision: '', purpose: '', marks: [] })
                          }
                          className="text-[11px] text-[var(--text-dim)] underline"
                        >
                          重置条件
                        </button>
                      )}
                    </div>
                    <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
                      {sourceOptions.length > 0 && (
                        <select
                          aria-label="预览来源"
                          value={sample.source}
                          onChange={(e) => setSample((s) => ({ ...s, source: e.target.value }))}
                          className="min-h-[30px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-[11px] text-[var(--text-primary)]"
                        >
                          <option value="">来源：不指定</option>
                          {sourceOptions.map(([val, label]) => (
                            <option key={val} value={val}>
                              {label}
                            </option>
                          ))}
                        </select>
                      )}
                      {decisionOptions.length > 0 && (
                        <select
                          aria-label="预览决策"
                          value={sample.decision}
                          onChange={(e) => setSample((s) => ({ ...s, decision: e.target.value }))}
                          className="min-h-[30px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-[11px] text-[var(--text-primary)]"
                        >
                          <option value="">决策：不指定</option>
                          {decisionOptions.map(([val, label]) => (
                            <option key={val} value={val}>
                              {label}
                            </option>
                          ))}
                        </select>
                      )}
                      {purposeOptions.length > 0 && (
                        <select
                          aria-label="预览目的"
                          value={sample.purpose}
                          onChange={(e) => setSample((s) => ({ ...s, purpose: e.target.value }))}
                          className="min-h-[30px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-[11px] text-[var(--text-primary)]"
                        >
                          <option value="">目的：不指定</option>
                          {purposeOptions.map(([val, label]) => (
                            <option key={val} value={val}>
                              {label}
                            </option>
                          ))}
                        </select>
                      )}
                    </div>
                    {markOptions.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {markOptions.map((mark) => {
                          const active = sample.marks.includes(mark);
                          return (
                            <button
                              key={mark}
                              type="button"
                              aria-pressed={active}
                              onClick={() =>
                                setSample((s) => ({
                                  ...s,
                                  marks: active
                                    ? s.marks.filter((m) => m !== mark)
                                    : [...s.marks, mark],
                                }))
                              }
                              className="rounded-full border px-2 py-0.5 text-[11px]"
                              style={
                                active
                                  ? {
                                      color: 'var(--gold)',
                                      borderColor: 'var(--gold)',
                                      backgroundColor:
                                        'color-mix(in srgb, var(--gold) 12%, transparent)',
                                    }
                                  : {
                                      color: 'var(--text-dim)',
                                      borderColor: 'var(--stroke)',
                                      backgroundColor: 'var(--card)',
                                    }
                              }
                            >
                              {mark}
                            </button>
                          );
                        })}
                      </div>
                    )}
                    <p className="text-[11px] text-[var(--text-primary)]">
                      {matchedPreview
                        ? matchedPreview.index >= 0
                          ? `结果：命中规则 #${matchedPreview.index + 1} → ${matchedPreview.destLabel}${matchedPreview.folderName ? `（${matchedPreview.folderName}）` : ''}`
                          : '结果：未命中自定义规则 → 使用对应的默认目录'
                        : '点选上方条件即可实时查看命中的保存位置。'}
                    </p>
                  </div>
                )}

                {/* Explicit Save bar */}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <span className="text-[11px] text-[var(--text-dim)]">
                    {isDirty ? '有未保存的规则更改，点保存后生效。' : '规则与当前服务端配置一致。'}
                  </span>
                  <div className="flex items-center gap-2">
                    {isDirty && (
                      <button
                        type="button"
                        disabled={anyBusy}
                        onClick={() => {
                          setDraftRules(prefs.rules.map(normalizeRule));
                          setError('');
                        }}
                        className="min-h-[34px] rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1 text-xs text-[var(--text-primary)] disabled:opacity-45"
                      >
                        还原
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={anyBusy || !prefs.connected || !isDirty || hasBlockingIssue}
                      onClick={() => void handleSaveRules()}
                      className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3.5 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-45"
                    >
                      {savingRules ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Save className="h-3.5 w-3.5" />
                      )}
                      <span>{savingRules ? '保存中' : '保存规则'}</span>
                    </button>
                  </div>
                </div>
              </div>
            </>
          ) : null}
        </div>
      )}

      {/* Add custom folder dialog */}
      {addDialog && !isBossMode && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4">
          <div
            aria-hidden="true"
            onClick={() => {
              if (!addDialog.saving) {
                folderSeqRef.current += 1;
                setAddDialog(null);
              }
            }}
            className="fixed inset-0 bg-[var(--bg-root)] opacity-80"
          />
          <dialog
            open
            aria-modal="true"
            aria-labelledby="folder-rules-add-title"
            className="relative z-10 m-0 flex max-h-[85vh] w-full max-w-lg flex-col overflow-hidden rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-0 text-[var(--text-primary)] shadow-2xl"
          >
            <div className="flex items-start justify-between gap-2 border-b border-[var(--stroke)] px-4 py-3">
              <div className="min-w-0">
                <h3 id="folder-rules-add-title" className="text-sm font-semibold text-[var(--ink)]">
                  新增常用目录
                </h3>
                <p className="text-[11px] text-[var(--text-dim)]">
                  浏览并明确点选一个非根目录文件夹，再输入易辨认的名称。
                </p>
              </div>
              <button
                type="button"
                disabled={addDialog.saving}
                aria-label="关闭"
                onClick={() => {
                  folderSeqRef.current += 1;
                  setAddDialog(null);
                }}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--stroke)] bg-[var(--soft)] text-[var(--text-dim)]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="border-b border-[var(--stroke)] bg-[var(--soft)] px-4 py-2 space-y-2">
              <div className="flex flex-wrap items-center gap-1 text-xs">
                <button
                  type="button"
                  disabled={addDialog.loading || addDialog.saving}
                  onClick={() => void loadFolders('', [])}
                  className="rounded px-1.5 py-0.5 font-medium text-[var(--text-primary)] hover:underline disabled:opacity-50"
                >
                  全部目录
                </button>
                {addDialog.stack.map((crumb, idx) => (
                  <span key={crumb.id} className="inline-flex items-center gap-1 min-w-0">
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--text-dim)]" />
                    <button
                      type="button"
                      disabled={addDialog.loading || addDialog.saving}
                      onClick={() =>
                        void loadFolders(crumb.id, addDialog.stack.slice(0, idx + 1))
                      }
                      className="max-w-[130px] truncate rounded px-1.5 py-0.5 font-medium text-[var(--text-primary)] hover:underline disabled:opacity-50"
                    >
                      {crumb.name}
                    </button>
                  </span>
                ))}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {addDialog.stack.length > 0 && (
                  <button
                    type="button"
                    disabled={addDialog.loading || addDialog.saving}
                    onClick={() => {
                      const nextStack = addDialog.stack.slice(0, -1);
                      const parentId =
                        nextStack.length > 0 ? nextStack[nextStack.length - 1].id : '';
                      void loadFolders(parentId, nextStack);
                    }}
                    className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2.5 py-1 text-xs text-[var(--text-primary)]"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    <span>上一级</span>
                  </button>
                )}

                {currentParent && (
                  <button
                    type="button"
                    disabled={addDialog.saving}
                    onClick={() =>
                      setAddDialog((prev) =>
                        prev ? { ...prev, selectedFolder: currentParent, error: '' } : prev,
                      )
                    }
                    className="inline-flex min-h-[30px] max-w-full items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium"
                    style={
                      addDialog.selectedFolder?.id === currentParent.id
                        ? {
                            color: 'var(--gold)',
                            borderColor: 'var(--gold)',
                            backgroundColor: 'color-mix(in srgb, var(--gold) 14%, transparent)',
                          }
                        : {
                            color: 'var(--text-primary)',
                            borderColor: 'var(--stroke)',
                            backgroundColor: 'var(--card)',
                          }
                    }
                  >
                    <Check className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">选择当前：{currentParent.name}</span>
                  </button>
                )}
              </div>
            </div>

            <div className="flex-1 overflow-y-auto px-4 py-3">
              {addDialog.error && (
                <p
                  role="alert"
                  className="mb-2.5 rounded-lg border px-3 py-2 text-xs text-[var(--danger)]"
                  style={{
                    borderColor: 'color-mix(in srgb, var(--danger) 40%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--danger) 10%, transparent)',
                  }}
                >
                  {addDialog.error}
                </p>
              )}

              {addDialog.loading ? (
                <div className="flex items-center justify-center gap-2 py-8 text-xs text-[var(--text-dim)]">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span>正在读取目录…</span>
                </div>
              ) : addDialog.items.length === 0 ? (
                <p className="rounded-xl border border-[var(--stroke)] bg-[var(--soft)] px-4 py-6 text-center text-xs text-[var(--text-dim)]">
                  当前层级下没有子文件夹。
                </p>
              ) : (
                <ul className="space-y-1.5">
                  {addDialog.items.map((folder) => {
                    const selected = addDialog.selectedFolder?.id === folder.id;
                    return (
                      <li
                        key={folder.id}
                        className="flex items-center gap-2 rounded-xl border px-2.5 py-2"
                        style={
                          selected
                            ? {
                                borderColor: 'var(--gold)',
                                backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                              }
                            : {
                                borderColor: 'var(--stroke)',
                                backgroundColor: 'var(--soft)',
                              }
                        }
                      >
                        <button
                          type="button"
                          disabled={addDialog.saving}
                          onClick={() =>
                            setAddDialog((prev) =>
                              prev ? { ...prev, selectedFolder: folder, error: '' } : prev,
                            )
                          }
                          className="flex min-w-0 flex-1 items-center gap-2 text-left"
                        >
                          <span
                            className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full border"
                            style={
                              selected
                                ? {
                                    borderColor: 'var(--gold)',
                                    backgroundColor: 'var(--gold)',
                                    color: 'var(--bg-root)',
                                  }
                                : {
                                    borderColor: 'var(--stroke)',
                                    backgroundColor: 'var(--card)',
                                  }
                            }
                          >
                            {selected && <Check className="h-3 w-3" />}
                          </span>
                          <Folder className="h-4 w-4 shrink-0 text-[var(--gold)]" />
                          <span className="truncate text-sm text-[var(--text-primary)]">
                            {folder.name}
                          </span>
                        </button>
                        <button
                          type="button"
                          disabled={addDialog.saving}
                          onClick={() =>
                            void loadFolders(folder.id, [...addDialog.stack, folder])
                          }
                          className="inline-flex min-h-[30px] shrink-0 items-center gap-0.5 rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-2 py-1 text-xs text-[var(--text-dim)]"
                        >
                          <span>进入</span>
                          <ChevronRight className="h-3.5 w-3.5" />
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            <div className="space-y-2.5 border-t border-[var(--stroke)] bg-[var(--soft)] px-4 py-3">
              <div className="text-xs text-[var(--text-dim)] truncate">
                {addDialog.selectedFolder
                  ? `已点选文件夹：${addDialog.selectedFolder.name}`
                  : '请从上方列表明确点选一个非根目录文件夹'}
              </div>
              <input
                type="text"
                maxLength={40}
                disabled={addDialog.saving}
                value={addDialog.label}
                onChange={(e) =>
                  setAddDialog((prev) =>
                    prev ? { ...prev, label: e.target.value, error: '' } : prev,
                  )
                }
                placeholder="输入常用目录名称"
                aria-label="常用目录名称"
                className="min-h-[36px] w-full rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1.5 text-xs text-[var(--text-primary)] focus-visible:outline-2 focus-visible:outline-[var(--gold)]"
              />
              <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
                <button
                  type="button"
                  disabled={addDialog.saving}
                  onClick={() => {
                    folderSeqRef.current += 1;
                    setAddDialog(null);
                  }}
                  className="min-h-[36px] rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-4 py-1.5 text-xs text-[var(--text-primary)]"
                >
                  取消
                </button>
                <button
                  type="button"
                  disabled={
                    !addDialog.selectedFolder ||
                    !addDialog.label.trim() ||
                    addDialog.loading ||
                    addDialog.saving
                  }
                  onClick={() => void handleConfirmAddFolder()}
                  className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg bg-[var(--gold)] px-4 py-1.5 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-45"
                >
                  {addDialog.saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  <span>{addDialog.saving ? '保存中' : '确认添加'}</span>
                </button>
              </div>
            </div>
          </dialog>
        </div>
      )}

      {/* Two-step remove custom destination dialog */}
      {confirmRemove && !isBossMode && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-3">
          <div
            aria-hidden="true"
            onClick={() => {
              if (!removingKey) setConfirmRemove(null);
            }}
            className="fixed inset-0 bg-[var(--bg-root)] opacity-80"
          />
          <dialog
            open
            aria-modal="true"
            aria-labelledby="folder-rules-remove-title"
            className="relative z-10 m-0 w-full max-w-md rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-5 text-[var(--text-primary)] shadow-2xl space-y-4"
          >
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[var(--danger)]" />
              <div className="space-y-1">
                <h3
                  id="folder-rules-remove-title"
                  className="text-sm font-semibold text-[var(--ink)]"
                >
                  确认移除常用目录「{confirmRemove.label}」？
                </h3>
                <p className="text-xs text-[var(--text-dim)] leading-relaxed">
                  仅移除此处的快捷目录配置，不会删除云端真实文件夹；如果仍有规则正在使用该目录，服务端会拒绝移除。
                </p>
              </div>
            </div>
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button
                type="button"
                disabled={Boolean(removingKey)}
                onClick={() => setConfirmRemove(null)}
                className="min-h-[36px] rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-4 py-1.5 text-xs text-[var(--text-primary)]"
              >
                取消
              </button>
              <button
                type="button"
                disabled={Boolean(removingKey)}
                onClick={() => void handleConfirmRemoveCustom()}
                className="inline-flex min-h-[36px] items-center justify-center gap-1.5 rounded-lg border px-4 py-1.5 text-xs font-semibold text-[var(--danger)]"
                style={{
                  borderColor: 'var(--danger)',
                  backgroundColor: 'color-mix(in srgb, var(--danger) 14%, transparent)',
                }}
              >
                {removingKey && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                <span>确认移除</span>
              </button>
            </div>
          </dialog>
        </div>
      )}
    </div>
  );
}
