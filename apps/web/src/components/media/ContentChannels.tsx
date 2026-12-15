import { GlassCapsule } from '@/components/ui/GlassKit';
import type { ClientConfig } from '@/types/amane';

type Channels = NonNullable<ClientConfig['content_types']>;

const labels: Record<string, string> = {
  jav: 'JAV', cn_selfie: '国产自拍/网黄', western: '欧美', anime: '里番',
  comic_3d: '3D/AI漫剧', cn_studio: '国产厂牌', cn: '国产', fc2: 'FC2', clip: '小视频',
};

export function channelLabel(key: string, channels?: Channels) {
  return channels?.find((c) => c.key === key)?.label || labels[key] || key;
}

export function ContentChannels({ channels, value, onChange, total, children }: {
  channels: Channels;
  value: string;
  onChange: (key: string) => void;
  total?: number;
  children?: React.ReactNode;
}) {
  const visible = channels.filter((c) => c.count > 0);
  if (!visible.length && !value && !children) return null;
  // The server's legacy "cn" category already includes every "cn_studio" title.
  const hasCn = visible.some((c) => c.key === 'cn');
  const count = total ?? visible.reduce((sum, c) => sum + (hasCn && c.key === 'cn_studio' ? 0 : c.count), 0);
  return (
    <div role="group" aria-label="内容频道" className={children ? "flex flex-wrap min-w-0 items-center gap-1.5" : "flex min-w-0 flex-1 gap-2 overflow-x-auto py-1.5"}>
      {[{ key: '', label: '全部', count }, ...visible].map((c) => (
        <GlassCapsule size={children ? 'sm' : undefined} key={c.key} active={value === c.key} aria-pressed={value === c.key}
          className="shrink-0" onClick={() => onChange(c.key)}>
          {c.label}
          <span className={`rounded-full px-1.5 text-[11px] tabular-nums ${value === c.key
            ? 'bg-[var(--accent)] text-[var(--on-accent)]' : 'bg-[var(--stroke)] text-[var(--text-dim)]'}`}>
            {c.count.toLocaleString()}
          </span>
        </GlassCapsule>
      ))}
      {children}
    </div>
  );
}
