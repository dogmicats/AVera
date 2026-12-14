/**
 * 轻量生命周期定时器容器：统一托管组件的 `setTimeout` / `setInterval`，
 * 在 `aboutToDisappear()` / `onPageHide()` 中一行 `this.timers.clearAll()` 彻底清零，杜绝定时器泄漏。
 */
export class TimerBag {
  private timeouts: Set<number> = new Set<number>();
  private intervals: Set<number> = new Set<number>();
  private disposed: boolean = false;

  reset(): void {
    this.disposed = false;
  }

  after(fn: () => void, ms: number): number {
    if (this.disposed) {
      return -1;
    }
    const id: number = setTimeout(() => {
      this.timeouts.delete(id);
      if (!this.disposed) {
        fn();
      }
    }, ms);
    this.timeouts.add(id);
    return id;
  }

  every(fn: () => void, ms: number): number {
    if (this.disposed) {
      return -1;
    }
    const id: number = setInterval(() => {
      if (!this.disposed) {
        fn();
      }
    }, ms);
    this.intervals.add(id);
    return id;
  }

  cancelTimeout(id: number): void {
    if (id >= 0) {
      clearTimeout(id);
      this.timeouts.delete(id);
    }
  }

  cancelInterval(id: number): void {
    if (id >= 0) {
      clearInterval(id);
      this.intervals.delete(id);
    }
  }

  clearAll(): void {
    this.disposed = true;
    this.timeouts.forEach((id: number) => {
      clearTimeout(id);
    });
    this.timeouts.clear();
    this.intervals.forEach((id: number) => {
      clearInterval(id);
    });
    this.intervals.clear();
  }
}
