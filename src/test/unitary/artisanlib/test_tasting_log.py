"""The tasting and grind log (artisanlib/tasting_log.py): what is typed into a number field can never lock the log, a
log that already holds such an entry still opens, and a saved tasting can be corrected or taken out. All data here is
made up."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent, QEventLoop, QPointF, Qt, QTimer
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QWidget

from artisanlib import tasting_log
from artisanlib.hold_button import HOLD_MS
from artisanlib.tasting_log import TastingDialog, TastingLog, describe

ROASTS = [
    {'name': '4 Sample Bean Washed 26-12-18_2000', 'bean': 'Sample Bean Washed', 'date': '2026-12-18', 'weight_in_g': 1200.0,
        'fcs_time': 545.0, 'drop_time': 685.0, 'dev_time': 140.0, 'dtr_pct': 20.4, 'loss_pct': 15.2},
    {'name': '3 Example Natural 26-12-15_2000', 'bean': 'Example Natural', 'date': '2026-12-15', 'weight_in_g': 900.0},
]


class FakeSettings:
    """Stands in for QSettings: the tests leave the settings of this computer alone."""

    values:dict[str, Any] = {}

    def value(self, key:str, default:Any = None, **_:Any) -> Any:
        return self.values.get(key, default)

    def setValue(self, key:str, value:Any) -> None: # noqa: N802 # pylint: disable=invalid-name
        self.values[key] = value


class Window(QWidget):
    """Stands in for Artisan's window."""

    def __init__(self) -> None:
        super().__init__()
        self.messages:list[str] = []

    def sendmessage(self, text:str) -> None:
        self.messages.append(text)


_app:list[QApplication] = [] # kept: a QApplication nobody holds is taken down, and the widgets with it


def application() -> QApplication:
    if not _app:
        running:QCoreApplication|None = QApplication.instance()
        _app.append(running if isinstance(running, QApplication) else QApplication([]))
    return _app[0]


@pytest.fixture
def log(tmp_path:Path) -> TastingLog:
    return TastingLog(str(tmp_path / 'tasting-log.jsonl'))


@pytest.fixture
def opened(log:TastingLog, monkeypatch:pytest.MonkeyPatch) -> Any:
    """Opens the dialog over the log, as the Tasting log button does; the window and what was told to the roast
    assistant are in .aw and .saved."""
    application()
    FakeSettings.values = {}
    monkeypatch.setattr(tasting_log, 'QSettings', FakeSettings)
    aw = Window()
    saved:list[dict[str, Any]] = []
    assist = SimpleNamespace(tastings=log, history=SimpleNamespace(roasts=lambda: ROASTS), tasting_saved=saved.append)
    def dialog() -> TastingDialog:
        dlg = TastingDialog(aw, assist, 4.0) # type: ignore[arg-type] # stand-ins for the window and the roast assistant
        dlg.aw_stub, dlg.saved_stub = aw, saved # type: ignore[attr-defined]
        return dlg
    return dialog


def lines(log:TastingLog) -> list[dict[str, Any]]:
    path = Path(log.path)
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] if path.exists() else []


def brew(**more:Any) -> dict[str, Any]:
    return {'roast': ROASTS[0]['name'], 'bean': ROASTS[0]['bean'], 'method': 'Espresso', 'grinder': 'Sample Grinder', 'grind': 12.5,
        'dose_g': 18.0, 'yield_g': 36.0, 'time_s': 28.0, **more}


# ---- the line that describes a tasting

def test_describe_a_tasting() -> None:
    text = describe(brew(score=4, development='right', descriptors=['Sweet', 'Bright'], notes='made up'))
    assert text == 'Espresso · Sample Grinder 12.5 · 18→36 g in 28 s (1:2.0) · 4/5 · right · sweet, bright · “made up”'


@pytest.mark.parametrize('entry', [
    brew(dose_g='.'), brew(dose_g='18g'), brew(yield_g='36 g'), brew(time_s='.'), brew(dose_g=None, yield_g=None, time_s='28s'),
    brew(dose_g=True), brew(dose_g=float('nan')), brew(dose_g=float('inf'), yield_g=float('inf')), brew(dose_g=[18]),
    brew(descriptors='Sweet'), brew(descriptors=[1, None]), brew(descriptors={'a': 1}), brew(notes=7), brew(method=None), brew(score='x'),
    {}, {'removes': 'abc'},
])
def test_describe_never_fails_on_what_a_log_may_hold(entry:dict[str, Any]) -> None:
    assert isinstance(describe(entry), str)


def test_describe_shows_what_is_not_a_number_so_that_it_can_be_corrected() -> None:
    assert '18g' in describe(brew(dose_g='18g'))


# ---- the file

def test_add_and_read_back(log:TastingLog) -> None:
    first = log.add(brew())
    second = log.add(brew(method='Pour-over'))
    assert first['id'] != second['id'] and first['recorded']
    assert [e['id'] for e in log.entries()] == [first['id'], second['id']]
    assert [e['id'] for e in log.query(method='espresso')] == [first['id']]
    assert log.for_roast('4')[0]['id'] == second['id'] # newest first, by the batch number alone too
    assert log.grinders() == ['Sample Grinder']


def test_a_line_that_cannot_be_read_is_skipped(log:TastingLog) -> None:
    kept = log.add(brew())
    with open(log.path, 'a', encoding='utf-8') as f:
        f.write('not json\n[1, 2]\n\n')
    assert [e['id'] for e in log.entries()] == [kept['id']]


def test_a_correction_takes_the_place_of_the_tasting(log:TastingLog) -> None:
    first = log.add(brew(dose_g=81.0))
    later = log.add(brew(method='Pour-over'))
    fixed = log.replace(first['id'], brew(dose_g=18.0))
    assert fixed is not None and fixed['replaces'] == first['id'] and fixed['id'] != first['id']
    assert fixed['recorded'] == first['recorded'] and fixed['corrected'] # when it was tasted stays; when it was corrected is kept too
    assert [e['id'] for e in log.entries()] == [fixed['id'], later['id']] # in the place of the one it corrects
    assert log.entries()[0]['dose_g'] == 18.0
    # nothing is rewritten: the first line is still in the file, the correction is a line after it
    assert [e['id'] for e in lines(log)] == [first['id'], later['id'], fixed['id']]
    again = log.replace(fixed['id'], brew(dose_g=18.5))
    assert again is not None and [e['id'] for e in log.entries()] == [again['id'], later['id']]


def test_a_tasting_taken_out_is_no_longer_listed(log:TastingLog) -> None:
    first = log.add(brew())
    second = log.add(brew(method='Pour-over'))
    assert log.remove(first['id']) is True
    assert [e['id'] for e in log.entries()] == [second['id']]
    assert log.for_roast('4') == [second] and log.query(method='Espresso') == []
    assert [e.get('id') for e in lines(log)][:2] == [first['id'], second['id']] and lines(log)[2]['removes'] == first['id']
    assert log.remove(first['id']) is False and log.remove('no such id') is False and log.remove('') is False
    assert len(lines(log)) == 3 # nothing written for a tasting that is not there


def test_a_correction_of_a_tasting_that_is_not_there_is_refused(log:TastingLog) -> None:
    first = log.add(brew())
    log.remove(first['id'])
    assert log.replace(first['id'], brew()) is None and log.replace('', brew()) is None
    assert log.entries() == []


def test_a_correction_whose_tasting_is_missing_from_the_file_is_still_listed(log:TastingLog) -> None:
    # a file put together by hand, or cut short: what was tasted is not lost for it
    with open(log.path, 'w', encoding='utf-8') as f:
        f.write(json.dumps({**brew(), 'id': 'b', 'replaces': 'a'}) + '\n' + json.dumps({'removes': 'zz'}) + '\n')
    assert [e['id'] for e in log.entries()] == ['b']


# ---- the dialog

def test_a_stray_dot_in_a_number_field_is_not_saved_and_the_log_still_opens(opened:Any, log:TastingLog) -> None:
    dlg = opened()
    dlg.fields['dose_g'].setText('.')
    dlg.fields['yield_g'].setText('36')
    dlg.save()
    assert lines(log) == [] # nothing written
    assert 'Dose g' in dlg.message.text() and dlg.result() == 0 # said, and the dialog stays open to put it right
    dlg.fields['dose_g'].setText('18')
    dlg.save()
    assert [e['dose_g'] for e in lines(log)] == [18.0] and dlg.result() == 1
    assert len(dlg.saved_stub) == 1 and 'Tasting saved' in dlg.aw_stub.messages[-1]
    again = opened() # the Tasting log button, the next time
    assert 'Tasted before (1 of 1)' in again.earlier.full


@pytest.mark.parametrize(('field', 'text'), [('dose_g', '18g'), ('yield_g', '36 g'), ('time_s', '28s'), ('time_s', '.'), ('water_c', '9o'),
    ('dose_g', 'nan'), ('yield_g', 'inf'), ('dose_g', '-18'), ('time_s', '1:30')])
def test_what_is_not_a_number_is_not_saved(opened:Any, log:TastingLog, field:str, text:str) -> None:
    dlg = opened()
    dlg.fields[field].setText(text)
    dlg.save()
    assert lines(log) == [] and dlg.message.text() and dlg.result() == 0
    assert dlg.target is dlg.fields[field] # the keypad is on the field to put right


def test_a_grind_setting_need_not_be_a_number_and_a_comma_is_a_decimal_point(opened:Any, log:TastingLog) -> None:
    dlg = opened()
    dlg.fields['grind'].setText('2.3.1')
    dlg.fields['dose_g'].setText('18,5')
    dlg.save()
    assert [(e['grind'], e['dose_g']) for e in lines(log)] == [('2.3.1', 18.5)]
    assert isinstance(describe(log.entries()[0]), str)


def test_an_empty_form_is_saved_as_before(opened:Any, log:TastingLog) -> None:
    dlg = opened()
    dlg.save()
    assert len(lines(log)) == 1 and lines(log)[0]['roast'] == ROASTS[0]['name'] and dlg.result() == 1


@pytest.mark.parametrize('bad', [{'dose_g': '.', 'yield_g': 36.0}, {'dose_g': '18g', 'yield_g': 36.0}, {'time_s': '.', 'dose_g': None, 'yield_g': None},
    {'descriptors': 'Sweet'}, {'roast': None}, {'bean': 7, 'method': 7}])
def test_a_log_that_already_holds_such_an_entry_opens(opened:Any, log:TastingLog, bad:dict[str, Any]) -> None:
    # as written by the build before this one, which saved the entry and then failed on it at every opening
    with open(log.path, 'w', encoding='utf-8') as f:
        f.write(json.dumps({**brew(), 'id': 'old1', 'recorded': '2026-12-20T10:00:00+00:00', **bad}) + '\n')
    dlg = opened()
    dlg.update_last()
    dlg.fill_last()
    dlg.show()
    dlg.close()


def test_a_saved_tasting_is_corrected(opened:Any, log:TastingLog) -> None:
    first = log.add(brew(dose_g='.', score=2, development='under', descriptors=['Sour'], notes='made up'))
    dlg = opened()
    assert 'Tasted before (1 of 1)' in dlg.earlier.full
    assert not dlg.correct_button.isHidden() and not dlg.remove_button.isHidden() and dlg.older_button.isHidden()
    dlg.start_correction()
    # the form holds the tasting as it was saved; what was not a number is there to be put right
    assert dlg.fields['dose_g'].text() == '.' and dlg.fields['yield_g'].text() == '36' and dlg.fields['grind'].text() == '12.5'
    assert dlg.grinder.currentText() == 'Sample Grinder' and dlg.score_group.checkedId() == 2 and dlg.notes.text() == 'made up'
    assert dlg.dev_group.checkedId() == 0 and [b.text() for b in dlg.descriptor_buttons if b.isChecked()] == ['Sour']
    assert 'correction' in dlg.save_button.text().lower()
    dlg.save()
    assert len(lines(log)) == 1 and dlg.result() == 0 # still '.': not saved
    dlg.fields['dose_g'].setText('18')
    dlg.save()
    now = log.entries()
    assert len(now) == 1 and now[0]['dose_g'] == 18.0 and now[0]['replaces'] == first['id'] and now[0]['recorded'] == first['recorded']
    assert now[0]['score'] == 2 and now[0]['notes'] == 'made up' and now[0]['roast'] == first['roast']
    assert len(lines(log)) == 2 and len(dlg.saved_stub) == 1 and dlg.result() == 1
    assert 'corrected' in dlg.aw_stub.messages[-1].lower()


def test_a_correction_can_empty_a_field(opened:Any, log:TastingLog) -> None:
    log.add(brew(score=5, development='over', descriptors=['Ashy'], notes='made up'))
    dlg = opened()
    dlg.start_correction()
    dlg.fields['time_s'].setText('')
    dlg.notes.setText('')
    dlg.save()
    now = log.entries()[0]
    assert 'time_s' not in now and 'notes' not in now and now['score'] == 5 and now['descriptors'] == ['Ashy']


def test_another_roast_chosen_ends_the_correction(opened:Any, log:TastingLog) -> None:
    log.add(brew())
    dlg = opened()
    dlg.start_correction()
    assert dlg.editing is not None
    dlg.roasts.setCurrentRow(1)
    assert dlg.editing is None and 'correction' not in dlg.save_button.text().lower()
    dlg.save() # a new tasting of the other roast, not a correction of the first
    assert len(log.entries()) == 2 and 'replaces' not in lines(log)[-1] and lines(log)[-1]['roast'] == ROASTS[1]['name']


def test_a_saved_tasting_is_taken_out_by_a_hold_only(opened:Any, log:TastingLog) -> None:
    first = log.add(brew())
    second = log.add(brew(method='Pour-over'))
    dlg = opened()
    assert 'Tasted before (1 of 2)' in dlg.earlier.full and 'Pour-over' in dlg.earlier.full and not dlg.older_button.isHidden()
    dlg.remove_button.let_go.emit() # a tap
    assert len(log.entries()) == 2 and 'hold' in dlg.message.text().lower()
    dlg.show_older()
    assert 'Tasted before (2 of 2)' in dlg.earlier.full and 'Espresso' in dlg.earlier.full
    dlg.remove_button.acted.emit() # held
    assert [e['id'] for e in log.entries()] == [second['id']] and lines(log)[-1]['removes'] == first['id']
    assert 'Tasted before (1 of 1)' in dlg.earlier.full and dlg.older_button.isHidden()
    assert '1 tasting' in dlg.roasts.item(0).text() and '1 tastings' not in dlg.roasts.item(0).text()
    assert len(dlg.saved_stub) == 1 # the roast archive is told, as for a tasting saved
    dlg.remove_button.acted.emit()
    assert log.entries() == [] and dlg.earlier.isHidden() and dlg.correct_button.isHidden() and dlg.remove_button.isHidden()
    assert 'tasting' not in dlg.roasts.item(0).text()
    assert dlg.result() == 0 # the dialog stays open


def test_the_tasting_being_corrected_cannot_be_taken_out_from_under_the_form(opened:Any, log:TastingLog) -> None:
    log.add(brew())
    dlg = opened()
    dlg.start_correction()
    dlg.remove_button.acted.emit()
    assert dlg.editing is None and log.entries() == [] # taken out, and the form is a new tasting again
    dlg.save()
    assert len(log.entries()) == 1 and 'replaces' not in log.entries()[0]


def test_a_tasting_without_an_id_is_shown_but_not_changed(opened:Any, log:TastingLog) -> None:
    with open(log.path, 'w', encoding='utf-8') as f: # a line written by hand
        f.write(json.dumps(brew()) + '\n')
    dlg = opened()
    assert 'Tasted before (1 of 1)' in dlg.earlier.full
    assert not dlg.correct_button.isEnabled() and not dlg.remove_button.isEnabled()


def test_start_from_last_and_the_last_tasting_of_the_method(opened:Any, log:TastingLog) -> None:
    log.add(brew())
    dlg = opened()
    assert 'Last espresso (this bean, #4)' in dlg.last.text() and '18→36 g' in dlg.last.text()
    dlg.fill_last()
    assert dlg.fields['grind'].text() == '12.5' and dlg.fields['dose_g'].text() == '18'
    assert dlg.editing is None # it starts a new tasting from the last one; it corrects nothing


def test_a_correction_of_a_tasting_taken_out_meanwhile_is_not_lost(opened:Any, log:TastingLog) -> None:
    first = log.add(brew())
    dlg = opened()
    dlg.start_correction()
    log.remove(first['id']) # by an agent, or on another computer that shares the roast folder
    dlg.fields['dose_g'].setText('19')
    dlg.save()
    assert log.entries() == [] and dlg.result() == 0 and 'no longer' in dlg.message.text() and dlg.editing is None
    dlg.save() # again: as a new tasting
    assert [e['dose_g'] for e in log.entries()] == [19.0] and 'replaces' not in log.entries()[0] and dlg.result() == 1


def test_a_correction_keeps_a_method_that_is_none_of_the_buttons(opened:Any, log:TastingLog) -> None:
    log.add(brew(method='Moka pot', source='agent'))
    dlg = opened()
    dlg.start_correction()
    dlg.fields['dose_g'].setText('17')
    dlg.save()
    assert log.entries()[0]['method'] == 'Moka pot' and log.entries()[0]['source'] == 'agent' and log.entries()[0]['dose_g'] == 17.0


def test_the_dialog_fits_its_new_row(opened:Any, log:TastingLog) -> None:
    log.add(brew(notes='made up ' * 12))
    log.add(brew(method='Pour-over'))
    dlg = opened()
    dlg.show()
    application().processEvents()
    for b in (dlg.older_button, dlg.correct_button, dlg.remove_button):
        assert b.isVisible() and b.height() >= 9 * 4 - 1 # the height of a touch button at the 4 px/mm of these tests
    rows = [b.geometry() for b in (dlg.older_button, dlg.correct_button, dlg.remove_button)]
    assert not rows[0].intersects(rows[1]) and not rows[1].intersects(rows[2])
    dlg.close()


def test_a_roast_with_a_tasting_makes_the_dialog_no_taller_than_its_buttons_do(opened:Any, log:TastingLog) -> None:
    # the line of the tasting shown is one line beside the roast's figures, however long its notes: the row is as tall
    # as a button, and the label never asks for the width
    log.add(brew(notes='made up ' * 60))
    dlg = opened()
    dlg.show()
    application().processEvents()
    assert dlg.earlier.height() < dlg.correct_button.height() and dlg.earlier.text().endswith('…') and dlg.earlier.full.endswith('”')
    assert dlg.earlier.geometry().right() < dlg.correct_button.geometry().left()
    assert dlg.roast_info.height() + dlg.earlier.height() <= dlg.correct_button.height() + 4
    dlg.close()


def test_the_dialog_is_as_tall_with_the_buttons_of_a_tasting_as_with_its_line_alone(opened:Any, log:TastingLog) -> None:
    # it has to fit the roaster's screen without scrolling: the list of roasts gives up what the buttons add
    def content_height() -> int:
        dlg = opened()
        dlg.show()
        application().processEvents()
        application().processEvents()
        height = int(dlg.body.sizeHint().height())
        line = int(dlg.earlier.fontMetrics().lineSpacing())
        dlg.close()
        return height if not log.entries() else height - line # the line that says what was tasted before, as there always was
    without = content_height()
    log.add(brew())
    assert abs(content_height() - without) <= 2


# ---- a log that is damaged, in another encoding, or long (the blind review of this change, 2026-12-27)

def raw(log:TastingLog) -> bytes:
    return Path(log.path).read_bytes()


def two_without_a_line_end(log:TastingLog) -> tuple[dict[str, Any], dict[str, Any]]:
    """Two tastings, and the file ends without a line end, as an editor may save it."""
    first, second = log.add(brew()), log.add(brew(method='Pour-over'))
    Path(log.path).write_bytes(raw(log).rstrip(b'\r\n'))
    return first, second


def test_a_new_tasting_is_not_glued_to_a_last_line_without_a_line_end(log:TastingLog) -> None:
    first, second = two_without_a_line_end(log)
    before = raw(log)
    third = log.add(brew(method='Cupping'))
    assert [e['id'] for e in log.entries()] == [first['id'], second['id'], third['id']]
    assert raw(log).startswith(before) # nothing rewritten: only added to


def test_a_removal_after_a_last_line_without_a_line_end_takes_out_the_tasting_named(log:TastingLog) -> None:
    first, second = two_without_a_line_end(log)
    assert log.remove(first['id']) is True
    assert [e['id'] for e in log.entries()] == [second['id']]


def test_a_correction_after_a_last_line_without_a_line_end_is_kept(log:TastingLog) -> None:
    first, second = two_without_a_line_end(log)
    fixed = log.replace(first['id'], brew(dose_g=19.0))
    assert fixed is not None and [e['id'] for e in log.entries()] == [fixed['id'], second['id']]


def test_a_half_written_last_line_does_not_swallow_what_is_written_next(log:TastingLog) -> None:
    first = log.add(brew())
    with open(log.path, 'ab') as f:
        f.write(b'{"roast": "4 Sample Bean Washed 26-12-18_2000", "method": "Espr') # the computer went off here
    before = raw(log)
    second = log.add(brew(method='Cupping'))
    assert [e['id'] for e in log.entries()] == [first['id'], second['id']] and raw(log).startswith(before)
    assert log.remove(first['id']) is True and [e['id'] for e in log.entries()] == [second['id']]


def test_an_empty_or_missing_log_gets_no_line_end_before_its_first_line(log:TastingLog) -> None:
    log.add(brew())
    assert not raw(log).startswith((b'\n', b'\r'))
    Path(log.path).write_bytes(b'')
    log.add(brew())
    assert not raw(log).startswith((b'\n', b'\r')) and len(log.entries()) == 1


def test_remove_in_the_dialog_takes_out_the_tasting_shown_when_the_log_has_no_last_line_end(opened:Any, log:TastingLog) -> None:
    first, second = two_without_a_line_end(log)
    dlg = opened()
    dlg.show_older()
    assert 'Espresso' in dlg.earlier.full # the first one
    dlg.remove_button.acted.emit()
    assert [e['id'] for e in log.entries()] == [second['id']] and dlg.message.text().startswith('Removed')
    assert 'Tasted before (1 of 1)' in dlg.earlier.full and 'Pour-over' in dlg.earlier.full
    assert first['id'] not in [e.get('id') for e in log.entries()]


def test_a_change_that_does_not_read_back_is_said_not_claimed(opened:Any, log:TastingLog, monkeypatch:pytest.MonkeyPatch) -> None:
    # whatever damages the file: Remove and Correct say what happened to the tasting shown, never 'Removed' for another
    first, second = log.add(brew()), log.add(brew(method='Pour-over'))
    def glued(self:TastingLog, line:dict[str, Any]) -> None: # as the build before wrote after a last line without a line end
        Path(self.path).write_bytes(raw(self).rstrip(b'\r\n') + json.dumps(line).encode() + b'\n')
    monkeypatch.setattr(TastingLog, 'write', glued)
    with pytest.raises(OSError, match='read back'):
        log.remove(first['id'])
    monkeypatch.undo()
    monkeypatch.setattr(tasting_log, 'QSettings', FakeSettings)
    log2 = TastingLog(log.path)
    kept = log2.add(brew())
    assert log2.entries()[-1]['id'] == kept['id']
    monkeypatch.setattr(TastingLog, 'write', glued)
    dlg = opened()
    dlg.show_older() # not the last line of the file: the glued line hides that one, and not the one shown
    dlg.remove_button.acted.emit()
    assert 'Removed' not in dlg.message.text() and 'read back' in dlg.message.text() and dlg.aw_stub.messages == []
    monkeypatch.undo()
    monkeypatch.setattr(tasting_log, 'QSettings', FakeSettings)
    log.add(brew(method='Cupping')) # a whole line again
    dlg = opened()
    monkeypatch.setattr(TastingLog, 'write', glued)
    dlg.show_older()
    dlg.start_correction()
    assert dlg.editing is not None
    dlg.save()
    assert 'read back' in dlg.message.text() and dlg.result() == 0 and dlg.editing is None
    assert not any('corrected' in m.lower() for m in dlg.aw_stub.messages) and second['id']


def test_two_tastings_with_one_id_are_shown_but_neither_is_changed(opened:Any, log:TastingLog) -> None:
    # a line copied by hand: which of the two a correction or a removal would mean cannot be told
    with open(log.path, 'w', encoding='utf-8') as f:
        f.write(json.dumps({**brew(), 'id': 'same'}) + '\n' + json.dumps({**brew(method='Pour-over'), 'id': 'same'}) + '\n')
    assert log.remove('same') is False and log.replace('same', brew()) is None and len(log.entries()) == 2
    dlg = opened()
    assert 'Tasted before (1 of 2)' in dlg.earlier.full and not dlg.correct_button.isEnabled() and not dlg.remove_button.isEnabled()
    dlg.remove_button.acted.emit()
    dlg.start_correction()
    assert len(log.entries()) == 2 and dlg.editing is None


@pytest.mark.parametrize('damage', ['cut inside a character', 'windows-1252', 'utf-16', 'utf-8 with a mark at its start', 'very deep'])
def test_a_log_that_is_not_all_utf8_opens_and_loses_nothing(opened:Any, log:TastingLog, damage:str) -> None:
    good = log.add(brew(notes='crème'))
    text = Path(log.path).read_text(encoding='utf-8')
    expected = 1
    if damage == 'cut inside a character':
        Path(log.path).write_bytes(raw(log) + json.dumps({**brew(), 'id': 'cut', 'notes': 'café'}, ensure_ascii=False).encode()[:-3]) # inside the é
    elif damage == 'windows-1252':
        Path(log.path).write_bytes(text.encode('cp1252') + json.dumps({**brew(), 'id': 'plain'}).encode() + b'\n')
        expected = 2 # both lines are read; the one with the é has a mark where it was
    elif damage == 'utf-16':
        Path(log.path).write_bytes(text.encode('utf-16'))
        expected = 0 # nothing of it can be read; nothing of it is touched
    elif damage == 'utf-8 with a mark at its start':
        Path(log.path).write_bytes(b'\xef\xbb\xbf' + raw(log)) # as Notepad saves
    else:
        Path(log.path).write_bytes(raw(log) + b'[' * 200000 + b'\n')
    before = raw(log)
    assert len(log.entries()) == expected
    if damage in {'cut inside a character', 'utf-8 with a mark at its start', 'very deep'}:
        assert log.entries()[0]['id'] == good['id'] and log.entries()[0]['notes'] == 'crème'
    dlg = opened() # the Tasting log button
    dlg.show()
    dlg.fields['dose_g'].setText('18')
    dlg.save()
    assert dlg.result() == 1 and len(log.entries()) == expected + 1 and log.entries()[-1]['dose_g'] == 18.0
    assert raw(log).startswith(before) # nothing lost, nothing rewritten
    if expected:
        again = opened()
        again.remove_button.acted.emit() # the newest: the one just saved
        assert len(log.entries()) == expected and raw(log).startswith(before)


def long_log(log:TastingLog, tastings:int, corrections:int) -> None:
    rows = [{**brew(), 'roast': f'{i % 40 + 1} Made Up Bean', 'id': f'id{i}', 'recorded': '2026-01-01T10:00:00+00:00'} for i in range(tastings)]
    rows += [{**brew(dose_g=19.0), 'roast': f'{i % 40 + 1} Made Up Bean', 'id': f'fix{i}', 'replaces': f'id{i * 3}'} for i in range(corrections)]
    rows += [{'removes': f'id{i * 3 + 1}'} for i in range(corrections // 10)]
    with open(log.path, 'w', encoding='utf-8') as f:
        f.write(''.join(json.dumps(r) + '\n' for r in rows))


def test_a_long_log_with_many_corrections_is_resolved_in_one_pass(log:TastingLog) -> None:
    # 20,000 tastings and 5,000 corrections took the first version of this change seven seconds for each reading
    long_log(log, 20000, 5000)
    start = time.perf_counter()
    entries = log.entries()
    assert time.perf_counter() - start < 3.0
    assert len(entries) == 20000 - 500 and entries[0]['id'] == 'fix0' and entries[2]['id'] == 'fix1'
    assert [e['id'] for e in entries[:4]] == ['fix0', 'id2', 'fix1', 'id5'] # in the place of what they correct; id1 and id4 taken out


def test_the_dialog_opens_on_a_long_log_in_the_time_it_takes_to_read_it_once(opened:Any, log:TastingLog, monkeypatch:pytest.MonkeyPatch) -> None:
    # 5,000 tastings and 1,000 corrections: 13 s for the first version of this change, 1.3 s for the build before
    long_log(log, 5000, 1000)
    roasts = [{'name': f'{n} Made Up Bean', 'bean': 'Made Up Bean', 'date': '2026-12-01', 'weight_in_g': 1200.0} for n in range(60, 0, -1)]
    reads:list[int] = []
    real = TastingLog.lines
    def counted(self:TastingLog) -> list[dict[str, Any]]:
        reads.append(1)
        return real(self)
    monkeypatch.setattr(TastingLog, 'lines', counted)
    saved = list(ROASTS)
    ROASTS[:] = roasts
    try:
        start = time.perf_counter()
        dlg = opened()
        dlg.show()
        application().processEvents()
        took = time.perf_counter() - start
    finally:
        ROASTS[:] = saved
    assert len(reads) <= 2, f'the file was read {len(reads)} times to open the dialog' # once, however many roasts are listed
    assert took < 2.0, f'{took:.1f} s'
    assert '#40 ' in dlg.roasts.item(20).text() and 'tastings' in dlg.roasts.item(20).text()
    dlg.close()


def test_what_is_read_is_read_again_when_the_file_changes(log:TastingLog) -> None:
    first = log.add(brew())
    assert len(log.entries()) == 1 and len(log.entries()) == 1
    with open(log.path, 'a', encoding='utf-8') as f: # by another program: an agent on another computer, a sync
        f.write(json.dumps({**brew(), 'id': 'other'}) + '\n')
    assert [e['id'] for e in log.entries()] == [first['id'], 'other']
    log.entries()[0]['dose_g'] = 99.0 # what a caller does to what it was given changes nothing for the next
    assert log.entries()[0]['dose_g'] == 18.0
    os.remove(log.path)
    assert log.entries() == []


# ---- the dialog: Older while correcting, and the hold on Remove with a real press

def test_while_correcting_the_tasting_shown_stays_the_one_corrected(opened:Any, log:TastingLog) -> None:
    first, second = log.add(brew()), log.add(brew(method='Pour-over'))
    dlg = opened()
    assert not dlg.older_button.isHidden()
    dlg.start_correction() # of the newest: the pour-over
    assert dlg.older_button.isHidden() # nothing else can be shown above the form while it corrects this one
    dlg.show_older()
    assert 'Pour-over' in dlg.earlier.full and 'Tasted before (1 of 2)' in dlg.earlier.full
    assert dlg.editing is not None and dlg.editing['id'] == second['id'] and 'shown above' in dlg.message.text()
    dlg.fields['dose_g'].setText('17')
    dlg.save()
    now = {e['method']: e for e in log.entries()}
    assert now['Pour-over']['dose_g'] == 17.0 and now['Espresso']['id'] == first['id'] and now['Espresso']['dose_g'] == 18.0


def test_older_is_back_once_the_correction_is_over(opened:Any, log:TastingLog) -> None:
    log.add(brew())
    log.add(brew(method='Pour-over'))
    dlg = opened()
    dlg.start_correction()
    dlg.remove_button.acted.emit() # the one being corrected is taken out
    assert dlg.editing is None
    log.add(brew(method='Cupping'))
    dlg.update_earlier()
    assert not dlg.older_button.isHidden()


def mouse(widget:QWidget, kind:QEvent.Type) -> None:
    """A press or a release of the left button in the middle of a widget, as the screen sends it."""
    at = QPointF(widget.rect().center())
    pressed = Qt.MouseButton.LeftButton if kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton
    QApplication.sendEvent(widget, QMouseEvent(kind, at, widget.mapToGlobal(at), Qt.MouseButton.LeftButton, pressed, Qt.KeyboardModifier.NoModifier))


def wait(ms:int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def test_remove_needs_a_real_hold_a_tap_or_a_short_press_removes_nothing(opened:Any, log:TastingLog) -> None:
    # with presses and releases as the screen sends them, not the button's signals: a Remove that acts on a tap fails here
    log.add(brew())
    log.add(brew(method='Pour-over'))
    log.add(brew(method='Cupping'))
    dlg = opened()
    dlg.show()
    application().processEvents()
    button = dlg.remove_button
    mouse(button, QEvent.Type.MouseButtonPress) # a tap
    mouse(button, QEvent.Type.MouseButtonRelease)
    application().processEvents()
    assert len(log.entries()) == 3 and 'hold' in dlg.message.text().lower()
    mouse(button, QEvent.Type.MouseButtonPress) # let go too early
    wait(HOLD_MS // 3)
    mouse(button, QEvent.Type.MouseButtonRelease)
    wait(HOLD_MS) # and nothing happens later either
    assert len(log.entries()) == 3
    mouse(button, QEvent.Type.MouseButtonPress) # held, and held on: one tasting, not one after the other
    wait(HOLD_MS * 3)
    assert len(log.entries()) == 2
    mouse(button, QEvent.Type.MouseButtonRelease)
    application().processEvents()
    assert [e['method'] for e in log.entries()] == ['Espresso', 'Pour-over'] and dlg.message.text().startswith('Removed')
    dlg.close()


def test_a_correction_is_of_the_day_it_was_tasted_and_is_not_what_the_next_tasting_starts_from(opened:Any, log:TastingLog) -> None:
    with open(log.path, 'w', encoding='utf-8') as f: # tasted on the 20th, three days after the made-up roast... of the 18th: two
        f.write(json.dumps({**brew(grinder='Old Grinder'), 'id': 'old1', 'recorded': '2026-12-20T10:00:00+00:00', 'days_off_roast': 2}) + '\n')
    dlg = opened()
    dlg.start_correction()
    dlg.fields['dose_g'].setText('17')
    dlg.save()
    now = log.entries()[0]
    assert now['recorded'] == '2026-12-20T10:00:00+00:00' and now['corrected'] != now['recorded'] and now['days_off_roast'] == 2
    assert FakeSettings.values == {} # the method and the grinder remembered for the next tasting are not the corrected one's


# ---- from the second look of the blind review (2026-12-28)

def test_a_log_that_cannot_be_read_for_a_moment_is_read_again(opened:Any, log:TastingLog, monkeypatch:pytest.MonkeyPatch) -> None:
    # another program holds the file for an instant (a sync, a virus scanner): the empty reading of that instant is
    # not kept as what the log holds
    first = log.add(brew())
    def held(*_:Any, **__:Any) -> Any:
        raise PermissionError(13, 'made up: the file is held by another program')
    monkeypatch.setattr(tasting_log, 'open', held, raising=False)
    assert log.entries() == [] # nothing can be read just now
    monkeypatch.delattr(tasting_log, 'open')
    assert [e['id'] for e in log.entries()] == [first['id']] # the file is as it was: so is what is listed
    dlg = opened()
    assert 'Tasted before (1 of 1)' in dlg.earlier.full and '1 tasting' in dlg.roasts.item(0).text()


def test_a_reading_that_worked_is_still_kept(log:TastingLog, monkeypatch:pytest.MonkeyPatch) -> None:
    log.add(brew())
    reads:list[int] = []
    real = TastingLog.lines
    def counted(self:TastingLog) -> list[dict[str, Any]]:
        reads.append(1)
        return real(self)
    monkeypatch.setattr(TastingLog, 'lines', counted)
    for _ in range(5):
        assert len(log.entries()) == 1
    assert len(reads) == 1


def test_a_hold_on_a_tasting_taken_out_elsewhere_says_so(opened:Any, log:TastingLog) -> None:
    first, second = log.add(brew()), log.add(brew(method='Pour-over'))
    dlg = opened()
    assert 'Pour-over' in dlg.earlier.full
    TastingLog(log.path).remove(second['id']) # by an agent, or on another computer that shares the roast folder
    dlg.remove_button.acted.emit()
    assert 'no longer in the log' in dlg.message.text() and 'Removed' not in dlg.message.text()
    assert [e['id'] for e in log.entries()] == [first['id']] # the other one is not touched
    assert 'Tasted before (1 of 1)' in dlg.earlier.full and 'Espresso' in dlg.earlier.full # and what is shown is what is there
    assert '1 tasting' in dlg.roasts.item(0).text() and '2 tastings' not in dlg.roasts.item(0).text()
    assert dlg.saved_stub == [] and dlg.aw_stub.messages == []


def test_correct_on_a_tasting_taken_out_elsewhere_says_so(opened:Any, log:TastingLog) -> None:
    only = log.add(brew())
    dlg = opened()
    TastingLog(log.path).remove(only['id'])
    dlg.start_correction()
    assert dlg.editing is None and 'no longer in the log' in dlg.message.text()
    assert dlg.earlier.isHidden() and dlg.correct_button.isHidden() and 'correction' not in dlg.save_button.text().lower()
    dlg.fields['dose_g'].setText('18')
    dlg.save() # the form is a new tasting
    assert len(log.entries()) == 1 and 'replaces' not in log.entries()[0]
