// 計測モード（--bench）: 縦・横に速くスクロールして、1 コマの時間と、読み込み中のセルが見えたコマの数を記録する。

export interface BenchHooks {
  scroller: HTMLElement;
  /** 前のコマから今までに、まだ届いていないセルを描こうとした数（数えたら 0 に戻す） */
  takeLoadingCount: () => number;
  /** 先頭の 3 行 × 5 列を選んでコピーする */
  copySample: () => Promise<void>;
  log: (message: string) => void;
}

export async function runBench({ scroller, takeLoadingCount, copySample, log }: BenchHooks): Promise<void> {
  const measure = (label: string, step: () => void, count: number) =>
    new Promise<void>((resolve) => {
      const times: number[] = [];
      let loadingFrames = 0;
      let last = performance.now();
      let frame = 0;
      const tick = () => {
        const now = performance.now();
        if (frame > 0) times.push(now - last);
        last = now;
        if (takeLoadingCount() > 0 && frame > 0) loadingFrames++;
        if (frame >= count) {
          times.sort((a, b) => a - b);
          const average = times.reduce((a, b) => a + b, 0) / times.length;
          const p95 = times[Math.floor(times.length * 0.95)];
          log(
            `bench ${label}: 平均 ${average.toFixed(1)} ms/コマ, 95% ${p95.toFixed(1)} ms, ` +
              `最大 ${times[times.length - 1].toFixed(1)} ms, 読み込み中が見えたコマ ${loadingFrames}/${count}`,
          );
          resolve();
          return;
        }
        step();
        frame++;
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
  await measure("縦に速く（1 コマ 900px）", () => (scroller.scrollTop += 900), 300);
  scroller.scrollTop = 0;
  await measure("縦にゆっくり（1 コマ 60px）", () => (scroller.scrollTop += 60), 300);
  await measure("横に速く（1 コマ 600px）", () => (scroller.scrollLeft += 600), 200);
  await measure("ページ送り（1 コマ 1 画面）", () => (scroller.scrollTop += scroller.clientHeight), 200);
  scroller.scrollTop = 0;
  scroller.scrollLeft = 0;
  await copySample();
}
