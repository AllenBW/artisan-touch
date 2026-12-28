"""The tasting and grind log (artisanlib/tasting_log.py): what is typed into a number field can never lock the log, a
log that already holds such an entry still opens, and a saved tasting can be corrected or taken out. All data here is
made up."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication, QWidget

from artisanlib import tasting_log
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
