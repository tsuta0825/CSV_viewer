// 設定画面（メニューの「設定」→「設定…」、Ctrl+,）。Python 版の settings_dialog.py に当たる。
//
// 「表示」: 表の文字サイズとテーマ。「日本語名」: C のソースや CSV から列の日本語名を取る。
// 「補助 CSV」: 差し込む補助 CSV。「試験パターン」: xlsm の読み方と色。「その他」: 読み込むファイル名の形。
// OK を押すまで、ここでの変更はアプリに反映しない。
import { message } from "@tauri-apps/plugin-dialog";
import { type ReactNode, useEffect, useRef, useState } from "react";

import {
  checkInput,
  type DialogData,
  type Entry,
  exportNames,
  importNames,
  isDir,
  loadCNames,
  type LoadedNames,
  type SettingsChange,
  type SpecialColumn,
  type ThemeKey,
} from "./api";
import { Dialog } from "./dialogs";
import {
  addHiddenColumn,
  type AuxColumn,
  auxColumnList,
  auxFileNote,
  baseName,
  describeFilePattern,
  moveItem,
  parentFolder,
  showColumnName,
} from "./editing";
import { chooseOpenFile, chooseSaveFile, ListBox, useColorChooser, usePrompt } from "./editors";
import { textColorFor } from "./layout";

const DEFAULT_FILE_PATTERN = "OC_#.csv";
const DEFAULT_ROW_PREFIX = "補";
const C_FILTERS = [
  { name: "C のソース", extensions: ["c", "h", "cpp"] },
  { name: "すべてのファイル", extensions: ["*"] },
];
const CSV_FILTERS = [
  { name: "CSV", extensions: ["csv"] },
  { name: "すべてのファイル", extensions: ["*"] },
];

const TABS = [
  ["display", "表示"],
  ["names", "日本語名"],
  ["aux", "補助 CSV"],
  ["pattern", "試験パターン"],
  ["other", "その他"],
] as const;
type Tab = (typeof TABS)[number][0];

export interface SettingsResult {
  fontSize: number;
  theme: ThemeKey;
  change: SettingsChange;
}

/** 候補から選べて、手でも書ける列名の欄（Qt の編集できる QComboBox）。 */
function KeyCombo(props: {
  id: string;
  value: string;
  candidates: string[];
  placeholder: string;
  onChange: (value: string) => void;
}) {
  return (
    <>
      <input
        className="edit"
        list={props.id}
        value={props.value}
        placeholder={props.placeholder}
        title={`列名は完全に一致する列（大文字小文字・前後の空白も区別する）。${props.placeholder}`}
        onChange={(event) => props.onChange(event.target.value)}
      />
      <datalist id={props.id}>
        {props.candidates.map((name) => (
          <option key={name} value={name} label={showColumnName(name)} />
        ))}
      </datalist>
    </>
  );
}

function Field(props: { label: string; children: ReactNode }) {
  return (
    <>
      <label>{props.label}</label>
      <div className="row">{props.children}</div>
    </>
  );
}

function ColorButton(props: { color: string; onClick: () => void }) {
  return (
    <button
      type="button"
      className="button color-button"
      style={{ background: props.color, color: textColorFor(props.color) }}
      onClick={props.onClick}
    >
      {props.color}
    </button>
  );
}

export function SettingsDialog(props: {
  data: DialogData;
  fontSize: number;
  defaultFontSize: number;
  minFontSize: number;
  maxFontSize: number;
  theme: ThemeKey;
  onDone: (result: SettingsResult | null, folder: string) => void;
}) {
  const { data } = props;
  const [tab, setTab] = useState<Tab>("display");
  const folder = useRef(data.setsFileFolder || data.lastFolder);
  const [prompt, ask] = usePrompt();
  const [colorChooser, chooseColor] = useColorChooser();
  const mainColumns = data.columns.slice(0, data.fixedCount);

  // ---- 表示 ----
  const [fontSize, setFontSize] = useState(props.fontSize);
  const [theme, setTheme] = useState<ThemeKey>(props.theme);

  // ---- 日本語名 ----
  const [structType, setStructType] = useState(data.cSourceSpec.structType);
  const [arrayName, setArrayName] = useState(data.cSourceSpec.arrayName);
  const [columnField, setColumnField] = useState(data.cSourceSpec.columnField);
  const [japaneseField, setJapaneseField] = useState(data.cSourceSpec.japaneseField);
  const [cFile, setCFile] = useState(data.cSourceFile);
  const [names, setNames] = useState<Entry[]>(data.names);
  const [nameSearch, setNameSearch] = useState("");
  const [status, setStatus] = useState<{ text: string; error: boolean }>({ text: "", error: false });
  const spec = () => ({
    structType: structType.trim() || data.cSourceSpec.structType,
    arrayName: arrayName.trim() || data.cSourceSpec.arrayName,
    columnField,
    japaneseField,
  });

  // ---- 補助 CSV ----
  const [auxFile, setAuxFile] = useState(data.aux.fileName);
  const [auxProblem, setAuxProblem] = useState<string | null>(null);
  const [mainKey, setMainKey] = useState(data.aux.mainKey);
  const [auxKey, setAuxKey] = useState(data.aux.auxKey);
  const [headerPrefix, setHeaderPrefix] = useState(data.aux.headerPrefix);
  const [rowPrefix, setRowPrefix] = useState(data.aux.rowPrefix);
  const [auxColumns, setAuxColumns] = useState<AuxColumn[]>(() =>
    auxColumnList(data.auxColumns, data.aux.hiddenColumns),
  );
  const [selAux, setSelAux] = useState<string[]>([]);
  const [hideText, setHideText] = useState("");
  useEffect(() => {
    let live = true;
    void checkInput("auxFileName", auxFile).then((problem) => live && setAuxProblem(problem));
    return () => {
      live = false;
    };
  }, [auxFile]);

  // ---- 試験パターン ----
  const [sheet, setSheet] = useState(data.pattern.sheet);
  const [timeCell, setTimeCell] = useState(data.pattern.timeCell);
  const [columnCell, setColumnCell] = useState(data.pattern.columnCell);
  const [timeColumn, setTimeColumn] = useState(data.pattern.timeColumn);
  const [patternColor, setPatternColor] = useState(data.pattern.color);
  const [specials, setSpecials] = useState<SpecialColumn[]>(() =>
    data.pattern.special.map((s) => ({ column: s.column, colors: s.colors.map(([v, c]) => [v, c]) })),
  );
  const [specialRow, setSpecialRow] = useState(specials.length > 0 ? 0 : -1);
  const [valueRow, setValueRow] = useState(-1);
  const valueRefs = useRef<(HTMLInputElement | null)[]>([]);
  const focusValue = useRef(-1);
  useEffect(() => {
    if (focusValue.current >= 0) {
      valueRefs.current[focusValue.current]?.focus();
      focusValue.current = -1;
    }
  });
  const special = specialRow >= 0 && specialRow < specials.length ? specials[specialRow] : null;
  const setColors = (colors: [string, string][]) =>
    setSpecials(specials.map((s, i) => (i === specialRow ? { ...s, colors } : s)));

  // ---- その他 ----
  const [filePattern, setFilePattern] = useState(data.filePattern);
  const [patternProblem, setPatternProblem] = useState<string | null>(null);
  const effectivePattern = filePattern.trim() || DEFAULT_FILE_PATTERN;
  useEffect(() => {
    let live = true;
    void checkInput("filePattern", effectivePattern).then((problem) => live && setPatternProblem(problem));
    return () => {
      live = false;
    };
  }, [effectivePattern]);

  const patternEdit = useRef<HTMLInputElement>(null);
  const auxFileEdit = useRef<HTMLInputElement>(null);
  const timeCellEdit = useRef<HTMLInputElement>(null);
  const columnCellEdit = useRef<HTMLInputElement>(null);

  // ---- 日本語名の取得・インポート／エクスポート ----

  const replaceNames = (result: LoadedNames, source: string) => {
    setNames(result.entries);
    setStatus({
      text: `${source} から ${result.entries.length} 件を取得しました（追加 ${result.added} 件、変更 ${result.changed} 件、削除 ${result.removed} 件）。OK を押すと保存します。`,
      error: false,
    });
  };
  const startDir = async (pathText = "") => {
    const parent = parentFolder(pathText);
    return parent && (await isDir(parent)) ? parent : folder.current;
  };
  const chooseCFile = async () => {
    const path = await chooseOpenFile("C のソースファイルを選ぶ", await startDir(cFile.trim()), C_FILTERS);
    if (path !== null) setCFile(path);
  };
  const fetchFromC = async () => {
    const path = cFile.trim();
    if (!path) {
      setStatus({ text: "C のソースファイルを選んでください。", error: true });
      return;
    }
    try {
      replaceNames(await loadCNames(path, spec(), names), baseName(path));
    } catch (error) {
      setStatus({ text: `${baseName(path)} から取得できませんでした: ${String(error)}`, error: true });
    }
  };
  const importFrom = async () => {
    const path = await chooseOpenFile("日本語名のインポート", await startDir(), CSV_FILTERS);
    if (path === null) return;
    try {
      const result = await importNames(path, names);
      folder.current = parentFolder(path);
      replaceNames(result, baseName(path));
    } catch (error) {
      setStatus({ text: `${baseName(path)} を読み込めませんでした: ${String(error)}`, error: true });
    }
  };
  const exportTo = async () => {
    const title = "日本語名のエクスポート";
    const path = await chooseSaveFile(title, await startDir(), "日本語名.csv", CSV_FILTERS);
    if (path === null) return;
    try {
      await exportNames(path, names);
    } catch (error) {
      await message(`書き出せませんでした。\n${String(error)}`, { title, kind: "warning" });
      return;
    }
    folder.current = parentFolder(path);
    setStatus({ text: `${names.length} 件を ${path} に書き出しました。`, error: false });
  };

  // ---- 特殊な列 ----

  const askSpecialName = async (title: string, current = "") => {
    const name = await ask(title, "特殊な列の列名（完全一致）:", current);
    if (name === null || !name.trim()) return null;
    if (name !== current && specials.some((s) => s.column === name)) {
      await message(`「${showColumnName(name)}」はもう一覧にあります。`, { title, kind: "info" });
      return null;
    }
    return name;
  };
  const showSpecial = (next: SpecialColumn[], index: number) => {
    setSpecials(next);
    setSpecialRow(next.length > 0 ? Math.max(-1, Math.min(index, next.length - 1)) : -1);
    setValueRow(-1);
  };

  // ---- OK ----

  const accept = async () => {
    const fail = async (to: Tab, edit: HTMLInputElement | null, text: string) => {
      setTab(to);
      requestAnimationFrame(() => edit?.focus());
      await message(text, { title: "設定", kind: "warning" });
    };
    let problem = await checkInput("filePattern", effectivePattern);
    if (problem) return fail("other", patternEdit.current, `読み込むファイル名の形が正しくありません。\n${problem}`);
    problem = await checkInput("auxFileName", auxFile);
    if (problem) return fail("aux", auxFileEdit.current, `補助 CSV のファイル名が正しくありません。\n${problem}`);
    for (const [text, edit] of [
      [timeCell, timeCellEdit],
      [columnCell, columnCellEdit],
    ] as const) {
      problem = await checkInput("cell", text);
      if (problem) return fail("pattern", edit.current, `試験パターンのセルの場所が正しくありません。\n${problem}`);
    }
    const keyName = (text: string) => (text.trim() ? text : "");
    props.onDone(
      {
        fontSize,
        theme,
        change: {
          cSourceFile: cFile.trim(),
          cSourceSpec: spec(),
          names,
          filePattern: effectivePattern,
          aux: {
            fileName: auxFile.trim(),
            mainKey: keyName(mainKey),
            auxKey: keyName(auxKey),
            headerPrefix,
            rowPrefix,
            hiddenColumns: auxColumns.filter((c) => !c.shown).map((c) => c.name),
          },
          pattern: {
            sheet,
            timeCell: timeCell.trim().toUpperCase(),
            columnCell: columnCell.trim().toUpperCase(),
            timeColumn: keyName(timeColumn),
            color: patternColor,
            special: specials,
          },
        },
      },
      folder.current,
    );
  };

  const needle = nameSearch.trim().toLowerCase();
  const shownNames = needle
    ? names.filter(([c, j]) => c.toLowerCase().includes(needle) || j.toLowerCase().includes(needle))
    : names;

  return (
    <Dialog title="設定" width={720} height={560} onClose={() => props.onDone(null, folder.current)}>
      <div className="tab-strip">
        {TABS.map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={key === tab ? "page-tab selected" : "page-tab"}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="page">
        {tab === "display" && (
          <div className="form">
            <Field label="文字サイズ:">
              <input
                className="edit spin"
                type="number"
                min={props.minFontSize}
                max={props.maxFontSize}
                value={fontSize}
                onChange={(event) =>
                  setFontSize(
                    Math.max(props.minFontSize, Math.min(props.maxFontSize, Number(event.target.value) || props.minFontSize)),
                  )
                }
              />
              <span>pt</span>
              <button type="button" className="button" onClick={() => setFontSize(props.defaultFontSize)}>
                標準に戻す（{props.defaultFontSize} pt）
              </button>
            </Field>
            <div className="dialog-label span-form">
              表のセル・行番号・列見出しの文字サイズです。見ながら変えるときは、表の上での Ctrl+ホイール、Ctrl++ / Ctrl+-、メニューの「表示」も使えます。
            </div>
            <Field label="テーマ:">
              <select className="combo" value={theme} onChange={(event) => setTheme(event.target.value as ThemeKey)}>
                <option value="auto">自動（Windows の設定に合わせる）</option>
                <option value="light">ライト</option>
                <option value="dark">ダーク</option>
              </select>
            </Field>
            <div className="dialog-label span-form">画面の明るさです。メニューの「表示」→「テーマ」でも変えられます。</div>
          </div>
        )}

        {tab === "names" && (
          <div className="column-page">
            <div className="dialog-label">
              C のソースの「型名 配列名[] = {"{"} {"{...}"}, ... {"}"};」から、各要素の決まった位置にある "..." を列名と日本語名として取得します。取得した日本語名は覚えておくので、C のファイルがなくても表示できます。
            </div>
            <div className="row">
              <span>型名:</span>
              <input className="edit stretch" value={structType} onChange={(e) => setStructType(e.target.value)} />
              <span>配列名:</span>
              <input className="edit stretch" value={arrayName} onChange={(e) => setArrayName(e.target.value)} />
              <span>列名:</span>
              <input
                className="edit spin"
                type="number"
                min={1}
                max={999}
                value={columnField}
                onChange={(e) => setColumnField(Math.max(1, Math.min(999, Number(e.target.value) || 1)))}
              />
              <span>番目</span>
              <span>日本語名:</span>
              <input
                className="edit spin"
                type="number"
                min={1}
                max={999}
                value={japaneseField}
                onChange={(e) => setJapaneseField(Math.max(1, Math.min(999, Number(e.target.value) || 1)))}
              />
              <span>番目</span>
            </div>
            <div className="row">
              <input
                className="edit stretch"
                placeholder="C のソースファイル（.c）"
                value={cFile}
                onChange={(e) => setCFile(e.target.value)}
              />
              <button type="button" className="button" onClick={() => void chooseCFile()}>
                参照…
              </button>
              <button type="button" className="button" onClick={() => void fetchFromC()}>
                C ファイルから取得
              </button>
            </div>
            {status.text && <div className={status.error ? "dialog-label error" : "dialog-label"}>{status.text}</div>}
            <input
              className="edit"
              type="search"
              placeholder="列名・日本語名で検索（部分一致）"
              value={nameSearch}
              onChange={(e) => setNameSearch(e.target.value)}
            />
            <div className="names-table">
              <table>
                <thead>
                  <tr>
                    <th>列名</th>
                    <th>日本語名</th>
                  </tr>
                </thead>
                <tbody>
                  {shownNames.map(([column, japanese], i) => (
                    <tr key={i}>
                      <td>{column}</td>
                      <td>{japanese}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="row">
              <span className="stretch">{needle ? `${shownNames.length} / ${names.length} 件` : `${names.length} 件`}</span>
              <button
                type="button"
                className="button"
                title="CSV（1 列目が列名、2 列目が日本語名）から取り込み、一覧を入れ替える"
                onClick={() => void importFrom()}
              >
                日本語名のインポート…
              </button>
              <button
                type="button"
                className="button"
                disabled={names.length === 0}
                title="一覧を CSV に書き出す（Excel で開けます）"
                onClick={() => void exportTo()}
              >
                日本語名のエクスポート…
              </button>
            </div>
          </div>
        )}

        {tab === "aux" && (
          <div className="form">
            <div className="dialog-label span-form">
              「補助 CSV を差し込む」（Ctrl+R）で、メインの表の行の間に補助 CSV の行を、キーの値の順で差し込みます。メインの表は並べ替えません。キーは両方とも数値なら数値の順、そうでなければ文字列の順で比べます。キーが同じなら補助の行はメインの行の後ろです。
            </div>
            <Field label="ファイル名:">
              <input
                ref={auxFileEdit}
                className="edit stretch"
                placeholder="例: event.csv、event_#.csv（空欄なら使わない）"
                value={auxFile}
                onChange={(e) => setAuxFile(e.target.value)}
              />
            </Field>
            <div className={auxProblem ? "dialog-label span-form error" : "dialog-label span-form"}>
              {auxFileNote(auxFile, auxProblem)}
            </div>
            <Field label="メインのキー列:">
              <KeyCombo
                id="main-key"
                value={mainKey}
                candidates={mainColumns}
                placeholder="空欄なら補助のキー列と同じ名前の列（なければ 1 列目）"
                onChange={setMainKey}
              />
            </Field>
            <Field label="補助のキー列:">
              <KeyCombo
                id="aux-key"
                value={auxKey}
                candidates={data.auxColumns ?? []}
                placeholder="空欄ならメインのキー列と同じ名前の列（なければ 1 列目）"
                onChange={setAuxKey}
              />
            </Field>
            <Field label="見出しの頭の文字:">
              <input
                className="edit stretch"
                placeholder="空欄なら列名そのまま（例: [補助] ）"
                value={headerPrefix}
                onChange={(e) => setHeaderPrefix(e.target.value)}
              />
            </Field>
            <Field label="行番号の頭の文字:">
              <input
                className="edit stretch"
                placeholder={`例: ${DEFAULT_ROW_PREFIX}`}
                value={rowPrefix}
                onChange={(e) => setRowPrefix(e.target.value)}
              />
            </Field>
            <div className="dialog-label span-form">
              補助 CSV の列（キー列を除く）は、固定列のすぐ右に並びます。チェックを外した列は表示しません。
              {data.auxColumns === null &&
                "今のフォルダに補助 CSV が見つからないので、表示しない列名は手で追加してください。"}
            </div>
            <div className="span-form">
              <ListBox
                className="aux-columns"
                items={auxColumns.map((c) => ({
                  key: c.name,
                  text: c.missing ? `${showColumnName(c.name)}（補助 CSV にない列）` : showColumnName(c.name),
                  italic: c.missing,
                  checked: c.shown,
                  title: "チェックを外した列は表示しない",
                }))}
                selected={selAux}
                onSelect={setSelAux}
                onCheck={(key, on) => setAuxColumns(auxColumns.map((c) => (c.name === key ? { ...c, shown: on } : c)))}
              />
            </div>
            <div className="row span-form">
              <input
                className="edit stretch"
                placeholder="表示しない列名を入れて追加"
                value={hideText}
                onChange={(e) => setHideText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && hideText.trim()) {
                    setAuxColumns(addHiddenColumn(auxColumns, hideText));
                    setHideText("");
                  }
                }}
              />
              <button
                type="button"
                className="button"
                onClick={() => {
                  if (!hideText.trim()) return;
                  setAuxColumns(addHiddenColumn(auxColumns, hideText));
                  setHideText("");
                }}
              >
                追加
              </button>
            </div>
          </div>
        )}

        {tab === "pattern" && (
          <div className="form">
            <div className="dialog-label span-form">
              「行の色」→「試験パターン取り込み…」（または xlsm のドラッグ＆ドロップ）で、xlsm から時刻と列名を読みます。値が 1 つ以上ある列を優先列として左に並べ、時刻の行に色をつけます。時刻は時・分・秒だけで比べます（日付は無視し、秒より細かいところは切り捨てます）。
            </div>
            <Field label="シート名:">
              <input
                className="edit stretch"
                placeholder="空欄ならいちばん左のシート"
                value={sheet}
                onChange={(e) => setSheet(e.target.value)}
              />
            </Field>
            <Field label="時刻の先頭のセル:">
              <input
                ref={timeCellEdit}
                className="edit stretch"
                title="ここから下へ、最初の空欄の手前まで時刻を読む"
                value={timeCell}
                onChange={(e) => setTimeCell(e.target.value)}
              />
            </Field>
            <Field label="列名の先頭のセル:">
              <input
                ref={columnCellEdit}
                className="edit stretch"
                title="ここから右へ、最初の空欄の手前まで列名を読む"
                value={columnCell}
                onChange={(e) => setColumnCell(e.target.value)}
              />
            </Field>
            <Field label="メインの時刻の列:">
              <KeyCombo
                id="time-column"
                value={timeColumn}
                candidates={mainColumns}
                placeholder="空欄なら補助 CSV のメインのキー列と同じ列"
                onChange={setTimeColumn}
              />
            </Field>
            <Field label="塗る色（標準）:">
              <ColorButton
                color={patternColor}
                onClick={() =>
                  void chooseColor("試験パターンの色", patternColor).then((c) => c !== null && setPatternColor(c))
                }
              />
            </Field>
            <div className="dialog-label span-form">
              特殊な列（列名で指定）は優先列に入れず、その値ごとに時刻の行の色を変えます。値がないか、一覧にない値の時刻は標準の色です。上の列ほど優先します。
            </div>
            <div className="side-body span-form special-list">
              <ListBox
                items={specials.map((s, i) => ({ key: String(i), text: showColumnName(s.column) }))}
                selected={special ? [String(specialRow)] : []}
                onSelect={(keys) => {
                  setSpecialRow(Number(keys[0]));
                  setValueRow(-1);
                }}
              />
              <div className="side-buttons">
                <button
                  type="button"
                  className="button"
                  onClick={() =>
                    void askSpecialName("特殊な列を追加").then((name) => {
                      if (name !== null) showSpecial([...specials, { column: name, colors: [] }], specials.length);
                    })
                  }
                >
                  追加…
                </button>
                <button
                  type="button"
                  className="button"
                  onClick={() => {
                    if (special === null) return;
                    void askSpecialName("名前を変更", special.column).then((name) => {
                      if (name !== null)
                        showSpecial(
                          specials.map((s, i) => (i === specialRow ? { ...s, column: name } : s)),
                          specialRow,
                        );
                    });
                  }}
                >
                  名前を変更…
                </button>
                <button
                  type="button"
                  className="button"
                  onClick={() => special && showSpecial(specials.filter((_, i) => i !== specialRow), specialRow)}
                >
                  削除
                </button>
                <button
                  type="button"
                  className="button"
                  onClick={() => {
                    const moved = moveItem(specials, specialRow, -1);
                    if (moved !== specials) showSpecial(moved, specialRow - 1);
                  }}
                >
                  上へ
                </button>
                <button
                  type="button"
                  className="button"
                  onClick={() => {
                    const moved = moveItem(specials, specialRow, 1);
                    if (moved !== specials) showSpecial(moved, specialRow + 1);
                  }}
                >
                  下へ
                </button>
              </div>
            </div>
            <div className="dialog-label span-form">
              {special ? `「${showColumnName(special.column)}」の値と色` : "特殊な列を追加すると、ここで値と色を決められます。"}
            </div>
            <div className="side-body span-form special-values">
              <div className={special ? "names-table" : "names-table disabled"}>
                <table>
                  <thead>
                    <tr>
                      <th>値</th>
                      <th>色（クリックで変更）</th>
                    </tr>
                  </thead>
                  <tbody>
                    {special?.colors.map(([value, color], i) => (
                      <tr key={i} className={i === valueRow ? "selected" : ""} onMouseDown={() => setValueRow(i)}>
                        <td>
                          <input
                            ref={(el) => {
                              valueRefs.current[i] = el;
                            }}
                            className="edit cell-edit"
                            value={value}
                            onFocus={() => setValueRow(i)}
                            onChange={(e) =>
                              setColors(special.colors.map((p, k) => (k === i ? [e.target.value, p[1]] : p)))
                            }
                          />
                        </td>
                        <td>
                          <ColorButton
                            color={color}
                            onClick={() =>
                              void chooseColor("値の色", color).then((c) => {
                                if (c !== null) setColors(special.colors.map((p, k) => (k === i ? [p[0], c] : p)));
                              })
                            }
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="side-buttons">
                <button
                  type="button"
                  className="button"
                  disabled={special === null}
                  onClick={() => {
                    if (special === null) return;
                    focusValue.current = special.colors.length;
                    setValueRow(special.colors.length);
                    setColors([...special.colors, ["", patternColor]]);
                  }}
                >
                  値を追加
                </button>
                <button
                  type="button"
                  className="button"
                  disabled={special === null}
                  onClick={() => {
                    if (special === null || valueRow < 0 || valueRow >= special.colors.length) return;
                    setColors(special.colors.filter((_, k) => k !== valueRow));
                    setValueRow(-1);
                  }}
                >
                  値を削除
                </button>
              </div>
            </div>
          </div>
        )}

        {tab === "other" && (
          <div className="form">
            <Field label="読み込むファイル名:">
              <input
                ref={patternEdit}
                className="edit stretch"
                placeholder={DEFAULT_FILE_PATTERN}
                value={filePattern}
                onChange={(e) => setFilePattern(e.target.value)}
              />
            </Field>
            <div className={patternProblem ? "dialog-label span-form error" : "dialog-label span-form"}>
              {patternProblem ??
                `フォルダ直下の ${describeFilePattern(effectivePattern)} を番号順のタブで表示します。# が番号の部分です（例: OC_#.csv、LOG_#.csv、OC_#_result.csv）。大文字小文字は区別しません。空欄なら標準の ${DEFAULT_FILE_PATTERN}。OK を押すと今のフォルダを読み直します。`}
            </div>
          </div>
        )}
      </div>
      <div className="buttons">
        <button type="button" className="button default" onClick={() => void accept()}>
          OK
        </button>
        <button type="button" className="button" onClick={() => props.onDone(null, folder.current)}>
          キャンセル
        </button>
      </div>
      {prompt}
      {colorChooser}
    </Dialog>
  );
}
