import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowUpRight, ClipboardCopy, KeyRound, RefreshCw } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { createScopedToken, disconnectGrant, fetchMcpInfo, fetchMcpSettings, listConnections, updateMcpSettings } from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { copyToClipboard } from '@/utils/clipboard';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

const permissions = {
  'mcp:read': ['只读', '查影片、演员和片单，首次连接建议选这一项。'],
  'mcp:curate': ['整理片库', '可管理片单和订阅，适合日常整理。'],
  'mcp:admin': ['管理服务', '可更改服务设置。允许 AI 写插件还需要单独开启。'],
  userscript: ['浏览器伴侣', '供油猴脚本将网页里的线索带回 AVera。'],
} as const;
type Permission = keyof typeof permissions;
const field = 'rounded-xl w-full min-w-0 bg-[var(--bg-raised)] border border-[var(--stroke-hi)] px-3 py-2.5';
const permission = (key: string) => permissions[key as Permission]?.[0] || '其他授权';

function GrantForm({ script, refresh }: { script: boolean; refresh: () => void }) {
  const { pushToast } = useApp();
  const [name, setName] = useState('');
  const [scope, setScope] = useState<Permission | ''>(script ? 'userscript' : '');
  const [issued, setIssued] = useState('');
  const [inFlight, setInFlight] = useState(false);
  const [reveal, setReveal] = useState(false);
  const [copied, setCopied] = useState(false);
  const issue = async () => {
    if (inFlight || !scope || !name.trim() || issued) return;
    setInFlight(true);
    try {
      const res = await createScopedToken(name.trim(), scope);
      setIssued(res.token);
      refresh();
    } catch {
      pushToast('暂时没拿到令牌。先刷新下方授权列表，避免重复创建。', 'danger');
    } finally { setInFlight(false); }
  };
  if (issued) return <div className="space-y-3 text-sm">
    <h4 className="font-bold">已给「{name}」开通{permission(scope)}</h4>
    <p className="text-[var(--text-dim)]">令牌只在这里提供一次。请粘贴到对应工具的{script ? '令牌' : ' Bearer Token '}栏，不要发到聊天里。</p>
    <div className="flex flex-wrap gap-2">
      <PrimaryCta size="sm" onClick={async () => {
        if (await copyToClipboard(issued)) setCopied(true);
        else { setReveal(true); pushToast('浏览器未允许复制，请手动复制。', 'info'); }
      }}><ClipboardCopy className="size-4"/>{copied ? '已复制' : '复制令牌'}</PrimaryCta>
      <GlassCapsule onClick={() => setReveal(!reveal)}>{reveal ? '隐藏' : '手动复制'}</GlassCapsule>
      <GlassCapsule onClick={() => {
        setIssued(''); setName(''); setReveal(false); setCopied(false); setScope(script ? 'userscript' : '');
      }}>已收好</GlassCapsule>
    </div>
    {reveal && <code className="block select-all break-all">{issued}</code>}
  </div>;
  return <div className="space-y-3">
    <label className="block">连接名称
      <input className={field + ' mt-2'} value={name} maxLength={60} autoComplete="off"
        onChange={e => setName(e.target.value)} placeholder={script ? '例如 笔记本浏览器' : '例如 客厅电脑上的 AI 助手'}/>
    </label>
    {!script && <fieldset className="space-y-2">
      <legend>允许它做什么</legend>
      {(['mcp:read', 'mcp:curate', 'mcp:admin'] as const).map(key =>
        <label key={key} className={`flex gap-3 cursor-pointer rounded-2xl border p-3 ${scope === key ? 'border-[var(--accent)] bg-[var(--soft)]' : 'border-[var(--stroke)]'}`}>
          <input className="accent-[var(--accent)]" type="radio" name="connection" checked={scope === key} onChange={() => setScope(key)} />
          <span><b>{permissions[key][0]}</b>
            <span className="block mt-1 text-xs leading-relaxed text-[var(--text-dim)]">{permissions[key][1]}</span>
          </span>
        </label>)}
    </fieldset>}
    <PrimaryCta disabled={inFlight || !scope || !name.trim()} size="sm" onClick={issue}>
      <KeyRound className="size-4"/>{inFlight ? '正在创建…' : scope ? `创建${permission(scope)}令牌` : '选择权限后创建令牌'}
    </PrimaryCta>
  </div>;
}

export function ExternalAccess({ script = false }: { script?: boolean }) {
  const { pushToast } = useApp();
  const grants = useQuery({ queryKey: ['own-connections'], queryFn: listConnections });
  const info = useQuery({ queryKey: ['v1-mcp-info'], queryFn: fetchMcpInfo, enabled: !script });
  const settings = useQuery({ queryKey: ['v1-mcp-settings'], queryFn: fetchMcpSettings, enabled: !script });
  const [changing, setChanging] = useState(false);
  const [confirm, setConfirm] = useState('');
  const endpoint = transport.resolveAbsoluteUrl('/mcp');
  const items = (grants.data || []).filter(item => (item.scope === 'userscript') === script);
  const toggle = async (allow: boolean) => {
    setChanging(true);
    try {
      await updateMcpSettings(allow);
      await Promise.all([info.refetch(), settings.refetch()]);
      pushToast(allow ? '已允许经确认后编写插件' : '已关闭 AI 编写插件', 'accent');
    } catch { pushToast('没能更改插件权限，请稍后再试。', 'danger'); }
    finally { setChanging(false); }
  };
  return <section className="space-y-5 min-w-0 text-sm">
    <div className="glass-card p-4 sm:p-6 space-y-5">
      <SectionHeader title={script ? '浏览器伴侣' : '连接外部 AI（MCP）'}
        subtitle={script ? permissions.userscript[1] : '让支持 MCP 的 AI 助手按你的授权访问片库。阅读和整理都无需开启插件写入。'}
        action={<Link className="text-xs text-[var(--ink)] inline-flex items-center whitespace-nowrap"
          to={script ? '/admin?tab=mcp' : '/admin?tab=plugins&sub=userscript'}>
          {script ? '连接 AI' : '接入油猴脚本'} <ArrowUpRight className="size-4"/></Link>}/>
      <div className={script ? 'max-w-xl' : 'grid gap-6 lg:grid-cols-2'}>
        {!script && <div className="space-y-4 min-w-0">
          <h4 className="font-semibold">1　添加服务器</h4>
          <p className="text-[var(--text-dim)] leading-relaxed">在 AI 客户端新增远程 MCP 服务，选择 Streamable HTTP，填入当前地址。</p>
          <div className="flex flex-wrap gap-2 items-center rounded-xl bg-[var(--soft)] p-3">
            <code className="min-w-0 flex-1 basis-44 break-all select-all" data-testid="mcp-endpoint">{endpoint}</code>
            <GlassCapsule size="sm" onClick={async () => pushToast(await copyToClipboard(endpoint) ? '地址已复制' : '请选中上方地址复制', 'info')}>
              <ClipboardCopy className="size-4" />复制地址
            </GlassCapsule>
          </div>
          {info.isError ? <button onClick={() => void info.refetch()} className="text-[var(--ink)]">未能确认服务状态，再检查</button> :
            <p className="text-xs text-[var(--text-dim)]">{info.data?.ok ? 'AVera 可响应。' : '正在检查服务…'}AI 客户端需要能访问这个地址。外网连接请用 HTTPS。</p>}
        </div>}
        <div className="min-w-0 space-y-4">
          {!script && <h4 className="font-semibold">2　授予访问权限</h4>}
          <GrantForm script={script} refresh={() => void grants.refetch()}/>
        </div>
      </div>
    </div>
    <div className="glass-card p-4 sm:p-6 space-y-3">
      <SectionHeader title="我的授权" badge={grants.data ? `${items.length} 项` : undefined}
        subtitle="名称和最近使用时间可以帮你认出每个连接。撤销只影响选中的工具。"
        action={<GlassCapsule size="sm" onClick={() => void grants.refetch()}><RefreshCw className="size-4"/>刷新</GlassCapsule>}/>
      {!grants.data && <p>{grants.isError ? '没有取得记录，请刷新重试。' : '正在查找…'}</p>}
      {grants.data && !items.length && <p className="text-[var(--text-dim)]">还没有给{script ? '浏览器伴侣' : '外部工具'}授权。</p>}
      {items.map(item => <div key={item.id} className="flex flex-wrap gap-3 items-center py-3 border-t border-[var(--stroke)]">
        <div className="flex-1 basis-48 min-w-0 break-words">
          <strong>{item.name}</strong> · {permission(item.scope)}
          <p className="text-xs mt-1 text-[var(--text-dim)]">创建于 {item.created_at.slice(0, 10)} · {item.last_used_at ? '最近使用 ' + new Date(item.last_used_at).toLocaleString() : '还未使用'}</p>
        </div>
        {confirm === item.id ? <div className="flex gap-2 items-center flex-wrap">
          <span>此工具将失去访问权限。</span><GlassCapsule size="sm" onClick={() => setConfirm('')}>取消</GlassCapsule>
          <GlassCapsule size="sm" onClick={async () => {
            try { await disconnectGrant(item.id); pushToast('已撤销这项授权', 'accent'); }
            catch { pushToast('未能确认撤销结果，请核对列表。', 'danger'); }
            setConfirm(''); void grants.refetch();
          }}>确认撤销</GlassCapsule>
        </div> : <GlassCapsule size="sm" onClick={() => setConfirm(item.id)}>撤销</GlassCapsule>}
      </div>)}
    </div>
    {!script && <details className="glass-card p-4 sm:p-5">
      <summary className="cursor-pointer">高级设置 · 允许外部 AI 编写私有插件</summary>
      <label className="flex gap-3 mt-4">
        <input type="checkbox" className="accent-[var(--accent)]" disabled={changing || !settings.data || settings.data.env_locked}
          checked={settings.data?.allow_plugin_write ?? !!info.data?.plugin_write_enabled}
          onChange={e => void toggle(e.target.checked)} />
        <span>{settings.isError ? '未能读取插件权限，请稍后刷新。' : settings.data?.env_locked ? '由服务器启动配置控制。' : '仅对有管理权限的连接生效。需要编写插件时再打开。'}</span>
      </label>
    </details>}
    <Link to="/admin?tab=system" className="inline-flex items-center text-[var(--ink)]">到系统管理已登录设备 <ArrowUpRight className="size-4"/></Link>
  </section>;
}
