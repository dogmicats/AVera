import { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { BookmarkPlus, Check } from 'lucide-react';
import { transport } from '@/adapters/transport';
import { getAccountSessionKey, useApp } from '@/state/appStore';
import { downloadChoices, saveLink, transfersChanged, type SaveLink } from '@/api/downloads';
import { GlassCapsule } from '@/components/ui/GlassKit';

export function resourceLabel(value: string | undefined, fallback: string) {
  return value && !/(magnet:|ed2k:|https?:|urn:btih:|[0-9a-f]{32})/i.test(value) ? value : fallback;
}

export function SaveResource({ resource, compact }: { resource: SaveLink; compact?: boolean }) {
  const { authUser, bossMode, captureSession, transportCfg, pushToast } = useApp();
  const navigate = useNavigate();
  const allowed = Boolean(authUser && !bossMode && !transport.isDemoMode() &&
    (authUser.role === 'admin' || authUser.can_download !== false) &&
    /^(?:magnet:\?|ed2k:\/\/\|file\|)/i.test(resource.selected_uri));
  const user = authUser ? getAccountSessionKey(authUser, transportCfg) : 'anon';
  const { data, isError } = useQuery({
    queryKey: ['download-choices', user, transportCfg.serverBase], queryFn: downloadChoices,
    enabled: allowed, staleTime: 20000, retry: false,
  });
  const inFlight = useRef(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<{ user: string; uri: string }>();
  if (!allowed || isError || !data?.link_shelf) return null;
  const showLinks = () => navigate('/downloads?tab=links');
  const onSave = async () => {
    if (inFlight.current) return;
    const current = captureSession();
    inFlight.current = true;
    setBusy(true);
    try {
      const reply = await saveLink(resource);
      if (!current()) return;
      setSaved({ user, uri: resource.selected_uri });
      transfersChanged();
      pushToast(reply.created ? '链接已保存，尚未下载' : '链接已在收藏中', 'accent', {
        label: '查看链接收藏',
        run: () => { if (current()) showLinks(); },
      });
    } catch {
      if (current()) pushToast('未能保存，请重新选择这条资源，或先复制链接。', 'danger');
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };
  return saved?.user === user && saved.uri === resource.selected_uri
    ? <GlassCapsule size="sm" onClick={showLinks}><Check className="size-4" />查看收藏</GlassCapsule>
    : <GlassCapsule size="sm" disabled={busy} onClick={() => void onSave()}>
      <BookmarkPlus className="size-4" />{busy ? '保存中…' : compact ? '保存链接' : '保存链接到下载中心'}
    </GlassCapsule>;
}
