"""Unit tests for artisanlib.axis_labels: the scale of the fan and drum steps on the roast graph."""

from artisanlib.axis_labels import scale_values, step_position


def test_values_named_on_the_scale() -> None:
    assert scale_values(120) == [0, 60, 120]
    assert scale_values(50) == [0, 25, 50]
    assert scale_values(0) == []


def test_where_a_step_is_drawn() -> None:
    # clamped to the temperature scale: at the value itself
    assert step_position(60, True, [0.0, 0.0]) == 60.0
    # else in the band of the first two event positions: 0 at the first, each unit the distance to the second
    assert step_position(0, False, [20.0, 20.5]) == 20.0
    assert step_position(120, False, [20.0, 20.5]) == 80.0
    # no band yet
    assert step_position(60, False, [0.0, 0.0]) is None
    assert step_position(60, False, []) is None
