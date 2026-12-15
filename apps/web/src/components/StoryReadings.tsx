import React, { useEffect, useRef, useState } from 'react';
import { BookOpen, X } from 'lucide-react';
import { formatMs } from '@/adapters/player';
import type { StoryPage, StoryReading } from '@/types/amane';

export const STORY_STYLE_OPTIONS = [
  { id: 'ultimate', label: '交织叙事', shortLabel: '交织叙事', desc: '多视角，每章一人讲，文风随情绪变化' },
  { id: 'light_novel', label: '轻小说', shortLabel: '轻小说', desc: '第三人称，跟着同一个人看完整个故事' },
  { id: 'diary_female', label: '女主视角', shortLabel: '女主视角', desc: '全篇由她讲，听见没说出口的念头' },
  { id: 'diary_male', label: '男主视角', shortLabel: '男主视角', desc: '全篇由他讲，看他看见了什么、错过了什么' },
  { id: 'erotica', label: '官能', shortLabel: '官能', desc: '贴近一个人的感官，写亲密中的变化' },
  { id: 'noir', label: '速览', shortLabel: '速览', desc: '短句分幕，快速读完情节' },
];

function name(style: string) {
  return STORY_STYLE_OPTIONS.find((opt) => opt.id === style)?.label || '其他写法';
}

function tabName(opt: StoryReading, original: string) {
  if (opt.previous) return '上一稿';
  if (opt.style === original) return '当前稿';
  return name(opt.style);
}

function Prose({ title, text, time }: { title: string; text: string; time: number }) {
  return (
    <article className="space-y-3">
      <h3 className="font-semibold text-[var(--ink)] flex items-center justify-between gap-2">
        {title}
        <span className="text-xs text-[var(--text-dim)] tabular-nums">{formatMs(time)}</span>
      </h3>
      {text.split(/\n+/).filter(Boolean).map((para, i) => (
        <p key={i} className="text-[15px] leading-8 tracking-wide break-words">{para}</p>
      ))}
    </article>
  );
}

export function StoryReadings({ page, style, previous }: { page: StoryPage; style: string; previous: boolean }) {
  const [selected, select] = useState<number | null>(null);
  const panel = useRef<HTMLDialogElement>(null);
  const copy = useRef<HTMLDivElement>(null);
  const choices = page.readings || [];
  const first = choices.findIndex((alt) =>
    (page.pov !== 'female' && alt.style === 'diary_female') || (page.pov !== 'male' && alt.style === 'diary_male'));
  const current = selected == null ? undefined : choices[selected];
  const open = selected !== null;
  useEffect(() => {
    if (!open) return;
    const dialog = panel.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, [open]);
  useEffect(() => { copy.current?.scrollTo({ top: 0 }); }, [selected]);
  if (!choices.length) return null;
  const hasOther = choices.some((opt) => opt.style !== style);
  const same = previous ? '上一稿' : name(style);
  const activate = (pos: number) => select(pos);
  return (
    <div>
      <button type="button" className="inline-flex items-center gap-2 text-sm font-medium rounded-full py-2 px-3 text-[var(--ink)] bg-[var(--card-hi)] hover:bg-white/10 cursor-pointer"
        onClick={() => activate(first >= 0 ? first : 0)} aria-haspopup="dialog">
        <BookOpen className="size-4" />
        {hasOther ? '同幕对读' : previous ? '对照当前稿' : '对照上一稿'}
        {first >= 0 && <span className="text-[var(--text-dim)] text-xs">{choices[first].style === 'diary_female' ? '她怎么想' : '他怎么想'}</span>}
      </button>
      {open && (
        <dialog ref={panel} aria-label="同幕对读" onCancel={() => select(null)}
          onClick={(e) => { if (e.target === e.currentTarget) select(null); }}
          className="m-auto rounded-3xl w-[min(94vw,1040px)] max-h-[88dvh] p-0 bg-[var(--bg-root)] text-white border border-[var(--stroke-hi)] shadow-2xl backdrop:bg-black/70">
          <div className="flex flex-col max-h-[87dvh]">
            <header className="p-4 sm:p-6 space-y-3 border-b border-[var(--stroke)] bg-[var(--card-hi)]">
              <div className="flex items-center justify-between gap-2">
                <strong>同幕对读</strong>
                <button type="button" onClick={() => select(null)} className="inline-flex gap-1.5 items-center text-sm text-[var(--text-dim)] hover:text-white cursor-pointer p-1">
                  回到原段 <X className="size-4" />
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <button type="button" aria-pressed={selected === -1} onClick={() => activate(-1)}
                  className="md:hidden py-2 px-3 rounded-full text-xs bg-[var(--card-hi)] aria-pressed:text-[var(--ink)] aria-pressed:ring-1 cursor-pointer">
                  {same}
                </button>
                {choices.map((choice, i) => (
                  <button key={choice.style} type="button" aria-pressed={selected === i} onClick={() => activate(i)}
                    className="py-2 px-3 rounded-full text-xs bg-[var(--card-hi)] hover:bg-white/10 aria-pressed:text-[var(--ink)] aria-pressed:ring-1 cursor-pointer">
                    {tabName(choice, style)}
                  </button>
                ))}
              </div>
            </header>
            <div className="min-h-0 flex-1 grid md:grid-cols-2">
              <div className={`min-h-0 overflow-y-auto overscroll-contain p-5 sm:p-7 md:border-r border-[var(--stroke)] ${selected === -1 ? '' : 'hidden md:block'}`}>
                <p className="text-xs mb-4 text-[var(--text-dim)]">正在读 · {same}</p>
                <Prose title={page.title} time={page.start_ms} text={page.narration} />
              </div>
              {current && (
                <div ref={copy} className="min-h-0 overflow-y-auto overscroll-contain p-5 sm:p-7 space-y-5">
                  <p className="text-xs text-[var(--text-dim)]">
                    {tabName(current, style)} · {current.passages.length > 1 ? `对应 ${current.passages.length} 幕` : '同一时段'}
                  </p>
                  {current.passages.map((part) => (
                    <Prose key={part.number} title={part.title} text={part.narration} time={part.start_ms} />
                  ))}
                </div>
              )}
            </div>
          </div>
        </dialog>
      )}
    </div>
  );
}
