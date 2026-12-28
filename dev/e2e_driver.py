"""Runs Artisan from source and operates it like a person would during a roast, against the FZ94
simulator (dev/fz94_sim.py), to test the complete capture pipeline end to end.

Started by dev/e2e-test.ps1, which prepares an isolated settings profile (E2E) pointing MODBUS at the simulator.
Taps and slider drags are delivered as real Qt mouse events, some tagged as coming from a touchscreen (as Qt
delivers touch on these widgets) and some from a mouse. Every scripted action is written to driver-<stamp>.jsonl
as ground truth for dev/e2e_verify.py.

Usage (from the repository root, environment prepared by e2e-test.ps1):
    python dev/e2e_driver.py --speed 4 --port 5020
"""

import argparse
import datetime
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'src'))
os.chdir(REPO / 'src')

from PyQt6.QtCore import Qt, QPoint, QPointF, QTimer, QEvent # noqa: E402
from PyQt6.QtGui import QMouseEvent, QPointingDevice, QPointingDeviceUniqueId, QInputDevice # noqa: E402
from PyQt6.QtWidgets import QAbstractButton, QApplication, QWidget, QSlider, QStyle, QStyleOptionSlider # noqa: E402
from pymodbus.client import ModbusTcpClient # noqa: E402

# roast time (s) of the scripted actions, matching the simulator's curve (DRY 329 s, FCs 540 s, DROP 680 s)
DRY_AT, FCS_AT, DROP_AT = 329, 540, 680

# Keeps the test's Artisan above every other window. The screen is recorded and the recording is checked: with a
# window left in front (a full-screen browser, on the first update run with the screen unlocked) the recording showed
# only that window, and the update was refused. No focus is taken: the taps are Qt events sent to the widgets.
# Returns whether the window is topmost (True where there is nothing to do: not Windows)
def keep_on_top(window: QWidget) -> bool:
    ok = True
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.SetWindowPos.restype = wintypes.BOOL
        hwnd = wintypes.HWND(int(window.winId()))
        def topmost() -> bool:
            return bool(user32.GetWindowLongPtrW(hwnd, -20) & 0x8) # GWL_EXSTYLE, WS_EX_TOPMOST
        if not topmost():
            user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10) # HWND_TOPMOST; no size, move or activation
        ok = topmost()
    return ok


PLAN_BEAN = 'E2E Plan Bean' # the bean of the roast plan e2e-test.ps1 writes for the run
TARGET_LEVEL = 2 # the roast level to drop at, set in the roast setup: City+ (index into artisanlib.roast_level.ROAST_LEVELS)


class Driver:
    def __init__(self, speed: float, port: int, out: Path, maximize: bool = False, faults: str = '') -> None:
        self.speed = speed
        self.maximize = maximize
        # faults injected by the simulator, eg. 'drop=25:10:3;reject=22:8193:250;dropwrite=23:4'
        self.faults = faults
        self.rejects = {tuple(int(x) for x in f.split('=', 1)[1].split(':')) for f in faults.split(';') if f.startswith('reject=')}
        # slaves whose 1st, (every+1)th, ... write the simulator leaves unanswered: pymodbus must get them through on a repeat
        self.write_drops = {int(f.split('=', 1)[1].split(':')[0]) for f in faults.split(';') if f.startswith('dropwrite=')}
        self.writes: list[tuple[int, int, int, bool]] = [] # outcome of every MODBUS write (device, register, value, confirmed)
        self.port = port
        self.sim = ModbusTcpClient('127.0.0.1', port=port)
        self.out = out.open('a', encoding='utf-8', buffering=1)
        self.out_dir = out.parent # full-resolution screenshots of Artisan's own window go next to the driver log
        self.aw: Any = None
        # parented to the application so it is destroyed with it and never outlives Qt on exit
        self.touch = QPointingDevice('e2e touchscreen', 4242, QInputDevice.DeviceType.TouchScreen,
            QPointingDevice.PointerType.Finger, QInputDevice.Capability.Position, 10, 0, '', QPointingDeviceUniqueId(), QApplication.instance())
        self.mouse = QPointingDevice.primaryPointingDevice()
        self.steps: list[tuple[str, Callable[[], bool]]] = []
        self.step_started = 0.0
        self.charged_at: float | None = None
        self.failures: list[str] = []
        self.agent_replies = 0
        self.tasting_roast = ''

    # The driver presses ON and sends fan and drum commands, so it must only ever run against the simulator. The
    # launcher (e2e-test.ps1) builds a settings profile that points there and checks it; this is the driver's own
    # check, on the settings Artisan actually loaded, so a mistake in the launcher or a run by hand under the roaster's
    # profile cannot reach the real roaster. Returns why not, or '' when all is well.
    def not_the_simulator(self, aw: Any) -> str:
        profile = os.environ.get('ARTISAN_SETTINGS_PROFILE', '')
        if profile != 'E2E':
            return f"the settings profile is {profile or 'the default'!r}, not 'E2E'"
        modbus = aw.modbus
        if int(modbus.type) != 3: # 3: MODBUS TCP (0-2 are the serial modes, the roaster is RTU on a COM port)
            return f'MODBUS type is {modbus.type} (port {modbus.comport}), not TCP'
        if str(modbus.host).strip() not in {'127.0.0.1', 'localhost'} or int(modbus.port) != self.port:
            return f'MODBUS points at {modbus.host}:{modbus.port}, not the simulator on 127.0.0.1:{self.port}'
        return ''

    def record(self, action: str, **data: Any) -> None:
        now = time.time()
        rec = {'ts': datetime.datetime.fromtimestamp(now, datetime.UTC).astimezone().isoformat(timespec='milliseconds'),
            'epoch': round(now, 3), 'action': action, **data}
        self.out.write(json.dumps(rec) + '\n')
        try:
            print(rec['ts'][11:23], action, data, flush=True)
        except (OSError, ValueError): # Artisan replaces stdout when it has no usable console
            pass

    # ---- input helpers (events go through QApplication.notify, like real input) ----

    def send(self, widget: QWidget, etype: QEvent.Type, pos: QPoint, device: QPointingDevice, buttons: Qt.MouseButton) -> None:
        button = Qt.MouseButton.LeftButton if etype != QEvent.Type.MouseMove else Qt.MouseButton.NoButton
        gpos = widget.mapToGlobal(pos)
        ev = QMouseEvent(etype, QPointF(pos), QPointF(pos), QPointF(gpos), button, buttons, Qt.KeyboardModifier.NoModifier, device)
        QApplication.sendEvent(widget, ev)

    def tap(self, widget: QWidget, name: str, touch: bool = True) -> None:
        device = self.touch if touch else self.mouse
        center = widget.rect().center()
        # the text as the interaction log has it: a button's, none for any other widget (a label's text is not logged)
        text = widget.text().replace('\n', ' ') if isinstance(widget, QAbstractButton) else ''
        self.record('tap', target=name, text=text, device='TouchScreen' if touch else 'Mouse')
        self.send(widget, QEvent.Type.MouseButtonPress, center, device, Qt.MouseButton.LeftButton)
        self.send(widget, QEvent.Type.MouseButtonRelease, center, device, Qt.MouseButton.NoButton)

    def drag(self, slider: QSlider, name: str, value: int, touch: bool = True) -> None:
        device = self.touch if touch else self.mouse
        opt = QStyleOptionSlider()
        slider.initStyleOption(opt)
        style = slider.style()
        assert style is not None
        handle = style.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, slider).center()
        before = slider.value()
        self.record('drag_start', target=name, value=before, goal=value, device='TouchScreen' if touch else 'Mouse')
        self.send(slider, QEvent.Type.MouseButtonPress, handle, device, Qt.MouseButton.LeftButton)
        pos = QPoint(handle)
        direction = -1 if value > before else 1 # vertical sliders: up increases the value
        for _ in range(slider.height() + slider.width() + 100): # one pixel per step, across the whole slider
            if (direction == -1 and slider.value() >= value) or (direction == 1 and slider.value() <= value):
                break
            pos.setY(pos.y() + direction)
            self.send(slider, QEvent.Type.MouseMove, pos, device, Qt.MouseButton.LeftButton)
        self.send(slider, QEvent.Type.MouseButtonRelease, pos, device, Qt.MouseButton.NoButton)
        self.record('drag_end', target=name, value=slider.value(), goal=value)
        if slider.value() != value:
            self.check(False, f'{name} reached {value} (stopped at {slider.value()})')

    def panel(self, name: str) -> QWidget:
        from PyQt6.QtWidgets import QPushButton
        w = self.aw.findChild(QPushButton, name)
        if w is None:
            raise LookupError(name)
        return w

    # taps panel buttons in a quick sequence (as a person would) and states the MODBUS writes that must follow
    def panel_taps(self, names: list[str], slider: str, value: int, writes: list[tuple[int, int, int]], within: float = 3.0,
            exactly: int | None = None, gap: float = 0.15) -> None:
        start = time.time()
        for i, name in enumerate(names):
            if i:
                QApplication.processEvents()
                time.sleep(gap)
            self.tap(self.panel(name), name)
        self.record('set', target=slider, value=value)
        for slave, register, v in writes:
            self.record('expect_write', slave=slave, register=register, value=v, after=round(start, 3), within=within, exactly=exactly)

    def extra_button(self, label: str) -> QWidget:
        for b in self.aw.buttonlist:
            if b.text().replace('\n', ' ') == label:
                return b
        raise LookupError(label)

    def sim_command(self, command: int, what: str) -> None:
        self.record('sim', command=what)
        self.sim.write_register(0, command, device_id=99)

    def roast_time(self) -> float:
        return 0 if self.charged_at is None else (time.time() - self.charged_at) * self.speed

    # Artisan's main window as it is drawn, at full resolution: only Artisan's pixels, never the rest of the desktop
    # (the screen recording has the whole screen at 5 fps)
    # The layout is the default one: the slider column the test shows to drag the sliders is hidden for the grab
    def shot(self, name: str) -> None:
        aw = self.aw
        sliders = aw.sliderDock.isVisible()
        if sliders:
            aw.hideSliders(changeDefault=False)
        QApplication.processEvents()
        path = self.out_dir / f'shot-{name}.png'
        ok = aw.grab().save(str(path))
        if sliders:
            aw.showSliders(changeDefault=False)
            QApplication.processEvents()
        self.record('shot', name=name, path=str(path), ok=ok)

    def check(self, ok: bool, what: str) -> None:
        self.record('check', what=what, ok=ok)
        if not ok:
            self.failures.append(what)

    # ---- the scripted roast ----

    def build(self) -> None:
        aw = self.aw
        qmc = aw.qmc
        wait = lambda seconds: (lambda: time.time() - self.step_started >= seconds) # noqa: E731
        def once(f: Callable[[], None]) -> Callable[[], bool]:
            return lambda: (f(), True)[1]
        def until_roast(t: float) -> Callable[[], bool]:
            return lambda: self.roast_time() >= t

        def charge() -> None:
            self.sim_command(1, 'charge')
            self.charged_at = time.time()
        def ensure_charge() -> bool:
            if qmc.timeindex[0] > -1:
                self.record('mark_seen', mark='CHARGE', auto=True)
                return True
            if time.time() - self.step_started > 20:
                self.record('mark_missing', mark='CHARGE', auto=True)
                self.tap(self.panel('assist_step'), 'CHARGE')
                return True
            return False
        def drop() -> None:
            if not self.faults: # the operator's tap: the mark, and the fan and the drum set for the drop
                assist, b = the_assist(), self.panel('assist_step')
                shown = b.text().replace('\n', ' ')
                self.check(b.isEnabled() and shown.startswith('DROP') and f'fan {assist.drop_fan}' in shown and f'drum {assist.drop_drum}' in shown,
                    f'the mark button says what a tap on DROP sets ({shown!r})')
                before = {name: assist.sections[name].setpoint() for name in ('fan', 'drum')}
                start = time.time()
                self.tap(b, 'DROP')
                QApplication.processEvents()
                self.check(qmc.timeindex[6] > 0, 'a tap on DROP marks it')
                for name, slider, value, slave in (('fan', 'fan slider', assist.drop_fan, 23), ('drum', 'drum slider', assist.drop_drum, 22)):
                    self.record('set', target=slider, value=value)
                    if before[name] != value:
                        self.record('expect_write', slave=slave, register=8193, value=value * 10, after=round(start, 3), within=3.0, exactly=None)
            self.sim_command(2, 'drop')
        def drop_settings_check() -> None:
            if self.faults:
                return
            assist = the_assist()
            now = {name: assist.sections[name].setpoint() for name in ('fan', 'drum')}
            self.check(now == {'fan': assist.drop_fan, 'drum': assist.drop_drum}, f'a tap on DROP set the fan and the drum for the drop ({now})')
        def ensure_drop() -> bool:
            if qmc.timeindex[6] > 0:
                self.record('mark_seen', mark='DROP', auto=bool(self.faults)) # tapped in the normal run, detected in the faults run
                return True
            if time.time() - self.step_started > 20:
                self.record('mark_missing', mark='DROP', auto=True)
                self.tap(self.panel('assist_step'), 'DROP')
                return True
            return False
        def dismiss_dialogs() -> None:
            modal = QApplication.activeModalWidget()
            if modal is not None:
                self.record('dismiss_dialog', title=modal.windowTitle(), cls=type(modal).__name__)
                modal.close()
        def writes_check() -> None:
            failed = [w for w in self.writes if not w[3] and w[:3] not in self.rejects]
            self.record('writes', count=len(self.writes), failed=failed, repeats=aw.modbus.write_retries)
            self.check(bool(self.writes) and not failed, f'every MODBUS write confirmed, except the rejected ones ({len(self.writes)} writes'
                + (f', not confirmed {failed}' if failed else '') + ')')
            if self.write_drops:
                dropped = [w for w in self.writes if w[0] in self.write_drops]
                self.check(aw.modbus.write_retries > 0 and all(w[3] for w in dropped),
                    f'writes left unanswered once got through on the automatic repeat ({aw.modbus.write_retries} repeated, {len(dropped)} writes to {sorted(self.write_drops)})')

        # the heating elements: the buttons in the row under the top row, the logged on periods and their lanes on the graph
        def elements_check(phase: str, expected: list[bool], periods_per_element: list[int] | None = None) -> None:
            from artisanlib import touch_controls
            assist = touch_controls._instance.assist if touch_controls._instance is not None else None # noqa: SLF001
            if assist is None:
                self.check(False, f'elements {phase}: touch panel present')
                return
            assist.refresh()
            buttons = [b.isChecked() for b in assist.element_buttons]
            texts = [b.text().replace('\n', ' ') for b in assist.element_buttons]
            panel = getattr(touch_controls._instance, 'panel', None) # noqa: SLF001
            in_top_row = panel is not None and panel.isAncestorOf(assist.elements_bar) # in the panel, with every other button
            # the buttons stay where they are while their time text changes (a moving target is easy to miss)
            places = [b.mapTo(aw, b.rect().topLeft()).x() for b in assist.element_buttons]
            self.element_places = getattr(self, 'element_places', None) or places
            self.check(places == self.element_places, f'elements {phase}: buttons in place ({places}, first seen at {self.element_places})')
            self.record('elements', phase=phase, buttons=buttons, texts=texts)
            self.check(buttons == expected and assist.elements == expected and in_top_row,
                f'elements {phase}: {texts} (expected {expected}, in the row under the top row: {in_top_row})')
            if periods_per_element is not None:
                periods = assist.lanes.periods()
                counts = [len(p) for p in periods]
                bars = len(assist.lanes.bars)
                self.record('element_periods', phase=phase, periods=[[(round(a, 1), None if b is None else round(b, 1)) for a, b in p] for p in periods], bars=bars)
                self.check(counts == periods_per_element and bars == sum(counts),
                    f'elements {phase}: on periods per element {counts} (expected {periods_per_element}), {bars} bars on the graph')

        # the next roast mark: one large button in the row under the top row that names the mark it makes. A second tap
        # right after (a double tap) makes no second mark; Artisan's row of small mark buttons stays hidden
        def mark_tap(target: str, label: str, slot: int, double: bool = False) -> None:
            b = self.panel('assist_step')
            shown = b.text().replace('\n', ' ')
            self.check(b.isVisible() and b.isEnabled() and shown.startswith(label), f'mark button shows {label} before its tap ({shown!r})')
            self.check(not aw.lowerbuttondialog.isVisible(), "Artisan's row of mark buttons hidden while the panel shows the marks")
            self.tap(b, target)
            if double:
                QApplication.processEvents()
                time.sleep(0.25)
                self.tap(b, f'{target} again')
                QApplication.processEvents()
                later = [i for i in (2, 6, 7) if i > slot and qmc.timeindex[i] > 0]
                self.check(not later, f'a double tap on {label} made no second mark ({later})')
            QApplication.processEvents()
            done = b.text().replace('\n', ' ')
            self.check(not b.isEnabled() and done.startswith(f'✓ {label}'), f'mark button confirms {label} ({done!r})')

        # every touch target of the panel and the row under the top row stays where it is, whatever the guide says and
        # whether a write is pending (roast #161: presets up to 9 mm from their previous tap's place)
        def panel_places_check(phase: str) -> None:
            from PyQt6.QtWidgets import QPushButton as _QPushButton
            QApplication.processEvents()
            places = {b.objectName(): (b.mapTo(aw, b.rect().topLeft()).x(), b.mapTo(aw, b.rect().topLeft()).y(), b.width(), b.height())
                for b in aw.findChildren(_QPushButton) if b.isVisible() and b.objectName().startswith(('touch_', 'assist_'))}
            first = getattr(self, 'panel_places', None)
            if first is None:
                self.panel_places = places
                self.record('panel_places', phase=phase, places=places)
                return
            # a window that is no longer maximized moves every button: said by its name, not as 31 moved buttons
            self.record('window', phase=phase, maximized=aw.isMaximized(), rect=list(aw.geometry().getRect()),
                least=[aw.minimumSizeHint().width(), aw.minimumSizeHint().height()])
            if self.maximize:
                self.check(aw.isMaximized(), f'the window is still maximized {phase} ({aw.geometry().getRect()}, needs at least {aw.minimumSizeHint().height()} px)')
            if aw.extraLCD1 and qmc.extradevicecolor1 and aw.extraCurveVisibility1 and aw.extraCurveVisibility1[0]:
                self.check(aw.extraLCD1[0].ink == str(qmc.extradevicecolor1[0])[:7] and aw.extraLCD1[0].ink != '',
                    f"the first extra reading's number has its curve's colour {phase} ({aw.extraLCD1[0].ink!r}, curve {qmc.extradevicecolor1[0]!r})")
            if aw.extraLCD2 and aw.extraCurveVisibility2 and not aw.extraCurveVisibility2[0]:
                self.check(aw.extraLCD2[0].ink == '', f'a reading with no curve keeps the quiet colour {phase} ({aw.extraLCD2[0].ink!r})')
            moved = {n: (first[n], p) for n, p in places.items() if n in first and first[n] != p}
            self.record('panel_places', phase=phase, moved=moved)
            self.check(not moved, f'panel buttons in place {phase} ({len(places)} buttons' + (f', moved: {dict(list(moved.items())[:3])}' if moved else '') + ')')
            from PyQt6.QtWidgets import QScrollArea
            area = aw.findChild(QScrollArea, 'touchPanel')
            bar = area.verticalScrollBar() if area is not None else None
            if bar is not None: # a panel that scrolls moves every button in it under a swiping finger
                self.check(bar.maximum() == 0, f'panel fits the screen without scrolling {phase} ({bar.maximum()} px too tall)')
            label = aw.findChild(QLabel, 'assist_guide')
            if label is not None: # the guide's fixed height holds all it says
                need = label.heightForWidth(label.width())
                self.check(need <= label.height(), f'guide text fits its fixed height {phase} (needs {need} of {label.height()} px)')
            # the value set for the fan and the drum is shown whole, also with three digits (120 was cut to '12(')
            cut = []
            for name in ('fan', 'drum'):
                value = aw.findChild(QLabel, f'touch_{name}_value')
                if value is not None:
                    need = max(value.fontMetrics().horizontalAdvance(value.text()), value.fontMetrics().horizontalAdvance('120'))
                    if need > value.width():
                        cut.append(f'{name} {value.text()!r}: needs {need} of {value.width()} px')
            self.check(not cut, f'fan and drum values are shown whole {phase}' + (f' ({"; ".join(cut)})' if cut else ''))

        def finish() -> None:
            self.check(qmc.timeindex[0] > -1, 'CHARGE marked')
            self.check(qmc.timeindex[1] > 0, 'DRY marked')
            self.check(qmc.timeindex[2] > 0, 'FCs marked')
            self.check(qmc.timeindex[6] > 0, 'DROP marked')
            self.record('quit', failures=self.failures)
            self.out.close()
            QTimer.singleShot(30000, lambda: os._exit(3)) # watchdog in case a dialog blocks quitting
            aw.close()

        # the display preset is offered once on a fresh profile; answer it like a person would
        def answer_preset_prompt() -> bool:
            from PyQt6.QtWidgets import QMessageBox
            box = aw.findChild(QMessageBox, 'touchPresetPrompt')
            if box is not None and box.isVisible():
                yes = box.button(QMessageBox.StandardButton.Yes)
                if yes is not None:
                    self.tap(yes, 'preset prompt Yes', touch=False)
                    return True
            if time.time() - self.step_started > 8:
                self.record('preset_prompt_missing')
                return True
            return False

        # after a fan/drum command: the panel shows it as not confirmed exactly when the simulator rejected it
        def check_panel_confirmation(section: str, slave: int, register: int, value: int) -> None:
            from PyQt6.QtWidgets import QLabel
            label = aw.findChild(QLabel, f'touch_{section}_actual')
            text = label.text() if label is not None else ''
            rejected = (slave, register, value) in self.rejects
            self.check(('not confirmed' in text) == rejected,
                f"panel shows {section} {value // 10} as {'not confirmed' if rejected else 'confirmed'} (shows '{text}')")

        # ---- roast assist (guide, roast setup, elements, charge preset, weigh-out)
        from PyQt6.QtWidgets import QDialog, QComboBox, QLineEdit, QListWidget, QLabel, QPushButton

        # every visible button and slider of a window: fully visible (not clipped by its containers or the window),
        # not overlapping another one, and the touch panel's buttons at least 8.5 mm tall
        def layout_check(phase: str, root: QWidget | None = None) -> None:
            from PyQt6.QtCore import QRect
            from PyQt6.QtWidgets import QAbstractButton
            from artisanlib.touch_controls import px_per_mm
            root = root or aw
            QApplication.processEvents() # pending layout and resize work first, as the screen would show it
            mm = px_per_mm(aw)
            def name(w: QWidget) -> str:
                text = getattr(w, 'text', lambda: '')().replace('\n', ' ').strip()
                return w.objectName() or (f'{type(w).__name__} {text!r}' if text else type(w).__name__)
            widgets = [w for w in [*root.findChildren(QAbstractButton), *root.findChildren(QSlider)]
                if w.isVisible() and w.window() is root and w.width() > 0 and w.height() > 0]
            rects: list[tuple[QWidget, QRect]] = []
            problems: list[str] = []
            for w in widgets:
                r = QRect(w.mapTo(root, QPoint(0, 0)), w.size())
                visible = QRect(r)
                p = w.parentWidget()
                while p is not None and p is not root:
                    visible = visible.intersected(QRect(p.mapTo(root, QPoint(0, 0)), p.size()))
                    p = p.parentWidget()
                visible = visible.intersected(root.rect())
                if visible != r:
                    problems.append(f'{name(w)} clipped ({visible.height()} of {r.height()} px tall visible)')
                if w.objectName().startswith(('touch_', 'assist_', 'tasting_', 'agent_', 'setup_', 'weigh_')) and r.height() < 8.5 * mm:
                    problems.append(f'{name(w)} only {r.height() / mm:.1f} mm tall')
                rects.append((w, r))
            for i, (a, ra) in enumerate(rects):
                for b, rb in rects[i + 1:]:
                    if a.isAncestorOf(b) or b.isAncestorOf(a):
                        continue
                    o = ra.intersected(rb)
                    if o.width() > 2 and o.height() > 2: # touching borders is fine
                        problems.append(f'{name(a)} overlaps {name(b)} ({o.width()}x{o.height()} px)')
            if root is not aw: # dialogs and panels: on the screen, out of the taskbar strip
                screen = root.screen()
                if screen is not None and not screen.availableGeometry().contains(root.frameGeometry()):
                    problems.append(f'window {root.frameGeometry().getRect()} outside the screen {screen.availableGeometry().getRect()}')
            self.record('layout', phase=phase, window=root.objectName() or type(root).__name__, widgets=len(rects), problems=problems[:20])
            self.check(not problems, f'layout {phase}: {len(rects)} buttons and sliders fully visible, none overlapping'
                + (f' ({len(problems)} problems: {"; ".join(problems[:4])})' if problems else ''))

        def guide_check(phase: str, *needles: str) -> None:
            layout_check(phase)
            label = aw.findChild(QLabel, 'assist_guide')
            text = label.text() if label is not None else ''
            plain = ' '.join(text.replace('<br>', ' ').split())
            missing = [n for n in needles if n not in plain]
            self.record('guide', phase=phase, text=plain[:300])
            self.check(not missing, f'guide during {phase} shows {needles}' + (f' (missing {missing})' if missing else ''))

        # the legend row names every line on the graph, and the display preset gave them colours that differ
        def legend_check() -> None:
            from artisanlib import touch_controls
            panel = touch_controls._instance # noqa: SLF001
            legend = panel.legend if panel is not None else None
            names = legend.labels() if legend is not None else []
            self.record('legend', names=names, items=legend.items if legend is not None else [])
            wanted = ('BT beans', 'ET air', 'ΔBT rise/min', 'Fan', 'Drum', 'Element on')
            background = [n for n in names if n.startswith('#') and n.endswith((' BT', ' ET'))]
            self.check(any(n.startswith('#') and n.endswith(' ΔBT') for n in names) == bool(qmc.DeltaBTBflag),
                "legend names the background roast's rate of rise when it is drawn")
            listed, width = ', '.join(names), legend.width() if legend is not None else 0
            self.check(all(w in names for w in wanted) and len(background) == 2 and legend is not None and legend.isVisible() and width > 100,
                f'legend names the lines, those of the background roast too ({listed}; {width} px wide)')
            cut = legend.cut_short() if legend is not None else []
            self.check(not cut, 'every name in the legend is shown in full' + (f' (cut short: {", ".join(cut)})' if cut else ''))
            # the background roast's fan and drum steps: drawn, dashed, and named
            fan_events = [e for e in qmc.backgroundEtypes if e == 0]
            line = qmc.l_backgroundeventtype1dots
            self.record('background_events', flag=qmc.backgroundeventsflag, fan_events=len(fan_events),
                style=str(line.get_linestyle()) if line is not None else None, strips=len(the_assist().lanes.background_bars))
            if fan_events:
                self.check(qmc.backgroundeventsflag and line is not None and line.get_linestyle() not in {'-', 'solid'}
                    and any(n.startswith('#') and n.endswith(' Fan') for n in names),
                    f"the background roast's fan steps are drawn dashed and named in the legend ({len(fan_events)} changes)")
            colors = [color.lower() for kind, color, _, _ in (legend.items if legend is not None else []) if kind not in {'dashed', 'dashstep'}]
            self.check(len(colors) == len(set(colors)), 'every line has a colour of its own (' + ', '.join(colors) + ')')
            preset = {color for pair in touch_controls.LINE_COLORS.values() for color in pair}
            self.check(str(qmc.palette['bt']) in preset and str(qmc.palette['et']) in preset and str(qmc.EvalueColor[0]) in preset
                and qmc.BTbacklinestyle == '--',
                f"display preset set the line colours and the dashed background ({qmc.palette['bt']}, {qmc.palette['et']}, {qmc.EvalueColor[0]})")

        def the_assist() -> Any:
            from artisanlib import touch_controls
            return touch_controls._instance.assist # noqa: SLF001

        # every button of the roast is in the panel on the right, in two columns: none is left of it
        def buttons_right_check() -> None:
            from artisanlib import touch_controls
            panel = touch_controls._instance.panel # noqa: SLF001
            assist = the_assist()
            left_edge = panel.mapTo(aw, panel.rect().topLeft()).x()
            names = ['assist_step', 'assist_auto', 'assist_setup', 'assist_charge', *[b.objectName() for b in assist.element_buttons],
                'touch_fan_on', 'touch_drum_on']
            outside = [n for n in names if not panel.isAncestorOf(self.panel(n)) or self.panel(n).mapTo(aw, self.panel(n).rect().topLeft()).x() < left_edge]
            self.record('buttons_right', panel_left=left_edge, window=aw.width(), outside=outside)
            self.check(not outside and left_edge > aw.width() * 0.55, f'every roast button is in the panel on the right (panel from x={left_edge} of {aw.width()})'
                + (f'; outside: {outside}' if outside else ''))

        # beside each time that counts up, the time left to its target in brackets: in the guide's first line (the
        # time into the phase) and beside the timer (the time left to the DROP the roast is aimed at)
        def countdown_check(phase: str) -> None:
            import re
            assist = the_assist()
            first = re.sub(r'<[^>]+>', '', assist.guide.text().split('<br>')[0])
            beside = assist.time_left_plain
            caption = assist.time_left_caption
            above = caption.geometry().bottom() <= (assist.time_left_label.height() - assist.time_left_label.fontMetrics().height()) // 2 + 6 # clear of the digits
            self.check(caption.text() in {'to DROP', 'past DROP'} and caption.isVisible() and above,
                f'the time left beside the timer says what it is counted to, over it {phase} ({caption.text()!r}, {caption.geometry().getRect()} in {assist.time_left_label.size().width()}x{assist.time_left_label.size().height()})')
            self.record('countdown', phase=phase, guide=first, timer=beside, drop_expected=assist.drop_expected)
            self.check(re.search(r'\d+:\d\d \([−+]\d+:\d\d\)', first) is not None,
                f"the guide's time into the phase has the time left beside it {phase} ({first!r})")
            self.check(re.fullmatch(r'\([−+]\d+:\d\d\)', beside) is not None and assist.time_left_label.isVisible()
                and assist.time_left_label.parentWidget() is aw.level1frame,
                f'the timer has the time left to the DROP aimed at beside it {phase} ({beside!r})')

        # the marks are flagged on the graph (a line over its height, a tab with name, time and BT), and while recording
        # a strip names the stages
        def stage_check(phase: str, flags: list[str], bars: list[str]) -> None:
            stages = the_assist().stages
            QApplication.processEvents()
            shown = [flag.get_text().split('\n')[0] for flag in stages.flags]
            strip = [name for name, _ in stages.bars]
            self.record('stage_marks', phase=phase, flags=[flag.get_text() for flag in stages.flags], strip=strip)
            self.check(shown == flags and all(':' in flag.get_text() for flag in stages.flags),
                f'the marks made are flagged on the graph {phase}, each with its time ({[flag.get_text() for flag in stages.flags]})')
            self.check(strip == bars, f'a strip on the graph names the stages {phase} ({strip})')

        # second crack has a button of its own, from first crack to DROP
        def second_crack() -> None:
            b = self.panel('assist_second')
            self.check(b.isVisible() and b.isEnabled() and b.text() == '2ND CRACK', f'the 2ND CRACK button takes a tap after first crack ({b.text()!r})')
            self.tap(b, 'SCs')
            QApplication.processEvents()
            time.sleep(0.3)
            self.tap(b, 'SCs again')
            QApplication.processEvents()
            the_assist().refresh()
            self.check(qmc.timeindex[4] > 0 and not b.isEnabled() and b.text().startswith('✓ 2ND CRACK'),
                f'a tap marks second crack, and a second tap does not take it back ({b.text()!r}, index {qmc.timeindex[4]})')

        # Undo (held) takes the last mark back; a tap on it does not. Second crack is marked again afterwards
        def undo_tap() -> None:
            b = self.panel('assist_undo')
            self.check(b.isVisible() and b.isEnabled() and b.text() == 'Undo\n2ND CRACK', f'Undo names the last mark made ({b.text()!r})')
            self.tap(b, 'Undo tapped')
            QApplication.processEvents()
            self.check(qmc.timeindex[4] > 0, 'a tap on Undo takes nothing back: it has to be held')
            center = b.rect().center()
            self.record('hold_start', target='Undo')
            self.send(b, QEvent.Type.MouseButtonPress, center, self.touch, Qt.MouseButton.LeftButton)
        def undo_release() -> None:
            b, second = self.panel('assist_undo'), self.panel('assist_second')
            self.send(b, QEvent.Type.MouseButtonRelease, b.rect().center(), self.touch, Qt.MouseButton.NoButton)
            QApplication.processEvents()
            the_assist().refresh()
            notes = str(qmc.roastingnotes or '')
            self.check(qmc.timeindex[4] == 0 and second.isEnabled() and second.text() == '2ND CRACK' and '[undo] 2ND CRACK taken back' in notes
                and b.text() == 'Undo\n1ST CRACK',
                f'Undo, held, takes second crack back and says the mark before it ({b.text()!r}, index {qmc.timeindex[4]})')
            self.tap(second, 'SCs') # by this name: it is the tap the mark's time is checked against
            QApplication.processEvents()
            the_assist().refresh()
            self.check(qmc.timeindex[4] > 0, 'second crack is marked again after the undo')

        # with beans in the drum: Stop has to be held, OFF asks before it ends the recording, Charge takes no tap
        def guards_check() -> None:
            from artisanlib import touch_controls
            panel, assist = touch_controls._instance, the_assist() # noqa: SLF001
            stop = self.panel('touch_fan_off')
            section = assist.sections['fan']
            touched, value = section.touched, section.setpoint()
            self.check(stop.text() == 'Stop\n(hold)', f'Stop says that it has to be held during a roast ({stop.text()!r})')
            self.tap(stop, 'Fan Stop tapped')
            QApplication.processEvents()
            self.check(section.touched == touched and section.setpoint() == value, 'a tap on Stop during a roast stops nothing')
            charge, drop = self.panel('assist_charge'), self.panel('assist_drop')
            self.check(not charge.isEnabled() and drop.isEnabled(), 'with beans in the drum Charge takes no tap, and Drop does')
            blocked = panel.off_guard.blocked
            self.tap(aw.buttonONOFF, 'OFF tapped once')
            QApplication.processEvents()
            self.check(bool(qmc.flagstart) and panel.off_guard.blocked == blocked + 1 and aw.buttonONOFF.text() == 'OFF?\nagain',
                f'one tap on OFF with beans in the drum does not end the recording: it asks ({aw.buttonONOFF.text()!r})')
            self.check(qmc.annotationsflag == 0, "Artisan's own notes at the marks are off: the flags say it")
        def guards_after() -> None:
            self.check(bool(qmc.flagstart) and aw.buttonONOFF.text() != 'OFF?\nagain',
                f'OFF is itself again when it was not tapped a second time ({aw.buttonONOFF.text()!r})')

        # the graph says what its axes are, while a roast is recorded too
        def axis_check() -> None:
            from artisanlib import touch_controls
            panel = touch_controls._instance # noqa: SLF001
            texts = [label.get_text() for label in panel.axis_labels.labels] if panel is not None else []
            self.record('axis_labels', texts=texts)
            missing = [name for name in ('TEMPERATURE (', 'RATE OF RISE (', 'TIME SINCE CHARGE', 'Hz · FAN, DRUM') if not any(name in t for t in texts)]
            self.check(not missing and all(label.axes is qmc.ax for label in panel.axis_labels.labels),
                f'the graph names its axes and the scale of the fan and drum steps while recording ({texts})' + (f' (missing {missing})' if missing else ''))

        # preheat: how long until the charge temperature at the rate ET rises, or that it is there, or that it is not rising
        def preheat_check() -> None:
            import re
            assist = the_assist()
            text = re.sub(r'<[^>]+>', '', assist.guide.text().replace('<br>', ' '))
            self.record('preheat', guide=text, sounds=list(assist.sounds_played))
            states = {'time left': re.search(r'Preheat\s+\(−\d+:\d\d\)', text) is not None and 'rising' in text,
                'ready': 'Ready to charge' in text, 'not rising': 'not rising' in text, 'too early to tell': 'to go)' in text and 'not rising' not in text}
            said = [name for name, yes in states.items() if yes]
            self.check(len(said) == 1, f'preheat says how long until the charge temperature, or why not ({said}: {text.strip()[:90]!r})')
            if 'ready' in said:
                self.check('ready' in assist.sounds_played, "'ready to charge' is heard (sound 'ready')")

        # what the operator has to do by hand is heard; AUTO's own changes have another sound
        def sounds_check() -> None:
            assist = the_assist()
            self.record('sounds', played=list(assist.sounds_played), on=assist.sounds_on)
            self.check('auto' in assist.sounds_played, "AUTO's announcement is heard (sound 'auto')")
            self.check(any(kind.startswith('manual') for kind in assist.sounds_played) and assist.sounds_on,
                f"a change left to the operator (Drum 45, after AUTO was stopped) is heard (sounds: {assist.sounds_played[-6:]})")

        # what is asked of the operator is asked until it is done or dismissed, harder the longer it waits; a tap on
        # the list dismisses it (Drum 45 here, left undone since AUTO was stopped)
        def alert_check() -> None:
            assist = the_assist()
            assist.update_cues()
            asked = [a['do'] for _, a in assist.alerting]
            hint = 'tap this list to dismiss' in assist.queue.text()
            self.record('alert', asked=asked, level=assist.alert_level, sounds=list(assist.sounds_played[-8:]))
            self.check(bool(asked) and assist.alert_level >= 0 and hint,
                f'what is not done is still asked for, and the list says how to dismiss it ({asked}, level {assist.alert_level})')
            self.tap(assist.queue, 'dismiss alert', touch=False)
            QApplication.processEvents()
            assist.update_cues()
            notes = str(qmc.roastingnotes or '')
            self.check(not assist.alerting and assist.alert_level == -1 and '[cue] dismissed, not done' in notes
                and 'tap this list to dismiss' not in assist.queue.text(),
                f'a tap on the list dismisses it, and the notes say it was not done ({[a["do"] for _, a in assist.alerting]}, level {assist.alert_level})')

        # View > Touch Controls on the Left mirrors the panel for the left hand, and back
        def hand_check() -> None:
            from artisanlib import touch_controls
            controls = touch_controls._instance # noqa: SLF001
            panel = controls.panel
            menu = aw.viewMenu.actions() if aw.viewMenu is not None else []
            self.check(controls.hand_action in menu and not controls.hand_action.isChecked(), 'View menu has the left-handed setting, off by default')
            def where() -> tuple[int, int, int]:
                QApplication.processEvents()
                fan = self.panel('touch_fan_on')
                guide = aw.findChild(QLabel, 'assist_guide')
                return (panel.mapTo(aw, panel.rect().topLeft()).x(), fan.mapTo(aw, fan.rect().center()).x(),
                    guide.mapTo(aw, guide.rect().center()).x())
            before = where()
            controls.hand_action.trigger()
            left = where()
            self.record('left_handed', right=before, left=left, window=aw.width())
            self.check(left[0] < aw.width() * 0.05 and left[1] < left[2] < aw.width() * 0.45,
                f'left-handed: the panel is left of the graph, fan and drum at the left edge (panel x={left[0]}, fan x={left[1]}, guide x={left[2]})')
            self.shot('left-handed')
            controls.hand_action.trigger()
            after = where()
            self.check(after == before and not controls.left_handed, f'and back: everything where it was ({before} -> {after})')

        # a tap on the guide opens the whole plan: targets, cues, lessons, and what there is to do in this roast
        def plan_dialog_check() -> None:
            guide = aw.findChild(QLabel, 'assist_guide')
            self.tap(guide, 'guide (opens the plan)')
            QApplication.processEvents()
            dlg = aw.findChild(QDialog, 'assist_plan_dialog')
            text = dlg.findChild(QLabel, 'plan_text').text() if dlg is not None else ''
            self.record('plan_dialog', text=text[:400])
            self.check(dlg is not None and 'India Natural' in text and 'BT 300: Fan to 60' in text and '0:50: Drum 40 (plan)' in text,
                'a tap on the guide opens the plan, with what there is to do in this roast')
            if dlg is not None:
                layout_check('plan dialog', dlg)
                self.tap(dlg.findChild(QPushButton, 'plan_close'), 'plan Close')
                QApplication.processEvents()

        # the next thing to set is said on the control (the line under the drum's value) and what follows is listed
        def cue_check() -> None:
            assist = the_assist()
            drum = assist.sections['drum']
            said, queue = drum.actual.text(), assist.queue.text()
            self.record('cue', drum=said, queue=queue)
            self.check(said.startswith('next: 40'), f"the drum's section says what the plan sets next ('{said}')")
            import re
            rows = [' '.join(re.sub(r'<[^>]+>', ' ', row).split()) for row in queue.split('</tr>') if '<td' in row]
            self.record('actions', rows=rows)
            self.check(bool(rows) and rows[0] == 'WHO WHAT WHEN', f'the list of what is to do has its columns named ({rows[:1]})')
            moves = rows[1:]
            self.check(len(moves) >= 3 and moves[0].startswith(('● DRUM 40', 'A DRUM 40')) and any('DRUM 45' in r for r in moves)
                and any('FAN 60' in r for r in moves),
                f'what is to do is a list of bullets under the guide, a move a row by its one name ({rows})')
            self.check(any('COOLING FAN ON' in r for r in moves), f'the cooling fan is in the list of what is to do, before the DROP ({rows})')
            second = self.panel('assist_second')
            self.check(second.isVisible() and not second.isEnabled(), 'the 2ND CRACK button is there, and takes no tap before first crack')

        # before START, AUTO does not arm: it is armed for the roast being recorded
        def auto_not_before_start() -> None:
            assist = the_assist()
            self.tap(self.panel('assist_auto'), 'AUTO (before START)')
            QApplication.processEvents()
            self.check(not assist.auto_armed and not assist.auto_button.isChecked() and not assist.auto_button.runner.isActive(),
                'AUTO does not arm before START')

        # AUTO: armed by a tap, it makes the plan's drum change at its moment after announcing it; a tap while the next
        # one is announced stops it, and that change is not made
        def auto_arm() -> None:
            assist = the_assist()
            self.check(not assist.auto_armed and 'off' in assist.auto_button.text(), f'AUTO is off until tapped ({assist.auto_button.text()!r})')
            tip = assist.auto_button.toolTip()
            self.check(all(w in tip for w in ('fan', 'drum', 'announced', 'Tap', 'DROP', 'elements')) and not assist.auto_button.runner.isActive(),
                f'hovering over AUTO says what it does, and nothing moves on it while it is off ({len(tip)} characters)')
            self.auto_from = len(self.writes)
            self.auto_announced = False
            self.tap(self.panel('assist_auto'), 'AUTO')
            QApplication.processEvents()
            assist.refresh()
            text = assist.auto_button.text().replace('\n', ' ')
            self.check(assist.auto_armed and assist.auto_button.isChecked() and 'ARMED' in text and 'Drum 40' in text,
                f'AUTO is armed by one tap and says what it will set next ({text})')
            phase = assist.auto_button.phase
            until = time.time() + 0.4
            while time.time() < until:
                QApplication.processEvents()
                time.sleep(0.02)
            self.check(assist.auto_button.runner.isActive() and assist.auto_button.phase != phase,
                f'while armed, the border of AUTO moves ({phase:.1f} -> {assist.auto_button.phase:.1f})')

        def auto_made() -> bool:
            assist = the_assist()
            self.auto_announced = self.auto_announced or any('Drum 40' in str(p.get('action', {}).get('do')) for p in assist.auto_pending.values())
            made = [w for w in self.writes[self.auto_from:] if tuple(w[:3]) == (22, 8193, 400)]
            if made or time.time() - self.step_started > 45:
                self.record('auto_made', writes=[list(w) for w in self.writes[self.auto_from:]], notes=str(qmc.roastingnotes)[-200:])
                self.check(bool(made) and all(w[3] for w in made) and assist.sections['drum'].setpoint() == 40,
                    'AUTO set the drum to 40 at its moment (plan, 0:50), and the write was confirmed')
                self.check(self.auto_announced, 'AUTO announced the change before making it')
                self.check('[auto] Drum 40 (plan, 0:50)' in str(qmc.roastingnotes), "what AUTO did is in the roast's notes")
                return True
            return False

        def auto_announces_next() -> bool:
            assist = the_assist()
            if assist.auto_pending:
                text = assist.auto_button.text().replace('\n', ' ')
                self.record('auto_pending', text=text)
                self.check('Drum 45 in' in text and 'tap to stop' in text, f'AUTO announces the next change with a countdown ({text})')
                self.check(bool(assist.auto_button.property('announcing')), 'while a change is announced, AUTO looks different from armed')
                self.tap(self.panel('assist_auto'), 'AUTO (stop)')
                QApplication.processEvents()
                self.check(not assist.auto_armed and not assist.auto_pending and not assist.auto_button.isChecked(),
                    'one tap on AUTO stops it: disarmed, and the change it had announced dropped')
                self.tap(self.panel('assist_auto'), 'AUTO (second tap of a double tap)', touch=False)
                QApplication.processEvents()
                self.check(not assist.auto_armed and not assist.auto_button.isChecked(),
                    'a second tap right after the stop does not arm AUTO again')
                return True
            if time.time() - self.step_started > 45:
                self.check(False, 'AUTO announces the next change with a countdown (none seen)')
                return True
            return False

        def auto_stayed_stopped() -> None:
            assist = the_assist()
            self.check(assist.sections['drum'].setpoint() == 40 and not any(tuple(w[:3]) == (22, 8193, 450) for w in self.writes)
                and not assist.auto_armed, 'the change AUTO had announced was not made after it was stopped')
            self.check(not assist.auto_button.runner.isActive(), 'and nothing moves on AUTO once it is stopped')

        # the BEAN / IN / OUT tiles: each expected text in 'caption value' of a tile, shown in full (not cut short)
        def tiles_check(phase: str, *needles: str, attention: str | None = None) -> None:
            from artisanlib import touch_controls
            assist = touch_controls._instance.assist if touch_controls._instance is not None else None # noqa: SLF001
            if assist is None:
                self.check(False, f'tiles {phase}: touch panel present')
                return
            assist.refresh_tiles()
            tiles = (assist.bean_tile, assist.in_tile, assist.out_tile)
            shown = ' | '.join(f'{t.caption.text()} {t.full_value}' for t in tiles)
            missing = [n for n in needles if n not in shown]
            cut = [t.full_value for t in tiles if t.value.text() != t.full_value]
            flagged = [t.objectName() for t in tiles if t.property('attention')]
            self.record('tiles', phase=phase, shown=shown, cut=cut, attention=flagged)
            self.check(not missing and not cut, f'tiles {phase} show {needles} ({shown})'
                + (f' missing {missing}' if missing else '') + (f' cut short {cut}' if cut else ''))
            if attention is not None:
                self.check(flagged == ([attention] if attention else []), f'tiles {phase}: highlighted {flagged}, expected {attention or "none"}')

        def roast_setup() -> None:
            tiles_check('before setup', 'IN set', 'OUT weigh')
            self.tap(self.panel('assist_setup'), 'Roast setup')
            QApplication.processEvents()
            dlg = aw.findChild(QDialog, 'assist_setup_dialog')
            if dlg is None:
                self.check(False, 'roast setup dialog opens')
                return
            layout_check('roast setup dialog', dlg)
            bean = dlg.findChild(QComboBox, 'setup_bean')
            # a bean with a plan and no roast yet (the test run's bean-plans.json): listed first; choosing it shows the plan
            # and takes its roast level and batch size; a bean without a plan hides it again
            plan = dlg.findChild(QLabel, 'setup_plan')
            if bean is not None and plan is not None:
                self.check(bean.itemText(0) == PLAN_BEAN, f'roast setup lists the bean with a plan first ({bean.itemText(0)})')
                # the beans last roasted are buttons under the field: one tap chooses one, typing narrows them
                first = dlg.findChild(QPushButton, 'setup_recent_0')
                self.check(first is not None and first.isVisible() and first.toolTip() == PLAN_BEAN,
                    f'the bean to roast next is a button under the bean field ({first.toolTip() if first is not None else None!r})')
                bean.setCurrentText('zzz no such bean')
                QApplication.processEvents()
                self.check(first is not None and first.toolTip() == PLAN_BEAN and not first.isChecked(),
                    'a bean typed that is none of the list leaves the buttons as they were')
                if first is not None:
                    self.tap(first, 'recent bean')
                    QApplication.processEvents()
                self.check(bean.currentText() == PLAN_BEAN and first is not None and first.isChecked(),
                    f'a tap on a bean button puts the bean into the field ({bean.currentText()!r})')
                bean.setCurrentText(PLAN_BEAN)
                QApplication.processEvents()
                city = dlg.findChild(QPushButton, 'setup_target_1')
                weight = dlg.findChild(QLineEdit, 'setup_weight')
                self.record('bean_plan', text=plan.text(), weight=weight.text() if weight is not None else '')
                self.check(plan.isVisible() and 'first crack 8:45' in plan.text() and 'Drying: Keep all three elements on.' in plan.text()
                    and 'Last time (#7, 2026-01-02): It ran fast.' in plan.text(), 'roast setup shows the plan of the bean chosen, and its last lesson')
                self.check(city is not None and city.isChecked() and weight is not None and weight.text() == '1200',
                    "roast setup takes the plan's roast level (City) and batch size (1200 g)")
                layout_check('roast setup dialog with a plan', dlg)
            else:
                self.check(False, 'roast setup has a bean list and a plan')
            if bean is not None:
                bean.setCurrentText('India Natural')
                QApplication.processEvents()
                self.check(plan is not None and plan.isVisible() and '●  FAN 60   ·   BT 300' in plan.text() and 'first crack 8:45' not in plan.text(),
                    "roast setup shows the plan of the bean chosen next, not the one before")
                self.record('set_bean', value='India Natural')
            preset = dlg.findChild(QPushButton, 'setup_weight_1200') # presets: the most roasted batch sizes
            if preset is not None:
                self.tap(preset, 'setup 1200 g')
            else:
                weight = dlg.findChild(QLineEdit, 'setup_weight')
                if weight is not None:
                    weight.setText('1200')
                    self.record('set_weight', value=1200)
            self.tap(dlg.findChild(QPushButton, f'setup_target_{TARGET_LEVEL}'), 'setup target City+')
            QApplication.processEvents()
            backgrounds = dlg.findChild(QListWidget, 'setup_backgrounds')
            first = backgrounds.item(0) if backgrounds is not None and backgrounds.count() else None
            suggested = str(first.data(Qt.ItemDataRole.UserRole)) if first is not None else ''
            self.record('suggested_background', path=suggested, text=first.text() if first is not None else '')
            self.tap(dlg.findChild(QPushButton, 'setup_apply'), 'setup Apply')
            QApplication.processEvents()
            w = aw.qmc.weight
            self.check(str(aw.qmc.beans) == 'India Natural' and float(w[0]) == 1200.0, f'roast setup set bean and weight ({aw.qmc.beans}, {w[0]})')
            self.check(aw.qmc.roastLevelTarget == TARGET_LEVEL, f'roast setup set the target roast level to City+ ({aw.qmc.roastLevelTarget})')
            bg = str(getattr(aw.qmc, 'backgroundpath', '') or '')
            self.check(bool(suggested) and os.path.normcase(bg) == os.path.normcase(suggested),
                f'suggested background loaded ({os.path.basename(suggested)} -> {os.path.basename(bg)})')
            import re as _re
            grams = _re.search(r'(\d+) g', first.text()) if first is not None else None
            self.check(' India Natural ' in os.path.basename(suggested) and grams is not None and abs(int(grams.group(1)) - 1200) <= 120,
                f"suggested background is an India Natural of the same batch size ({grams.group(1) if grams else '?'} g)")
            tiles_check('after setup', 'BEAN · vs #', 'India Natural', 'IN 1200 g', 'OUT weigh', attention='')

        # the roast level: the level named for the BT read, in the guide too, and the alerts for the target level set in the
        # roast setup. The levels expected are those of the default limits (BT 195, 200, 204, 209, 212 C); with other limits
        # in the settings tested only what is shown is checked against itself
        def roast_level_check(phase: str, expected: tuple[int, ...], in_guide: bool = True) -> None:
            if not qmc.roastLevelFlag:
                self.record('roast_level_off', phase=phase)
                return
            level, estimate, nxt, secs = aw.roastLevelStatus()
            to_target = aw.roastLevelSeconds(TARGET_LEVEL)
            alerts = sorted(aw.roastLevelAlerted)
            defaults = (list(qmc.roastLevelLimits) == [195, 200, 204, 209, 212] and qmc.roastLevelOffset == 0
                and qmc.roastLevelETweight == 0 and qmc.roastLevelXweight == 0)
            self.record('roast_level', phase=phase, bt=qmc.temp2[-1] if qmc.temp2 else None, level=level, estimate=estimate, next=nxt,
                seconds=secs, seconds_to_target=to_target, alerts=alerts, limits=list(qmc.roastLevelLimits), defaults=defaults)
            names = ' or '.join(aw.roastLevelName(i) for i in expected)
            if defaults:
                self.check(level in expected, f'roast level {phase}: {aw.roastLevelName(level) if level is not None else None} at BT {estimate} (expected {names})')
            if level is not None and in_guide:
                guide_check(f'roast level {phase}', aw.roastLevelName(level))
            # ahead of the target: an alert once the countdown is within 30 s; from the target on: the alert to drop
            if level is not None and level >= TARGET_LEVEL:
                self.check(('reached', TARGET_LEVEL) in aw.roastLevelAlerted, f'roast level {phase}: alert given on reaching the target ({alerts})')
            else:
                self.check(('reached', TARGET_LEVEL) not in aw.roastLevelAlerted, f'roast level {phase}: no alert for a target not reached ({alerts})')
                if to_target is not None and to_target <= 30:
                    self.check(('soon', TARGET_LEVEL) in aw.roastLevelAlerted, f'roast level {phase}: alert given {to_target:.0f} s ahead of the target ({alerts})')

        def weigh_out() -> None:
            self.tap(self.panel('assist_weigh'), 'Weigh out')
            QApplication.processEvents()
            dlg = aw.findChild(QDialog, 'assist_weigh_dialog')
            if dlg is None:
                self.check(False, 'weigh-out dialog opens')
                return
            layout_check('weigh-out dialog', dlg)
            tare, reading = dlg.findChild(QLineEdit, 'weigh_tare'), dlg.findChild(QLineEdit, 'weigh_reading')
            self.check(tare is not None and tare.text() == '1246', f"cooling container defaults to 1246 g ({tare.text() if tare else None})")
            if tare is not None and reading is not None:
                tare.setText('1246')
                reading.setFocus()
                for k in '2270':
                    self.tap(dlg.findChild(QPushButton, f'weigh_key_{k}'), f'key {k}', touch=True)
            result = dlg.findChild(QLabel, 'weigh_result')
            self.record('weigh_result', text=result.text() if result is not None else '')
            self.tap(dlg.findChild(QPushButton, 'weigh_apply'), 'weigh Apply')
            QApplication.processEvents()
            self.check(float(aw.qmc.weight[1]) == 1024.0, f'weight out = reading - container ({aw.qmc.weight[1]})')
            tiles_check('after weigh-out', 'OUT 14.7 % 1024 g', 'IN 1200 g', attention='')

        # ---- agent panel (its Anthropic connection), against dev/fake_claude_api.py (ANTHROPIC_BASE_URL set by e2e-test.ps1)
        from PyQt6.QtWidgets import QTextBrowser

        def agent_panel() -> QWidget | None:
            return next((w for w in QApplication.topLevelWidgets() if w.objectName() == 'agent_panel' and w.isVisible()), None)

        def agent_open() -> None:
            self.tap(self.panel('assist_agent'), 'Ask agent')
            QApplication.processEvents()
            panel = agent_panel()
            self.check(panel is not None, 'Agent panel opens')
            if panel is not None:
                layout_check('Agent panel', panel)

        def agent_ask(index: int) -> None:
            panel = agent_panel()
            if panel is None:
                return
            self.agent_replies = panel.findChild(QTextBrowser, 'agent_view').toPlainText().count('FAKE-CLAUDE reply')
            self.tap(panel.findChild(QPushButton, f'agent_quick_{index}'), f'Agent quick prompt {index}')

        def agent_reply() -> bool:
            panel = agent_panel()
            text = panel.findChild(QTextBrowser, 'agent_view').toPlainText() if panel is not None else ''
            if text.count('FAKE-CLAUDE reply') > self.agent_replies:
                line = next(l for l in reversed(text.splitlines()) if 'FAKE-CLAUDE reply' in l)
                self.record('agent_reply', text=line)
                self.check('BT is None' not in line, f'Agent panel reply used the live roast tool ({line.strip()})')
                return True
            if time.time() - self.step_started > 90: # the first reply includes loading the SDK
                self.check(False, f'Agent panel replied (shows {text[-200:]!r})')
                return True
            return False

        def agent_close() -> None:
            panel = agent_panel()
            if panel is not None:
                panel.close()

        # ---- tasting log (the profile points the log at the test folder)
        def tasting_dialog() -> QDialog | None:
            return next((d for d in aw.findChildren(QDialog, 'assist_tasting_dialog') if d.isVisible()), None)

        def tasting_entry() -> None:
            self.tap(self.panel('assist_tasting'), 'Tasting log')
            QApplication.processEvents()
            dlg = tasting_dialog()
            if dlg is None or not dlg.isVisible():
                self.check(False, 'tasting dialog opens')
                return
            layout_check('tasting dialog', dlg)
            def tap_name(name: str) -> None:
                self.tap(dlg.findChild(QPushButton, name), name)
            tap_name('tasting_method_espresso')
            for field, keys in (('grind', '12'), ('dose_g', '18'), ('yield_g', '36'), ('time_s', '28')):
                tap_name(f'tasting_select_{field}')
                for k in keys:
                    tap_name(f'tasting_key_{k}')
                if field == 'grind':
                    tap_name('tasting_step_+0.5')
            tap_name('tasting_score_4')
            tap_name('tasting_dev_right')
            tap_name('tasting_taste_sweet')
            roasts = dlg.findChild(QListWidget, 'tasting_roasts')
            item = roasts.currentItem() if roasts is not None else None
            self.tasting_roast = (item.data(Qt.ItemDataRole.UserRole) or {}).get('name', '') if item is not None else ''
            self.record('tasting_roast', roast=self.tasting_roast)
            tap_name('tasting_save')
            QApplication.processEvents()
            from artisanlib import touch_controls
            path = touch_controls._instance.assist.tastings.path if touch_controls._instance is not None else '' # noqa: SLF001
            rows = [json.loads(l) for l in Path(path).read_text(encoding='utf-8').splitlines() if l.strip()] if path and Path(path).exists() else []
            last = rows[-1] if rows else {}
            self.record('tasting_saved', path=path, entry=last)
            self.check(last.get('roast') == self.tasting_roast and last.get('method') == 'Espresso' and last.get('grind') == 12.5
                and last.get('dose_g') == 18 and last.get('yield_g') == 36 and last.get('time_s') == 28 and last.get('score') == 4
                and last.get('development') == 'right' and last.get('descriptors') == ['Sweet'], f'tasting saved with the brew settings ({last})')

        def tasting_recall() -> None:
            self.tap(self.panel('assist_tasting'), 'Tasting log')
            QApplication.processEvents()
            dlg = tasting_dialog()
            if dlg is None:
                return
            self.tap(dlg.findChild(QPushButton, 'tasting_method_espresso'), 'tasting_method_espresso')
            last = dlg.findChild(QLabel, 'tasting_last')
            text = last.text() if last is not None else ''
            self.check('Last espresso' in text and '12.5' in text and '18→36 g' in text, f'tasting dialog recalls the last espresso ({text})')
            self.tap(dlg.findChild(QPushButton, 'tasting_use_last'), 'tasting_use_last')
            grind = dlg.findChild(QLineEdit, 'tasting_grind')
            self.check(grind is not None and grind.text() == '12.5', f"'Start from last' fills the grind ({grind.text() if grind else None})")
            self.tap(dlg.findChild(QPushButton, 'tasting_close'), 'tasting_close')

        # this build's layout: the readings in the row under the top row (no View > Readings), the sliders hidden until
        # View > Sliders shows them; the panel sets fan and drum. The test then shows them, to drag them as well
        def layout_defaults() -> None:
            from PyQt6.QtCore import QRect
            from artisanlib import touch_controls
            controls = touch_controls._instance # noqa: SLF001
            row = getattr(controls, 'readings_row', None)
            self.check(row is not None and aw.lcdFrame.isVisible() and aw.lcdFrame.parentWidget() is row
                and controls.panel.isAncestorOf(row),
                f'readings shown across the top of the panel (visible: {aw.lcdFrame.isVisible()})')
            sizes = {name: (lcd.width(), lcd.height()) for name, lcd in (('ET', aw.lcd2), ('BT', aw.lcd3), ('dBT', aw.lcd5)) if lcd.isVisible()}
            self.record('readings', sizes=sizes, row=row.width() if row is not None else 0, frame=aw.lcdFrame.width())
            self.check(bool(sizes) and all(w >= 96 and h >= 44 for w, h in sizes.values()) and row is not None
                and aw.lcdFrame.width() <= row.width(),
                f'the readings are larger than Artisan has them (35 px tall, 80 wide) and fit the panel: {sizes} in {row.width() if row else 0} px')
            timer = QRect(aw.lcd1.mapTo(aw.level1frame, aw.lcd1.rect().topLeft()), aw.lcd1.size())
            self.check(aw.level1frame.rect().contains(timer) and aw.lcd1.height() >= aw.lcd1.minimumHeight(),
                f'the timer is shown whole in the top row ({timer.height()} px of {aw.lcd1.minimumHeight()} asked, row {aw.level1frame.height()} px)')
            legend = getattr(controls, 'legend', None)
            self.check(legend is not None and legend.parentWidget() is aw.level1frame and legend.isVisible(),
                'the legend is in the top row: no row of its own takes height from the graph')
            menu = aw.viewMenu.actions() if aw.viewMenu is not None else []
            self.check(aw.readingsAction not in menu and aw.readingsAction.shortcut().isEmpty(), 'no View > Readings, no shortcut X')
            self.check(not aw.sliderDock.isVisible() and aw.eventslidersflags == [0, 0, 0],
                f'sliders hidden by default (flags {aw.eventslidersflags})')
            self.check(not aw.extrabuttondialogs.isVisible(), 'Fan/Drum On/Off buttons hidden: the panel has Run/Stop')
            shown = [aw.qmc.device_name_subst(n) for i, n in enumerate(aw.qmc.extraname2[:len(aw.qmc.extradevices)])
                if aw.extraLCDframe2[i].isVisible()]
            self.check(not {'drum', 'air', 'fan'} & {s.strip().lower() for s in shown},
                f'drive speeds not repeated in the readings row (shown: {shown})')
            actions = getattr(aw.ntb, '_actions', {})
            off = [n for n in ('back', 'forward', 'pan', 'zoom') if n in actions and actions[n].isVisible() and not actions[n].isEnabled()]
            self.check(len(off) == 4, f'Pan/Zoom/Back/Forward take no taps while the roaster is on (greyed: {off})')
            self.check(aw.qmc.backgroundeventsflag, "background roast's fan and drum changes are drawn (layout defaults)")
            step = self.panel('assist_step')
            from artisanlib import touch_controls
            self.check(step.isVisible() and touch_controls._instance.panel.isAncestorOf(step) and not step.isEnabled(), # noqa: SLF001
                f"mark button in the panel, waiting for START ({step.text()!r})")
        def show_sliders() -> None: # after START, which applies the sliders' visibility for recording
            self.check(not aw.sliderDock.isVisible(), 'sliders still hidden while recording')
            aw.showSliders(changeDefault=False)
            QApplication.processEvents()
            self.check(aw.sliderDock.isVisible(), 'View > Sliders shows them')
            # the slider column moves everything right of it, deliberately: the element buttons' places are taken anew
            self.element_places = None
            self.panel_places = None

        # the roast archive commits and pushes in the background after saves and tastings (after a debounce): wait
        # until it is idle and the remote has what was committed, for up to two minutes
        def archive_synced() -> bool:
            from artisanlib import roast_archive
            archive = roast_archive._instance # noqa: SLF001
            if archive is None or time.time() - self.step_started > 120:
                return True
            if time.time() - self.step_started < 10 or archive.lock.locked() or archive.timer.isActive() or archive.pending:
                return False
            import subprocess
            def head(repo: str) -> str:
                git = archive.git or 'git'
                # --git-dir: with safe.bareRepository=explicit, git -C refuses the bare remote
                return subprocess.run([git, '--git-dir', repo, 'rev-parse', 'HEAD'], capture_output=True, text=True, check=False).stdout.strip()
            remote = str(Path(archive.repo).parent / 'archive-remote.git')
            local = head(str(Path(archive.repo) / '.git'))
            return bool(local) and local == head(remote)

        def check_window() -> None:
            g = aw.frameGeometry()
            screen = aw.screen()
            if self.maximize and screen is not None:
                avail = screen.availableGeometry()
                self.check(g.height() >= 0.9 * avail.height() and g.width() >= 0.9 * avail.width(),
                    f'window fills the screen ({g.width()}x{g.height()} of {avail.width()}x{avail.height()})')

        self.steps = [
            ('preset prompt', answer_preset_prompt),
            ('settle', wait(2)),
            ('window', once(check_window)),
            ('history indexed', wait(6)), # first scan of the roast folder runs in the background
            ('roast setup', once(roast_setup)),
            ('layout off', once(lambda: layout_check('before ON'))),
            ('buttons on the right', once(buttons_right_check)),
            ('left-handed', once(hand_check)),
            ('plan dialog', once(plan_dialog_check)),
            ('right element off before ON', once(lambda: self.tap(self.panel('assist_element_R'), 'element R'))),
            ('ON', once(lambda: self.tap(aw.buttonONOFF, 'ON'))),
            ('sampling', wait(5)),
            ('elements at ON', once(lambda: elements_check('at ON (all on for a new roast)', [True, True, True]))),
            ('layout defaults', once(layout_defaults)),
            ('guide preheat', once(lambda: guide_check('preheat', 'Preheat', 'ET'))),
            ('preheat estimate', once(preheat_check)),
            ('panel places preheat', once(lambda: panel_places_check('in preheat'))),
            ('auto before START', once(auto_not_before_start)),
            ('START', once(lambda: self.tap(aw.buttonSTARTSTOP, 'START', touch=False))),
            ('recording', wait(6)),
            ('show sliders', once(show_sliders)),
            ('fan on', once(lambda: self.tap(self.panel('touch_fan_on'), 'Fan On'))),
            ('drum on', once(lambda: self.tap(self.panel('touch_drum_on'), 'Drum On', touch=False))),
            ('fan 30', once(lambda: self.drag(aw.slider1, 'fan slider', 30))),
            ('drum 50', once(lambda: self.drag(aw.slider2, 'drum slider', 50))),
            ('charge preset', once(lambda: self.panel_taps(['assist_charge'], 'fan slider', 120, [(23, 8193, 1200)]))),
            ('charge and drop buttons', once(lambda: self.check(
                [line.strip() for line in self.panel('assist_charge').text().split('\n')] == ['Charge', f'fan {the_assist().charge_fan}', f'drum {the_assist().charge_drum}']
                and [line.strip() for line in self.panel('assist_drop').text().split('\n')] == ['Drop', f'fan {the_assist().drop_fan}', f'drum {the_assist().drop_drum}']
                and self.panel('assist_drop').isVisible() and self.panel('assist_drop').width() >= self.panel('assist_drop').sizeHint().width() - 2,
                f"Charge and Drop each say what they set, in full ({self.panel('assist_charge').text()!r}, {self.panel('assist_drop').text()!r}, "
                f"{self.panel('assist_drop').width()} px for {self.panel('assist_drop').sizeHint().width()})"))),
            ('preheat', wait(5)),
            ('charge', once(charge)),
            ('wait charge', ensure_charge),
            ('to TP+60', until_roast(130)),
            ('elements after charge', once(lambda: elements_check('after CHARGE', [True, True, True], [1, 1, 1]))),
            ('guide drying', once(lambda: guide_check('drying', 'Drying', 'DRY END at'))),
            ('cue on the control', once(cue_check)),
            ('countdown drying', once(lambda: countdown_check('while drying'))),
            ('axis labels', once(axis_check)),
            ('legend', once(legend_check)),
            ('panel places drying', once(lambda: panel_places_check('while drying'))),
            ('fan 20', once(lambda: self.drag(aw.slider1, 'fan slider', 20))),
            ('agent open', once(agent_open)),
            ('agent ask 1', once(lambda: agent_ask(0))),
            ('agent reply 1', agent_reply),
            ('agent ask 2', once(lambda: agent_ask(1))), # a follow-up: the whole conversation goes with it
            ('agent reply 2', agent_reply),
            ('agent close', once(agent_close)),
            ('auto arm', once(auto_arm)),
            ('auto sets drum', auto_made),
            ('auto announces next', auto_announces_next),
            ('auto stopped', wait(7)),
            ('auto stayed stopped', once(auto_stayed_stopped)),
            ('sounds', once(sounds_check)),
            ('alert waits', wait(22)),
            ('alert escalates', once(lambda: self.check(the_assist().alert_level >= 1 and 'manual2' in the_assist().sounds_played,
                f'an action left undone is asked for harder after a while (level {the_assist().alert_level}, sounds {the_assist().sounds_played[-6:]})'))),
            ('alert dismissed', once(alert_check)),
            ('to DRY', until_roast(DRY_AT)),
            ('DRY', once(lambda: mark_tap('DRY', 'DRY END', 1, double=True))),
            ('right element off', once(lambda: self.tap(self.panel('assist_element_R'), 'element R'))),
            ('after DRY', wait(1)), # a person looks at the screen before the next action
            ('panel fan 120', once(lambda: self.panel_taps(['touch_fan_preset_120'], 'fan slider', 120, [(23, 8193, 1200)]))),
            # the fan quantifier moves the slider to the drive's readback while it ramps; a preset tap on the value it
            # passes through is still sent (it was skipped before: the drive went on to 120)
            ('readback moves fan', once(lambda: aw.moveslider(0, 80))),
            ('panel fan 80 mid-ramp', once(lambda: self.panel_taps(['touch_fan_preset_80'], 'fan slider', 80, [(23, 8193, 800)]))),
            ('fan 80 settle', wait(1.5)),
            ('panel fan 120 again', once(lambda: self.panel_taps(['touch_fan_preset_120'], 'fan slider', 120, [(23, 8193, 1200)]))),
            ('heat 190', once(lambda: self.drag(aw.slider4, 'heat slider', 190, touch=False))),
            ('panel drum 25', once(lambda: self.panel_taps(['touch_drum_preset_25'], 'drum slider', 25, [(22, 8193, 250)]))),
            ('drum 25 outcome', wait(1.5)),
            ('check drum 25', once(lambda: check_panel_confirmation('drum', 22, 8193, 250))),
            ('to mid', until_roast(450)),
            ('guide maillard', once(lambda: guide_check('Maillard', 'Maillard', 'First crack ~'))),
            ('stage marks maillard', once(lambda: stage_check('in Maillard', ['DRY END'], ['DRYING', 'MAILLARD']))),
            ('countdown maillard', once(lambda: countdown_check('in Maillard'))),
            ('guards', once(guards_check)),
            ('guards wait', wait(5)),
            ('guards after', once(guards_after)),
            ('panel places maillard', once(lambda: panel_places_check('in Maillard'))),
            ('shot maillard', once(lambda: self.shot('maillard'))),
            ('elements right off', once(lambda: elements_check('right off', [True, True, False], [1, 1, 1]))),
            ('right element on', once(lambda: self.tap(self.panel('assist_element_R'), 'element R'))),
            ('elements right on', once(lambda: elements_check('right on again', [True, True, True], [1, 1, 2]))),
            # four quick -5 taps: one command (1000) after the taps stop, not four
            ('panel fan -20', once(lambda: self.panel_taps(['touch_fan_minus'] * 4, 'fan slider', 100, [(23, 8193, 1000)], exactly=1))),
            ('panel settle', wait(2)),
            ('panel drum +5', once(lambda: self.panel_taps(['touch_drum_plus'], 'drum slider', 30, [(22, 8193, 300)], exactly=1))),
            ('to FCs', until_roast(FCS_AT)),
            ('FCs', once(lambda: mark_tap('FCs', 'FIRST CRACK', 2))),
            ('fan 120 again', once(lambda: self.drag(aw.slider1, 'fan slider', 120))),
            ('development', wait(4)),
            ('guide development', once(lambda: guide_check('development', 'Development', 'Drop window'))),
            ('countdown development', once(lambda: countdown_check('in development'))),
            ('second crack', once(second_crack)),
            ('undo tap', once(undo_tap)),
            ('undo hold', wait(1)),
            ('undo release', once(undo_release)),
            ('stage marks development', once(lambda: stage_check('in development', ['DRY END', 'FIRST CRACK', '2ND CRACK'],
                ['DRYING', 'MAILLARD', 'DEVELOPMENT']))),
            ('panel places development', once(lambda: panel_places_check('in development'))),
            ('shot development', once(lambda: self.shot('development'))),
            ('to City', until_roast(650)), # BT 200 to 201: City begins at 200, Half City at 195
            ('roast level development', once(lambda: roast_level_check('in development', (0, 1)))),
            ('shot late development', once(lambda: self.shot('late-development'))),
            ('to DROP', until_roast(DROP_AT)),
            ('drop', once(drop)),
            ('wait drop', ensure_drop),
            ('roast level drop', once(lambda: roast_level_check('at DROP', (1, 2), in_guide=False))), # BT 204: City+ begins there
            ('cooling', wait(6)),
            ('drop settings', once(drop_settings_check)),
            ('dialogs', once(dismiss_dialogs)),
            ('guide after drop', once(lambda: guide_check('cool-down', 'Dropped', 'development', 'Weigh out'))),
            ('no countdown after drop', once(lambda: self.check(the_assist().time_left_label.text() == '',
                f'after DROP nothing counts down beside the timer ({the_assist().time_left_label.text()!r})'))),
            ('panel places cool-down', once(lambda: panel_places_check('in cool-down'))),
            # after DROP the button shows it done for some seconds without taking a tap (double-tap guard); a person sees
            # COOL END come up, so the test waits for it as well
            ('mark button unlocked', lambda: self.panel('assist_step').isEnabled() or time.time() - self.step_started > 15),
            ('mark button cool', once(lambda: mark_tap('COOL', 'COOL END', 7))),
            ('tiles after drop', once(lambda: tiles_check('after drop', 'OUT weigh', attention='assist_weigh'))),
            ('weigh out', once(weigh_out)),
            ('panel drum stop', once(lambda: self.panel_taps(['touch_drum_off'], 'drum slider',
                the_assist().drop_drum if not self.faults else 30, [(22, 8192, 1)]))),
            ('drum off', once(lambda: self.tap(self.panel('touch_drum_off'), 'Drum Off'))),
            ('fan off', once(lambda: self.tap(self.panel('touch_fan_off'), 'Fan Off', touch=False))),
            ('settle off', wait(3)),
            ('OFF', once(lambda: self.tap(aw.buttonONOFF, 'OFF'))),
            ('autosave', wait(5)),
            ('dialogs again', once(dismiss_dialogs)),
            ('layout after OFF', once(lambda: layout_check('after OFF'))),
            ('guide saved', once(lambda: guide_check('after OFF', 'Last roast', 'SAVED', 'India Natural'))),
            ('save said', once(lambda: self.check('saved' in the_assist().sounds_played,
                f"the save at the end of the roast is heard (sounds: {the_assist().sounds_played[-5:]})"))),
            ('saved roast listed', once(lambda: self.check(any(os.path.normcase(os.path.normpath(str(r['path']))) == os.path.normcase(os.path.normpath(str(aw.curFile)))
                for r in the_assist().history.roasts()), 'the roast just saved is among the roasts to follow, without a restart'))),
            ('tasting', once(tasting_entry)),
            ('tasting recall', once(tasting_recall)),
            ('archive sync', archive_synced), # the roast archive commits and pushes after saves and tastings
            ('writes', once(writes_check)),
            ('finish', once(finish)),
        ]

    def tick(self) -> None:
        try:
            if self.aw is not None:
                keep_on_top(self.aw) # again with every tick: showing a window anew may drop it
            if self.aw is None:
                for w in QApplication.topLevelWidgets():
                    if type(w).__name__ == 'ApplicationWindow' and w.isVisible():
                        problem = self.not_the_simulator(w)
                        if problem: # nothing has been tapped yet: leave at once, without closing through the GUI
                            self.record('abort', why=f'not driving this Artisan: {problem}')
                            os._exit(4)
                        self.aw = w
                        assert self.sim.connect(), 'simulator not reachable'
                        w.modbus.write_listeners.append(lambda *outcome: self.writes.append(outcome)) # from the MODBUS thread
                        if self.maximize: # the layout used at the roaster: the full available screen area
                            screen = w.screen()
                            if screen is not None:
                                w.setWindowState(Qt.WindowState.WindowNoState)
                                w.setGeometry(screen.availableGeometry())
                            w.showMaximized()
                            QApplication.processEvents()
                        self.check(keep_on_top(w), "Artisan's window is kept above other windows (the screen is recorded)")
                        g = w.frameGeometry()
                        self.record('app_ready', settings=QApplication.applicationName(), speed=self.speed, maximized=self.maximize,
                            window=[g.x(), g.y(), g.width(), g.height()], faults=self.faults)
                        self.build()
                        self.step_started = time.time()
                return
            while self.steps:
                name, done = self.steps[0]
                if not done():
                    return
                self.record('step_done', step=name)
                self.steps.pop(0)
                self.step_started = time.time()
        except Exception as e: # pylint: disable=broad-except
            self.record('driver_error', error=repr(e))
            self.failures.append(repr(e))
            self.steps = [s for s in self.steps if s[0] in {'OFF', 'finish'}] # stop sampling and quit cleanly
            if not self.steps: # failed before the script was built
                QTimer.singleShot(1000, (self.aw.close if self.aw is not None else QApplication.quit))
                QTimer.singleShot(30000, lambda: os._exit(3))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--speed', type=float, default=4.0)
    ap.add_argument('--port', type=int, default=5020)
    ap.add_argument('--maximize', action='store_true', help='maximize the window, as used at the roaster')
    ap.add_argument('--faults', default='', help="faults injected by the simulator, eg. 'drop=25:10:3;reject=22:8193:250;dropwrite=23:4'")
    args = ap.parse_args()
    if os.environ.get('ARTISAN_SETTINGS_PROFILE', '') != 'E2E': # before Artisan is even started (see not_the_simulator)
        sys.exit("The E2E driver only runs with the settings profile 'E2E' (ARTISAN_SETTINGS_PROFILE), which "
            'dev/e2e-test.ps1 points at the simulator. It presses ON and sends fan and drum commands.')
    session = Path(os.environ.get('ARTISAN_SESSION_DIR', Path.home() / 'artisan-sessions'))
    session.mkdir(parents=True, exist_ok=True)

    from artisanlib import main as artisan_main # creates the QApplication
    driver = Driver(args.speed, args.port, session / f'driver-{datetime.datetime.now(datetime.UTC).astimezone():%Y%m%d-%H%M%S}.jsonl', args.maximize, args.faults)
    timer = QTimer()
    timer.timeout.connect(driver.tick)
    timer.start(100)
    artisan_main.main()


if __name__ == '__main__':
    main()
