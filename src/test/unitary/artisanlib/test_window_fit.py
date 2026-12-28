"""No window larger than the screen or partly off it (artisanlib/window_fit.py)."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QRect
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QVBoxLayout

from artisanlib.window_fit import fit, install, placed

SCREEN = QRect(0, 0, 1254, 665) # a 3840x2160 laptop screen at 175 %, less the taskbar


def application() -> QApplication:
    app:QCoreApplication|None = QApplication.instance()
    return app if isinstance(app, QApplication) else QApplication([])


def test_a_window_that_fits_stays() -> None:
    frame = QRect(100, 50, 600, 400)
    assert placed(frame, SCREEN) == frame


def test_too_tall_is_as_tall_as_the_screen() -> None:
    assert placed(QRect(300, -40, 600, 900), SCREEN) == QRect(300, 0, 600, 665)


def test_over_an_edge_is_moved_inside() -> None:
    assert placed(QRect(1000, 500, 600, 400), SCREEN) == QRect(654, 265, 600, 400)
    assert placed(QRect(-30, -30, 600, 400), SCREEN) == QRect(0, 0, 600, 400)


def test_a_screen_not_at_the_origin() -> None:
    second = QRect(1254, 100, 800, 600)
    assert placed(QRect(1900, 650, 1000, 700), second) == QRect(1254, 100, 800, 600)


def test_a_dialog_that_asks_for_more_than_the_screen_has_its_button_in_reach() -> None:
    app = application()
    screen = app.primaryScreen()
    assert screen is not None
    available = screen.availableGeometry()
    dlg = QDialog()
    layout = QVBoxLayout(dlg)
    text = QLabel('\n'.join(f'line {n}' for n in range(400))) # far taller than any screen
    button = QPushButton('Apply')
    layout.addWidget(text)
    layout.addWidget(button)
    dlg.show()
    app.processEvents()
    assert dlg.frameGeometry().height() > available.height() # the case: its button is under the screen
    assert fit(dlg)
    app.processEvents()
    assert available.contains(dlg.frameGeometry())
    assert available.contains(QRect(button.mapToGlobal(button.rect().topLeft()), button.size()))
    assert not fit(dlg) # nothing left to do
    dlg.close()


def test_installed_it_fits_a_window_as_it_is_shown() -> None:
    app = application()
    screen = app.primaryScreen()
    assert screen is not None
    available = screen.availableGeometry()
    watcher = install(app)
    try:
        dlg = QDialog()
        dlg.resize(available.width() + 300, available.height() + 300)
        dlg.move(available.right() - 50, available.bottom() - 50)
        dlg.show()
        for _ in range(5):
            app.processEvents()
        assert available.contains(dlg.frameGeometry())
        dlg.close()
    finally:
        app.removeEventFilter(watcher)
