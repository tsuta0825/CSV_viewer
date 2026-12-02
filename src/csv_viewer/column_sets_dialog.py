"""列セットの管理ダイアログ（名前の変更・削除・並べ替え・今の並びで上書き）。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from .column_sets import (
    MAX_SHORTCUT_SETS,
    ColumnSet,
    conflicting_names,
    export_text,
    find_by_name,
    merge_sets,
    parse_import_text,
)

FILE_FILTER = "列セット (*.json);;すべてのファイル (*)"
DEFAULT_EXPORT_NAME = "列セット.json"
EMPTY_GUIDE = (
    "列セットはまだありません。\n"
    "「列セットのインポート…」でファイルから取り込むか、\n"
    "「列」→「今の並びを列セットに保存…」で作れます。"
)


def describe_columns(columns: list[str]) -> str:
    return "、".join(columns) if columns else "（優先列なし）"


class ColumnSetsDialog(QDialog):
    def __init__(
        self,
        sets: list[ColumnSet],
        current_priority: list[str],
        parent=None,
        file_folder: str = "",
    ):
        super().__init__(parent)
        self.setWindowTitle("列セットの管理")
        self.resize(620, 440)
        self._sets = [ColumnSet(s.name, list(s.columns)) for s in sets]
        self._current_priority = list(current_priority)
        self.file_folder = file_folder  # インポート／エクスポートのダイアログの初期フォルダ

        intro = QLabel(
            f"上から {MAX_SHORTCUT_SETS} 個までのセットは Ctrl+1〜Ctrl+{MAX_SHORTCUT_SETS} で"
            "切り替えられます。Ctrl+0 で優先列を外します。"
        )
        intro.setWordWrap(True)

        self.list = QListWidget(self)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setWordWrap(True)
        self.list.currentRowChanged.connect(self._update_buttons)

        self.up = QPushButton("上へ")
        self.down = QPushButton("下へ")
        self.rename = QPushButton("名前を変更…")
        self.overwrite = QPushButton("今の並びで上書き")
        self.overwrite.setToolTip("今の優先列: " + describe_columns(self._current_priority))
        self.delete = QPushButton("削除")
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        self.rename.clicked.connect(self._rename)
        self.overwrite.clicked.connect(self._overwrite)
        self.delete.clicked.connect(self._delete)
        self.import_button = QPushButton("列セットのインポート…")
        self.import_button.setToolTip("ファイルから列セットを取り込む")
        self.export_button = QPushButton("列セットのエクスポート…")
        self.export_button.setToolTip("一覧のすべての列セットをファイルに書き出す")
        self.import_button.clicked.connect(self._choose_import)
        self.export_button.clicked.connect(self._choose_export)

        side = QVBoxLayout()
        for button in (self.up, self.down, self.rename, self.overwrite):
            button.setAutoDefault(False)
            side.addWidget(button)
        side.addSpacing(16)
        for button in (self.import_button, self.export_button):
            button.setAutoDefault(False)
            side.addWidget(button)
        side.addStretch(1)
        self.delete.setAutoDefault(False)
        side.addWidget(self.delete)

        body = QHBoxLayout()
        body.addWidget(self.list, 1)
        body.addLayout(side)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(body, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addWidget(buttons)

        self._refresh(0 if self._sets else -1)

    def sets(self) -> list[ColumnSet]:
        return [ColumnSet(s.name, list(s.columns)) for s in self._sets]

    def _refresh(self, select: int) -> None:
        self.list.clear()
        for i, column_set in enumerate(self._sets):
            key = f"Ctrl+{i + 1}" if i < MAX_SHORTCUT_SETS else "ショートカットなし"
            self.list.addItem(
                f"{i + 1}. {column_set.name}   [{key}]\n    {describe_columns(column_set.columns)}"
            )
        if self._sets:
            self.list.setCurrentRow(max(0, min(select, len(self._sets) - 1)))
        else:  # 0 件のときは、選べない案内の行を出す
            guide = QListWidgetItem(EMPTY_GUIDE)
            guide.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(guide)
        self._update_buttons()

    def _update_buttons(self, *_args) -> None:
        row = self.list.currentRow()
        has = 0 <= row < len(self._sets)
        self.up.setEnabled(has and row > 0)
        self.down.setEnabled(has and row < len(self._sets) - 1)
        for button in (self.rename, self.delete):
            button.setEnabled(has)
        self.overwrite.setEnabled(has and bool(self._current_priority))
        self.export_button.setEnabled(bool(self._sets))

    def _move(self, step: int) -> None:
        row = self.list.currentRow()
        target = row + step
        if 0 <= row < len(self._sets) and 0 <= target < len(self._sets):
            self._sets[row], self._sets[target] = self._sets[target], self._sets[row]
            self._refresh(target)

    def _rename(self) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self._sets):
            return
        name, ok = QInputDialog.getText(
            self, "名前を変更", "セットの名前:", text=self._sets[row].name
        )
        name = name.strip()
        if not ok or not name or name == self._sets[row].name:
            return
        if find_by_name(self._sets, name) is not None:
            QMessageBox.warning(self, "名前を変更", f"「{name}」という名前のセットは既にあります。")
            return
        self._sets[row].name = name
        self._refresh(row)

    def _overwrite(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._sets) and self._current_priority:
            self._sets[row].columns = list(self._current_priority)
            self._refresh(row)

    def _delete(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._sets):
            del self._sets[row]
            self._refresh(row)

    # ---- インポート／エクスポート ----

    def _start_path(self, file_name: str = "") -> str:
        folder = self.file_folder if self.file_folder and Path(self.file_folder).is_dir() else ""
        return str(Path(folder) / file_name) if folder and file_name else folder or file_name

    def _choose_export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "列セットのエクスポート", self._start_path(DEFAULT_EXPORT_NAME), FILE_FILTER
        )
        if path:
            self.export_to(Path(path))

    def _choose_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "列セットのインポート", self._start_path(), FILE_FILTER
        )
        if path:
            self.import_from(Path(path))

    def export_to(self, path: Path) -> bool:
        try:
            path.write_text(export_text(self._sets), encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, "列セットのエクスポート", f"書き出せませんでした。\n{error}")
            return False
        self.file_folder = str(path.parent)
        QMessageBox.information(
            self, "列セットのエクスポート", f"{len(self._sets)} 個の列セットを書き出しました。\n{path}"
        )
        return True

    def import_from(self, path: Path) -> bool:
        """取り込んだら True。ダイアログを OK で閉じたときに保存される。"""
        try:
            incoming = parse_import_text(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError) as error:
            QMessageBox.warning(self, "列セットのインポート", f"読み込めませんでした。\n{error}")
            return False
        self.file_folder = str(path.parent)
        conflicts = conflicting_names(self._sets, incoming)
        overwrite = False
        if conflicts:
            choice = self._ask_conflict(conflicts)
            if choice is None:
                return False
            overwrite = choice == "overwrite"
        self._sets = merge_sets(self._sets, incoming, overwrite)
        self._refresh(self.list.currentRow())
        self.status.setText(
            f"{path.name} から {len(incoming)} 個の列セットを取り込みました。OK を押すと保存します。"
        )
        return True

    def _ask_conflict(self, names: list[str]) -> str | None:
        return ask_import_conflict(self, "列セットのインポート", "列セット", names)


def ask_import_conflict(parent, title: str, label: str, names: list[str]) -> str | None:
    """取り込むものと同じ名前があるとき。"overwrite"／"rename"／None（やめる）。"""
    shown = "、".join(f"「{n}」" for n in names[:5]) + (" ほか" if len(names) > 5 else "")
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(title)
    box.setText(f"同じ名前の{label}が {len(names)} 個あります: {shown}")
    box.setInformativeText("上書きすると、今の中身はファイルの中身に置き換わります。")
    overwrite = box.addButton("上書き", QMessageBox.ButtonRole.AcceptRole)
    rename = box.addButton("別の名前で追加", QMessageBox.ButtonRole.ActionRole)
    box.addButton("やめる", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(rename)
    box.exec()
    clicked = box.clickedButton()
    if clicked is overwrite:
        return "overwrite"
    if clicked is rename:
        return "rename"
    return None
