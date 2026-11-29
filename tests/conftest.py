"""テスト全体で QApplication を 1 つだけ作って使い回す。

終了時に Qt のウィンドウが残ったまま Python が後片付けをすると、プロセスが落ちることがある。
そのため、最後にウィンドウを削除し、削除待ちのオブジェクトを片付けてから終わる。
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])


def flush_deleted_objects() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()


@pytest.fixture(scope="session")
def app():
    return _APP


@pytest.fixture(scope="session", autouse=True)
def _delete_widgets_at_end():
    yield
    for widget in QApplication.topLevelWidgets():
        widget.close()
        widget.deleteLater()
    flush_deleted_objects()
