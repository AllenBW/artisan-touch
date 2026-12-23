"""Unit tests for artisanlib.touch_theme and graph_look: the colours of the roast screen can be read, and the dots at the
ends of the curves are where the last reading is."""

import math
import os

import pytest
from PyQt6.QtGui import QColor

from artisanlib.graph_look import curve_tip, own_colors
from artisanlib.touch_theme import FONT_FILES, GRAPH_PALETTE, STAGE_COLORS, Theme, is_dark, on_color
from artisanlib.util import getResourcePath


def luminance(color:str) -> float:
    c = QColor(color)
    assert c.isValid(), color
    def linear(v:float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * linear(c.redF()) + 0.7152 * linear(c.greenF()) + 0.0722 * linear(c.blueF())


def contrast(a:str, b:str) -> float:
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize('dark', [True, False])
def test_text_can_be_read_on_the_window(dark:bool) -> None:
    theme = Theme()
    theme.use(dark)
    assert is_dark(theme.window) is dark
    assert contrast(theme.ink, theme.window) >= 12
    for color in (theme.muted, theme.attention, theme.accent, theme.good, theme.bad):
        assert contrast(color, theme.window) >= 4.5, color
    assert contrast(theme.faint, theme.window) >= 3
    assert contrast(theme.on_attention, theme.attention_fill) >= 7
    n = 0 if dark else 1
    assert contrast(GRAPH_PALETTE['text'][n], GRAPH_PALETTE['background'][n]) >= 12
    assert contrast(GRAPH_PALETTE['ylabel'][n], GRAPH_PALETTE['background'][n]) >= 4.5


def test_text_on_coloured_buttons() -> None:
    theme = Theme()
    for color in (*STAGE_COLORS.values(), theme.stop, theme.heat, theme.attention_fill, theme.ink):
        assert contrast(on_color(color), color) >= 4.4, color


def test_fonts_are_shipped() -> None:
    for name in (*FONT_FILES, 'BarlowTouch-OFL.txt'):
        assert os.path.isfile(os.path.join(getResourcePath(), name))


def test_own_colors() -> None:
    assert own_colors(GRAPH_PALETTE['background'][0]) and own_colors(GRAPH_PALETTE['background'][1].upper())
    assert not own_colors('#ffffff')


def test_curve_tip() -> None:
    assert curve_tip([]) is None
    assert curve_tip([(1.0, 100.0), (3.0, 101.5)]) == (3.0, 101.5)
    # a lost reading has no dot, rather than one where the curve was
    assert curve_tip([(1.0, 100.0), (3.0, -1.0)]) is None
    assert curve_tip([(1.0, 100.0), (3.0, math.nan)]) is None
