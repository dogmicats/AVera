import { UIContext } from '@kit.ArkUI';

// One signed-in browsing session. Never serialize these private, temporary choices.
export const TONIGHT_EPOCH_KEY: string = 'averaTonightEpoch';

export enum TonightToggleResult {
  ADDED = 'added',
  REMOVED = 'removed',
  FULL = 'full',
  INVALID = 'invalid',
}

export class Tonight {
  static readonly MAX_ITEMS: number = 24;
  static readonly EPOCH_KEY: string = TONIGHT_EPOCH_KEY;

  private static _ids: number[] = [];
  private static _stamps: Map<number, number> = new Map<number, number>();
  private static _revision: number = 0;
  private static _epoch: number = 0;
  private static _detailsRevision: number = 0;

  static detailsRevision(): number { return Tonight._detailsRevision; }
  static detailChanged(id: number): void {
    if (Tonight.contains(id)) {
      Tonight._detailsRevision += 1;
      Tonight.touch();
    }
  }

  private static normalizeId(id: number): number {
    if (!Number.isFinite(id)) { return 0; }
    const n: number = Math.trunc(id);
    return n > 0 && n === id ? n : 0;
  }

  private static touch(): void {
    Tonight._revision += 1;
    Tonight._epoch += 1;
    AppStorage.setOrCreate<number>(Tonight.EPOCH_KEY, Tonight._epoch);
  }

  static revision(): number { return Tonight._revision; }
  static epoch(): number { return Tonight._epoch; }
  static count(): number { return Tonight._ids.length; }
  static isEmpty(): boolean { return Tonight._ids.length === 0; }
  static isFull(): boolean { return Tonight._ids.length >= Tonight.MAX_ITEMS; }
  static ids(): number[] { return Tonight._ids.slice(); }
  static contains(id: number): boolean {
    const n: number = Tonight.normalizeId(id);
    return n > 0 && Tonight._stamps.has(n);
  }

  static add(id: number): boolean {
    const n: number = Tonight.normalizeId(id);
    if (n <= 0) { return false; }
    if (Tonight._stamps.has(n)) { return true; }
    if (Tonight._ids.length >= Tonight.MAX_ITEMS) { return false; }
    Tonight._ids.push(n);
    Tonight._revision += 1;
    Tonight._stamps.set(n, Tonight._revision);
    Tonight._epoch += 1;
    AppStorage.setOrCreate<number>(Tonight.EPOCH_KEY, Tonight._epoch);
    return true;
  }

  // A swipe may only undo the entry it added. A later remove/add is a new choice.
  static undoAdd(id: number, stamp: number): void {
    if (stamp > 0 && Tonight._stamps.get(id) === stamp) { Tonight.remove(id); }
  }

  static toggleWithFeedback(id: number, ui: UIContext): void {
    const result: TonightToggleResult = Tonight.toggle(id);
    if (result === TonightToggleResult.INVALID) { return; }
    const message: string = result === TonightToggleResult.ADDED ? `已加入今晚候选（${Tonight.count()}）` :
      result === TonightToggleResult.REMOVED ? '已移出今晚候选' : '今晚已有 24 部，请先移出一部';
    try { ui.getPromptAction().showToast({ message: message, duration: 1600 }); } catch (_) {}
  }

  static remove(id: number): boolean {
    const n: number = Tonight.normalizeId(id);
    if (n <= 0 || !Tonight._stamps.has(n)) { return false; }
    const idx: number = Tonight._ids.indexOf(n);
    if (idx >= 0) { Tonight._ids.splice(idx, 1); }
    Tonight._stamps.delete(n);
    Tonight.touch();
    return true;
  }

  static toggle(id: number): TonightToggleResult {
    const n: number = Tonight.normalizeId(id);
    if (n <= 0) { return TonightToggleResult.INVALID; }
    if (Tonight.remove(n)) { return TonightToggleResult.REMOVED; }
    if (Tonight._ids.length >= Tonight.MAX_ITEMS) { return TonightToggleResult.FULL; }
    Tonight.add(n);
    return TonightToggleResult.ADDED;
  }

  static removeMissing(requestedIds: number[], keptIds: Set<number>, maxRevision?: number): number {
    let removed: number = 0;
    for (let i = 0; i < requestedIds.length; i++) {
      const n: number = Tonight.normalizeId(requestedIds[i]);
      if (n <= 0 || keptIds.has(n)) { continue; }
      const stamp: number | undefined = Tonight._stamps.get(n);
      if (stamp === undefined || (maxRevision !== undefined && stamp > maxRevision)) { continue; }
      const idx: number = Tonight._ids.indexOf(n);
      if (idx >= 0) { Tonight._ids.splice(idx, 1); }
      Tonight._stamps.delete(n);
      removed += 1;
    }
    if (removed > 0) { Tonight.touch(); }
    return removed;
  }

  static clear(): void {
    if (Tonight._ids.length === 0) { return; }
    Tonight._ids = [];
    Tonight._stamps.clear();
    Tonight.touch();
  }

  static reset(): void {
    Tonight._ids = [];
    Tonight._stamps.clear();
    Tonight.touch();
  }
}
