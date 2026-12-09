import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  CheckCircle2,
  FolderSync,
  Globe,
  HardDrive,
  Inbox,
  Plus,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Trash2,
  Wrench,
} from 'lucide-react';
import {
  createAffixRule,
  createPathMapping,
  createV1Library,
  deleteAffixRule,
  deletePathMapping,
  executeOrganizer,
  fetchAffixRules,
  fetchOrganizerLedger,
  fetchOrganizerPolicies,
  fetchPathMappings,
  fetchProxies,
  fetchQualityRedundant,
  fetchRecycleBin,
  fetchScraperSourcesHealth,
  fetchTriageInbox,
  fetchV1Libraries,
  fixTriageItem,
  markTriageNonStandard,
  previewOrganizer,
  recycleRedundantSource,
  resetScraperSource,
  restoreRecycledFile,
  rollbackOrganizerBatch,
  runManualScrape,
  saveOrganizerPolicy,
  saveProxies,
  scanV1Library,
  testProxyChannel,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { EmptyGlassState, GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

export const LibrariesAndNetworkPanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: libs = [], refetch: refetchLibs } = useQuery({ queryKey: ['v1-libs'], queryFn: fetchV1Libraries });
  const { data: mappings = [], refetch: refetchMap } = useQuery({ queryKey: ['v1-path-maps'], queryFn: fetchPathMappings });
  const { data: proxies, refetch: refetchProxies } = useQuery({ queryKey: ['v1-proxies'], queryFn: fetchProxies });

  const [libKey, setLibKey] = useState('');
  const [libName, setLibName] = useState('');
  const [libProvider, setLibProvider] = useState('local');
  const [libRoot, setLibRoot] = useState('');
  const [libCloud, setLibCloud] = useState(false);

  const [mapName, setMapName] = useState('');
  const [mapSrc, setMapSrc] = useState('');
  const [mapDst, setMapDst] = useState('');
  const [mapSmb, setMapSmb] = useState('');

  const [scraperProxy, setScraperProxy] = useState('');
  const [aiProxy, setAiProxy] = useState('');
  const [bypassHosts, setBypassHosts] = useState('');
  const [proxyTestMsg, setProxyTestMsg] = useState('');

  useEffect(() => {
    if (proxies) {
      setScraperProxy(proxies.scraper_proxy || '');
      setAiProxy(proxies.ai_proxy || '');
      setBypassHosts((proxies.local_bypass_hosts || []).join(', '));
    }
  }, [proxies]);

  return (
    <div className="space-y-6">
      {/* 多源媒体库接入 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="全源片库管理（本地只读 / 网盘 .strm / Emby / Jellyfin）"
          subtitle="默认以 :ro 内核只读方式保护原片；网盘库自动启用零风控防探针模式"
        />
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {libs.map((l) => (
            <div key={l.library_key} className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-bold text-white truncate">{l.name}</span>
                  <span className="px-2 py-0.5 rounded-full text-[10px] bg-[var(--soft)] text-[var(--ink)]">{l.provider}</span>
                  {l.is_cloud_mount ? (
                    <span className="px-2 py-0.5 rounded-full text-[10px] bg-sky-500/20 text-sky-300">网盘防风控</span>
                  ) : null}
                </div>
                <div className="text-[11px] text-[var(--text-faint)] truncate mt-0.5">{l.root_path}</div>
              </div>
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  try {
                    const r = await scanV1Library(l.library_key);
                    pushToast(`扫描「${l.name}」完成：${JSON.stringify(r).slice(0, 80)}`, 'accent');
                    await refetchLibs();
                  } catch (e) {
                    pushToast(e instanceof Error ? e.message : '扫描失败', 'danger');
                  }
                }}
              >
                <RefreshCw className="w-3.5 h-3.5" /> 扫描
              </GlassCapsule>
            </div>
          ))}
        </div>

        <div className="pt-3 border-t border-[var(--stroke)] grid grid-cols-1 md:grid-cols-5 gap-2.5 text-xs">
          <select
            value={libProvider}
            onChange={(e) => setLibProvider(e.target.value)}
            className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
          >
            <option value="local" className="bg-[#161215]">本地目录</option>
            <option value="strm" className="bg-[#161215]">网盘 .strm</option>
            <option value="emby" className="bg-[#161215]">Emby 桥接</option>
            <option value="jellyfin" className="bg-[#161215]">Jellyfin 桥接</option>
          </select>
          <input
            value={libKey}
            onChange={(e) => setLibKey(e.target.value)}
            placeholder="唯一键（如 local_4k）"
            className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
          />
          <input
            value={libName}
            onChange={(e) => setLibName(e.target.value)}
            placeholder="显示名称"
            className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
          />
          <input
            value={libRoot}
            onChange={(e) => setLibRoot(e.target.value)}
            placeholder="路径或地址（/media）"
            className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
          />
          <PrimaryCta
            size="sm"
            disabled={!libKey.trim() || !libName.trim() || !libRoot.trim()}
            onClick={async () => {
              try {
                await createV1Library({
                  library_key: libKey.trim(),
                  name: libName.trim(),
                  provider: libProvider,
                  root_path: libRoot.trim(),
                  read_only: true,
                  is_cloud_mount: libCloud || libProvider === 'strm',
                });
                setLibKey('');
                setLibName('');
                setLibRoot('');
                pushToast('媒体库已接入', 'accent');
                await refetchLibs();
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '接入失败', 'danger');
              }
            }}
          >
            <Plus className="w-3.5 h-3.5" /> 接入片库
          </PrimaryCta>
        </div>
        <label className="inline-flex items-center gap-2 text-xs text-[var(--text-dim)] cursor-pointer">
          <input type="checkbox" checked={libCloud} onChange={(e) => setLibCloud(e.target.checked)} className="accent-[var(--accent)]" />
          标记为网盘挂载（CloudDrive2 / Rclone / 115：开启 4MiB 块缓存与防风控模式）
        </label>
      </div>

      {/* 桌面端局域网 SMB 直通路径映射 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="桌面端 SMB 局域网直通路径映射"
          subtitle="将容器/NAS 路径映射为 Windows/macOS 本地盘符或 \\\\NAS\\Share，桌面端 libmpv 零中转直接硬解"
        />
        <div className="space-y-2">
          {mappings.map((m) => (
            <div key={m.id} className="px-4 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-3 text-xs">
              <div className="min-w-0 truncate">
                <span className="font-bold text-white">{m.name}</span>
                <span className="text-[var(--text-faint)] mx-2">{m.source_prefix} → {m.target_prefix}</span>
                {m.desktop_smb_prefix ? (
                  <span className="px-2 py-0.5 rounded bg-[var(--soft)] text-[var(--ink)]">SMB: {m.desktop_smb_prefix}</span>
                ) : null}
              </div>
              <button
                type="button"
                onClick={async () => {
                  await deletePathMapping(m.id);
                  await refetchMap();
                }}
                className="p-1 text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          ))}
        </div>
        <div className="grid grid-cols-1 md:grid-cols-5 gap-2 text-xs">
          <input value={mapName} onChange={(e) => setMapName(e.target.value)} placeholder="规则名" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          <input value={mapSrc} onChange={(e) => setMapSrc(e.target.value)} placeholder="源前缀 (/media)" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          <input value={mapDst} onChange={(e) => setMapDst(e.target.value)} placeholder="服务端前缀" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          <input value={mapSmb} onChange={(e) => setMapSmb(e.target.value)} placeholder="桌面 SMB (Z:\\Media)" className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          <PrimaryCta
            size="sm"
            disabled={!mapName.trim() || !mapSrc.trim()}
            onClick={async () => {
              await createPathMapping({
                name: mapName.trim(),
                source_prefix: mapSrc.trim(),
                target_prefix: mapDst.trim() || mapSrc.trim(),
                desktop_smb_prefix: mapSmb.trim(),
                priority: 100,
              });
              setMapName('');
              setMapSrc('');
              setMapDst('');
              setMapSmb('');
              pushToast('路径映射已保存', 'accent');
              await refetchMap();
            }}
          >
            添加映射
          </PrimaryCta>
        </div>
      </div>

      {/* 四通道网络代理分流 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="四通道智能网络代理"
          subtitle="局域网强制直连、刮削代理、站点专属代理与 AI 通道严格隔离，互不串线"
        />
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
          <div>
            <label className="block text-[var(--text-dim)] mb-1">刮削通道代理（HTTP / SOCKS5）</label>
            <input value={scraperProxy} onChange={(e) => setScraperProxy(e.target.value)} placeholder="http://127.0.0.1:7890" className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">AI / LLM 专用通道代理</label>
            <input value={aiProxy} onChange={(e) => setAiProxy(e.target.value)} placeholder="留空直连" className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          </div>
          <div>
            <label className="block text-[var(--text-dim)] mb-1">局域网直连白名单（逗号分隔）</label>
            <input value={bypassHosts} onChange={(e) => setBypassHosts(e.target.value)} placeholder="127.0.0.1, localhost, 192.168.*" className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white" />
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <PrimaryCta
            size="sm"
            onClick={async () => {
              await saveProxies({
                scraper_proxy: scraperProxy.trim(),
                ai_proxy: aiProxy.trim(),
                local_bypass_hosts: bypassHosts.split(',').map((s) => s.trim()).filter(Boolean),
              });
              pushToast('四通道代理配置已保存（敏感凭据掩码保护）', 'accent');
              await refetchProxies();
            }}
          >
            <Globe className="w-3.5 h-3.5" /> 保存代理配置
          </PrimaryCta>
          <GlassCapsule
            size="sm"
            onClick={async () => {
              setProxyTestMsg('测通中…');
              try {
                const r = await testProxyChannel('scraper', 'https://www.google.com/generate_204');
                setProxyTestMsg(`状态：${r.ok ? '连通' : '异常'} · ${String(r.latency_ms ?? '-')}ms`);
              } catch (e) {
                setProxyTestMsg(e instanceof Error ? e.message : '测试失败');
              }
            }}
          >
            测试刮削通道连通性
          </GlassCapsule>
          {proxyTestMsg ? <span className="text-xs text-[var(--ink)]">{proxyTestMsg}</span> : null}
        </div>
      </div>
    </div>
  );
};

export const ScraperTriagePanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: health, refetch: refetchHealth } = useQuery({ queryKey: ['v1-scraper-health'], queryFn: fetchScraperSourcesHealth });
  const { data: inbox, refetch: refetchInbox } = useQuery({ queryKey: ['v1-triage-inbox'], queryFn: () => fetchTriageInbox('open') });
  const { data: affixes = [], refetch: refetchAffix } = useQuery({ queryKey: ['v1-affixes'], queryFn: fetchAffixRules });

  const [manualNum, setManualNum] = useState('');
  const [scrapeRes, setScrapeRes] = useState('');
  const [fixDrafts, setFixDrafts] = useState<Record<number, string>>({});
  const [newAffix, setNewAffix] = useState('');

  const healthList = Object.entries((health?.health as Record<string, Record<string, unknown>>) || {});

  return (
    <div className="space-y-6">
      {/* 刮削异常分诊收件箱 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="刮削异常分诊收件箱"
          badge={`${inbox?.total ?? 0} 条待处理`}
          subtitle="无法自动提取番号或全源失败的文件自动归档至此；手动纠正同时自动学习前后缀规则"
        />
        {(inbox?.items || []).length === 0 ? (
          <EmptyGlassState
            icon={<CheckCircle2 className="w-6 h-6" />}
            title="异常分诊收件箱已清空"
            desc="当前所有入库影片均已成功匹配番号与元数据"
          />
        ) : (
          <div className="space-y-2.5">
            {(inbox?.items || []).map((it) => (
              <div key={it.id} className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] space-y-2.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-mono text-white truncate max-w-2xl">{it.file_path}</div>
                  <span className="px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-200">{it.reason || '待人工确认'}</span>
                </div>
                {it.fix_hint ? <div className="text-[var(--ink)]">建议：{it.fix_hint}</div> : null}
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    value={fixDrafts[it.id] ?? it.guessed_number ?? ''}
                    onChange={(e) => setFixDrafts((p) => ({ ...p, [it.id]: e.target.value }))}
                    placeholder="输入正确番号（如 SSIS-001）"
                    className="px-3 py-1.5 rounded-xl bg-white/[0.07] border border-[var(--stroke)] text-white w-52"
                  />
                  <PrimaryCta
                    size="sm"
                    onClick={async () => {
                      const num = (fixDrafts[it.id] ?? it.guessed_number ?? '').trim();
                      if (!num) return;
                      await fixTriageItem(it.id, num, true);
                      pushToast(`已纠正为 ${num} 并触发重刮 + 前后缀自学习`, 'accent');
                      await refetchInbox();
                    }}
                  >
                    <Inbox className="w-3.5 h-3.5" /> 纠偏并重刮
                  </PrimaryCta>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      const title = (fixDrafts[it.id] || it.file_path.split(/[\\/]/).pop() || '非标影片').trim();
                      await markTriageNonStandard(it.id, title);
                      pushToast('已归入非标/无番号独立轨道', 'info');
                      await refetchInbox();
                    }}
                  >
                    标为非标影片
                  </GlassCapsule>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 手动即时刮削 & 17 源健康熔断面板 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="glass-card p-6 space-y-4">
          <SectionHeader title="即时单号刮削验证" subtitle="基于三级规则包实测多源汇聚与人脸裁图" />
          <div className="flex gap-2 text-xs">
            <input
              value={manualNum}
              onChange={(e) => setManualNum(e.target.value)}
              placeholder="输入番号（如 SSIS-001）"
              className="flex-1 px-3.5 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
            <PrimaryCta
              size="sm"
              disabled={!manualNum.trim()}
              onClick={async () => {
                setScrapeRes('正在刮削中…');
                try {
                  const r = await runManualScrape({ number: manualNum.trim(), use_cache: true, persist: false });
                  setScrapeRes(JSON.stringify(r, null, 2).slice(0, 800));
                } catch (e) {
                  setScrapeRes(e instanceof Error ? e.message : '刮削失败');
                }
              }}
            >
              <Sparkles className="w-3.5 h-3.5" /> 试刮
            </PrimaryCta>
          </div>
          {scrapeRes ? (
            <pre className="p-3 rounded-xl bg-black/45 text-[11px] text-[var(--text-dim)] max-h-48 overflow-auto">
              {scrapeRes}
            </pre>
          ) : null}

          <div className="pt-3 border-t border-[var(--stroke)] space-y-2">
            <div className="text-xs font-semibold text-white">文件名清洗前后缀自学习规则 ({affixes.length})</div>
            <div className="flex gap-2 text-xs">
              <input
                value={newAffix}
                onChange={(e) => setNewAffix(e.target.value)}
                placeholder="新增剔除前缀/后缀（如 hhd800.com@）"
                className="flex-1 px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
              <GlassCapsule
                size="sm"
                onClick={async () => {
                  if (!newAffix.trim()) return;
                  await createAffixRule(newAffix.trim());
                  setNewAffix('');
                  await refetchAffix();
                }}
              >
                添加规则
              </GlassCapsule>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {affixes.map((a) => (
                <span key={a.id} className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/[0.06] text-[11px] text-white/90">
                  {a.pattern}
                  <button
                    type="button"
                    onClick={async () => {
                      await deleteAffixRule(a.id);
                      await refetchAffix();
                    }}
                    className="text-[var(--text-faint)] hover:text-[var(--danger)] cursor-pointer"
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          </div>
        </div>

        <div className="glass-card p-6 space-y-4">
          <SectionHeader
            title="刮削源健康与熔断器"
            badge={`规则包 v${String(health?.rule_pack_version || '1')}`}
            action={
              <GlassCapsule size="sm" onClick={() => void refetchHealth()}>
                <RefreshCw className="w-3.5 h-3.5" /> 刷新
              </GlassCapsule>
            }
          />
          <div className="space-y-2 max-h-80 overflow-y-auto">
            {healthList.length === 0 ? (
              <div className="text-xs text-[var(--text-dim)]">全部已配置刮削源均处于健康就绪状态。</div>
            ) : (
              healthList.map(([sid, st]) => (
                <div key={sid} className="px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2 text-xs">
                  <div>
                    <span className="font-semibold text-white">{sid}</span>
                    <span className="text-[11px] text-[var(--text-faint)] ml-2">
                      状态：{String(st.state || 'closed')} · 失败 {String(st.failures ?? 0)} 次
                    </span>
                  </div>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      await resetScraperSource(sid);
                      pushToast(`已复位刮削源 ${sid} 熔断器`, 'accent');
                      await refetchHealth();
                    }}
                  >
                    复位
                  </GlassCapsule>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export const QualityOrganizerPanel: React.FC = () => {
  const { pushToast } = useApp();
  const { data: redundant, refetch: refetchRed } = useQuery({ queryKey: ['v1-quality-red'], queryFn: fetchQualityRedundant });
  const { data: bin, refetch: refetchBin } = useQuery({ queryKey: ['v1-recycle-bin'], queryFn: fetchRecycleBin });
  const { data: libs = [] } = useQuery({ queryKey: ['v1-libs'], queryFn: fetchV1Libraries });
  const { data: policies = [], refetch: refetchPol } = useQuery({ queryKey: ['v1-org-policies'], queryFn: fetchOrganizerPolicies });
  const { data: ledger = [], refetch: refetchLedger } = useQuery({ queryKey: ['v1-org-ledger'], queryFn: fetchOrganizerLedger });

  const [orgLib, setOrgLib] = useState('');
  const [previewRes, setPreviewRes] = useState<Record<string, unknown> | null>(null);
  const [orgBusy, setOrgBusy] = useState(false);

  useEffect(() => {
    if (!orgLib && libs.length > 0) setOrgLib(libs[0].library_key);
  }, [libs, orgLib]);

  return (
    <div className="space-y-6">
      {/* 智能洗版与冗余副本清理 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="智能洗版与冗余副本治理"
          badge={`${redundant?.duplicate_groups ?? 0} 组 · 可释放 ${(redundant?.reclaimable_gb ?? 0).toFixed(2)} GB`}
          subtitle="仅移入同卷 .avera_recycle/ 安全回收站，绝不硬删；:ro 只读盘自动输出人话权限指引"
        />
        {(redundant?.groups || []).length === 0 ? (
          <EmptyGlassState icon={<HardDrive className="w-6 h-6" />} title="暂无待洗版冗余副本" desc="片库当前无重复低配版本需要清理" />
        ) : (
          <div className="space-y-3">
            {(redundant?.groups || []).map((g) => (
              <div key={g.canonical_key} className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-bold text-[var(--ink)]">{g.number || g.canonical_key}</span>
                  <span className="text-[var(--text-dim)] truncate ml-2">{g.title}</span>
                </div>
                {g.candidates.map((cand) => {
                  const sid = Number(cand.source_id || cand.id || 0);
                  return (
                    <div key={sid} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-black/30">
                      <span className="font-mono text-[11px] text-white/85 truncate max-w-xl">
                        {String(cand.file_path || '')}
                      </span>
                      <GlassCapsule
                        size="sm"
                        onClick={async () => {
                          if (!window.confirm(`确认将低配副本移入同卷安全回收站？\n${String(cand.file_path || '')}`)) return;
                          try {
                            await recycleRedundantSource(sid);
                            pushToast('已安全移入同卷 .avera_recycle/ 回收站', 'accent');
                            await refetchRed();
                            await refetchBin();
                          } catch (e) {
                            pushToast(e instanceof Error ? e.message : '回收失败（请检查是否只读挂载）', 'danger');
                          }
                        }}
                      >
                        <Trash2 className="w-3 h-3" /> 移入回收站
                      </GlassCapsule>
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 安全回收站一键还原 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader title="同卷安全回收站" badge={`${bin?.total ?? 0} 条`} subtitle="随时一键原地还原，零跨盘拷贝" />
        {(bin?.items || []).length === 0 ? (
          <div className="text-xs text-[var(--text-dim)]">回收站为空。</div>
        ) : (
          <div className="space-y-2">
            {(bin?.items || []).map((r) => (
              <div key={String(r.id)} className="px-4 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-3 text-xs">
                <span className="font-mono text-white/90 truncate">{String(r.original_path || r.recycle_path || '')}</span>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    await restoreRecycledFile(Number(r.id));
                    pushToast('已从回收站原地还原文件', 'accent');
                    await refetchBin();
                    await refetchRed();
                  }}
                >
                  <RotateCcw className="w-3 h-3" /> 原地还原
                </GlassCapsule>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 本地文件整理（默认关闭 · 干跑预览 + 执行 + 一键整批撤销） */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="刮削后本地文件整理（干跑预检 + 一键整批撤销）"
          subtitle="默认关闭保护原盘；需先干跑核对目标路径，执行后每批次均登记账本支持整批无损撤销"
        />
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select
            value={orgLib}
            onChange={(e) => setOrgLib(e.target.value)}
            className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
          >
            {libs.map((l) => (
              <option key={l.library_key} value={l.library_key} className="bg-[#161215]">
                {l.name} ({l.library_key})
              </option>
            ))}
          </select>
          <GlassCapsule
            size="sm"
            disabled={!orgLib || orgBusy}
            onClick={async () => {
              setOrgBusy(true);
              try {
                const res = await previewOrganizer(orgLib, 30);
                setPreviewRes(res);
                pushToast('整理干跑预览已生成（零文件移动）', 'accent');
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '干跑失败', 'danger');
              } finally {
                setOrgBusy(false);
              }
            }}
          >
            <FolderSync className="w-3.5 h-3.5" /> 干跑预览
          </GlassCapsule>
          <PrimaryCta
            size="sm"
            disabled={!orgLib || orgBusy}
            onClick={async () => {
              if (!window.confirm('确认执行本批本地文件整理？执行后可随时通过下方批次账本一键撤销。')) return;
              setOrgBusy(true);
              try {
                const res = await executeOrganizer(orgLib, 30);
                setPreviewRes(res);
                pushToast('本地文件整理已执行并记入可撤销账本', 'accent');
                await refetchLedger();
              } catch (e) {
                pushToast(e instanceof Error ? e.message : '执行失败（检查该库是否允许写回）', 'danger');
              } finally {
                setOrgBusy(false);
              }
            }}
          >
            <Wrench className="w-3.5 h-3.5" /> 执行整理
          </PrimaryCta>
          {orgLib ? (
            <GlassCapsule
              size="sm"
              onClick={async () => {
                await saveOrganizerPolicy(orgLib, { enabled: true, preset: 'actor_number', mode: 'hardlink' });
                pushToast(`已为 ${orgLib} 启用安全硬链整理策略`, 'accent');
                await refetchPol();
              }}
            >
              启用硬链策略 ({policies.length})
            </GlassCapsule>
          ) : null}
        </div>

        {previewRes ? (
          <pre className="p-3 rounded-xl bg-black/45 text-[11px] text-[var(--text-dim)] max-h-48 overflow-auto">
            {JSON.stringify(previewRes, null, 2)}
          </pre>
        ) : null}

        {ledger.length > 0 ? (
          <div className="space-y-2 pt-2 border-t border-[var(--stroke)]">
            <div className="text-xs font-semibold text-white">历史整理批次账本（支持一键撤销）</div>
            {ledger.slice(0, 8).map((b, idx) => (
              <div key={String(b.batch_id || idx)} className="px-3.5 py-2.5 rounded-xl bg-white/[0.04] flex items-center justify-between text-xs">
                <div>
                  <span className="font-mono text-[var(--ink)]">{String(b.batch_id)}</span>
                  <span className="text-[var(--text-dim)] ml-2">状态：{String(b.status || 'done')}</span>
                </div>
                <GlassCapsule
                  size="sm"
                  onClick={async () => {
                    await rollbackOrganizerBatch(String(b.batch_id));
                    pushToast(`批次 ${String(b.batch_id)} 已整批撤销还原`, 'accent');
                    await refetchLedger();
                  }}
                >
                  <RotateCcw className="w-3 h-3" /> 一键撤销
                </GlassCapsule>
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
};
