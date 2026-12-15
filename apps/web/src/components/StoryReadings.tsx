import React, { useRef } from 'react';
import { Check, ChevronDown, LoaderCircle, X } from 'lucide-react';
import type { Narrator, StoryPage, VoiceChoice } from '@/types/amane';

export const STORY_STYLE_OPTIONS = [
  { id: 'ultimate', label: '交织叙事', shortLabel: '交织叙事', desc: '多视角，每章一人讲，文风随情绪变化' },
  { id: 'light_novel', label: '轻小说', shortLabel: '轻小说', desc: '第三人称，跟着同一个人看完整个故事' },
  { id: 'diary_female', label: '女主视角', shortLabel: '女主视角', desc: '全篇由她讲，听见没说出口的念头' },
  { id: 'diary_male', label: '男主视角', shortLabel: '男主视角', desc: '全篇由他讲，看他看见了什么、错过了什么' },
  { id: 'erotica', label: '官能', shortLabel: '官能', desc: '贴近一个人的感官，写亲密中的变化' },
  { id: 'noir', label: '速览', shortLabel: '速览', desc: '短句分幕，快速读完情节' },
];

const voices: Record<Narrator, { label: string; hint: string }> = {
  female: { label: '女主视角', hint: '听她讲，那时她在想什么' },
  male: { label: '男主视角', hint: '从他看见和误解的地方读起' },
  third: { label: '第三人称', hint: '跟着人物，留意两个人之间的细节' },
};

type Props = {
  page: StoryPage;
  canWrite: boolean;
  busy: boolean;
  disabled: boolean;
  onChoose: (choice: VoiceChoice, write: boolean) => void;
};

/** The manuscript and alternatives all occupy the same space in the reader. */
export function ChapterVoicePicker({ page, canWrite, busy, disabled, onChoose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const voice = page.voice;
  if (!voice || (!canWrite && !voice.saved.length)) return null;
  const { position, origin, selected, saved } = voice;
  const choices: VoiceChoice[] = ['original', ...(Object.keys(voices) as Narrator[]).filter((key) =>
    key !== origin && (canWrite || saved.includes(key)))];
  const label = selected !== 'original' ? voices[selected].label : origin ? voices[origin].label : '原文';
  const needsWriting = (key: VoiceChoice) => key !== 'original' && !saved.includes(key);
  return (
    <>
      <button type="button" aria-haspopup="dialog" aria-label={`第 ${position} 章换视角，${label}`}
        data-testid={`chapter-voice-${position}`} disabled={disabled} onClick={() => dialog.current?.showModal()}
        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-[var(--card-hi)] text-xs text-[var(--ink)] hover:bg-[var(--soft)] cursor-pointer disabled:cursor-default">
        {busy ? <><LoaderCircle className="size-3.5 animate-spin" /> 正在切换本章</> : (
          <>{label}<span className="text-[var(--text-dim)]">换视角</span><ChevronDown className="size-3.5" /></>
        )}
      </button>
      <dialog ref={dialog} aria-label="本章换视角"
        onClick={(e) => { if (e.target === e.currentTarget) dialog.current?.close(); }}
        className="m-auto w-[min(94vw,430px)] max-h-[90dvh] overflow-y-auto rounded-3xl bg-[var(--bg-root)] text-white border border-[var(--stroke-hi)] shadow-2xl backdrop:bg-black/70 p-0">
        <section className="p-5 sm:p-6">
          <header className="flex items-start gap-3 mb-5">
            <div className="min-w-0 flex-1">
              <p className="text-xs text-[var(--ink)] truncate">第 {position} 章 · {page.title}</p>
              <h3 className="mt-1.5 text-xl font-semibold">这一章，换谁来讲？</h3>
            </div>
            <button type="button" aria-label="继续阅读" onClick={() => dialog.current?.close()}
              className="p-2 text-[var(--text-dim)] hover:text-white cursor-pointer"><X className="size-5" /></button>
          </header>
          <div className="space-y-2">
            {choices.map((key) => {
              const active = key === selected;
              const write = needsWriting(key);
              return (
                <button type="button" key={key} aria-pressed={active} disabled={active || disabled}
                  className="flex gap-3 items-center text-left w-full p-3.5 rounded-2xl bg-[var(--card-hi)] enabled:hover:bg-[var(--soft)] aria-pressed:ring-1 aria-pressed:ring-[var(--ink)] enabled:cursor-pointer"
                  onClick={() => { dialog.current?.close(); onChoose(key, write); }}>
                  <span className="min-w-0 grow">
                    <span className="block font-medium text-sm">{key === 'original' ? (origin ? `原文 · ${voices[origin].label}` : '原文') : voices[key].label}</span>
                    <span className="block text-xs leading-5 text-[var(--text-dim)] mt-1">
                      {key === 'original' ? '保留这一稿原来的叙述' : voices[key].hint}
                    </span>
                  </span>
                  <span className="flex items-center gap-1 text-xs font-medium text-[var(--ink)] shrink-0">
                    {active ? <><Check className="size-4" /> 正在读</> : key === 'original' ? '切回原文' : write ? '写这一章' : '直接切换'}
                  </span>
                </button>
              );
            })}
          </div>
          <p className="text-xs leading-5 text-[var(--text-dim)] mt-4">
            {choices.some(needsWriting) ? '点「写这一章」会把本章和前后章衔接处交给写作模型，可能消耗额度。' : ''}
            只改变你读到的这一章。写过的视角随时切换，原文一直保留。
          </p>
        </section>
      </dialog>
    </>
  );
}
