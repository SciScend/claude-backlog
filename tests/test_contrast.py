"""Every text of the board can be read: at least 4.5:1 against what is behind it, in
both themes, also on the colors of the projects (design section 3, "The look"). The
colors are read from the variables of style.css."""

import re

import pytest

from claude_backlog.projects import COLORS
from claude_backlog.server import STATIC

LEAST = 4.5
HUES = 7  # the other colors are these with stripes

# What stands on what: the texts, and the surfaces that each of them is used on.
SURFACES = ("canvas", "surface", "card", "raised", "hover")
TONES = ("brand", "amber", "sage", "rose", "plum")
PAIRS = [
    *((text, surface) for text in ("text", "text-2") for surface in (*SURFACES, "field")),
    *(("muted", surface) for surface in ("canvas", "surface", "card", "raised", "field")),
    ("text", "brand-soft"), ("text-2", "brand-soft"),  # a chosen row of the List
    *((tone, f"{tone}-soft") for tone in TONES),
    *((tone, surface) for tone in TONES
      for surface in ("canvas", "surface", "card", "raised")),
    ("text", "amber-soft"), ("on-action", "action"), ("on-action", "action-hover"),
    ("canvas", "text"),  # the value over the handle of a limit
    *((f"p{n}-ink", f"p{n}-{part}") for n in range(HUES) for part in ("bg", "stripe")),
]


def variables(theme):
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    block = re.search(rf':root\[data-theme="{theme}"\] {{(.*?)\n}}', css, re.S).group(1)
    return dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", block))


def luminance(color):
    parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(one, other):
    dark, light = sorted((luminance(one), luminance(other)))
    return (light + 0.05) / (dark + 0.05)


def test_the_measure():
    assert contrast("#000000", "#ffffff") == pytest.approx(21)
    assert contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_texts_can_be_read(theme):
    colors = variables(theme)
    low = {f"{text} on {back}": round(contrast(colors[text], colors[back]), 2)
           for text, back in PAIRS if contrast(colors[text], colors[back]) < LEAST}
    assert not low


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_stripes_of_the_week_can_be_seen(theme):
    """What is kept for the user lies over the empty track and over each fill: one of
    the two colors of the stripes stands out from it, 3:1 as for all graphics."""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    rule = re.search(r"^\.kept, \.kept-sign {(.*?)}", css, re.M).group(1)
    colors = variables(theme)
    stripes = [colors[name] for name in re.findall(r"var\(--([\w-]+)\)", rule)]
    assert len(stripes) == 2
    for back in ("track", "fill-ok", "fill-high", "fill-over"):
        assert max(contrast(stripe, colors[back]) for stripe in stripes) >= 3, back


def test_both_themes_have_the_same_colors():
    dark, light = variables("dark"), variables("light")
    assert dark.keys() == light.keys()
    assert COLORS == 2 * HUES and f"p{HUES - 1}-ink" in dark and f"p{HUES}-ink" not in dark
