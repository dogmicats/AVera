import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Ban,
  Check,
  ChevronDown,
  ChevronUp,
  KeyRound,
  Monitor,
  Plus,
  RefreshCw,
  Shield,
  Trash2,
  UserCheck,
} from 'lucide-react';
import { transport } from '@/adapters/transport';
import {
  createAdminUser,
  deleteAdminUser,
  fetchAdminSessions,
  fetchAdminUsers,
  fetchAuthSettings,
  fetchV1Libraries,
  resetAdminUserPassword,
  revokeAuthSession,
  setAdminUserDisabled,
  updateAdminUser,
  updateAuthSettings,
} from '@/api/averaV1';
import { useApp } from '@/state/appStore';
import { GlassCapsule, PrimaryCta, SectionHeader } from '@/components/ui/GlassKit';
import type { AdminUserRecord } from '@/types/amane';

export const UsersAndSessionsPanel: React.FC = () => {
  const { pushToast, refreshAuthMe, authUser } = useApp();
  const { data: users = [], refetch: refetchUsers, isFetching: loadingUsers } = useQuery({
    queryKey: ['v1-admin-users'],
    queryFn: fetchAdminUsers,
  });
  const { data: libs = [] } = useQuery({
    queryKey: ['v1-libs'],
    queryFn: fetchV1Libraries,
  });
  const { data: sessions = [], refetch: refetchSessions, isFetching: loadingSessions } = useQuery({
    queryKey: ['v1-admin-sessions'],
    queryFn: () => fetchAdminSessions(true),
  });
  const { data: authSettings, refetch: refetchSettings } = useQuery({
    queryKey: ['v1-admin-auth-settings'],
    queryFn: fetchAuthSettings,
  });

  // Create User drawer state
  const [createOpen, setCreateOpen] = useState(false);
  const [newUsername, setNewUsername] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [newDisplayName, setNewDisplayName] = useState('');
  const [newRole, setNewRole] = useState<'viewer' | 'admin'>('viewer');
  const [newHidden, setNewHidden] = useState(false);
  const [newRestrictLibs, setNewRestrictLibs] = useState(false);
  const [newLibIds, setNewLibIds] = useState<string[]>([]);
  const [newCanCast, setNewCanCast] = useState(true);
  const [newCanDownload, setNewCanDownload] = useState(true);
  const [newCanUseAi, setNewCanUseAi] = useState(true);
  const [newCanEditMeta, setNewCanEditMeta] = useState(false);
  const [newMaxSessions, setNewMaxSessions] = useState('0');
  const [creating, setCreating] = useState(false);

  // Expanded per-user RBAC editor state
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState<{
    role: 'admin' | 'viewer';
    display_name: string;
    avatar_url: string;
    hidden_on_login: boolean;
    restrict_libs: boolean;
    allowed_library_ids: string[];
    can_download: boolean;
    can_use_ai: boolean;
    ai_daily_budget_usd: string;
    can_cast: boolean;
    can_edit_meta: boolean;
    max_concurrent_sessions: string;
  } | null>(null);
  const [savingUser, setSavingUser] = useState(false);

  // Inline password reset state
  const [resetTargetId, setResetTargetId] = useState<number | null>(null);
  const [resetPw, setResetPw] = useState('');
  const [resetRevoke, setResetRevoke] = useState(true);

  const openEditor = (u: AdminUserRecord) => {
    if (editingId === u.id) {
      setEditingId(null);
      setEditDraft(null);
      return;
    }
    setEditingId(u.id);
    setResetTargetId(null);
    setEditDraft({
      role: u.role === 'admin' ? 'admin' : 'viewer',
      display_name: u.display_name || u.username,
      avatar_url: u.avatar_url || '',
      hidden_on_login: Boolean(u.hidden_on_login),
      restrict_libs: Array.isArray(u.allowed_library_ids),
      allowed_library_ids: Array.isArray(u.allowed_library_ids) ? [...u.allowed_library_ids] : [],
      can_download: Boolean(u.can_download),
      can_use_ai: Boolean(u.can_use_ai),
      ai_daily_budget_usd: u.ai_daily_budget_usd !== null && u.ai_daily_budget_usd !== undefined ? String(u.ai_daily_budget_usd) : '',
      can_cast: Boolean(u.can_cast),
      can_edit_meta: Boolean(u.can_edit_meta),
      max_concurrent_sessions: String(u.max_concurrent_sessions ?? 0),
    });
  };

  const toggleLib = (list: string[], key: string) =>
    list.includes(key) ? list.filter((x) => x !== key) : [...list, key];

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newUsername.trim() || newPassword.length < 6) {
      pushToast('请输入用户名，且密码不少于 6 位', 'danger');
      return;
    }
    setCreating(true);
    try {
      await createAdminUser({
        username: newUsername.trim(),
        password: newPassword,
        role: newRole,
        display_name: newDisplayName.trim(),
        hidden_on_login: newHidden,
        allowed_library_ids: newRestrictLibs ? newLibIds : null,
        can_download: newCanDownload,
        can_use_ai: newCanUseAi,
        can_cast: newCanCast,
        can_edit_meta: newRole === 'admin' ? true : newCanEditMeta,
        max_concurrent_sessions: Math.max(0, Number(newMaxSessions) || 0),
      });
      pushToast(`成员「${newDisplayName.trim() || newUsername.trim()}」已创建`, 'accent');
      setNewUsername('');
      setNewPassword('');
      setNewDisplayName('');
      setNewRole('viewer');
      setNewHidden(false);
      setNewRestrictLibs(false);
      setNewLibIds([]);
      setNewCanCast(true);
      setNewCanDownload(true);
      setNewCanUseAi(true);
      setNewCanEditMeta(false);
      setNewMaxSessions('0');
      setCreateOpen(false);
      await refetchUsers();
    } catch (err) {
      pushToast(err instanceof Error ? err.message : '创建成员失败', 'danger');
    } finally {
      setCreating(false);
    }
  };

  const handleSaveEdit = async (u: AdminUserRecord) => {
    if (!editDraft) return;
    setSavingUser(true);
    try {
      const budgetTrim = editDraft.ai_daily_budget_usd.trim();
      await updateAdminUser(u.id, {
        role: editDraft.role,
        display_name: editDraft.display_name.trim(),
        avatar_url: editDraft.avatar_url.trim(),
        hidden_on_login: editDraft.hidden_on_login,
        allowed_library_ids: editDraft.restrict_libs ? editDraft.allowed_library_ids : null,
        can_download: editDraft.can_download,
        can_use_ai: editDraft.can_use_ai,
        ai_daily_budget_usd: budgetTrim === '' ? null : Number(budgetTrim),
        can_cast: editDraft.can_cast,
        can_edit_meta: editDraft.can_edit_meta,
        max_concurrent_sessions: Math.max(0, Number(editDraft.max_concurrent_sessions) || 0),
      });
      pushToast(`成员「${u.username}」权限已更新`, 'accent');
      setEditingId(null);
      setEditDraft(null);
      await refetchUsers();
      if (authUser?.id === u.id) {
        await refreshAuthMe();
      }
    } catch (err) {
      pushToast(err instanceof Error ? err.message : '保存失败', 'danger');
    } finally {
      setSavingUser(false);
    }
  };

  return (
    <div className="space-y-6" data-testid="admin-users-panel">
      {/* 1. 多成员与权限管理 */}
      <div className="glass-card p-6 space-y-4">
        <SectionHeader
          title="成员与权限管理"
          badge={`${users.length} 人`}
          action={
            <div className="flex items-center gap-2">
              <GlassCapsule size="sm" onClick={() => void refetchUsers()} disabled={loadingUsers}>
                <RefreshCw className={`w-3.5 h-3.5 ${loadingUsers ? 'animate-spin' : ''}`} />
              </GlassCapsule>
              <PrimaryCta size="sm" onClick={() => setCreateOpen((v) => !v)}>
                <Plus className="w-3.5 h-3.5" /> {createOpen ? '收起新建' : '新建成员'}
              </PrimaryCta>
            </div>
          }
        />

        {createOpen ? (
          <form
            onSubmit={(e) => void handleCreate(e)}
            className="p-4 rounded-2xl bg-black/30 border border-[rgba(var(--ink-rgb),0.35)] space-y-3 text-xs"
          >
            <div className="font-semibold text-white">创建新成员账号</div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
              <input
                value={newUsername}
                onChange={(e) => setNewUsername(e.target.value)}
                placeholder="登录用户名（唯一）"
                className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
              <input
                type="password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="初始密码（≥6位）"
                className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
              <input
                value={newDisplayName}
                onChange={(e) => setNewDisplayName(e.target.value)}
                placeholder="显示昵称（可选）"
                className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              />
              <select
                value={newRole}
                onChange={(e) => setNewRole(e.target.value as 'viewer' | 'admin')}
                className="px-3 py-2 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
              >
                <option value="viewer" className="bg-[#161215]">普通成员</option>
                <option value="admin" className="bg-[#161215]">管理员</option>
              </select>
            </div>

            <div className="flex flex-wrap items-center gap-4 pt-1">
              <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                <input type="checkbox" checked={newCanCast} onChange={(e) => setNewCanCast(e.target.checked)} className="accent-[var(--accent)]" />
                允许投屏
              </label>
              <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                <input type="checkbox" checked={newCanDownload} onChange={(e) => setNewCanDownload(e.target.checked)} className="accent-[var(--accent)]" />
                允许下载
              </label>
              <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                <input type="checkbox" checked={newCanUseAi} onChange={(e) => setNewCanUseAi(e.target.checked)} className="accent-[var(--accent)]" />
                允许 AI 功能
              </label>
              <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                <input type="checkbox" checked={newCanEditMeta} onChange={(e) => setNewCanEditMeta(e.target.checked)} className="accent-[var(--accent)]" />
                允许修改影片信息
              </label>
              <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                <input type="checkbox" checked={newHidden} onChange={(e) => setNewHidden(e.target.checked)} className="accent-[var(--accent)]" />
                登录页隐藏头像
              </label>
              <label className="inline-flex items-center gap-1.5 text-[var(--text-dim)]">
                同时在线上限
                <input
                  type="number"
                  min={0}
                  value={newMaxSessions}
                  onChange={(e) => setNewMaxSessions(e.target.value)}
                  className="w-16 px-2 py-1 rounded-lg bg-white/[0.06] border border-[var(--stroke)] text-white text-center"
                />
                <span className="text-[10px] text-[var(--text-faint)]">(0=不限)</span>
              </label>
            </div>

            {/* 可见片库范围 */}
            <div className="pt-2 border-t border-[var(--stroke)] space-y-2">
              <label className="inline-flex items-center gap-2 cursor-pointer text-[var(--text-dim)]">
                <input
                  type="checkbox"
                  checked={newRestrictLibs}
                  onChange={(e) => setNewRestrictLibs(e.target.checked)}
                  className="accent-[var(--accent)]"
                />
                <span>仅允许访问指定片库（不勾选则默认全部可见）</span>
              </label>
              {newRestrictLibs ? (
                <div className="flex flex-wrap gap-1.5">
                  {libs.length === 0 ? (
                    <span className="text-[11px] text-[var(--text-faint)]">暂无片库，创建后可随时回来勾选</span>
                  ) : (
                    libs.map((lib) => {
                      const active = newLibIds.includes(lib.library_key);
                      return (
                        <button
                          key={lib.library_key}
                          type="button"
                          onClick={() => setNewLibIds((prev) => toggleLib(prev, lib.library_key))}
                          className={[
                            'px-2.5 py-1 rounded-full border text-[11px] cursor-pointer transition-colors',
                            active
                              ? 'bg-[rgba(var(--accent-rgb),0.22)] border-[rgba(var(--ink-rgb),0.55)] text-white'
                              : 'bg-white/[0.04] border-white/10 text-[var(--text-dim)]',
                          ].join(' ')}
                        >
                          {active ? '✓ ' : ''}{lib.name}
                        </button>
                      );
                    })
                  )}
                </div>
              ) : null}
            </div>

            <div className="flex justify-end gap-2 pt-1">
              <GlassCapsule size="sm" onClick={() => setCreateOpen(false)}>取消</GlassCapsule>
              <PrimaryCta size="sm" type="submit" disabled={creating || !newUsername.trim() || newPassword.length < 6}>
                <Check className="w-3.5 h-3.5" /> {creating ? '创建中…' : '确认创建'}
              </PrimaryCta>
            </div>
          </form>
        ) : null}

        {/* 成员列表 */}
        <div className="space-y-2.5">
          {users.map((u) => {
            const label = u.display_name || u.username;
            const isEditing = editingId === u.id && editDraft !== null;
            const isResetting = resetTargetId === u.id;
            return (
              <div
                key={u.id}
                data-testid={`admin-user-row-${u.username}`}
                className="rounded-2xl bg-white/[0.04] border border-[var(--stroke)] overflow-hidden"
              >
                <div className="p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
                  <div className="flex items-center gap-3 min-w-0">
                    <div
                      className={[
                        'w-10 h-10 rounded-full overflow-hidden flex items-center justify-center text-sm font-bold shrink-0 border',
                        u.is_disabled
                          ? 'border-white/10 bg-white/5 text-[var(--text-faint)]'
                          : 'border-[rgba(var(--ink-rgb),0.45)] bg-[var(--soft)] text-[var(--ink)]',
                      ].join(' ')}
                    >
                      {u.avatar_url ? (
                        <img src={transport.resolveMediaUrl(u.avatar_url)} alt={label} className="w-full h-full object-cover" />
                      ) : (
                        label.slice(0, 1).toUpperCase()
                      )}
                    </div>
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-bold text-white">{label}</span>
                        <span className="font-mono text-[11px] text-[var(--text-faint)]">@{u.username}</span>
                        <span
                          className={[
                            'px-2 py-0.5 rounded-full text-[10px] font-semibold',
                            u.role === 'admin' ? 'bg-[var(--soft)] text-[var(--ink)]' : 'bg-white/10 text-white/80',
                          ].join(' ')}
                        >
                          {u.role === 'admin' ? '管理员' : '普通成员'}
                        </span>
                        {u.is_disabled ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] bg-red-500/20 text-red-300">已停用</span>
                        ) : null}
                        {u.hidden_on_login ? (
                          <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/10 text-[var(--text-dim)]">登录隐藏</span>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--text-dim)]">
                        <span>
                          片库：{u.allowed_library_ids === null ? '全部' : `${u.allowed_library_ids.length} 个`}
                        </span>
                        <span>·</span>
                        <span>在线 {u.active_sessions} 台{u.max_concurrent_sessions > 0 ? ` / 上限 ${u.max_concurrent_sessions}` : ''}</span>
                        {!u.can_cast ? <span>· 禁投屏</span> : null}
                        {!u.can_use_ai ? <span>· 禁 AI</span> : null}
                        {u.can_edit_meta && u.role !== 'admin' ? <span>· 可改信息</span> : null}
                      </div>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    <GlassCapsule size="sm" active={isEditing} onClick={() => openEditor(u)}>
                      权限 {isEditing ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      active={isResetting}
                      onClick={() => {
                        setResetTargetId(isResetting ? null : u.id);
                        setResetPw('');
                        setEditingId(null);
                      }}
                    >
                      <KeyRound className="w-3 h-3" /> 重置密码
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        try {
                          await setAdminUserDisabled(u.id, !u.is_disabled);
                          pushToast(u.is_disabled ? `已重新启用「${u.username}」` : `已停用「${u.username}」并踢出所有设备`, 'accent');
                          await Promise.all([refetchUsers(), refetchSessions()]);
                        } catch (err) {
                          pushToast(err instanceof Error ? err.message : '操作失败', 'danger');
                        }
                      }}
                    >
                      {u.is_disabled ? <UserCheck className="w-3 h-3" /> : <Ban className="w-3 h-3" />}
                      {u.is_disabled ? '启用' : '停用'}
                    </GlassCapsule>
                    <GlassCapsule
                      size="sm"
                      onClick={async () => {
                        if (!window.confirm(`确定删除成员「${u.username}」？其个人观看记录与会话将一并清理。`)) return;
                        try {
                          await deleteAdminUser(u.id);
                          pushToast(`已删除成员「${u.username}」`, 'info');
                          await Promise.all([refetchUsers(), refetchSessions()]);
                        } catch (err) {
                          pushToast(err instanceof Error ? err.message : '删除失败', 'danger');
                        }
                      }}
                    >
                      <Trash2 className="w-3 h-3 text-[var(--danger)]" />
                    </GlassCapsule>
                  </div>
                </div>

                {/* 内联重置密码 */}
                {isResetting ? (
                  <div className="px-4 py-3 border-t border-[var(--stroke)] bg-black/25 flex flex-wrap items-center gap-2 text-xs">
                    <input
                      type="password"
                      value={resetPw}
                      onChange={(e) => setResetPw(e.target.value)}
                      placeholder="输入新密码（≥6位）"
                      className="px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white w-48"
                    />
                    <label className="inline-flex items-center gap-1.5 text-[var(--text-dim)] cursor-pointer">
                      <input type="checkbox" checked={resetRevoke} onChange={(e) => setResetRevoke(e.target.checked)} className="accent-[var(--accent)]" />
                      同时踢下线该成员全部设备
                    </label>
                    <PrimaryCta
                      size="sm"
                      disabled={resetPw.length < 6}
                      onClick={async () => {
                        try {
                          await resetAdminUserPassword(u.id, resetPw, resetRevoke);
                          pushToast(`已重置「${u.username}」密码`, 'accent');
                          setResetTargetId(null);
                          setResetPw('');
                          await Promise.all([refetchUsers(), refetchSessions()]);
                        } catch (err) {
                          pushToast(err instanceof Error ? err.message : '重置失败', 'danger');
                        }
                      }}
                    >
                      确认重置
                    </PrimaryCta>
                  </div>
                ) : null}

                {/* 展开精细 RBAC 权限编辑区 */}
                {isEditing && editDraft ? (
                  <div className="px-4 py-4 border-t border-[var(--stroke)] bg-black/25 space-y-3 text-xs">
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                      <div>
                        <label className="block text-[11px] text-[var(--text-faint)] mb-1">显示昵称</label>
                        <input
                          value={editDraft.display_name}
                          onChange={(e) => setEditDraft({ ...editDraft, display_name: e.target.value })}
                          className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] text-[var(--text-faint)] mb-1">角色</label>
                        <select
                          value={editDraft.role}
                          onChange={(e) => setEditDraft({ ...editDraft, role: e.target.value as 'admin' | 'viewer' })}
                          className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                        >
                          <option value="viewer" className="bg-[#161215]">普通成员</option>
                          <option value="admin" className="bg-[#161215]">管理员</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-[11px] text-[var(--text-faint)] mb-1">在线设备上限（0=不限）</label>
                        <input
                          type="number"
                          min={0}
                          value={editDraft.max_concurrent_sessions}
                          onChange={(e) => setEditDraft({ ...editDraft, max_concurrent_sessions: e.target.value })}
                          className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                        />
                      </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      <div>
                        <label className="block text-[11px] text-[var(--text-faint)] mb-1">头像链接（可选）</label>
                        <input
                          value={editDraft.avatar_url}
                          onChange={(e) => setEditDraft({ ...editDraft, avatar_url: e.target.value })}
                          placeholder="留空则显示首字母"
                          className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] text-[var(--text-faint)] mb-1">AI 每日额度上限（美元，留空跟随全局）</label>
                        <input
                          type="number"
                          min={0}
                          step="0.1"
                          value={editDraft.ai_daily_budget_usd}
                          onChange={(e) => setEditDraft({ ...editDraft, ai_daily_budget_usd: e.target.value })}
                          placeholder="留空不单独设限"
                          className="w-full px-3 py-1.5 rounded-xl bg-white/[0.06] border border-[var(--stroke)] text-white"
                        />
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-4">
                      <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                        <input
                          type="checkbox"
                          checked={editDraft.can_cast}
                          onChange={(e) => setEditDraft({ ...editDraft, can_cast: e.target.checked })}
                          className="accent-[var(--accent)]"
                        />
                        允许投屏
                      </label>
                      <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                        <input
                          type="checkbox"
                          checked={editDraft.can_download}
                          onChange={(e) => setEditDraft({ ...editDraft, can_download: e.target.checked })}
                          className="accent-[var(--accent)]"
                        />
                        允许下载
                      </label>
                      <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                        <input
                          type="checkbox"
                          checked={editDraft.can_use_ai}
                          onChange={(e) => setEditDraft({ ...editDraft, can_use_ai: e.target.checked })}
                          className="accent-[var(--accent)]"
                        />
                        允许使用 AI
                      </label>
                      <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                        <input
                          type="checkbox"
                          checked={editDraft.can_edit_meta}
                          onChange={(e) => setEditDraft({ ...editDraft, can_edit_meta: e.target.checked })}
                          className="accent-[var(--accent)]"
                        />
                        允许修改影片信息
                      </label>
                      <label className="inline-flex items-center gap-1.5 cursor-pointer text-[var(--text-dim)]">
                        <input
                          type="checkbox"
                          checked={editDraft.hidden_on_login}
                          onChange={(e) => setEditDraft({ ...editDraft, hidden_on_login: e.target.checked })}
                          className="accent-[var(--accent)]"
                        />
                        登录页隐藏头像
                      </label>
                    </div>

                    <div className="pt-2 border-t border-[var(--stroke)] space-y-2">
                      <label className="inline-flex items-center gap-2 cursor-pointer text-[var(--text-dim)]">
                        <input
                          type="checkbox"
                          checked={editDraft.restrict_libs}
                          onChange={(e) => setEditDraft({ ...editDraft, restrict_libs: e.target.checked })}
                          className="accent-[var(--accent)]"
                        />
                        <span>限定可见片库（不勾选 = 全部片库可见）</span>
                      </label>
                      {editDraft.restrict_libs ? (
                        <div className="flex flex-wrap gap-1.5">
                          {libs.map((lib) => {
                            const active = editDraft.allowed_library_ids.includes(lib.library_key);
                            return (
                              <button
                                key={lib.library_key}
                                type="button"
                                onClick={() =>
                                  setEditDraft({
                                    ...editDraft,
                                    allowed_library_ids: toggleLib(editDraft.allowed_library_ids, lib.library_key),
                                  })
                                }
                                className={[
                                  'px-2.5 py-1 rounded-full border text-[11px] cursor-pointer transition-colors',
                                  active
                                    ? 'bg-[rgba(var(--accent-rgb),0.22)] border-[rgba(var(--ink-rgb),0.55)] text-white'
                                    : 'bg-white/[0.04] border-white/10 text-[var(--text-dim)]',
                                ].join(' ')}
                              >
                                {active ? '✓ ' : ''}{lib.name}
                              </button>
                            );
                          })}
                        </div>
                      ) : null}
                    </div>

                    <div className="flex justify-end gap-2">
                      <GlassCapsule size="sm" onClick={() => { setEditingId(null); setEditDraft(null); }}>
                        取消
                      </GlassCapsule>
                      <PrimaryCta size="sm" disabled={savingUser} onClick={() => void handleSaveEdit(u)}>
                        {savingUser ? '保存中…' : '保存权限'}
                      </PrimaryCta>
                    </div>
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>

      {/* 2. 全服在线设备监控 & 全局登录安全策略 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="glass-card p-6 space-y-4">
          <SectionHeader
            title="已登录设备"
            badge={`${sessions.length} 台`}
            action={
              <GlassCapsule size="sm" onClick={() => void refetchSessions()} disabled={loadingSessions}>
                <RefreshCw className={`w-3.5 h-3.5 ${loadingSessions ? 'animate-spin' : ''}`} />
              </GlassCapsule>
            }
          />
          {sessions.length === 0 ? (
            <div className="text-xs text-[var(--text-faint)]">当前没有其他已登录设备。</div>
          ) : (
            <div className="space-y-2 max-h-72 overflow-y-auto pr-0.5">
              {sessions.map((s) => {
                const refKey = s.session_ref || s.session_id || '';
                return (
                  <div
                    key={refKey}
                    className="px-3.5 py-2.5 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex items-center justify-between gap-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="font-semibold text-white truncate flex items-center gap-1.5">
                        <Monitor className="w-3.5 h-3.5 text-[var(--ink)] shrink-0" />
                        <span>{s.display_name || s.username}</span>
                        <span className="text-[11px] text-[var(--text-dim)] font-normal truncate">· {s.device_name}</span>
                      </div>
                      <div className="text-[10px] text-[var(--text-faint)] font-mono mt-0.5">
                        {s.ip} · 最近活跃 {String(s.last_seen_at || s.created_at || '').slice(0, 16).replace('T', ' ')}
                      </div>
                    </div>
                    <KickSessionButton
                      label={`${s.display_name || s.username} (${s.device_name})`}
                      onConfirm={async () => {
                        if (!refKey) return;
                        await revokeAuthSession(refKey);
                        pushToast(`已踢下线：${s.display_name || s.username} (${s.device_name})`, 'accent');
                        await Promise.all([refetchSessions(), refetchUsers()]);
                      }}
                    />
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="glass-card p-6 space-y-4">
          <SectionHeader title="登录安全策略" />
          <div className="space-y-3 text-xs">
            <label className="flex items-center justify-between gap-3 p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] cursor-pointer">
              <div>
                <div className="font-semibold text-white">外网访问时隐藏成员头像</div>
                <div className="text-[11px] text-[var(--text-faint)]">局域网内可点选头像登录，外网访问需手动输入账号密码</div>
              </div>
              <input
                type="checkbox"
                checked={Boolean(authSettings?.hide_users_on_wan ?? true)}
                onChange={async (e) => {
                  await updateAuthSettings({ hide_users_on_wan: e.target.checked });
                  pushToast('公网登录策略已更新', 'accent');
                  await refetchSettings();
                }}
                className="accent-[var(--accent)]"
              />
            </label>

            <label className="flex items-center justify-between gap-3 p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] cursor-pointer">
              <div>
                <div className="font-semibold text-white">全局关闭登录头像列表</div>
                <div className="text-[11px] text-[var(--text-faint)]">即使在局域网内也隐藏成员头像，始终手动输入用户名密码</div>
              </div>
              <input
                type="checkbox"
                checked={Boolean(authSettings?.hide_all_public_users ?? false)}
                onChange={async (e) => {
                  await updateAuthSettings({ hide_all_public_users: e.target.checked });
                  pushToast('全局登录策略已更新', 'accent');
                  await refetchSettings();
                }}
                className="accent-[var(--accent)]"
              />
            </label>

            <div className="p-3 rounded-xl bg-white/[0.04] border border-[var(--stroke)] flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="font-semibold text-white flex items-center gap-1.5">
                  <Shield className="w-3.5 h-3.5 text-[var(--ink)]" /> 同时在线设备超出上限时
                </div>
                <div className="text-[11px] text-[var(--text-faint)]">当成员登录设备超过限制时的处理方式</div>
              </div>
              <select
                value={authSettings?.session_limit_policy || 'evict_oldest'}
                onChange={async (e) => {
                  await updateAuthSettings({
                    session_limit_policy: e.target.value as 'evict_oldest' | 'reject',
                  });
                  pushToast('并发设备策略已更新', 'accent');
                  await refetchSettings();
                }}
                className="px-2.5 py-1.5 rounded-xl bg-white/[0.08] border border-[var(--stroke)] text-white text-xs"
              >
                <option value="evict_oldest" className="bg-[var(--bg-raised)]">自动挤掉最早设备</option>
                <option value="reject" className="bg-[var(--bg-raised)]">拒绝新设备登录</option>
              </select>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

const KickSessionButton: React.FC<{ label: string; onConfirm: () => Promise<void> }> = ({ label, onConfirm }) => {
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  return (
    <GlassCapsule
      size="sm"
      active={armed}
      disabled={busy}
      title={armed ? `再次点击确认将 ${label} 踢下线` : `将 ${label} 踢下线`}
      onClick={async () => {
        if (!armed) {
          setArmed(true);
          window.setTimeout(() => setArmed(false), 3500);
          return;
        }
        setBusy(true);
        try {
          await onConfirm();
        } finally {
          setBusy(false);
          setArmed(false);
        }
      }}
    >
      <Trash2 className="w-3 h-3" /> {busy ? '处理中…' : armed ? '再点确认' : '踢下线'}
    </GlassCapsule>
  );
};
