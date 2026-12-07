// 計測モード（--bench-ops）: 決まった操作を順に行い（Python 版の bench_gui.py と同じ手順。タグ python-final に残してある）、
// 操作ごとに「見えているセルが全部描かれるまで」の秒数を 1 行の JSON で記録する。
import type { Action, Snapshot } from "./api";

export interface OpsHooks {
  run: (action: Action) => Promise<unknown>;
  /** 今の表の、見えているセルが全部描かれるまで待つ（全部つなげている間も待つ） */
  waitShown: () => Promise<void>;
  snapshot: () => Snapshot | null;
  log: (message: string) => void;
}

export async function runOps({ run, waitShown, snapshot, log }: OpsHooks): Promise<void> {
  const emit = (record: object) => log(JSON.stringify(record));
  const tabIndex = (number: string) => snapshot()?.tabs.findIndex((t) => t.number === number) ?? -1;
  const step = async (name: string, action: () => Promise<unknown>) => {
    const start = performance.now();
    await action();
    await waitShown();
    const table = snapshot()?.table;
    // 同じ状態になったかを Python 版と突き合わせるため、表の大きさも書く
    emit({ name, seconds: [(performance.now() - start) / 1000], shape: table ? [table.rowCount, table.columns.length] : null });
  };
  const act = (action: Action) => () => run(action);

  await step("OC_100 のタブへ", act({ kind: "selectTab", index: tabIndex("100") }));
  await step("変化した行だけ オン", act({ kind: "setChangeFilter", on: true }));
  await step("変化した行だけ オフ", act({ kind: "setChangeFilter", on: false }));
  await step("変化したセルを強調 オン", act({ kind: "setChangeHighlight", on: true }));
  await step("変化したセルを強調 オフ", act({ kind: "setChangeHighlight", on: false }));
  await step("列名フィルタ「1」", act({ kind: "setFilterText", text: "1" }));
  await step("列名フィルタを消す", act({ kind: "setFilterText", text: "" }));
  await step("補助 CSV を差し込む オン", act({ kind: "setAuxInsert", on: true }));
  await step("補助 CSV を差し込む オフ", act({ kind: "setAuxInsert", on: false }));
  await step("OC_8 のタブへ", act({ kind: "selectTab", index: tabIndex("8") }));
  await step("タブを 30 個順に", async () => {
    const count = Math.min(30, snapshot()?.tabs.length ?? 0);
    for (let i = 0; i < count; i++) {
      await run({ kind: "selectTab", index: i });
      await waitShown();
    }
  });
  await step("全部つなげて表示", act({ kind: "setCombined", on: true }));
  await step("変化した行だけ オン（つなげた表）", act({ kind: "setChangeFilter", on: true }));
  await step("変化した行だけ オフ（つなげた表）", act({ kind: "setChangeFilter", on: false }));
  emit({ name: "done" });
}
