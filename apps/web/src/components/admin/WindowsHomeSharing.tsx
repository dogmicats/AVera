import { useState } from 'react';
import { QRCodeSVG } from 'qrcode.react';
import { House, RefreshCw } from 'lucide-react';
import { setHomeNetwork, updateLanDiscoveryConfig, type HomeNetwork } from '@/api/averaV1';

export function WindowsHomeSharing({ home, name, reload }: {
  home: HomeNetwork; name: string; reload: () => Promise<unknown>;
}) {
  const [network, select] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [draft, setDraft] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const chosen = home.networks.find(n => n.key === network) ||
    home.networks.find(n => n.key === home.selected) ||
    (home.networks.length === 1 ? home.networks[0] : undefined);
  const status = home.active ? '已开启' : home.enabled ? '已暂停' : '仅本机';
  const act = async (work?: () => Promise<unknown>) => {
    setBusy(true); setError(''); setCopied(false);
    try {
      if (work) await work();
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : '未能确认设置，请刷新后检查。');
    } finally { setBusy(false); }
  };
  const button = 'rounded-full border border-[var(--stroke)] px-4 py-2 font-semibold disabled:opacity-50';
  return <section className="space-y-3 rounded-2xl border border-[var(--stroke)] p-4" aria-label="家庭影音服务器">
    <div className="flex items-center justify-between flex-wrap gap-3">
      <h3 className="flex items-center gap-2 text-sm font-semibold"><House size={18} />家庭影音服务器
        <span className="text-xs text-[var(--accent)]" role="status">{status}</span>
      </h3>
      {home.local && <div className="flex gap-2 flex-wrap">
        <button type="button" className={button} onClick={() => act()} disabled={busy} aria-label="刷新家庭网络"><RefreshCw size={14} /></button>
        <button type="button" className={button} disabled={busy || (!home.enabled && !chosen)}
          onClick={() => act(() => setHomeNetwork(home.enabled ? '' : chosen!.key))}>
          {busy ? '正在核对…' : home.enabled ? '关闭共享' : '开启局域网共享'}
        </button>
      </div>}
    </div>
    {!home.local ? <p>请在运行 AVera 的 Windows 电脑上从托盘打开本机页面管理共享。</p> : <>
      <p className="text-[var(--text-dim)] leading-relaxed">只在信任的家庭网络使用。手机和电脑连接同一网络后，使用 AVera 账号登录。局域网连接使用 HTTP，电脑休眠或退出后无法访问。</p>
      {!home.enabled && home.networks.length > 0 && <label className="flex flex-wrap items-center gap-2">共享到
        <select aria-label="选择家庭网络" disabled={busy} className="max-w-full rounded-xl bg-[var(--bg)] px-3 py-2"
          value={chosen?.key || ''} onChange={e => select(e.target.value)}>
          {!chosen && <option value="">选择专用网络</option>}
          {home.networks.map(n => <option key={n.key} value={n.key}>{n.name} · {n.ip}</option>)}
        </select></label>}
      {!home.networks.length && !home.issue && <p>未找到合适的专用网络。请在 Windows 的“网络和 Internet”中检查家庭 Wi-Fi 或以太网的网络配置文件，再点刷新。请勿将公共 Wi-Fi 改为专用。</p>}
      {home.active && <div className="flex flex-wrap items-center gap-4">
        <QRCodeSVG value={home.address} size={128} marginSize={4} title="扫描地址，用手机浏览器打开" />
        <div className="min-w-0 flex-1 basis-48 space-y-2">
          <p className="break-words">{home.discovery ? `在手机连接页选择「${name}」，或用相机扫码打开。` : '用手机相机扫码，或在浏览器打开下方地址。'}</p>
          <a className="block break-all font-mono text-sm text-[var(--accent)] select-all" href={home.address}>{home.address}</a>
          <button type="button" className={button} onClick={async () => {
            try { await navigator.clipboard.writeText(home.address); setCopied(true); }
            catch { setError('无法使用剪贴板，请选择上方地址手动复制。'); }
          }}>{copied ? '已复制' : '复制地址'}</button>
        </div>
      </div>}
      {home.issue && <p role="status">{home.issue}</p>}
      <details>
        <summary className="cursor-pointer text-[var(--text-dim)]">设备名称与连接帮助</summary>
        <div className="mt-3 flex flex-wrap gap-2">
          <input aria-label="设备名称" maxLength={64} value={draft ?? name} onChange={e => setDraft(e.target.value)}
            className="min-w-0 rounded-xl border border-[var(--stroke)] bg-transparent px-3 py-2" />
          <button className={button} type="button" disabled={busy || !draft?.trim() || draft.trim() === name}
            onClick={() => act(async () => { await updateLanDiscoveryConfig({ server_name: draft!.trim() }); setDraft(null); })}>保存名称</button>
        </div>
        <p className="mt-2 leading-relaxed">Windows 防火墙询问时只允许专用网络。搜索不到时检查手机本地网络权限，或直接扫码。若扫码也打不开，请检查路由器是否隔离了设备，以及防火墙是否允许 AVera 在专用网络接收连接（网页 TCP 8780，发现 UDP 8781）。无需设置公网端口转发。关闭共享会断开手机连接，保留账号和播放进度。</p>
      </details>
      {error && <p role="alert">{error}</p>}
    </>}
  </section>;
}
