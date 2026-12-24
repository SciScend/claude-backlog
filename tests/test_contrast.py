"""Every text of the board can be read: at least 4.5:1 against what is behind it, in
both themes, also on the colors of the projects (design section 3, "The look"). The
colors are read from the variables of style.css."""

import itertools
import json
import re
import shutil
import subprocess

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


def frame_function(name):
    script = (STATIC / "frame.js").read_text(encoding="utf-8")
    found = re.search(rf"^function {name}\(.*?^}}", script, re.M | re.S)
    assert found, f"no function {name} in frame.js"
    return found.group(0)


def limit_colors(percents):
    """What limitColor of frame.js gives for each of them, run with node."""
    if not shutil.which("node"):
        pytest.skip("needs node")
    call = f"console.log(JSON.stringify({json.dumps(percents)}.map(limitColor)));"
    code = f"{frame_function('limitColor')}\n{call}"
    out = subprocess.run(["node", "-"], input=code, capture_output=True, text=True,
                         timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def mixed(css, colors):
    """The color of "color-mix(in srgb, var(--a) N%, var(--b))"."""
    pattern = r"color-mix\(in srgb, var\(--([\w-]+)\) ([\d.]+)%, var\(--([\w-]+)\)\)"
    one, share, other = re.fullmatch(pattern, css).groups()
    part = float(share) / 100
    assert 0 <= part <= 1
    pairs = zip(channels(colors[one]), channels(colors[other]), strict=True)
    return "#" + "".join(f"{round(a * part + b * (1 - part)):02x}" for a, b in pairs)


def scale(theme):
    """The color of a limit's bar at 0%, 1%, ... 100%."""
    colors = variables(theme)
    return [mixed(css, colors) for css in limit_colors(list(range(101)))]


def channels(color):
    return [int(color[i:i + 2], 16) for i in (1, 3, 5)]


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
    for back in (colors["track"], *scale(theme)):
        assert max(contrast(stripe, back) for stripe in stripes) >= 3, back


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_scale_of_the_limits(theme):
    """Green at 0%, amber at 50%, red at 100%, without a jump between two percents."""
    colors, steps = variables(theme), scale(theme)
    assert [steps[0], steps[50], steps[100]] == [
        colors[f"limit-{name}"] for name in ("low", "mid", "full")]
    (r, g, b), (mr, mg, mb), (fr, fg, fb) = (channels(steps[n]) for n in (0, 50, 100))
    assert g > max(r, b) and mr > mg > 2 * mb and fr > 2 * max(fg, fb)
    for one, other in itertools.pairwise(steps):
        pairs = zip(channels(one), channels(other), strict=True)
        assert max(abs(a - b) for a, b in pairs) <= 6


def test_the_scale_ends_at_the_whole_limit():
    below, zero, full, above = limit_colors([-5, 0, 100, 130])
    assert below == zero and above == full


def test_every_bar_of_a_limit_has_the_scale():
    """Both bars of the menu and both on the phone, each by its own percentage; the
    ceiling and "Keep for me" have no part in it."""
    for name in ("renderBar", "renderUsageLine"):
        assert "limitColor(pct)" in frame_function(name)
    usage = frame_function("renderUsage")
    assert re.search(r'renderBar\("window", [^;]*five_hour_pct', usage)
    assert re.search(r'renderBar\("week", [^;]*weekly_pct', usage)
    assert "fillClass" not in (STATIC / "frame.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_limits_can_be_seen(theme):
    """The filled part, against the empty track and the card, and the line around a
    handle or a mark against the filled part: 3:1 as for all graphics."""
    colors = variables(theme)
    for color in scale(theme):
        for name in ("track", "card", "surface"):
            assert contrast(color, colors[name]) >= 3, (color, name)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_parallel_tasks_are_grey(theme):
    """The segments have no color of the limits or the brand, and a used one can still
    be told from a free one."""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    rules = "".join(re.findall(r"^\.slots i.*?}", css, re.M))
    assert set(re.findall(r"var\(--([\w-]+)\)", rules)) == {"track", "slot"}
    colors = variables(theme)
    for name in ("track", "slot"):
        assert max(channels(colors[name])) - min(channels(colors[name])) <= 12, name
    assert contrast(colors["slot"], colors["track"]) >= 3
    assert contrast(colors["slot"], colors["card"]) >= 3


def test_both_themes_have_the_same_colors():
    dark, light = variables("dark"), variables("light")
    assert dark.keys() == light.keys()
    assert COLORS == 2 * HUES and f"p{HUES - 1}-ink" in dark and f"p{HUES}-ink" not in dark
