"""アプリの起動。"""

from __future__ import annotations

import sys

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from .main_window import APP_TITLE, MainWindow
from .settings import APPLICATION, ORGANIZATION


def main() -> int:
    app = QApplication(sys.argv)
    app.setOrganizationName(ORGANIZATION)
    app.setApplicationName(APPLICATION)
    app.setApplicationDisplayName(APP_TITLE)
    window = MainWindow()
    window.show()
    code = app.exec()
    # QApplication より先にウィンドウを確実に消す（逆順だと終了時に落ちることがある）。
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    del window
    return code
