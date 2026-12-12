import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { KeyRound, LogOut, Monitor, RefreshCw, Shield, Trash2, User } from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  changeMyPassword,
  fetchAuthSessions,
  revokeAuthSession,
  updateMyProfile,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';

export const AccountSelfServicePanel: React.FC = () => {
  const { authUser, refreshAuthMe, logoutSession, pushToast } = useApp();
  const [displayName, setDisplayName] = useState(authUser?.display_name || authUser?.username || '');
  const [avatarUrl, setAvatarUrl] = useState(authUser?.avatar_url || '');
  const [savingProfile, setSavingProfile] = useState(false);

  const [oldPw, setOldPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [savingPw, setSavingPw] = useState(false);

  useEffect(() => {
    setDisplayName(authUser?.display_name || authUser?.username || '');
    setAvatarUrl(authUser?.avatar_url || '');
  }, [authUser?.display_name, authUser?.username, authUser?.avatar_url]);

  const {
    data: sessions = [],
    refetch: refetchSessions,
    isFetching: loadingSessions,
  } = useQuery({
    queryKey: ['my-auth-sessions', authUser?.id],
    queryFn: fetchAuthSessions,
    enabled: !transport.isDemoMode() && Boolean(authUser),
  });

  if (transport.isDemoMode() || !authUser) return null;

  const isAdmin = authUser.role === 'admin';
  const mySessions = sessions.filter((s) => !s.revoked_at && (!authUser.id || s.user_id === authUser.id));
  const label = authUser.display_name || authUser.username;

  return (
    <section className="glass-card p-6 space-y-5" data-testid="account-self-service-panel">
      <SectionHeader
        title="我的账号与安全"
        action={
          <GlassCapsule size="sm" onClick={() => void logoutSession()}>
            <LogOut className="w-3.5 h-3.5" /> 切换账号 / 退出
          </GlassCapsule>
        }
      />

      {/* 当前成员身份摘要 */}
      <div className="p-4 rounded-2xl bg-white/[0.04] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3.5 min-w-0">
          <div className="w-12 h-12 rounded-full overflow-hidden border-2 border-[var(--ink)] bg-[var(--accent)] text-[var(--on-accent)] flex items-center justify-center text-base font-bold shrink-0">
            {authUser.avatar_url ? (
              <img
                src={transport.resolveMediaUrl(authUser.avatar_url)}
                alt={label}
                className="w-full h-full object-cover"
              />
            ) : (
              <span>{label.slice(0, 1).toUpperCase()}</span>
            )}
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-sm font-bold text-white truncate">{label}</span>
              <span className="text-xs text-[var(--text-faint)] font-mono">@{authUser.username}</span>
              <span
                className={[
                  'px-2 py-0.5 rounded-full text-[10px] font-semibold',
                  isAdmin ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-white/10 text-white/80',
                ].join(' ')}
              >
                {isAdmin ? '管理员' : '普通成员'}
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5 mt-1.5 text-[10px] text-[var(--text-dim)]">
              <span className="px-2 py-0.5 rounded-full bg-white/[0.05]">
                可见片库：{authUser.allowed_library_ids === null || authUser.allowed_library_ids === undefined ? '全部' : `${authUser.allowed_library_ids.length} 个指定库`}
              </span>
              {authUser.can_cast === false && !isAdmin ? (
                <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300">未开启投屏</span>
              ) : null}
              {authUser.can_use_ai === false && !isAdmin ? (
                <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300">未开启 AI</span>
              ) : null}
              {authUser.max_concurrent_sessions && authUser.max_concurrent_sessions > 0 ? (
                <span className="px-2 py-0.5 rounded-full bg-white/[0.05]">
                  在线设备上限 {authUser.max_concurrent_sessions} 台
                </span>
              ) : null}
            </div>
          </div>
        </div>
      </div>

      {/* 资料修改 & 密码修改 双栏 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs">
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            setSavingProfile(true);
            try {
              await updateMyProfile({
                display_name: displayName.trim(),
                avatar_url: avatarUrl.trim(),
              });
              await refreshAuthMe();
              pushToast('个人资料已保存', 'accent');
            } catch (err) {
              pushToast(err instanceof Error ? err.message : '保存资料失败', 'danger');
            } finally {
              setSavingProfile(false);
            }
          }}
          className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3"
        >
          <div className="font-semibold text-white flex items-center gap-1.5">
            <User className="w-3.5 h-3.5 text-[var(--ink)]" /> 显示名称与头像
          </div>
          <div>
            <label className="block text-[11px] text-[var(--text-faint)] mb-1">显示名称</label>
            <input
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="输入显示昵称"
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
          </div>
          <div>
            <label className="block text-[11px] text-[var(--text-faint)] mb-1">头像链接（可选，留空显示首字母）</label>
            <input
              value={avatarUrl}
              onChange={(e) => setAvatarUrl(e.target.value)}
              placeholder="https://... 或留空"
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
          </div>
          <div className="flex justify-end">
            <PrimaryCta size="sm" type="submit" disabled={savingProfile}>
              {savingProfile ? '保存中…' : '保存资料'}
            </PrimaryCta>
          </div>
        </form>

        <form
          onSubmit={async (e) => {
            e.preventDefault();
            if (!oldPw || newPw.length < 6) {
              pushToast('请输入当前密码，且新密码不少于 6 位', 'danger');
              return;
            }
            setSavingPw(true);
            try {
              const res = await changeMyPassword(oldPw, newPw);
              setOldPw('');
              setNewPw('');
              pushToast(
                res.revoked_other_sessions
                  ? `密码已更新，并自动下线其他 ${res.revoked_other_sessions} 台设备`
                  : '密码已更新',
                'accent',
              );
              await refetchSessions();
            } catch (err) {
              pushToast(err instanceof Error ? err.message : '修改密码失败', 'danger');
            } finally {
              setSavingPw(false);
            }
          }}
          className="p-4 rounded-2xl bg-white/[0.03] border border-[var(--stroke)] space-y-3"
        >
          <div className="font-semibold text-white flex items-center gap-1.5">
            <KeyRound className="w-3.5 h-3.5 text-[var(--ink)]" /> 修改登录密码
          </div>
          <div>
            <label className="block text-[11px] text-[var(--text-faint)] mb-1">当前密码</label>
            <input
              type="password"
              value={oldPw}
              onChange={(e) => setOldPw(e.target.value)}
              placeholder="输入当前密码"
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
          </div>
          <div>
            <label className="block text-[11px] text-[var(--text-faint)] mb-1">新密码（至少 6 位，改后其他设备自动下线）</label>
            <input
              type="password"
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              placeholder="输入新密码"
              className="w-full px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
            />
          </div>
          <div className="flex justify-end">
            <PrimaryCta size="sm" type="submit" disabled={savingPw || !oldPw || newPw.length < 6}>
              <Shield className="w-3.5 h-3.5" /> {savingPw ? '提交中…' : '更新密码'}
            </PrimaryCta>
          </div>
        </form>
      </div>

      {/* 我的在线设备 */}
      <div className="space-y-2.5 text-xs">
        <div className="flex items-center justify-between">
          <div className="font-semibold text-white flex items-center gap-1.5">
            <Monitor className="w-3.5 h-3.5 text-[var(--ink)]" /> 我的在线设备（{mySessions.length}）
          </div>
          <button
            type="button"
            onClick={() => void refetchSessions()}
            disabled={loadingSessions}
            className="text-[11px] text-[var(--text-dim)] hover:text-white inline-flex items-center gap-1 cursor-pointer"
          >
            <RefreshCw className={`w-3 h-3 ${loadingSessions ? 'animate-spin' : ''}`} /> 刷新
          </button>
        </div>
        {mySessions.length === 0 ? (
          <div className="text-[var(--text-faint)]">暂无其他在线会话。</div>
        ) : (
          <div className="space-y-1.5">
            {mySessions.map((s) => {
              const refKey = s.session_ref || s.session_id || '';
              return (
                <div
                  key={refKey}
                  className="px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2"
                >
                  <div className="min-w-0">
                    <div className="font-semibold text-white truncate">
                      {s.device_name || s.device_type || '设备'}
                    </div>
                    <div className="text-[10px] text-[var(--text-faint)] font-mono">
                      {s.ip} · 最近活跃 {String(s.last_seen_at || s.created_at || '').slice(0, 16).replace('T', ' ')}
                    </div>
                  </div>
                  <GlassCapsule
                    size="sm"
                    onClick={async () => {
                      if (!refKey) return;
                      await revokeAuthSession(refKey);
                      pushToast('已下线该设备', 'accent');
                      await refetchSessions();
                    }}
                  >
                    <Trash2 className="w-3 h-3" /> 下线
                  </GlassCapsule>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
};
