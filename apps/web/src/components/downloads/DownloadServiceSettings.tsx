import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Loader2, RefreshCw, Shield } from 'lucide-react';
import {
  enableDownloadReceiver,
  listDownloads,
  TRANSFERS_CHANGED,
  transfersChanged,
  type DownloadList,
  type DownloadProvider,
  type InstallableReceiver,
} from '@/api/downloads';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { ProviderAccess } from './ProviderAccess';
import { RoutePreferences } from './RoutePreferences';

export function DownloadServiceSettings() {
  const { authUser, bossMode, transportCfg, pushToast } = useApp();
  const sessionKey = authUser ? getAccountSessionKey(authUser, transportCfg) : '';
  const isAdmin = String(authUser?.role ?? '').toLowerCase() === 'admin';
  const [data, setData] = useState<DownloadList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [enablingId, setEnablingId] = useState<string | null>(null);
  const [confirmEnable, setConfirmEnable] = useState<InstallableReceiver | null>(null);
  const seqRef = useRef(0);

  const load = useCallback(async () => {
    const seq = ++seqRef.current;
    setLoading(true);
    setError('');
    try {
      const next = await listDownloads('active', 1, 0);
      if (seq !== seqRef.current) return;
      setData(next);
    } catch {
      if (seq !== seqRef.current) return;
      setError('暂时无法读取下载服务连接状态，请稍后重试。');
    } finally {
      if (seq === seqRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, sessionKey]);

  useEffect(() => {
    const onChanged = () => {
      void load();
    };
    window.addEventListener(TRANSFERS_CHANGED, onChanged);
    return () => window.removeEventListener(TRANSFERS_CHANGED, onChanged);
  }, [load]);

  const handleProviderUpdated = useCallback((updated: DownloadProvider) => {
    setData((prev) => {
      if (!prev) return prev;
      const exists = prev.providers.some((p) => p.id === updated.id);
      const nextProviders = exists
        ? prev.providers.map((p) => (p.id === updated.id ? updated : p))
        : [...prev.providers, updated];
      return { ...prev, providers: nextProviders };
    });
    transfersChanged();
  }, []);

  const handleConfirmEnable = useCallback(async () => {
    if (!confirmEnable || enablingId) return;
    setEnablingId(confirmEnable.id);
    try {
      await enableDownloadReceiver(confirmEnable.id);
      pushToast(`已启用 ${confirmEnable.name}`, 'accent');
      setConfirmEnable(null);
      transfersChanged();
      await load();
    } catch {
      pushToast('启用失败，请稍后重试', 'danger');
    } finally {
      setEnablingId(null);
    }
  }, [confirmEnable, enablingId, load, pushToast]);

  if (bossMode) {
    return (
      <div className="max-w-3xl flex items-center gap-2 rounded-2xl border border-[var(--stroke)] bg-white/[0.03] px-4 py-3 text-xs text-[var(--gold)]">
        <Shield className="h-4 w-4 shrink-0" />
        <span>隐私遮罩已开启，已隐藏下载服务账号与保存目录。</span>
      </div>
    );
  }

  if (loading && !data) {
    return (
      <div className="max-w-3xl flex items-center gap-2.5 rounded-2xl border border-[var(--stroke)] bg-white/[0.03] px-4 py-6 text-xs text-[var(--text-dim)]">
        <Loader2 className="h-4 w-4 animate-spin text-[var(--gold)]" />
        <span>正在读取下载服务与保存目录...</span>
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className="max-w-3xl flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--stroke)] bg-white/[0.03] px-4 py-4 text-xs">
        <span className="inline-flex items-center gap-2 text-[var(--danger)]">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          {error}
        </span>
        <button
          type="button"
          onClick={() => void load()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)]"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          重试
        </button>
      </div>
    );
  }

  if (!data) return null;

  const installable = Array.isArray(data.installable) ? data.installable : [];

  return (
    <div className="max-w-3xl space-y-3">
      {data.providers.length > 0 ? (
        <>
          {data.restricted || data.edition_dispatch?.length ? (
            <div className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] px-4 py-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-[var(--text-dim)]">
              {Object.entries(data.selection?.routes ?? {}).map(([kind, rule]) =>
                rule ? (
                  <span key={kind}>
                    手选{kind === 'magnet' ? '磁力' : ' ED2K'} → {rule.name} ·{' '}
                    {rule.available ? '默认保存到' + (rule.folder || '待选文件夹') : '服务暂不可用'}
                  </span>
                ) : null,
              )}
              {data.edition_routes?.map((r, i) => (
                <span key={i}>
                  {r.target_mark ? r.target_mark + ' 洗版' : r.label} ·{' '}
                  {r.protocol === 'magnet' ? '磁力' : 'ED2K'} →{' '}
                  {r.name || data.providers.find((p) => p.id === r.provider)?.name || '原服务暂不可用'}
                  {r.exact && r.folder ? ' → ' + r.folder : r.name ? ' · 按所选版本核对位置' : ''}
                </span>
              ))}
            </div>
          ) : (
            <RoutePreferences
              providers={data.providers}
              routes={data.routes}
              onRefresh={() => void load()}
            />
          )}

          <ProviderAccess
            providers={data.providers}
            onProviderUpdated={handleProviderUpdated}
            disabled={enablingId !== null}
          />
        </>
      ) : installable.length === 0 ? (
        <div className="rounded-2xl border border-[var(--stroke)] bg-white/[0.03] px-4 py-4 text-xs text-[var(--text-dim)] leading-relaxed">
          当前没有可用的云下载插件。你可以直接把磁力或 ED2K 链接收藏到下载中心，再复制到常用软件里下载。
        </div>
      ) : null}

      {isAdmin && installable.length > 0 && (
        <div className="rounded-2xl border border-[var(--stroke)] bg-[var(--card)] p-4 space-y-2.5">
          <div className="text-xs font-semibold text-[var(--ink)]">可启用的本机接收插件</div>
          <div className="space-y-2">
            {installable.map((item) => (
              <div
                key={item.id}
                className="flex flex-col gap-2 rounded-xl border border-[var(--stroke)] bg-[var(--soft)] p-3 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="text-xs font-semibold text-[var(--ink)] break-words">{item.name}</div>
                  {item.description && (
                    <p className="text-[11px] text-[var(--text-dim)] leading-relaxed break-words">
                      {item.description}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  disabled={enablingId !== null}
                  onClick={() => setConfirmEnable(item)}
                  className="inline-flex min-h-[34px] shrink-0 items-center justify-center rounded-lg border px-3.5 py-1.5 text-xs font-medium text-[var(--gold)] disabled:opacity-50"
                  style={{
                    borderColor: 'color-mix(in srgb, var(--gold) 45%, transparent)',
                    backgroundColor: 'color-mix(in srgb, var(--gold) 12%, transparent)',
                  }}
                >
                  启用
                </button>
              </div>
            ))}
          </div>

          {confirmEnable && (
            <div
              role="region"
              aria-label="确认启用接收插件"
              className="space-y-2 rounded-xl border p-3 text-xs"
              style={{
                borderColor: 'color-mix(in srgb, var(--gold) 42%, transparent)',
                backgroundColor: 'color-mix(in srgb, var(--gold) 9%, transparent)',
              }}
            >
              <p className="text-[var(--text-primary)] leading-relaxed">
                确认启用「{confirmEnable.name}」？启用后可在上方连接账号并指定默认保存目录。
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={enablingId !== null}
                  onClick={() => void handleConfirmEnable()}
                  className="inline-flex min-h-[32px] items-center gap-1.5 rounded-lg bg-[var(--gold)] px-3 py-1 text-xs font-semibold text-[var(--bg-root)] disabled:opacity-50"
                >
                  {enablingId === confirmEnable.id && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  确认启用
                </button>
                <button
                  type="button"
                  disabled={enablingId !== null}
                  onClick={() => setConfirmEnable(null)}
                  className="inline-flex min-h-[32px] items-center rounded-lg border border-[var(--stroke)] bg-[var(--card)] px-3 py-1 text-xs text-[var(--text-primary)]"
                >
                  取消
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 px-1 pt-1 text-xs">
        <span className="text-[var(--text-faint)]">只需手动复制磁力或 ED2K 链接时，无需任何设置。</span>
        <Link to="/radar?mode=pool" className="inline-flex items-center text-[var(--ink)] hover:underline shrink-0">
          前往订阅池选择链接 ›
        </Link>
      </div>
    </div>
  );
}
