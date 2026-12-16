import React from 'react';
import { Camera, Loader2 } from 'lucide-react';

export type FrameAsCoverProps = {
  readFrame: () => HTMLVideoElement | null;
  save: (dataUrl: string) => Promise<void>;
};

export function FrameAsCover({ readFrame, save }: FrameAsCoverProps) {
  const [busy, setBusy] = React.useState(false);
  const [msg, setMsg] = React.useState('');
  const busyRef = React.useRef(false);
  const aliveRef = React.useRef(true);
  React.useEffect(() => { aliveRef.current = true; return () => { aliveRef.current = false; }; }, []);
  const handleClick = async () => {
    if (busyRef.current) return;
    const video = readFrame();
    if (!video || video.error || video.readyState < 2 || video.seeking || video.networkState === 3) { setMsg('当前画面尚未就绪，请等待画面稳定后再试'); return; }
    const vw = video.videoWidth;
    const vh = video.videoHeight;
    if (!Number.isFinite(vw) || !Number.isFinite(vh) || vw <= 0 || vh <= 0) { setMsg('当前画面尺寸无效，暂无法读取'); return; }
    const srcKey = video.currentSrc || video.src;
    const maxSide = Math.max(vw, vh);
    const scale = maxSide > 1280 ? 1280 / maxSide : 1;
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(vw * scale));
    canvas.height = Math.max(1, Math.round(vh * scale));
    let dataUrl = '';
    try {
      const ctx = canvas.getContext('2d');
      if (!ctx) { setMsg('当前环境暂不支持读取画面'); return; }
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      dataUrl = canvas.toDataURL('image/jpeg', 0.86);
      if (!dataUrl.startsWith('data:image/jpeg;base64,') || dataUrl.length <= 32) { setMsg('无法生成封面图片，请稍后再试'); return; }
    } catch (err) {
      const tainted = (err instanceof DOMException || err instanceof Error) && err.name === 'SecurityError';
      setMsg(tainted ? '当前视频源受跨域限制，无法读取画面' : '无法读取当前画面，请稍后再试');
      return;
    } finally { canvas.width = 0; canvas.height = 0; }
    busyRef.current = true; setBusy(true); setMsg('');
    try {
      await save(dataUrl);
      if (aliveRef.current && readFrame() === video && (video.currentSrc || video.src) === srcKey) setMsg('已更新封面');
    } catch { if (aliveRef.current && readFrame() === video && (video.currentSrc || video.src) === srcKey) setMsg('封面保存未完成，请稍后再试'); }
    finally { busyRef.current = false; if (aliveRef.current) setBusy(false); }
  };
  return (
    <div className='space-y-1'>
      <button type='button' disabled={busy} onClick={handleClick} className='w-full flex items-center justify-between flex-wrap gap-x-2 gap-y-0.5 px-3 py-2 rounded-lg border border-[var(--stroke)] bg-[var(--soft)] text-left transition-opacity disabled:opacity-60 cursor-pointer disabled:cursor-not-allowed'>
        <span className='flex items-center gap-2 min-w-0'>{busy ? <Loader2 className='w-3.5 h-3.5 shrink-0 animate-spin text-[var(--ink)]' /> : <Camera className='w-3.5 h-3.5 shrink-0 text-[var(--ink)]' />}<span className='text-xs font-medium text-[var(--ink)] truncate'>{busy ? '正在保存封面…' : '用当前画面作封面'}</span></span>
        <span className='text-[11px] text-[var(--text-dim)]'>仅用于我的片库，不另读影片</span>
      </button>
      {msg ? <p role='status' aria-live='polite' className='text-[11px] text-[var(--text-dim)] px-0.5'>{msg}</p> : null}
    </div>
  );
}
