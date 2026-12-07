// ダイアログの中の決まり（画面を持たないので試験しやすい）。Python 版の各ダイアログと同じ結果にする。
import type { ColorRule, ColumnSet, Condition, Operator } from "./api";

/** 「列名（日本語名）」。日本語名がなければ列名だけ。 */
export function columnLabel(name: string, japanese: Record<string, string>): string {
  const text = japanese[name];
  return text ? `${name}（${text}）` : name;
}

/** 列名か日本語名に、検索の文字が含まれるか（大文字小文字は区別しない）。 */
export function matchesSearch(needle: string, name: string, japanese: Record<string, string>): boolean {
  const text = needle.trim().toLowerCase();
  return name.toLowerCase().includes(text) || (japanese[name] ?? "").toLowerCase().includes(text);
}

/** 前後に空白のある列名は引用符で囲んで見せる（Python 版の show_column_name）。 */
export function showColumnName(name: string): string {
  return name !== name.trim() ? `"${name}"` : name;
}

/** 同じ名前の 2 つ目からを捨てる（並びはそのまま）。 */
export function unique(names: string[]): string[] {
  return [...new Set(names)];
}

/** index の項目を step だけ動かした並び（動かせなければそのまま）。 */
export function moveItem<T>(items: T[], index: number, step: number): T[] {
  const target = index + step;
  if (index < 0 || index >= items.length || target < 0 || target >= items.length) return items;
  const result = [...items];
  [result[index], result[target]] = [result[target], result[index]];
  return result;
}

export function findByName(sets: ColumnSet[], name: string): number {
  return sets.findIndex((s) => s.name === name);
}

/** 「除外リスト3」のような、まだない名前（番号は件数＋1 から）。 */
export function nextNumberedName(sets: ColumnSet[], base: string): string {
  let number = sets.length + 1;
  while (findByName(sets, `${base}${number}`) >= 0) number += 1;
  return `${base}${number}`;
}

/** 列セットの列の並び（なければ「（優先列なし）」）。 */
export function describeColumns(columns: string[]): string {
  return columns.length > 0 ? columns.join("、") : "（優先列なし）";
}

/** 取り込むものと同じ名前があるときの文（5 個まで並べる）。 */
export function conflictText(label: string, names: string[]): string {
  const shown = names.slice(0, 5).map((n) => `「${n}」`).join("、") + (names.length > 5 ? " ほか" : "");
  return `同じ名前の${label}が ${names.length} 個あります: ${shown}`;
}

/** 変化率の書き方（1 桁の小数と %）。 */
export function formatRate(rate: number): string {
  return `${(rate * 100).toFixed(1)}%`;
}

/** 除外する列の一覧の 1 行。 */
export interface Excluded {
  name: string;
  checked: boolean;
}

/**
 * 自動検出。変化率が threshold %以上の列を、変化率の高い順にチェック付きで入れる。
 * すでに一覧にあってチェックがなければチェックを付ける。新しく入れた（チェックした）列名も返す。
 */
export function autoDetect(
  rates: { name: string; rate: number }[],
  threshold: number,
  excluded: Excluded[],
): { excluded: Excluded[]; added: string[] } {
  const limit = threshold / 100;
  const seen = new Set<string>();
  const candidates = rates
    .filter((r) => !seen.has(r.name) && seen.add(r.name) && r.rate >= limit - 1e-12)
    .sort((a, b) => b.rate - a.rate)
    .map((r) => r.name);
  const result = excluded.map((e) => ({ ...e }));
  const added: string[] = [];
  for (const name of candidates) {
    const found = result.find((e) => e.name === name);
    if (found === undefined) {
      result.push({ name, checked: true });
      added.push(name);
    } else if (!found.checked) {
      found.checked = true;
      added.push(name);
    }
  }
  return { excluded: result, added };
}

// ---- 色のルール ----

export const DEFAULT_RULE_COLOR = "#ffd54f";

export function valueCount(op: string, operators: Operator[]): number {
  return operators.find((o) => o.op === op)?.values ?? 1;
}

/** 条件の説明（Python 版の Condition.describe）。 */
export function describeCondition(condition: Condition, operators: Operator[]): string {
  const label = operators.find((o) => o.op === condition.op)?.label ?? condition.op;
  switch (valueCount(condition.op, operators)) {
    case 0:
      return `${condition.column} ${label}`;
    case 2:
      return `${condition.column} が ${condition.value}〜${condition.value2}`;
    default:
      return `${condition.column} が ${condition.value} ${label}`;
  }
}

/** ルールの説明（条件を「 かつ 」、どれかを満たすルールなら「 または 」でつなぐ）。 */
export function describeRule(rule: ColorRule, operators: Operator[]): string {
  if (rule.conditions.length === 0) return "（条件なし）";
  return rule.conditions.map((c) => describeCondition(c, operators)).join(rule.match_any ? " または " : " かつ ");
}

export function newCondition(column: string): Condition {
  return { column, op: "equals", value: "", value2: "" };
}

/** 「追加」で作るルール（名前は「ルール{件数＋1}」、条件は最初の列）。 */
export function newRule(rules: ColorRule[], columns: string[]): ColorRule {
  return {
    name: `ルール${rules.length + 1}`,
    color: DEFAULT_RULE_COLOR,
    conditions: [newCondition(columns[0] ?? "")],
    enabled: true,
    match_any: false,
  };
}

// ---- ファイルの場所 ----

/** ファイルを選ぶダイアログで最初に出す場所（フォルダがあればその中の file_name）。 */
export function startPath(folder: string, folderExists: boolean, fileName = ""): string | undefined {
  const base = folderExists ? folder : "";
  if (base && fileName) return `${base.replace(/[\\/]+$/, "")}\\${fileName}`;
  return base || fileName || undefined;
}

/** パスの親のフォルダ。 */
export function parentFolder(path: string): string {
  const index = Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/"));
  return index > 0 ? path.slice(0, index) : "";
}

/** パスのファイル名。 */
export function baseName(path: string): string {
  return path.slice(Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/")) + 1);
}

// ---- 設定 ----

/** ファイル名の形の呼び方（'OC_#.csv' → 'OC_数字.csv'）。 */
export function describeFilePattern(pattern: string): string {
  return pattern.trim().replaceAll("#", "数字");
}

/** 補助 CSV のファイル名の説明（おかしければ problem）。 */
export function auxFileNote(name: string, problem: string | null): string {
  const text = name.trim();
  if (problem) return problem;
  if (!text) return "空欄のときは差し込みを使いません。";
  if (text.includes("#")) {
    return `開いたフォルダの直下の ${text.replaceAll("#", "数字")} を番号の順につなげて、1 つの補助 CSV として使います。`;
  }
  return `開いたフォルダの直下の ${text} を使います（大文字小文字は区別しない）。`;
}

/** 補助 CSV の列の一覧（見つかった列を先に、表示しない列で見つからないものを後に）。 */
export interface AuxColumn {
  name: string;
  shown: boolean;
  missing: boolean;
}

export function auxColumnList(known: string[] | null, hidden: string[]): AuxColumn[] {
  const list: AuxColumn[] = (known ?? []).map((name) => ({ name, shown: !hidden.includes(name), missing: false }));
  for (const name of hidden) {
    if (!(known ?? []).includes(name)) list.push({ name, shown: false, missing: known !== null });
  }
  return list;
}

/** 表示しない列名を足す（一覧にあればチェックを外すだけ）。 */
export function addHiddenColumn(list: AuxColumn[], name: string): AuxColumn[] {
  if (!name.trim()) return list;
  if (list.some((c) => c.name === name)) return list.map((c) => (c.name === name ? { ...c, shown: false } : c));
  return [...list, { name, shown: false, missing: false }];
}

/** 色の絞り込みの一覧で color を押したあとに残す色（null は絞り込みをやめる）。
 * 絞り込んでいなければその色だけにし、絞り込み中なら足し引きする（全部外したらやめる）。 */
export function toggleColor(colors: { color: string; checked: boolean }[], color: string): string[] | null {
  const checked = colors.filter((c) => c.checked).map((c) => c.color);
  const next = checked.includes(color) ? checked.filter((c) => c !== color) : [...checked, color];
  return next.length === 0 ? null : next;
}
