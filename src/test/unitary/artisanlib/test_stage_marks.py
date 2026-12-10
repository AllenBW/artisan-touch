"""Unit tests for artisanlib.stage_marks: the marks and the stages of a roast as they are flagged on the graph."""

from artisanlib.stage_marks import flag_rows, marks, stages

TIMEX = [float(2 * i) for i in range(500)] # a reading every 2 s
BT = [100.0 + 0.2 * i for i in range(500)]


def test_marks_of_a_roast() -> None:
    # CHARGE at 20 s, DRY END at 420 s, first crack at 620 s, no DROP yet
    found = marks(TIMEX, BT, [10, 210, 310, 0, 0, 0, 0, 0])
    assert found == [('DRY END', 420.0, 400.0, 142.0), ('FIRST CRACK', 620.0, 600.0, 162.0)]
    assert [m[0] for m in marks(TIMEX, BT, [10, 210, 310, 0, 0, 0, 400, 0])] == ['DRY END', 'FIRST CRACK', 'DROP']
    assert [m[0] for m in marks(TIMEX, BT, [10, 210, 310, 0, 380, 0, 400, 0])] == ['DRY END', 'FIRST CRACK', '2ND CRACK', 'DROP']
    # before CHARGE there is nothing to flag; a reading that is missing leaves the temperature out
    assert marks(TIMEX, BT, [-1, 0, 0, 0, 0, 0, 0, 0]) == []
    assert marks(TIMEX, [-1] * 500, [10, 210, 0, 0, 0, 0, 0, 0]) == [('DRY END', 420.0, 400.0, None)]
    assert marks([], [], [0, 0, 0, 0, 0, 0, 0, 0]) == []


def test_stages_from_the_marks() -> None:
    assert stages(TIMEX, [10, 0, 0, 0, 0, 0, 0, 0]) == [('DRYING', 20.0, None)]
    assert stages(TIMEX, [10, 210, 0, 0, 0, 0, 0, 0]) == [('DRYING', 20.0, 420.0), ('MAILLARD', 420.0, None)]
    assert stages(TIMEX, [10, 210, 310, 0, 0, 0, 400, 0]) == [('DRYING', 20.0, 420.0), ('MAILLARD', 420.0, 620.0),
        ('DEVELOPMENT', 620.0, 800.0)]
    # DRY END not marked: drying runs to first crack, and there is no Maillard stage to show
    assert stages(TIMEX, [10, 0, 310, 0, 0, 0, 0, 0]) == [('DRYING', 20.0, 620.0), ('DEVELOPMENT', 620.0, None)]
    assert stages(TIMEX, [-1, 0, 0, 0, 0, 0, 0, 0]) == []


def test_flags_that_are_close_do_not_cover_each_other() -> None:
    # far apart: all in the top row
    assert flag_rows([0.1, 0.5, 0.8], space=0.07) == [0, 0, 0]
    # second crack right after first crack: a row lower; the drop after it is back at the top
    assert flag_rows([0.45, 0.65, 0.67, 0.80], space=0.07) == [0, 0, 1, 0]
    # three in one place take three rows, a fourth the row used longest ago
    assert flag_rows([0.50, 0.51, 0.52, 0.53], space=0.07) == [0, 1, 2, 0]
    assert flag_rows([]) == []
