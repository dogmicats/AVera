import { SiteRulesPanel } from './SiteRulesPanel';
import React, { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  ClipboardCopy,
  Cpu,
  Download,
  HardDrive,
  KeyRound,
  PauseCircle,
  PlayCircle,
  Plus,
  Puzzle,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react';
import {
  createScopedToken,
  executeBackupRollback,
  exportV1Backup,
  fetchAuthSessions,
  fetchBackupList,
  fetchBackupRollbackInfo,
  fetchMcpInfo,
  fetchMcpSettings,
  fetchPlugins,
  fetchTranslatePlan,
  fetchUpdateManifest,
  fetchV1LlmConfig,
  fetchV1LlmUsage,
  importV1Backup,
  reloadPlugins,
  resetV1LlmBreaker,
  revokeAuthSession,
  runPluginAction,
  runTranslateBackfill,
  saveV1LlmConfig,
  testV1LlmConfig,
  testV1LlmProfile,
  type V1LlmConfigResponse,
  type V1LlmConfigState,
  type V1LlmProfileItem,
  toggleV1LlmPause,
  triggerHotBackup,
  updateMcpSettings,
  updatePluginConfig,
  type PluginDescriptor,
} from '@/api/averaV1';
import { cleanStorageBlock, fetchStorageReport } from '@/api/client';
import { useApp } from '@/state/appStore';
import { detectLlmPresetId, mergeLlmPresets } from '@/design/llmPresets';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import { copyToClipboard } from '@/utils/clipboard';

/* =========================================================================
 * 插件市场（按 config_schema 自动渲染设置表单）+ 原生 MCP + 设备会话与作用域令牌
 * ========================================================================= */
export const PluginsAndMcpPanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: pluginsRes, refetch: refetchPlugins } = useQuery({ queryKey: ['v1-plugins'], queryFn: fetchPlugins });
  const { data: mcpInfo, refetch: refetchMcpInfo } = useQuery({ queryKey: ['v1-mcp-info'], queryFn: fetchMcpInfo });
  const { data: mcpSettings, refetch: refetchMcpSettings } = useQuery({ queryKey: ['v1-mcp-settings'], queryFn: fetchMcpSettings });
  const { data: sessions = [], refetch: refetchSessions } = useQuery({ queryKey: ['v1-sessions'], queryFn: fetchAuthSessions });

  const [drafts, setDrafts] = useState<Record<string, Record<string, unknown>>>({});
  const [expandedPluginId, setExpandedPluginId] = useState('');
  const [runningActionKey, setRunningActionKey] = useState('');
  const [actionResults, setActionResults] = useState<Record<string, { label: string; data: Record<string, unknown> }>>({});
  const [pickedNums, setPickedNums] = useState<Record<string, string[]>>({});
  const [tokName, setTokName] = useState('Tampermonkey 伴侣');
  const [tokScope, setTokScope] = useState<'userscript' | 'mcp:read' | 'mcp:curate' | 'mcp:admin'>('mcp:admin');
  const [mintedToken, setMintedToken] = useState('');
  const [tokenCopied, setTokenCopied] = useState(false);

  const plugins = useMemo(() => {
    const raw = Array.isArray(pluginsRes?.items) ? pluginsRes.items : [];
    return raw.map((item) => {
      const m = (item.manifest || {}) as Record<string, unknown>;
      const pid = String(item.id || item.plugin_id || m.id || '');
      const actions = Array.isArray(item.actions)
        ? item.actions
        : Array.isArray(m.actions)
          ? (m.actions as PluginDescriptor['actions'])
          : [];
      const rawSchema = (item.config_schema || m.config_schema || {}) as Record<string, unknown>;
      const props = (rawSchema.properties && typeof rawSchema.properties === 'object'
        ? rawSchema.properties
        : Object.fromEntries(
            Object.entries(rawSchema).filter(([, v]) => v && typeof v === 'object' && !Array.isArray(v)),
          )) as NonNullable<PluginDescriptor['config_schema']>['properties'];
      return {
        ...item,
        id: pid,
        description: item.description || String(m.description || ''),
        error: item.error || item.last_error || '',
        actions,
        config_schema: { type: 'object', properties: props || {} },
      };
    });
  }, [pluginsRes]);

  const getDraft = (p: PluginDescriptor) => drafts[p.id] ?? p.config ?? {};
  const patchDraft = (pid: string, key: string, val: unknown, base: Record<string, unknown>) => {
    setDrafts((prev) => ({
      ...prev,
      [pid]: { ...(prev[pid] ?? base), [key]: val },
    }));
  };

  const togglePickedNum = (pid: string, num: string) => {
    setPickedNums((prev) => {
      const cur = new Set(prev[pid] ?? []);
      if (cur.has(num)) cur.delete(num);
      else cur.add(num);
      return { ...prev, [pid]: Array.from(cur) };
    });
  };

  const executePluginAction = async (
    pid: string,
    actionId: string,
    label: string,
    payload: Record<string, unknown> = {},
  ) => {
    const key = `${pid}:${actionId}`;
    setRunningActionKey(key);
    try {
      const r = await runPluginAction(pid, actionId, payload);
      const inner = (r.result && typeof r.result === 'object' ? r.result : r) as Record<string, unknown>;
      setActionResults((prev) => ({ ...prev, [pid]: { label, data: inner } }));
      const msg = String(inner.summary || inner.message || r.message || r.summary || (r.ok === false ? r.error : '执行完成'));
      pushToast(`${label}：${msg}`, r.ok === false || inner.ok === false ? 'danger' : 'accent');
    } catch (e) {
      pushToast(e instanceof Error ? e.message : '动作执行失败', 'danger');
    } finally {
      setRunningActionKey('');
    }
  };

  return (
    <div className="space-y-6">
      <SiteRulesPanel />
      {/* 六槽位插件市场（Schema 驱动自动表单） */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="插件与扩展"
          badge={`${plugins.length} 款`}
          subtitle="管理已安装的扩展功能，或交给外部 AI 帮你新增个人私有插件"
          action={
            <GlassCapsule
              size="sm"
              onClick={async () => {
                await reloadPlugins();
                pushToast('已刷新全部插件', 'accent');
                await refetchPlugins();
              }}
            >
              <RefreshCw className="w-3.5 h-3.5" /> 刷新插件
            </GlassCapsule>
          }
        />

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {plugins.map((p) => {
            const props = p.config_schema?.properties ?? {};
            const cfg = getDraft(p);
            const actRes = actionResults[p.id];
            const resData = actRes?.data;
            const upgradeList = Array.isArray(resData?.need_upgrade)
              ? (resData.need_upgrade as Array<Record<string, unknown>>)
              : [];
            const brandNewList = Array.isArray(resData?.brand_new)
              ? (resData.brand_new as Array<Record<string, unknown>>)
              : [];
            const selectableList = [...upgradeList, ...brandNewList].filter((x) => typeof x?.number === 'string' && x.number);
            const hasPickAction = Boolean(p.actions?.some((a) => a.id === 'pick_numbers'));
            const curPicked = pickedNums[p.id] ?? [];
            return (
              <div key={p.id} className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <Puzzle className="w-4 h-4 text-[var(--ink)] shrink-0" />
                      <span className="text-sm font-bold text-white">{p.name}</span>
                      <span className="px-2 py-0.5 rounded-full text-[10px] bg-[var(--soft)] text-[var(--ink)]">
                        {p.slot}
                      </span>
                      {p.source_type === 'local' ? (
                        <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/10 text-white/80">
                          私有
                        </span>
                      ) : null}
                      <span className="text-[10px] text-[var(--text-faint)]">v{p.version}</span>
                    </div>
                    {p.description ? <p className="text-xs text-[var(--text-dim)] mt-1">{p.description}</p> : null}
                    {p.error ? <p className="text-xs text-[var(--danger)] mt-1">加载异常：{p.error}</p> : null}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {Object.keys(props).length > 0 ? (
                      <GlassCapsule
                        size="sm"
                        active={expandedPluginId === p.id}
                        onClick={() => setExpandedPluginId((cur) => (cur === p.id ? '' : p.id))}
                      >
                        {expandedPluginId === p.id ? '收起配置' : '配置'}
                      </GlassCapsule>
                    ) : null}
                    <GlassCapsule
                      size="sm"
                      active={p.enabled}
                      onClick={async () => {
                        await updatePluginConfig(p.id, { enabled: !p.enabled, config: cfg });
                        pushToast(`${p.name} 已${p.enabled ? '禁用' : '启用'}`, 'accent');
                        await refetchPlugins();
                      }}
                    >
                      {p.enabled ? '已启用' : '已禁用'}
                    </GlassCapsule>
                  </div>
                </div>

                {/* Schema 自动渲染表单（渐进披露：点「配置」才展开，平时零表单噪音） */}
                {Object.keys(props).length > 0 && expandedPluginId === p.id ? (
                  <div className="space-y-2.5 pt-2 border-t border-[var(--stroke)] text-xs">
                    {Object.entries(props).map(([k, spec]) => {
                      const val = cfg[k] ?? spec.default ?? '';
                      if (spec.type === 'boolean') {
                        return (
                          <label key={k} className="flex items-center justify-between gap-2 cursor-pointer">
                            <span className="text-[var(--text-dim)]">{spec.title || k}</span>
                            <input
                              type="checkbox"
                              checked={Boolean(val)}
                              onChange={(e) => patchDraft(p.id, k, e.target.checked, p.config ?? {})}
                              className="accent-[var(--accent)]"
                            />
                          </label>
                        );
                      }
                      if (spec.enum && spec.enum.length > 0) {
                        return (
                          <div key={k} className="flex items-center justify-between gap-2">
                            <span className="text-[var(--text-dim)]">{spec.title || k}</span>
                            <select
                              value={String(val)}
                              onChange={(e) => patchDraft(p.id, k, e.target.value, p.config ?? {})}
                              className="px-2.5 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white"
                            >
                              {spec.enum.map((opt) => (
                                <option key={opt} value={opt} className="bg-[#161215]">{opt}</option>
                              ))}
                            </select>
                          </div>
                        );
                      }
                      const isLongText =
                        spec.format === 'textarea' ||
                        k.endsWith('_json') ||
                        String(val).length > 80 ||
                        String(val).includes('\n');
                      return (
                        <div key={k}>
                          <label className="block text-[11px] text-[var(--text-dim)] mb-1">{spec.title || k}</label>
                          {isLongText && spec.format !== 'password' ? (
                            <textarea
                              rows={4}
                              value={typeof val === 'string' ? val : JSON.stringify(val, null, 2)}
                              onChange={(e) => patchDraft(p.id, k, e.target.value, p.config ?? {})}
                              placeholder={spec.description || ''}
                              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white font-mono text-[11px]"
                            />
                          ) : (
                            <input
                              type={spec.format === 'password' ? 'password' : spec.type === 'integer' || spec.type === 'number' ? 'number' : 'text'}
                              value={String(val)}
                              onChange={(e) =>
                                patchDraft(
                                  p.id,
                                  k,
                                  spec.type === 'integer' || spec.type === 'number' ? Number(e.target.value) : e.target.value,
                                  p.config ?? {},
                                )
                              }
                              placeholder={
                                spec.format === 'password' && cfg[`_has_${k}`]
                                  ? '已保存（留空则保持不变）'
                                  : spec.description || ''
                              }
                              className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                            />
                          )}
                        </div>
                      );
                    })}
                    <div className="flex justify-end pt-1">
                      <PrimaryCta
                        size="sm"
                        onClick={async () => {
                          await updatePluginConfig(p.id, { enabled: p.enabled, config: cfg });
                          pushToast(`插件「${p.name}」配置已保存`, 'accent');
                          await refetchPlugins();
                        }}
                      >
                        保存插件配置
                      </PrimaryCta>
                    </div>
                  </div>
                ) : null}

                {/* 插件动作按钮 */}
                {p.actions && p.actions.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[var(--stroke)]">
                    {p.actions.map((a) => {
                      const busy = runningActionKey === `${p.id}:${a.id}`;
                      return (
                        <GlassCapsule
                          key={a.id}
                          size="sm"
                          edgeLight={p.enabled}
                          onClick={() => {
                            if (!p.enabled) {
                              pushToast('请先启用该插件再执行动作', 'info');
                              return;
                            }
                            if (a.id === 'pick_numbers' && curPicked.length > 0) {
                              void executePluginAction(p.id, a.id, a.label, { numbers: curPicked });
                            } else {
                              void executePluginAction(p.id, a.id, a.label, {});
                            }
                          }}
                        >
                          {busy ? <RefreshCw className="w-3 h-3 animate-spin" /> : <PlayCircle className="w-3.5 h-3.5 text-[var(--ink)]" />}
                          {a.label}
                          {a.id === 'pick_numbers' && curPicked.length > 0 ? ` (${curPicked.length})` : ''}
                        </GlassCapsule>
                      );
                    })}
                  </div>
                ) : null}

                {/* 动作执行结果回显区 */}
                {actRes && resData ? (
                  <div className="p-3 rounded-xl bg-black/40 border border-white/10 space-y-2 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[var(--ink)]">
                        {actRes.label} · {String(resData.summary || resData.message || (resData.ok === false ? resData.error : '已完成'))}
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setActionResults((prev) => {
                            const next = { ...prev };
                            delete next[p.id];
                            return next;
                          })
                        }
                        className="text-[11px] text-[var(--text-faint)] hover:text-white cursor-pointer"
                      >
                        收起
                      </button>
                    </div>
                    {selectableList.length > 0 ? (
                      <div className="space-y-2">
                        <div className="flex flex-wrap gap-1.5 max-h-40 overflow-y-auto">
                          {selectableList.slice(0, 40).map((it) => {
                            const num = String(it.number);
                            const selected = curPicked.includes(num);
                            const isUpgrade = upgradeList.includes(it);
                            return (
                              <button
                                key={num}
                                type="button"
                                onClick={() => togglePickedNum(p.id, num)}
                                title={String(it.title || num)}
                                className={[
                                  'px-2 py-1 rounded-lg border text-[11px] tabular-nums cursor-pointer transition-colors',
                                  selected
                                    ? 'bg-[var(--accent)]/25 border-[var(--accent)] text-white'
                                    : 'bg-white/[0.04] border-white/10 text-white/80 hover:border-white/30',
                                ].join(' ')}
                              >
                                {num}
                                <span className="ml-1 text-[10px] opacity-75">{isUpgrade ? '洗版' : '新片'}</span>
                              </button>
                            );
                          })}
                        </div>
                        {hasPickAction && curPicked.length > 0 ? (
                          <div className="flex items-center justify-between pt-1">
                            <span className="text-[11px] text-[var(--text-dim)]">已勾选 {curPicked.length} 部</span>
                            <PrimaryCta
                              size="sm"
                              onClick={() => void executePluginAction(p.id, 'pick_numbers', '选片入库', { numbers: curPicked })}
                            >
                              选片入池 ({curPicked.length})
                            </PrimaryCta>
                          </div>
                        ) : null}
                      </div>
                    ) : (
                      <pre className="text-[11px] text-[var(--text-dim)] whitespace-pre-wrap break-all max-h-36 overflow-y-auto">
                        {JSON.stringify(resData, null, 2)}
                      </pre>
                    )}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>

      {/* 连接外部 AI（MCP）与访问令牌 + 已登录设备 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="glass-card p-6 space-y-4">
          <SectionHeader
            title="连接外部 AI（MCP）"
            badge={`${String(mcpInfo?.tools_count ?? 28)} 项能力`}
            subtitle="签发访问令牌交给外部 AI 客户端或浏览器脚本，令牌仅在签发时显示一次"
          />
          <div className="p-3 rounded-xl bg-black/40 text-xs text-[var(--text-dim)] space-y-2">
            <div>连接地址：<code className="text-[var(--ink)]">{String(mcpInfo?.endpoint || '/mcp')}</code></div>
            <label className="flex items-center justify-between gap-3 pt-1 border-t border-white/10 cursor-pointer">
              <div>
                <div className="text-white font-medium">允许外部 AI 编写私有插件</div>
                <div className="text-[11px] text-[var(--text-faint)]">
                  开启后，授权的 AI 客户端可经你确认帮你创建或修改个人插件
                </div>
              </div>
              <input
                type="checkbox"
                checked={Boolean(mcpSettings?.allow_plugin_write ?? mcpInfo?.plugin_write_enabled)}
                disabled={Boolean(mcpSettings?.env_locked)}
                onChange={async (e) => {
                  try {
                    const next = await updateMcpSettings(e.target.checked);
                    pushToast(next.allow_plugin_write ? '已允许外部 AI 编写私有插件' : '已关闭外部 AI 编写插件', 'accent');
                    await Promise.all([refetchMcpSettings(), refetchMcpInfo()]);
                  } catch (err) {
                    pushToast(err instanceof Error ? err.message : '保存设置失败', 'danger');
                  }
                }}
                className="w-4 h-4 accent-[var(--accent)] shrink-0"
              />
            </label>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
            <input
              value={tokName}
              onChange={(e) => setTokName(e.target.value)}
              placeholder="令牌备注名"
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <select
              value={tokScope}
              onChange={(e) => setTokScope(e.target.value as typeof tokScope)}
              className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            >
              <option value="userscript" className="bg-[#161215]">油猴伴侣（浏览器采集）</option>
              <option value="mcp:read" className="bg-[#161215]">AI 只读访问</option>
              <option value="mcp:curate" className="bg-[#161215]">AI 片单与订阅管理</option>
              <option value="mcp:admin" className="bg-[#161215]">AI 完全管理（可写插件）</option>
            </select>
            <PrimaryCta
              size="sm"
              onClick={async () => {
                const res = await createScopedToken(tokName.trim() || 'AVera Token', tokScope);
                setMintedToken(res.token);
                setTokenCopied(false);
                pushToast('令牌已签发，请立即复制保存', 'accent');
              }}
            >
              <KeyRound className="w-3.5 h-3.5" /> 签发令牌
            </PrimaryCta>
          </div>
          {mintedToken ? (
            <div className="p-3 rounded-xl bg-[var(--soft)] border border-[rgba(var(--ink-rgb),0.45)] flex items-center justify-between gap-2 text-xs">
              <code className="text-[var(--ink)] break-all select-all">{mintedToken}</code>
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  const ok = await copyToClipboard(mintedToken);
                  if (ok) {
                    setTokenCopied(true);
                    pushToast('令牌已复制到剪贴板（页面刷新后不再显示）', 'accent');
                    window.setTimeout(() => setTokenCopied(false), 2500);
                  } else {
                    pushToast('浏览器限制自动复制，请直接双击上方令牌按 Ctrl+C 复制', 'info');
                  }
                }}
              >
                {tokenCopied ? <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" /> : <ClipboardCopy className="w-3.5 h-3.5" />}
                {tokenCopied ? '已复制' : '复制'}
              </GlassCapsule>
            </div>
          ) : null}
        </div>

        <div className="glass-card p-6 space-y-4">
          <SectionHeader
            title="已登录设备"
            badge={`${sessions.length} 台`}
            subtitle="可随时让任意设备退出登录"
            action={
              <GlassCapsule size="sm" onClick={() => void refetchSessions()}>
                <RefreshCw className="w-3.5 h-3.5" />
              </GlassCapsule>
            }
          />
          <div className="space-y-2 max-h-64 overflow-y-auto">
            {sessions.map((s) => {
              const refKey = s.session_ref || s.session_id || '';
              return (
                <div key={refKey} className="px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2 text-xs">
                  <div className="min-w-0">
                    <div className="font-semibold text-white truncate">
                      {s.device_name} <span className="text-[10px] text-[var(--ink)]">({s.device_type})</span>
                    </div>
                    <div className="text-[11px] text-[var(--text-faint)]">
                      {s.display_name || s.username} · {s.ip} · {s.created_at?.slice(0, 16)}
                    </div>
                  </div>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      if (!refKey) return;
                      await revokeAuthSession(refKey);
                      pushToast(`已让设备退出登录：${s.device_name}`, 'accent');
                      await refetchSessions();
                    }}
                  >
                    <Trash2 className="w-3 h-3" /> 退出登录
                  </GlassCapsule>
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};

/* =========================================================================
 * 分池 LLM 预算与账本 + 多 Profile + 批量补译
 * ========================================================================= */
const DEFAULT_SLOTS: NonNullable<V1LlmConfigState['task_slots']> = [
  { key: 'search', label: '语义搜片' },
  { key: 'translate', label: '翻译与字幕精译' },
  { key: 'plot_split', label: '剧情拆解' },
  { key: 'story', label: '视觉轻小说写文' },
  { key: 'creator_norm', label: '创作者归类清洗' },
  { key: 'vision', label: '剧照视觉理解' },
];

const profileField = 'mt-1 w-full min-w-0 px-3 py-2 rounded-xl bg-[var(--bg-raised)] border border-[var(--stroke-hi)] text-[var(--text-primary)] focus:outline-none focus:border-[var(--ink)]';
const emptyDraft = { name: '', base_url: '', model: '', api_key: '', supports_vision: false };

function isLocalModel(address: string) {
  try {
    const url = new URL(address);
    return ['localhost', '127.0.0.1', '[::1]', 'ollama', 'host.docker.internal'].includes(url.hostname) || url.port === '11434';
  } catch {
    return false;
  }
}

// Only send editable fields. The server retains each stored key by stable profile id.
function profileFields({ has_api_key, api_key_masked, ...fields }: V1LlmProfileItem) {
  return fields;
}

export function LlmProfilePool({
  cfg,
  presets,
  hideAddForm = false,
  onEditProfile,
  onAddNew,
}: {
  cfg: V1LlmConfigState;
  presets: ReturnType<typeof mergeLlmPresets>;
  hideAddForm?: boolean;
  onEditProfile?: (p: V1LlmProfileItem) => void;
  onAddNew?: () => void;
}) {
  const { pushToast } = useApp();
  const qc = useQueryClient();
  const profiles = cfg.profiles ?? [];
  const slots = cfg.task_slots?.length ? cfg.task_slots : DEFAULT_SLOTS;
  const defaultId = cfg.default_profile_id || '';
  const [routeEdits, setRouteEdits] = useState<Record<string, string>>({});
  const routes = { ...cfg.task_routes, ...routeEdits };
  const [expanded, setExpanded] = useState(() => Object.values(cfg.task_routes ?? {}).some(Boolean));
  const [editingId, setEditingId] = useState('');
  const editing = profiles.find((p) => p.id === editingId);
  const [draft, setDraft] = useState(emptyDraft);
  const [presetId, setPresetId] = useState('');
  const [customModel, setCustomModel] = useState(false);
  const [busy, setBusy] = useState(false);
  const [tests, setTests] = useState<Record<string, string>>({});
  const [draftResult, setDraftResult] = useState('');
  const draftPreset = useMemo(() => presets.find((p) => p.id === presetId) || null, [presets, presetId]);
  const useDraftModelSelect = Boolean(draftPreset && draftPreset.models.length > 0 && !customModel);

  const edit = (p?: V1LlmProfileItem) => {
    setEditingId(p?.id || '');
    const pid = p ? detectLlmPresetId(p.base_url, presets) : '';
    const matched = presets.find((x) => x.id === pid);
    setPresetId(pid);
    setCustomModel(Boolean(p?.model && matched && matched.models.length > 0 && !matched.models.includes(p.model)));
    setDraft(p ? { name: p.name, base_url: p.base_url, model: p.model, supports_vision: !!p.supports_vision, api_key: '' } : emptyDraft);
    setDraftResult('');
  };

  const changeDraft = (fields: Partial<typeof emptyDraft>) => {
    setDraft({ ...draft, ...fields });
    setDraftResult('');
  };

  const save = async (patch: Record<string, unknown>, message: string) => {
    setBusy(true);
    try {
      const result = await saveV1LlmConfig(patch);
      qc.setQueryData<V1LlmConfigResponse>(['v1-llm-cfg'], (prev) => prev && ({ ...prev, config: result.config }));
      pushToast(message, 'accent');
      return true;
    } catch {
      pushToast('未能保存，请检查连接和管理权限后重试。', 'danger');
      return false;
    } finally {
      setBusy(false);
    }
  };

  const draftFields = () => {
    const preset = presets.find((p) => p.id === presetId);
    const key = draft.api_key.trim();
    return {
      ...(preset && preset.id !== 'custom' && (!editing || presetId !== detectLlmPresetId(editing.base_url, presets)) ? {
        price_in_per_m: preset.priceInPerM, price_out_per_m: preset.priceOutPerM, disable_thinking: preset.disableThinking,
      } : {}),
      name: draft.name.trim(), model: draft.model.trim(), base_url: draft.base_url.trim(),
      supports_vision: draft.supports_vision, ...(key ? { api_key: key } : {}),
    };
  };

  const saveProfile = async () => {
    const fields = draftFields();
    if (!fields.name || !fields.model || !/^https?:\/\/[^/\s]+/i.test(fields.base_url)) {
      pushToast('请填写方案名、完整的服务地址和模型名。', 'danger');
      return;
    }
    if (profiles.some((p) => p.name === fields.name && p.id !== editingId)) {
      pushToast('这个名字已在使用，点对应方案的「编辑」即可更新。', 'danger');
      return;
    }
    const canReuse = editing?.has_api_key && editing.base_url.replace(/\/+$/, '') === fields.base_url.replace(/\/+$/, '');
    if (!fields.api_key && !canReuse && (editing?.has_api_key || !isLocalModel(fields.base_url))) {
      pushToast('请为这个服务地址填写新密钥。使用免密服务时，请另建方案。', 'danger');
      return;
    }
    const id = editingId || `model-${crypto.getRandomValues(new Uint32Array(3)).join('-')}`;
    const next = profiles.map(profileFields);
    if (editing) {
      const i = profiles.indexOf(editing);
      next[i] = { ...next[i], ...fields };
    } else {
      next.push({ id, ...fields });
    }
    if (await save({ profiles: next }, '方案已保存')) {
      setTests({ ...tests, [id]: '' });
      edit();
    }
  };

  const test = async (profile?: V1LlmProfileItem) => {
    const report = (msg: string) => profile ? setTests((prev) => ({ ...prev, [profile.id]: msg })) : setDraftResult(msg);
    setBusy(true);
    report('正在测试…');
    try {
      const r = await testV1LlmProfile(profile ? { profile_id: profile.id }
        : { profile_id: editingId || undefined, draft: draftFields() });
      report(r.ok ? `✓ ${Math.round(r.latency_ms)}ms` : r.error || '未能连通，请检查地址和密钥。');
    } catch {
      report('测试未完成，请检查连接和管理权限。');
    } finally {
      setBusy(false);
    }
  };

  const remove = async (p: V1LlmProfileItem) => {
    if (!window.confirm(`删除「${p.name}」？使用它的功能将恢复跟随全局默认。`)) return;
    const without = (map: Record<string, string>) => Object.fromEntries(Object.entries(map).filter(([, id]) => id !== p.id));
    const ok = await save({
      profiles: profiles.filter((item) => item.id !== p.id).map(profileFields),
      default_profile_id: defaultId === p.id ? '' : defaultId,
      task_routes: without(cfg.task_routes ?? {}),
    }, '已删除方案');
    if (ok) {
      setRouteEdits(without(routeEdits));
      if (editingId === p.id) edit();
    }
  };

  return (
    <fieldset disabled={busy} className="glass-card min-w-0 space-y-4 p-5 text-xs">
      <SectionHeader
        title="多模型方案与按功能路由"
        subtitle="在上方表单点「加入方案池」即可沉淀多个模型，再按需为不同 AI 功能单独指定。"
        action={
          hideAddForm && onAddNew ? (
            <GlassCapsule size="sm" onClick={onAddNew}>+ 添加新方案</GlassCapsule>
          ) : undefined
        }
      />
      {profiles.length === 0 ? (
        <div className="text-[var(--text-dim)]">
          暂无多模型方案（当前所有功能统一使用上方全局默认模型）。点击「+ 添加新方案」即可保存如 Gemini / DeepSeek 等多套配置。
        </div>
      ) : null}
      {profiles.map((p) => (
        <div key={p.id} className="flex flex-wrap items-center gap-2 border-b border-[var(--stroke)] pb-3">
          <div className="min-w-0 flex-1 basis-44">
            <div className="flex flex-wrap items-center gap-2">
              <strong className="break-all">{p.name || p.model}</strong>
              {p.id === defaultId && <span className="rounded-full px-2 py-0.5 bg-[var(--accent)] text-[var(--on-accent)]">默认</span>}
              {p.supports_vision && <span className="text-[var(--ink)]">可看图</span>}
            </div>
            <div className="mt-1 text-[var(--text-dim)] break-all">
              {p.model} · {p.has_api_key ? '已存密钥' : isLocalModel(p.base_url) ? '本地免密' : '待填密钥'}
            </div>
            {tests[p.id] && <div role="status" className="mt-1 text-[var(--ink)]">{tests[p.id]}</div>}
          </div>
          <div className="flex flex-wrap gap-1.5">
            <GlassCapsule size="sm" onClick={() => void test(p)}>测通</GlassCapsule>
            <GlassCapsule size="sm" onClick={() => (onEditProfile ? onEditProfile(p) : edit(p))}>编辑</GlassCapsule>
            <GlassCapsule size="sm" onClick={() => void save({ default_profile_id: p.id === defaultId ? '' : p.id }, '已更新默认模型')}>
              {p.id === defaultId ? '取消默认' : '设为默认'}
            </GlassCapsule>
            <GlassCapsule size="sm" className="text-[var(--danger)]" onClick={() => void remove(p)}>删除</GlassCapsule>
          </div>
        </div>
      ))}

      {!hideAddForm ? (
      <div className="space-y-3">
        <div className="font-semibold">{editing ? `编辑「${editing.name}」` : '添加方案'}</div>
        <div className="grid gap-3 sm:grid-cols-2 text-[var(--text-dim)]">
          <label>方案名
            <input className={profileField} value={draft.name} placeholder="例如：本地翻译"
              onChange={(e) => changeDraft({ name: e.target.value })} />
          </label>
          <label>服务商预设
            <select className={profileField} value={presetId} onChange={(e) => {
              const preset = presets.find((p) => p.id === e.target.value);
              setPresetId(e.target.value);
              setCustomModel(false);
              if (preset && preset.id !== 'custom') {
                changeDraft({ base_url: preset.baseUrl, model: preset.defaultModel, api_key: '' });
              }
            }}>
              <option value="">选择后自动填写地址和模型</option>
              {presets.map((p) => <option key={p.id} value={p.id}>{p.shortName}</option>)}
            </select>
          </label>
          <label>服务地址（Base URL）
            <input className={profileField} type="url" value={draft.base_url}
              onChange={(e) => {
                setPresetId(detectLlmPresetId(e.target.value, presets));
                changeDraft({ base_url: e.target.value, api_key: '' });
              }} />
          </label>
          <label>
            <span className="flex items-center justify-between">
              <span>模型名</span>
              {draftPreset && draftPreset.models.length > 0 ? (
                <button
                  type="button"
                  onClick={() => setCustomModel((v) => !v)}
                  className="text-[11px] text-[var(--ink)] hover:underline cursor-pointer"
                >
                  {customModel ? '切回推荐列表' : '手动输入'}
                </button>
              ) : null}
            </span>
            {useDraftModelSelect && draftPreset ? (
              <select
                className={profileField}
                value={draftPreset.models.includes(draft.model) ? draft.model : draftPreset.defaultModel}
                onChange={(e) => {
                  if (e.target.value === '__custom__') {
                    setCustomModel(true);
                    return;
                  }
                  changeDraft({ model: e.target.value });
                }}
              >
                {draftPreset.models.map((m) => (
                  <option key={m} value={m} className="bg-[#161215] text-white">
                    {m}{m === draftPreset.defaultModel ? '（推荐）' : ''}
                  </option>
                ))}
                <option value="__custom__" className="bg-[#161215] text-white/75">自定义其他模型…</option>
              </select>
            ) : (
              <input className={profileField} value={draft.model} onChange={(e) => changeDraft({ model: e.target.value })} />
            )}
          </label>
          <label>API Key
            <input type="password" autoComplete="new-password" className={profileField} value={draft.api_key}
              placeholder={editing?.has_api_key ? '地址不变时留空沿用已存密钥' : '本地免密服务可留空'}
              onChange={(e) => changeDraft({ api_key: e.target.value })} />
          </label>
          <label className="flex items-center gap-2 sm:mt-4">
            <input type="checkbox" className="accent-[var(--accent)]" checked={draft.supports_vision}
              onChange={(e) => changeDraft({ supports_vision: e.target.checked })} /> 支持视觉看图
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <PrimaryCta size="sm" onClick={() => void saveProfile()}>保存方案</PrimaryCta>
          <GlassCapsule size="sm" onClick={() => void test()}>测试连通</GlassCapsule>
          {editing && <GlassCapsule size="sm" onClick={() => edit()}>取消编辑</GlassCapsule>}
          <span role="status" className="text-[var(--ink)]">{draftResult}</span>
        </div>
      </div>
      ) : null}

      <div className="border-t border-[var(--stroke)] pt-4">
        <GlassCapsule active={expanded} aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          高级设置：按功能独立指派模型 {expanded ? '▴' : '▾'}
        </GlassCapsule>
        {expanded && (
          <div className="mt-4 space-y-4">
            {!profiles.length && <p className="text-[var(--text-dim)]">先添加方案，再为各项功能选择模型。</p>}
            <div className="grid sm:grid-cols-2 gap-3">
              {slots.map((slot) => (
                <label key={slot.key} className="min-w-0">{slot.label}
                  <select className={profileField} value={routes[slot.key] || ''}
                    onChange={(e) => setRouteEdits({ ...routeEdits, [slot.key]: e.target.value })}>
                    <option value="">{slot.key === 'story_plan' ? '跟随小说正文' : '跟随全局默认'}</option>
                    {profiles.map((p) => <option key={p.id} value={p.id}>{p.name} · {p.model}</option>)}
                  </select>
                  {slot.key === 'story_plan' && (
                    <span className="block mt-1 text-[var(--text-dim)]">
                      一套模型就能写完整本。单独指定后，会将影片资料、分场梗概与部分对白交给该模型拟大纲，调用次数不变。
                    </span>
                  )}
                  {slot.hint && <span className="block mt-1 text-[var(--text-dim)]">{slot.hint}</span>}
                </label>
              ))}
            </div>
            <PrimaryCta size="sm" onClick={async () => {
              const task_routes = Object.fromEntries(Object.entries(routes).filter(([, id]) => profiles.some((p) => p.id === id)));
              if (await save({ task_routes, default_profile_id: defaultId }, '已保存各功能的模型选择')) setRouteEdits({});
            }}>保存功能路由</PrimaryCta>
          </div>
        )}
      </div>
    </fieldset>
  );
}

export const LlmDualPoolPanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: cfgResp, refetch: refetchCfg } = useQuery({ queryKey: ['v1-llm-cfg'], queryFn: fetchV1LlmConfig });
  const { data: usage, refetch: refetchUsage } = useQuery({ queryKey: ['v1-llm-usage'], queryFn: fetchV1LlmUsage });
  const { data: transPlan, refetch: refetchTrans } = useQuery({ queryKey: ['v1-trans-plan'], queryFn: () => fetchTranslatePlan() });

  const cfg = cfgResp?.config;
  const presets = useMemo(() => mergeLlmPresets(cfgResp?.presets), [cfgResp?.presets]);

  const [presetId, setPresetId] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [lightLimit, setLightLimit] = useState('150000');
  const [backfillLimit, setBackfillLimit] = useState('300000');
  const [backfillItems, setBackfillItems] = useState('30');
  const [testMsg, setTestMsg] = useState('');

  useEffect(() => {
    if (cfg) {
      const nextUrl = String(cfg.base_url || '');
      setBaseUrl(nextUrl);
      setModel(String(cfg.model || ''));
      setPresetId(detectLlmPresetId(nextUrl, presets));
      setLightLimit(String(cfg.daily_light_token_limit ?? 150000));
      setBackfillLimit(String(cfg.daily_backfill_token_limit ?? 300000));
      setBackfillItems(String(cfg.daily_backfill_item_limit ?? 30));
    }
  }, [cfg?.base_url, cfg?.model, cfg?.daily_light_token_limit, cfg?.daily_backfill_token_limit, cfg?.daily_backfill_item_limit, presets]);

  const activePreset = useMemo(() => presets.find((p) => p.id === presetId) || null, [presets, presetId]);
  const lightPool = (usage?.today_light_pool || {}) as Record<string, number>;
  const backPool = (usage?.today_backfill_pool || {}) as Record<string, number>;
  const paused = Boolean(usage?.paused);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 md:grid-cols-4 gap-3.5">
        <div className="glass-card p-4">
          <div className="text-xs text-[var(--text-dim)]">今日轻交互池（搜索/即时）</div>
          <div className="text-xl font-bold text-white mt-1 tabular-nums">{(lightPool.tokens ?? 0).toLocaleString()} tok</div>
          <div className="text-[11px] text-[var(--ink)]">费用 ¥{(lightPool.cost ?? 0).toFixed(4)}</div>
        </div>
        <div className="glass-card p-4">
          <div className="text-xs text-[var(--text-dim)]">今日后台回填池（拆解/补译）</div>
          <div className="text-xl font-bold text-white mt-1 tabular-nums">{(backPool.tokens ?? 0).toLocaleString()} tok</div>
          <div className="text-[11px] text-[var(--ink)]">影片 {backPool.films ?? 0} 部 · ¥{(backPool.cost ?? 0).toFixed(4)}</div>
        </div>
        <div className="glass-card p-4">
          <div className="text-xs text-[var(--text-dim)]">待补译影片候选</div>
          <div className="text-xl font-bold text-white mt-1 tabular-nums">{String(transPlan?.total ?? 0)} 部</div>
          <div className="text-[11px] text-[var(--text-dim)]">已复刻旧翻译缓存零重复扣费</div>
        </div>
        <div className="glass-card p-4 flex flex-col justify-between">
          <div className="text-xs text-[var(--text-dim)]">7 道保险丝与熔断状态</div>
          <div className="flex flex-wrap gap-1.5 mt-2">
            <GlassCapsule
              size="sm"
              active={paused}
              onClick={async () => {
                await toggleV1LlmPause(!paused);
                pushToast(paused ? '已恢复 LLM 调用' : '已全局暂停 LLM', 'accent');
                await refetchUsage();
              }}
            >
              {paused ? <PlayCircle className="w-3.5 h-3.5" /> : <PauseCircle className="w-3.5 h-3.5" />}
              {paused ? '恢复' : '暂停'}
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              onClick={async () => {
                await resetV1LlmBreaker();
                pushToast('已复位 LLM 熔断器', 'accent');
                await refetchUsage();
              }}
            >
              复位熔断
            </GlassCapsule>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="glass-card p-6 space-y-4 text-xs">
          <SectionHeader title="全局默认模型与每日预算" subtitle="选择服务商即可填入地址和模型，已存密钥不会显示。" />
          <div>
            <label className="block text-[var(--text-dim)] mb-1">AI 服务商预设</label>
            <select
              value={presetId}
              onChange={(e) => {
                const nextId = e.target.value;
                setPresetId(nextId);
                const chosen = presets.find((p) => p.id === nextId);
                if (chosen && chosen.id !== 'custom') {
                  setBaseUrl(chosen.baseUrl);
                  setModel(chosen.defaultModel || chosen.models[0] || '');
                }
              }}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke-hi)] text-white cursor-pointer"
            >
              <option value="" className="bg-[#161215] text-white/70">选择常用服务商自动填入默认项…</option>
              {presets.map((p) => (
                <option key={p.id} value={p.id} className="bg-[#161215] text-white">{p.name}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">OpenAI 兼容 Base URL</label>
            <input
              value={baseUrl}
              onChange={(e) => {
                setBaseUrl(e.target.value);
                setPresetId(detectLlmPresetId(e.target.value, presets));
              }}
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-[var(--text-dim)] mb-1">模型名称</label>
              <input value={model} onChange={(e) => setModel(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">API Key（{cfg?.has_api_key ? `已存 ${cfg.api_key_masked || ''}` : '留空保持已存密钥'}）</label>
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={activePreset?.keyPlaceholder || 'sk-...'}
                className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="block text-[var(--text-dim)] mb-1">日常搜索每日额度上限</label>
              <input type="number" value={lightLimit} onChange={(e) => setLightLimit(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">后台整理每日额度上限</label>
              <input type="number" value={backfillLimit} onChange={(e) => setBackfillLimit(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
            <div>
              <label className="block text-[var(--text-dim)] mb-1">日限去重片数</label>
              <input type="number" value={backfillItems} onChange={(e) => setBackfillItems(e.target.value)} className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <PrimaryCta
              size="sm"
              onClick={async () => {
                await saveV1LlmConfig({
                  base_url: baseUrl.trim(),
                  model: model.trim(),
                  ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
                  daily_light_token_limit: Number(lightLimit) || 150000,
                  daily_backfill_token_limit: Number(backfillLimit) || 300000,
                  daily_backfill_item_limit: Number(backfillItems) || 30,
                });
                setApiKey('');
                pushToast('LLM 分池配置已保存', 'accent');
                await refetchCfg();
              }}
            >
              <Cpu className="w-3.5 h-3.5" /> 保存配置
            </PrimaryCta>
            <GlassCapsule
              size="sm"
              onClick={async () => {
                setTestMsg('连通测试中…');
                try {
                  const r = await testV1LlmConfig({ base_url: baseUrl.trim(), model: model.trim(), ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}) });
                  setTestMsg(r.ok ? `连通成功 (${String(r.latency_ms ?? 0)}ms)` : `失败：${String(r.error || '检查 Key')}`);
                } catch (e) {
                  setTestMsg(e instanceof Error ? e.message : '测试失败');
                }
              }}
            >
              连通测试
            </GlassCapsule>
            <GlassCapsule
              size="sm"
              onClick={async () => {
                const r = await runTranslateBackfill(10, true);
                pushToast(
                `已提交批量补译${typeof (r as { translated?: number }).translated === 'number' ? `（完成 ${(r as { translated?: number }).translated} 部）` : ''}`,
                'accent',
              );
                await refetchTrans();
              }}
            >
              <Sparkles className="w-3.5 h-3.5" /> 补译 10 部
            </GlassCapsule>
          </div>
          {testMsg ? <div className="text-[var(--ink)]">{testMsg}</div> : null}
        </div>

        {cfg && <LlmProfilePool cfg={cfg} presets={presets} />}
      </div>
    </div>
  );
};

/* =========================================================================
 * 冷热存储治理 + SQLite 在线热备 + 11 类用户资产导出/导入与非破坏回滚
 * ========================================================================= */
export const BackupAndStoragePanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: storage, refetch: refetchStorage } = useQuery({ queryKey: ['v1-storage'], queryFn: fetchStorageReport });
  const { data: backups = [], refetch: refetchBackups } = useQuery({ queryKey: ['v1-backups'], queryFn: fetchBackupList });
  const { data: rbInfo, refetch: refetchRb } = useQuery({ queryKey: ['v1-rb-info'], queryFn: fetchBackupRollbackInfo });
  const { data: manifest } = useQuery({ queryKey: ['v1-update-manifest'], queryFn: fetchUpdateManifest });

  return (
    <div className="space-y-6">
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="存储与缓存清理"
          subtitle={`总占用 ${storage?.total_mb?.toFixed(1) ?? 0} MB · 清理缓存绝不影响影片原文件与个人记录`}
        />
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {(storage?.blocks || []).map((b) => (
            <div key={b.key} className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex flex-col justify-between gap-3">
              <div>
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-white">{b.label}</span>
                  <span className="text-xs font-bold text-[var(--ink)] tabular-nums">{(b.used_mb || 0).toFixed(1)} MB</span>
                </div>
                {b.desc ? <p className="text-[11px] text-[var(--text-dim)] mt-1">{b.desc}</p> : null}
              </div>
              {b.cleanable ? (
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    const r = await cleanStorageBlock(b.key, 0);
                    pushToast(`已清理「${b.label}」，释放 ${(r.freed_mb ?? 0).toFixed(1)} MB`, 'accent');
                    await refetchStorage();
                  }}
                >
                  <Trash2 className="w-3.5 h-3.5" /> 清理缓存
                </GlassCapsule>
              ) : null}
            </div>
          ))}
        </div>
      </div>

      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="数据备份与恢复"
          badge={`${backups.length} 份备份`}
          subtitle="备份你的收藏、观看进度、评分、片单、字幕与自改信息"
        />
        <div className="flex flex-wrap items-center gap-2.5">
          <PrimaryCta
            size="sm"
            onClick={async () => {
              await triggerHotBackup();
              pushToast('备份已创建', 'accent');
              await refetchBackups();
              await refetchRb();
            }}
          >
            <HardDrive className="w-3.5 h-3.5" /> 立即备份
          </PrimaryCta>
          <GlassCapsule
            size="sm"
            onClick={async () => {
              const data = await exportV1Backup();
              const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
              const url = URL.createObjectURL(blob);
              const a = document.createElement('a');
              a.href = url;
              a.download = `avera-backup-${new Date().toISOString().slice(0, 10)}.json`;
              a.click();
              URL.revokeObjectURL(url);
              pushToast('备份文件已导出', 'accent');
            }}
          >
            <Download className="w-3.5 h-3.5" /> 导出备份文件
          </GlassCapsule>
          <label className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium glass-capsule cursor-pointer">
            <Upload className="w-3.5 h-3.5" /> 导入备份
            <input
              type="file"
              accept="application/json"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                const reader = new FileReader();
                reader.onload = async () => {
                  try {
                    const parsed = JSON.parse(String(reader.result || '{}')) as Record<string, unknown>;
                    await importV1Backup({ ...parsed, mode: 'merge', dry_run: false });
                    pushToast('备份已合并导入', 'accent');
                    await refetchRb();
                  } catch (err) {
                    pushToast(err instanceof Error ? err.message : '导入失败', 'danger');
                  }
                };
                reader.readAsText(file);
              }}
            />
          </label>
          {rbInfo?.available ? (
            <GlassCapsule
              size="sm"
              onClick={async () => {
                if (!window.confirm('确认恢复到上次导入前的自动保护备份？')) return;
                await executeBackupRollback();
                pushToast('已恢复到导入前的状态', 'accent');
                await refetchRb();
              }}
            >
              <RotateCcw className="w-3.5 h-3.5" /> 撤销上次导入
            </GlassCapsule>
          ) : null}
        </div>

        {manifest ? (
          <div className="pt-3 border-t border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-dim)]">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-emerald-400" />
              <span>
                当前版本：<strong className="text-white">{String((manifest.server as Record<string, unknown>)?.version || '-')}</strong>
              </span>
            </div>
            <span className="inline-flex items-center gap-1 text-[var(--ink)]">
              <CheckCircle2 className="w-3.5 h-3.5" /> 运行正常
            </span>
          </div>
        ) : null}
      </div>
    </div>
  );
};
