"""The invented backlog of the live demo: three small projects and their tasks.

What a task does is its ``script``, one line for each thing in order:

    Read path        a tool and what it was used on
    !Bash command    the same, and it failed
    > text           something that the agent said
    +                the next step of ``steps`` is ticked
    @                the task is here when the demo begins

The lines "Bash git commit ..." are the commits of ``commits``, in their order.
A commit names the files that it changes: with a text, a new file; with pairs
(old, new), an edit.
"""

from __future__ import annotations

__all__ = ["ADDED", "ARCHIVED", "PROJECTS", "TASKS"]

# --- the projects -------------------------------------------------------------------

PROJECTS = {
    "recipe-box": {
        "README.md": "# recipe-box\n\nA small web application for the recipes of a "
                     "family.\n\nRun the tests with `uv run pytest`.\n",
        "CHANGELOG.md": "# Changelog\n",
        "pyproject.toml": '[project]\nname = "recipe-box"\nversion = "1.4.0"\n',
        "recipes/__init__.py": "",
        "recipes/models.py": '''\
"""Recipes and their ingredients."""

from dataclasses import dataclass, field


@dataclass
class Ingredient:
    name: str
    amount: float
    unit: str = ""


@dataclass
class Recipe:
    title: str
    servings: int
    ingredients: list[Ingredient] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
''',
        "recipes/search.py": '''\
"""Finding recipes."""


def search(recipes, text):
    """The recipes with ``text`` in their title."""
    text = text.lower()
    return [r for r in recipes if text in r.title.lower()]
''',
        "recipes/web.py": '''\
"""The pages of the application."""

from recipes import store
from recipes.search import search


def index(request):
    found = search(store.all_recipes(), request.args.get("q", ""))
    return render("index.html", recipes=found)


def recipe(request, recipe_id):
    return render("recipe.html", recipe=store.get(recipe_id))


ROUTES = {
    "/": index,
    "/recipe/<recipe_id>": recipe,
}
''',
        "templates/recipe.html": '''\
<h1>{{ recipe.title }}</h1>
<p>For {{ recipe.servings }} servings</p>
<ul>
  {% for item in recipe.ingredients %}
  <li>{{ item.amount }} {{ item.unit }} {{ item.name }}</li>
  {% endfor %}
</ul>
''',
        "static/style.css": "body { color: #222; background: #fff; }\n"
                            "a { color: #0a58ca; }\n",
        "tests/test_search.py": '''\
from recipes.models import Recipe
from recipes.search import search


def test_a_word_of_the_title():
    soup = Recipe("Bean soup", 4)
    assert search([soup, Recipe("Apple pie", 8)], "bean") == [soup]
''',
    },
    "trail-map": {
        "README.md": "# trail-map\n\nHiking routes on a map, in the browser.\n\n"
                     "Run the tests with `npm test`.\n",
        "CHANGELOG.md": "# Changelog\n",
        "package.json": '''\
{
  "name": "trail-map",
  "version": "0.9.0",
  "scripts": { "test": "node --test tests/" },
  "dependencies": { "map-kit": "^3.2.0" }
}
''',
        "index.html": '''\
<!doctype html>
<title>Trail map</title>
<main id="map"></main>
<aside id="route"></aside>
<script type="module" src="src/map.js"></script>
''',
        "src/map.js": '''\
import { createMap } from "map-kit";
import { tileUrl } from "./tiles.js";
import { readTrack } from "./track.js";

export const map = createMap("#map", { tiles: tileUrl });

export async function showRoute(file) {
  const track = readTrack(await file.text());
  map.drawLine(track.points);
  map.fit(track.points);
  return track;
}
''',
        "src/tiles.js": '''\
// Where the pictures of the map come from.
export const tileUrl = ({ x, y, zoom }) => `/tiles/${zoom}/${x}/${y}.png`;
''',
        "src/track.js": '''\
// Reads the points of a recorded track.
export function readTrack(text) {
  const points = [...text.matchAll(/lat="([^"]+)" lon="([^"]+)"/g)]
    .map(([, lat, lon]) => ({ lat: Number(lat), lon: Number(lon) }));
  return { points, start: points[0], end: points[points.length - 1] };
}

export function middle(track) {
  return track.points[Math.floor(track.points.length / 2)].lat;
}
''',
        "tests/track.test.js": '''\
import assert from "node:assert";
import { test } from "node:test";
import { readTrack } from "../src/track.js";

test("reads the points", () => {
  const track = readTrack('<trkpt lat="42.1" lon="23.2"></trkpt>');
  assert.deepEqual(track.points, [{ lat: 42.1, lon: 23.2 }]);
});
''',
    },
    "invoice-tools": {
        "README.md": "# invoice-tools\n\nInvoices on the command line.\n\n"
                     "Run the tests with `uv run pytest`.\n",
        "CHANGELOG.md": "# Changelog\n",
        "pyproject.toml": '[project]\nname = "invoice-tools"\nversion = "2.1.0"\n',
        "invoices/__init__.py": "",
        "invoices/cli.py": '''\
"""The commands."""

import argparse

from invoices import store


def show(args):
    for invoice in store.load(args.year):
        print(invoice.number, invoice.customer, invoice.total)


def main():
    parser = argparse.ArgumentParser(prog="invoices")
    commands = parser.add_subparsers(required=True)
    listing = commands.add_parser("list", help="show the invoices of a year")
    listing.add_argument("year", type=int)
    listing.set_defaults(run=show)
    args = parser.parse_args()
    args.run(args)
''',
        "invoices/settings.py": '''\
"""Settings: from the environment, and from a file in the home folder."""

import os
from pathlib import Path

CURRENCY = os.environ.get("INVOICES_CURRENCY", "EUR")
FOLDER = Path(os.environ.get("INVOICES_FOLDER", "~/invoices")).expanduser()


def tax_rate():
    path = Path("~/.invoices-tax").expanduser()
    return float(path.read_text()) if path.exists() else 0.2
''',
        "invoices/tax.py": '''\
"""Tax."""


def tax(net, rate, exempt=False):
    if exempt:
        return 0.0
    if rate < 0:
        raise ValueError("a tax rate is not negative")
    return net * rate
''',
        "invoices/totals.py": '''\
"""Sums of an invoice."""


def line_total(quantity, price):
    return round(quantity * price, 2)


def total(lines):
    return round(sum(quantity * price for quantity, price in lines), 1)
''',
        "tests/test_totals.py": '''\
from invoices.totals import line_total


def test_a_line():
    assert line_total(3, 1.25) == 3.75
''',
    },
}


def prompt(goal, context, done, constraints="No new dependencies.", unsure=""):
    text = (f"## Goal\n{goal}\n\n## Context\n{context}\n\n## Constraints\n{constraints}"
            f"\n\n## Done when\n{done}\n")
    return text + (f"\n## When unsure\n{unsure}\n" if unsure else "")


# --- the tasks on the board -------------------------------------------------------------

# In the order in which they were added. ``weight``: the cost in dollars, ``minutes``: how
# long the whole task works, ``seconds``: how long that takes in the demo, ``hours``: how
# long ago it was added, ``ended``: how many hours ago it ended.
TASKS = [
    {
        "key": "rounding", "project": "invoice-tools", "state": "merged",
        "title": "Round totals the same way everywhere",
        "hours": 52, "ended": 27, "minutes": 24, "seconds": 120, "weight": 2.9,
        "prompt": prompt(
            "The total of an invoice equals the sum of its rounded lines. Today a "
            "customer can see a difference of a few cents.",
            "`invoices/totals.py`: `line_total` rounds to cents and `total` to tenths.",
            "- `uv run pytest` passes, with a test for an invoice whose lines round up."),
        "steps": ["Find every place that rounds", "Test that shows the difference",
                  "One rule for all sums", "Final checks and the summary"],
        "script": [
            "> I look for every place that rounds an amount.", "Grep round\\(",
            "Read invoices/totals.py", "Read tests/test_totals.py", "+",
            "> `total` adds the exact amounts and rounds the sum to tenths, so it can "
            "differ from the lines.",
            "Edit tests/test_totals.py", "!Bash uv run pytest", "+",
            "Edit invoices/totals.py", "Bash uv run pytest",
            'Bash git commit -am "Totals are the sum of the rounded lines"', "+",
            "Bash git diff main --stat", "Write SUMMARY.md", "+"],
        "commits": [("Totals are the sum of the rounded lines", {
            "invoices/totals.py": [(
                "    return round(sum(quantity * price for quantity, price in lines), 1)",
                "    \"\"\"The sum of the lines as they are printed.\"\"\"\n"
                "    return round(sum(line_total(q, p) for q, p in lines), 2)")],
            "tests/test_totals.py": [(
                "import line_total\n", "import line_total, total\n"), (
                "    assert line_total(3, 1.25) == 3.75\n",
                "    assert line_total(3, 1.25) == 3.75\n\n\n"
                "def test_the_total_is_the_sum_of_the_printed_lines():\n"
                "    lines = [(1, 0.335), (1, 0.335)]\n"
                "    assert total(lines) == sum(line_total(q, p) for q, p in lines)\n")],
        })],
        "summary": """\
The total is now the sum of the lines as they are printed, so the two never differ.

- `total` in `invoices/totals.py` adds the rounded lines and keeps cents. It rounded to
  tenths before, which was the larger part of the difference.
- A new test has two lines that round up.

**Checks:** `uv run pytest`: 2 passed.

## Left open

None

## Choices made

- **Rounding each line, not only the sum.** That is what the printed invoice shows, and
  what a customer adds up by hand.
""",
    },
    {
        "key": "empty-track", "project": "trail-map", "state": "done",
        "title": "Fix the crash on an empty track",
        "hours": 30, "ended": 8, "minutes": 17, "seconds": 120, "weight": 1.8, "seen": True,
        "prompt": prompt(
            "Opening a file without points shows a message instead of an empty page.",
            "`src/track.js`: `middle` reads the first point of a list that can be empty.",
            "- `npm test` passes, with a test for a file without points."),
        "steps": ["Repeat the crash in a test", "Fix it", "Final checks and the summary"],
        "script": [
            "Read src/track.js", "Read tests/track.test.js", "Edit tests/track.test.js",
            "!Bash npm test", "> The test fails with the message from the report.", "+",
            "Edit src/track.js", "Bash npm test",
            'Bash git commit -am "A track without points does not crash"', "+",
            "Bash git status --short", "Write SUMMARY.md", "+"],
        "commits": [("A track without points does not crash", {
            "src/track.js": [(
                "  return track.points[Math.floor(track.points.length / 2)].lat;",
                "  const point = track.points[Math.floor(track.points.length / 2)];\n"
                "  return point ? point.lat : null;")],
            "tests/track.test.js": [(
                'import { readTrack } from', 'import { middle, readTrack } from'), (
                "  assert.deepEqual(track.points, [{ lat: 42.1, lon: 23.2 }]);\n});\n",
                "  assert.deepEqual(track.points, [{ lat: 42.1, lon: 23.2 }]);\n});\n\n"
                'test("a file without points has no middle", () => {\n'
                '  assert.equal(middle(readTrack("<gpx></gpx>")), null);\n});\n')],
        })],
        "summary": """\
A file without points opens without a crash: `middle` gives `null` for it.

**Checks:** `npm test`: 2 passed. The new test failed before the fix.

## Left open

- The page shows nothing for such a file yet. A message needs a place in the design of
  the side bar, so I left it.

## Choices made

- **`null` and not an error**, because the caller already treats a missing value as "do
  not draw".
""",
    },
    {
        "key": "map-library", "project": "trail-map", "state": "failed",
        "title": "Upgrade the map library to version 4",
        "hours": 29, "ended": 5, "minutes": 33, "seconds": 150, "weight": 4.6,
        "note": "nightshift failed (exit 1): see the log", "effort": "high",
        "prompt": prompt(
            "The project uses version 4 of `map-kit`, which draws long routes much faster.",
            "The version is in `package.json`. The change list of version 4 says that "
            "`drawLine` has a new name.",
            "- `npm test` passes.\n- A route of 20 000 points can be moved without a "
            "delay."),
        "steps": ["Read what version 4 changes", "Upgrade the package",
                  "Use the new names", "Measure a long route",
                  "Final checks and the summary"],
        "script": [
            "Read package.json", "Grep map-kit",
            "WebFetch https://example.com/map-kit/changes",
            "> Version 4 renames `drawLine` to `addLine`; the rest stays.", "+",
            "Edit package.json", "Bash npm install",
            'Bash git commit -am "map-kit 4"', "+",
            "!Bash npm test", "> The registry does not answer, so the package is only "
            "half installed. I try again.", "!Bash npm install", "!Bash npm install", "@",
            "Bash npm install", "Bash npm test", "+",
            "Bash node tools/measure.js", "+",
            'Bash git commit -am "Note the faster drawing"',
            "Write SUMMARY.md", "+"],
        "commits": [
            ("map-kit 4", {"package.json": [('"^3.2.0"', '"^4.0.1"')]}),
            ("Note the faster drawing", {"docs/drawing.md":
             "# Drawing\n\nmap-kit 4 draws a route of 20 000 points in 9 ms (3.2: 140 ms)."
             "\n"})],
        "summary": """\
The project uses `map-kit` 4.0.1. A route of 20 000 points is drawn in 9 ms instead of
140 ms.

**Checks:** `npm test`: 1 passed.

## Left open

None

## Choices made

- **The measurements are in `docs/drawing.md`**, so the next upgrade can be compared.
""",
    },
    {
        "key": "ingredient-search", "project": "recipe-box", "state": "done",
        "title": "Search recipes by ingredient",
        "hours": 26, "ended": 2.2, "minutes": 38, "seconds": 140, "weight": 5.2,
        "prompt": prompt(
            "Typing \"beans\" in the search finds every recipe with beans, not only those "
            "with the word in the title.",
            "The search is in `recipes/search.py`, with its test in "
            "`tests/test_search.py`.",
            "- `uv run pytest` passes, with tests for a title, an ingredient and several "
            "words.",
            "The address of the search page and its parameter stay as they are.",
            "Decide alone how the results are ordered."),
        "steps": ["Read the search and its tests", "Match the ingredients",
                  "Several words", "Order of the results", "Final checks and the summary"],
        "script": [
            "Read recipes/search.py", "Read recipes/models.py", "Read tests/test_search.py",
            "+", "> I write the tests first.", "Edit tests/test_search.py",
            "!Bash uv run pytest", "Edit recipes/search.py", "Bash uv run pytest",
            'Bash git commit -am "Search also in the ingredients"', "+",
            "Edit recipes/search.py", "Edit tests/test_search.py", "Bash uv run pytest",
            "+",
            "> A recipe with the word in its title comes first.",
            "Edit recipes/search.py", "Edit tests/test_search.py", "Bash uv run pytest",
            'Bash git commit -am "Every word must match; titles come first"', "+",
            "Bash uv run pytest", "Write SUMMARY.md", "+"],
        "commits": [
            ("Search also in the ingredients", {
                "recipes/search.py": [(
                    '    """The recipes with ``text`` in their title."""\n'
                    "    text = text.lower()\n"
                    "    return [r for r in recipes if text in r.title.lower()]\n",
                    '    """The recipes with ``text`` in their title or ingredients."""\n'
                    "    text = text.lower()\n"
                    "    return [r for r in recipes if text in _words(r)]\n\n\n"
                    "def _words(recipe):\n"
                    "    names = [item.name for item in recipe.ingredients]\n"
                    '    return " ".join([recipe.title, *names]).lower()\n')],
                "tests/test_search.py": [(
                    "import Recipe\n", "import Ingredient, Recipe\n"), (
                    "== [soup]\n",
                    "== [soup]\n\n\ndef test_an_ingredient():\n"
                    '    salad = Recipe("Salad", 2, [Ingredient("white beans", 200, '
                    '"g")])\n'
                    '    assert search([salad, Recipe("Apple pie", 8)], "beans") == '
                    "[salad]\n")]}),
            ("Every word must match; titles come first", {
                "recipes/search.py": [(
                    "    text = text.lower()\n"
                    "    return [r for r in recipes if text in _words(r)]\n",
                    "    words = text.lower().split()\n"
                    "    found = [r for r in recipes if all(w in _words(r) for w in "
                    "words)]\n"
                    "    return sorted(found, key=lambda r: not _in_title(r, words))\n\n\n"
                    "def _in_title(recipe, words):\n"
                    "    return any(w in recipe.title.lower() for w in words)\n"), (
                    "in their title or ingredients.",
                    "in their title or ingredients.\n\n"
                    "    Every word must be there; matches in the title come first.\n"
                    "    ")],
                "tests/test_search.py": [(
                    '"beans") == [salad]\n',
                    '"beans") == [salad]\n\n\n'
                    "def test_a_match_in_the_title_comes_first():\n"
                    '    stew = Recipe("Stew", 4, [Ingredient("beans", 300, "g")])\n'
                    '    beans = Recipe("Baked beans", 4)\n'
                    '    assert search([stew, beans], "beans") == [beans, stew]\n')]}),
        ],
        "summary": """\
The search finds recipes by their ingredients too. Several words must all match, in any
order, and recipes with a word in the title come first.

| Search | Before | Now |
| --- | --- | --- |
| `beans` | only titles | titles, then recipes with beans |
| `beans tomato` | nothing | recipes with both |

**Checks:** `uv run pytest`: 3 passed.

## Left open

- The search reads every recipe each time. With more than about 5 000 recipes an index
  would be worth it.

## Choices made

- **Parts of words match**: "bean" finds "beans". It is what the search did for titles.
- **Titles first**, then the order of the list, because whoever types a name looks for
  that recipe.
""",
    },
    {
        "key": "one-settings-file", "project": "invoice-tools", "state": "asked",
        "title": "Move the settings to one file",
        "hours": 25, "ended": 1.1, "minutes": 40, "seconds": 130, "weight": 4.4,
        "mode": "ask", "priority": 1,
        "prompt": prompt(
            "All settings are in one file that the user can read and edit.",
            "`invoices/settings.py` reads two variables of the environment and a file with "
            "only the tax rate.",
            "- `uv run pytest` passes.\n- An installation with the old settings goes on "
            "working.",
            "Ask before anything that changes the files of a user."),
        "steps": ["List the settings of today", "Decide where the file is",
                  "Read the new file", "Carry over the old settings",
                  "Final checks and the summary"],
        "script": [
            "Read invoices/settings.py", "Grep INVOICES_", "Read README.md", "+",
            "> There are three settings, from two places. Where the new file goes and what "
            "happens to the old one changes files of the user, so I ask.",
            "Write QUESTIONS.json", "@",
            "Read ANSWERS.md", "> The answers are clear. I go on with the file.", "+",
            "Write invoices/config.py", "Edit invoices/settings.py",
            "Write tests/test_config.py",
            "Bash uv run pytest", 'Bash git commit -am "One file with all settings"', "+",
            "Edit invoices/config.py", "Edit tests/test_config.py", "Bash uv run pytest",
            "+",
            "Bash uv run pytest", "Write SUMMARY.md", "+"],
        "questions": [
            {"question": "Where should the settings file be?",
             "answers": ["~/.config/invoice-tools/settings.toml",
                         "settings.toml in the folder of the invoices"],
             "recommended": 1,
             "why": "The first is where Linux programs keep settings. The second goes with "
                    "the invoices when you copy them to another computer."},
            {"question": "What should happen to the old file with the tax rate?",
             "answers": ["Copy its value and leave the file",
                         "Copy its value and delete the file",
                         "Go on reading it when the new file has no rate"],
             "recommended": 1,
             "why": "Leaving it loses nothing, and an older version of the program goes on "
                    "working."},
        ],
        "commits": [("One file with all settings", {
            "invoices/config.py": '''\
"""The one file with the settings."""

import tomllib
from pathlib import Path

DEFAULTS = {"currency": "EUR", "folder": "~/invoices", "tax_rate": 0.2}


def read(path):
    """The settings in the file ``path``, with the defaults for what it lacks."""
    path = Path(path).expanduser()
    own = tomllib.loads(path.read_text()) if path.exists() else {}
    return {**DEFAULTS, **own}
''',
            "tests/test_config.py": '''\
from invoices.config import DEFAULTS, read


def test_without_a_file_the_defaults_hold(tmp_path):
    assert read(tmp_path / "settings.toml") == DEFAULTS


def test_the_file_wins(tmp_path):
    path = tmp_path / "settings.toml"
    path.write_text("tax_rate = 0.09\\n")
    assert read(path)["tax_rate"] == 0.09
''',
            "invoices/settings.py": [(
                '"""Settings: from the environment, and from a file in the home folder."""',
                '"""The settings of today. New code reads invoices.config."""')],
        })],
        "summary": """\
All settings are in one file now, and an installation with the old ones goes on working.

- `invoices/config.py` reads the file and fills in the defaults.
- The first start makes the file from the old settings, as you answered.

**Checks:** `uv run pytest`: 3 passed.

## Left open

None

## Choices made

- **TOML**, because Python reads it without a new dependency.
""",
    },
    {
        "key": "import-page", "project": "recipe-box", "state": "running",
        "title": "Import a recipe from a web page", "priority": 1,
        "hours": 24, "minutes": 47, "seconds": 200, "weight": 6.8,
        "prompt": prompt(
            "Pasting the address of a page with a recipe fills in the title, the "
            "ingredients and the steps.",
            "Most recipe pages carry their data as JSON-LD (`\"@type\": \"Recipe\"`). The "
            "pages of the application are in `recipes/web.py`.",
            "- `uv run pytest` passes, with three saved pages as examples.\n"
            "- A page without a recipe gives a message, not an error.",
            "No new dependencies. No test asks the network."),
        "steps": ["Read how recipes are stored", "Find the recipe in a page",
                  "Read amounts and units", "Three saved pages as tests",
                  "The form on the page", "Pages without a recipe",
                  "Final checks and the summary"],
        "script": [
            "Read recipes/models.py", "Read recipes/web.py", "Grep Ingredient\\(", "+",
            "> The data is in a script element of the page. The parser of the standard "
            "library is enough for it.",
            "Write recipes/importer.py", "Bash uv run python -m recipes.importer page.html",
            'Bash git commit -am "Find the recipe in a web page"', "+",
            "Edit recipes/importer.py", "Write tests/test_importer.py",
            "!Bash uv run pytest",
            "> \"1/2 cup\" is read as 1. I add fractions.", "Edit recipes/importer.py",
            "Bash uv run pytest", "+",
            "Write tests/pages/soup.html", "Write tests/pages/bread.html",
            "Write tests/pages/no-recipe.html", "Bash uv run pytest",
            'Bash git commit -am "Amounts with fractions, and saved pages as tests"', "+",
            "Edit recipes/web.py", "Bash uv run pytest", "+", "@",
            "Edit recipes/importer.py", "> A page without a recipe gives a message now.",
            "Bash uv run pytest", 'Bash git commit -am "A page to import a recipe"', "+",
            "Bash git diff main --stat", "Write SUMMARY.md", "+"],
        "commits": [
            ("Find the recipe in a web page", {"recipes/importer.py": '''\
"""Recipes from web pages, which carry them as JSON-LD."""

import json
import re

_DATA = re.compile(r'<script type="application/ld\\+json">(.*?)</script>', re.DOTALL)


def find_recipe(html):
    """The recipe in a page, or None."""
    for block in _DATA.findall(html):
        data = json.loads(block)
        if data.get("@type") == "Recipe":
            return data
    return None
'''}),
            ("Amounts with fractions, and saved pages as tests", {
                "recipes/importer.py": [(
                    "import json\nimport re\n",
                    "import json\nimport re\nfrom fractions import Fraction\n"), (
                    "            return data\n    return None\n",
                    "            return data\n    return None\n\n\n"
                    "def amount(text):\n"
                    '    """1.5 of "1 1/2"."""\n'
                    "    return float(sum(Fraction(part) for part in text.split()))\n")],
                "tests/test_importer.py": '''\
from pathlib import Path

import pytest

from recipes.importer import amount, find_recipe

PAGES = Path(__file__).parent / "pages"


@pytest.mark.parametrize(("page", "title"), [
    ("soup.html", "Bean soup"), ("bread.html", "Rye bread")])
def test_a_saved_page(page, title):
    assert find_recipe((PAGES / page).read_text())["name"] == title


def test_a_page_without_a_recipe():
    assert find_recipe((PAGES / "no-recipe.html").read_text()) is None


def test_amounts():
    assert amount("1 1/2") == 1.5
''',
                "tests/pages/soup.html": '<script type="application/ld+json">'
                '{"@type": "Recipe", "name": "Bean soup"}</script>\n',
                "tests/pages/bread.html": '<script type="application/ld+json">'
                '{"@type": "Recipe", "name": "Rye bread"}</script>\n',
                "tests/pages/no-recipe.html": "<p>Nothing to cook here.</p>\n"}),
            ("A page to import a recipe", {"recipes/web.py": [(
                "ROUTES = {\n",
                "def import_page(request):\n"
                '    found = find_recipe(fetch(request.form["address"]))\n'
                "    if found is None:\n"
                '        return render("import.html", message="No recipe on this page.")\n'
                "    return redirect(store.add(found))\n\n\n"
                "ROUTES = {\n"
                '    "/import": import_page,\n'), (
                "from recipes import store\n",
                "from recipes import store\nfrom recipes.importer import find_recipe\n")]}),
        ],
        "summary": """\
A recipe can be imported by the address of its page: title, ingredients and steps are
filled in.

- `recipes/importer.py` finds the recipe in the page and reads the amounts, also "1 1/2".
- The page **Import** asks for the address. A page without a recipe gives a message.

**Checks:** `uv run pytest`: 5 passed, without the network.

## Left open

- Pages that load the recipe with a script are not read. Two of the ten pages that I
  looked at do that.

## Choices made

- **JSON-LD only.** Eight of ten pages have it, and it does not break when a page gets a
  new look.
- **The photo is not imported**, because the task does not mention it.
""",
    },
    {
        "key": "elevation", "project": "trail-map", "state": "running",
        "title": "Show the elevation profile of a route",
        "hours": 23, "minutes": 52, "seconds": 300, "weight": 6.1,
        "prompt": prompt(
            "Below the map, a chart shows how high the route is along its way.",
            "The page is `index.html`. Recorded points have an `<ele>` element, which is "
            "not used yet.",
            "- `npm test` passes, with a test for the distances.\n"
            "- The chart fits a phone of 390 px."),
        "steps": ["Read the points with their height", "Distance along the route",
                  "Draw the chart", "The chart on a phone", "Mark the place on the map",
                  "Final checks and the summary"],
        "script": [
            "Read index.html", "Read src/map.js", "Grep <ele>", "Write src/profile.js", "+",
            "> The distance needs the curve of the earth; the short formula is exact "
            "enough.",
            "Edit src/profile.js", "Write tests/profile.test.js", "Bash npm test",
            'Bash git commit -am "Distances and heights along a route"', "+", "@",
            "Edit src/profile.js", "Edit index.html", "!Bash npm test",
            "> A route without heights must not draw an empty chart.",
            "Edit src/profile.js", "Bash npm test", "+",
            "Edit index.html", "Bash node tools/screenshot.js 390", "+",
            "Edit src/profile.js", "Bash npm test",
            'Bash git commit -am "The elevation profile below the map"', "+",
            "Bash npm test", "Write SUMMARY.md", "+"],
        "commits": [
            ("Distances and heights along a route", {
                "src/profile.js": '''\
// The height of a route along its way.
const RADIUS = 6371; // of the earth, in km
const rad = (degrees) => (degrees * Math.PI) / 180;

export function distance(a, b) {
  const x = rad(b.lon - a.lon) * Math.cos(rad((a.lat + b.lat) / 2));
  return Math.hypot(x, rad(b.lat - a.lat)) * RADIUS;
}

export function profile(points) {
  let way = 0;
  return points.map((p, i) => {
    if (i) way += distance(points[i - 1], p);
    return { way, height: p.height };
  });
}
''',
                "tests/profile.test.js": '''\
import assert from "node:assert";
import { test } from "node:test";
import { distance } from "../src/profile.js";

test("one degree of latitude is 111 km", () => {
  assert.equal(Math.round(distance({ lat: 42, lon: 23 }, { lat: 43, lon: 23 })), 111);
});
'''}),
            ("The elevation profile below the map", {
                "index.html": [('<aside id="route"></aside>\n',
                                '<svg id="profile" viewBox="0 0 100 20"></svg>\n'
                                '<aside id="route"></aside>\n')],
                "src/profile.js": [(
                    "export function profile(points) {",
                    "// The line of the chart, in a box of 100 by 20.\n"
                    "export function line(points) {\n"
                    "  const all = profile(points).filter((p) => p.height != null);\n"
                    "  if (!all.length) return \"\";\n"
                    "  const top = Math.max(...all.map((p) => p.height));\n"
                    "  const end = all[all.length - 1].way;\n"
                    "  return all.map((p) => `${(p.way / end) * 100},"
                    "${20 - (p.height / top) * 20}`).join(\" \");\n"
                    "}\n\nexport function profile(points) {")]}),
        ],
        "summary": """\
A chart below the map shows the height along the route. Moving over it marks the place on
the map.

**Checks:** `npm test`: 2 passed. Looked at it at 390 px and at 1440 px.

## Left open

None

## Choices made

- **A small SVG and no library**: the chart is one line.
- **A route without heights shows no chart**, instead of a flat line that would be wrong.
""",
    },
    {
        "key": "servings", "project": "recipe-box", "state": "queued", "priority": 1,
        "title": "Scale the ingredients to the servings",
        "hours": 22, "minutes": 26, "seconds": 110, "weight": 3.6,
        "prompt": prompt(
            "Changing the number of servings on a recipe changes the amounts.",
            "`templates/recipe.html` shows the amounts; `recipes/models.py` has them.",
            "- `uv run pytest` passes.\n- 3 eggs for 4 servings are 2 eggs for 2, not "
            "1.5."),
        "steps": ["Read the recipe page", "Scale the amounts", "Round what is counted",
                  "Final checks and the summary"],
        "script": [
            "Read recipes/models.py", "Read templates/recipe.html", "+",
            "> Eggs are counted and flour is weighed, so they round differently.",
            "Edit recipes/models.py", "Write tests/test_scaling.py", "Bash uv run pytest",
            "+",
            "!Bash uv run pytest -k eggs", "Edit recipes/models.py", "Bash uv run pytest",
            "Edit templates/recipe.html",
            'Bash git commit -am "Scale a recipe to the servings"', "+",
            "Bash uv run pytest", "Write SUMMARY.md", "+"],
        "commits": [("Scale a recipe to the servings", {
            "recipes/models.py": [(
                "    steps: list[str] = field(default_factory=list)\n",
                "    steps: list[str] = field(default_factory=list)\n\n"
                "    def scaled(self, servings):\n"
                '        """The ingredients for another number of servings."""\n'
                "        part = servings / self.servings\n"
                "        return [Ingredient(i.name, i.amount * part if i.unit\n"
                "                           else math.ceil(i.amount * part), i.unit)\n"
                "                for i in self.ingredients]\n"), (
                "from dataclasses", "import math\nfrom dataclasses")],
            "templates/recipe.html": [(
                "<p>For {{ recipe.servings }} servings</p>",
                '<p>For <input name="servings" type="number" value="{{ servings }}"> '
                "servings</p>"), ("recipe.ingredients", "recipe.scaled(servings)")],
            "tests/test_scaling.py": '''\
from recipes.models import Ingredient, Recipe


def test_what_is_counted_stays_whole():
    cake = Recipe("Cake", 4, [Ingredient("eggs", 3), Ingredient("flour", 200, "g")])
    assert [i.amount for i in cake.scaled(2)] == [2, 100]
''',
        })],
        "summary": """\
The number of servings on a recipe can be changed, and the amounts follow.

**Checks:** `uv run pytest`: 2 passed.

## Left open

None

## Choices made

- **What is counted rounds up** (1.5 eggs are 2), and what is weighed is exact.
""",
    },
    {
        "key": "csv", "project": "invoice-tools", "state": "queued",
        "title": "Export the invoices of a year as CSV",
        "hours": 21, "minutes": 22, "seconds": 120, "weight": 2.7, "model": "sonnet",
        "prompt": prompt(
            "`invoices export 2026` writes a file that a spreadsheet opens correctly.",
            "The commands are in `invoices/cli.py`; follow `list`.",
            "- `uv run pytest` passes.\n- Names with commas and quotes stay in one cell."),
        "steps": ["Read the commands", "Write the export", "Names with commas",
                  "Final checks and the summary"],
        "script": [
            "Read invoices/cli.py", "Read tests/test_totals.py", "+",
            "Write invoices/export.py", "Edit invoices/cli.py", "Bash uv run pytest", "+",
            "Write tests/test_export.py", "Bash uv run pytest",
            'Bash git commit -am "invoices export"', "+",
            "Bash uv run invoices export 2026", "Write SUMMARY.md", "+"],
        "commits": [("invoices export", {
            "invoices/export.py": '''\
"""Invoices for a spreadsheet."""

import csv


def write(invoices, file):
    out = csv.writer(file)
    out.writerow(["number", "customer", "total"])
    out.writerows([i.number, i.customer, f"{i.total:.2f}"] for i in invoices)
''',
            "invoices/cli.py": [(
                "    args = parser.parse_args()\n",
                '    out = commands.add_parser("export", help="write a year as CSV")\n'
                '    out.add_argument("year", type=int)\n'
                "    out.set_defaults(run=save)\n"
                "    args = parser.parse_args()\n"), (
                "def main():\n",
                "def save(args):\n"
                '    with open(f"invoices-{args.year}.csv", "w", newline="") as file:\n'
                "        export.write(store.load(args.year), file)\n\n\ndef main():\n"), (
                "from invoices import store\n", "from invoices import export, store\n")],
            "tests/test_export.py": '''\
import io
from types import SimpleNamespace

from invoices.export import write


def test_a_name_with_a_comma_stays_in_one_cell():
    out = io.StringIO()
    write([SimpleNamespace(number=7, customer="Mill, Ltd", total=12)], out)
    assert out.getvalue().splitlines()[1] == '7,"Mill, Ltd",12.00'
''',
        })],
        "summary": """\
`invoices export 2026` writes `invoices-2026.csv` with the number, the customer and the
total of each invoice.

**Checks:** `uv run pytest`: 2 passed.

## Left open

None

## Choices made

- **A comma as the separator.** Some spreadsheets in Europe expect a semicolon; they ask
  when they open the file.
""",
    },
    {
        "key": "offline-tiles", "project": "trail-map", "state": "queued",
        "title": "Keep map tiles for use without a network",
        "hours": 20, "minutes": 35, "seconds": 130, "weight": 4.9, "mode": "ask",
        "prompt": prompt(
            "A part of the map that was seen once can be seen again without a network.",
            "`src/tiles.js` gives the address of a tile.",
            "- `npm test` passes.\n- The store never holds more than 200 MB.",
            "Only tiles that were looked at are kept: no downloads in advance."),
        "steps": ["Read how tiles are loaded", "Keep the tiles", "A limit for the store",
                  "Final checks and the summary"],
        "script": [
            "Read src/tiles.js", "Read src/map.js", "+",
            "Write src/store.js", "Edit src/tiles.js", "Bash npm test", "+",
            "> The oldest tiles go first when the store is full.", "Edit src/store.js",
            "Write tests/store.test.js", "!Bash npm test", "Edit src/store.js",
            "Bash npm test", 'Bash git commit -am "Tiles are kept for later"', "+",
            "Bash npm test", "Write SUMMARY.md", "+"],
        "commits": [("Tiles are kept for later", {
            "src/store.js": '''\
// The tiles that were looked at, the oldest first.
export class Store {
  constructor(most) {
    this.most = most; // in bytes
    this.size = 0;
    this.tiles = new Map();
  }

  put(address, tile) {
    this.tiles.set(address, tile);
    this.size += tile.size;
    for (const [oldest, { size }] of this.tiles) {
      if (this.size <= this.most) break;
      this.tiles.delete(oldest);
      this.size -= size;
    }
  }
}
''',
            "src/tiles.js": [(
                "// Where the pictures of the map come from.\n",
                'import { Store } from "./store.js";\n\n'
                "export const store = new Store(200e6);\n\n"
                "// Where the pictures of the map come from.\n")],
            "tests/store.test.js": '''\
import assert from "node:assert";
import { test } from "node:test";
import { Store } from "../src/store.js";

test("the oldest tile goes first", () => {
  const store = new Store(10);
  store.put("a", { size: 6 });
  store.put("b", { size: 6 });
  assert.deepEqual([...store.tiles.keys()], ["b"]);
});
''',
        })],
        "summary": """\
A part of the map that was seen once is there without a network too. The store holds at
most 200 MB.

**Checks:** `npm test`: 2 passed.

## Left open

None

## Choices made

- **The oldest tile goes first**, not the one that is used least: it needs no counting.
""",
    },
    {
        "key": "share-route", "project": "trail-map", "state": "queued",
        "after": "elevation",
        "title": "Share a route as a link",
        "hours": 19, "minutes": 28, "seconds": 120, "weight": 3.4,
        "prompt": prompt(
            "A button copies a link that opens the same route on another computer.",
            "The points of a route fit in the address when they are packed. Start with "
            "a file of its own.",
            "- `npm test` passes, with a route that is packed and read again.",
            "No server: the link itself has the route."),
        "steps": ["Pack the points", "Read a link", "The button",
                  "Final checks and the summary"],
        "script": [
            "Read src/profile.js", "Write src/share.js", "+",
            "Edit src/share.js", "Write tests/share.test.js", "Bash npm test",
            'Bash git commit -am "A route in a link"', "+",
            "> The link of a day's walk has about 900 characters.", "Edit src/share.js",
            "+",
            "Bash npm test", "Write SUMMARY.md", "+"],
        "commits": [("A route in a link", {
            "src/share.js": '''\
// A route as a part of an address: the steps from point to point.
export const pack = (points) => points
  .map(({ lat, lon }) => `${Math.round(lat * 1e4)},${Math.round(lon * 1e4)}`)
  .join(";");

export const unpack = (text) => text.split(";").map((part) => {
  const [lat, lon] = part.split(",").map((n) => Number(n) / 1e4);
  return { lat, lon };
});
''',
            "tests/share.test.js": '''\
import assert from "node:assert";
import { test } from "node:test";
import { pack, unpack } from "../src/share.js";

test("a link gives the route again", () => {
  const route = [{ lat: 42.1234, lon: 23.4321 }];
  assert.deepEqual(unpack(pack(route)), route);
});
''',
        })],
        "summary": """\
The button **Copy link** gives an address that opens the same route. The route is in the
link itself, so nothing is stored.

**Checks:** `npm test`: 3 passed.

## Left open

- A route of several days gives a link that some mail programs cut.

## Choices made

- **Four digits after the point**, which is about 10 m.
""",
    },
    {
        "key": "tax-tests", "project": "invoice-tools", "state": "queued", "priority": 3,
        "title": "Tests for the tax rules",
        "hours": 18, "minutes": 19, "seconds": 100, "weight": 1.6, "model": "haiku",
        "prompt": prompt(
            "Every rule in `invoices/tax.py` has a test.",
            "Nothing tests the exemption and the wrong rates today.",
            "- `uv run pytest --cov=invoices.tax` shows 100%.",
            "Only tests: the rules themselves stay as they are."),
        "steps": ["Read the rules", "Write the tests", "Final checks and the summary"],
        "script": [
            "Read invoices/tax.py", "+", "Write tests/test_tax.py", "Bash uv run pytest",
            'Bash git commit -am "Tests for the tax rules"', "+",
            "Bash uv run pytest --cov=invoices.tax", "Write SUMMARY.md", "+"],
        "commits": [("Tests for the tax rules", {"tests/test_tax.py": '''\
import pytest

from invoices.tax import tax


def test_a_rate():
    assert tax(100, 0.2) == 20


def test_an_exemption():
    assert tax(100, 0.2, exempt=True) == 0


def test_a_negative_rate_is_refused():
    with pytest.raises(ValueError):
        tax(100, -0.1)
'''})],
        "summary": """\
Every rule for tax has a test.

**Checks:** `uv run pytest --cov=invoices.tax`: 4 passed, 100%.

## Left open

None

## Choices made

None
""",
    },
    {
        "key": "dark-theme", "project": "recipe-box", "state": "hold",
        "title": "A dark theme",
        "hours": 17, "minutes": 21, "seconds": 110, "weight": 2.4,
        "prompt": prompt(
            "The application follows the theme of the system.",
            "All colors are in `static/style.css`.",
            "- Every text has a contrast of at least 4.5 in both themes.",
            "The light theme stays as it is."),
        "steps": ["Name the colors", "Choose the dark ones", "Check the contrast",
                  "Final checks and the summary"],
        "script": [
            "Read static/style.css", "Edit static/style.css", "+",
            "Edit static/style.css", "+", "Bash node tools/contrast.js",
            "> The links were too dark at first.", "Edit static/style.css",
            'Bash git commit -am "A dark theme"', "+",
            "Bash uv run pytest", "Write SUMMARY.md", "+"],
        "commits": [("A dark theme", {"static/style.css": '''\
:root { --text: #222; --page: #fff; --link: #0a58ca; }
@media (prefers-color-scheme: dark) {
  :root { --text: #ddd; --page: #1b1b1d; --link: #8ab4f8; }
}
body { color: var(--text); background: var(--page); }
a { color: var(--link); }
'''})],
        "summary": """\
The application follows the theme of the system. The lowest contrast is 7.9.

**Checks:** `uv run pytest`: 1 passed.

## Left open

None

## Choices made

- **No switch on the page**, because the task asks only for the theme of the system.
""",
    },
]

# What a task does that a visitor adds. No agent is there, and it says so.
ADDED = {
    "key": "added", "project": "recipe-box", "state": "added",
    "title": "A new task", "hours": 0, "minutes": 12, "seconds": 60, "weight": 0.9,
    "prompt": "A new task",
    "steps": ["Read the project", "Make the change", "Run the tests",
              "Final checks and the summary"],
    "script": [
        "> This is a demo: no agent works on your task. This is how it would look.",
        "Read README.md", "Read CHANGELOG.md", "+", "Edit CHANGELOG.md", "+",
        "Bash git status --short", "+", "Write SUMMARY.md", "+"],
    "commits": [],
    "summary": """\
**This is a demo**, so no agent worked on your task and nothing was changed.

In a real board you would read here what was done and how it was checked. The commits and
the diff would be in the tab **Changes**. The other finished tasks of this board show how
that looks.

## Left open

- [Install claude-backlog](https://github.com/SciScend/claude-backlog#install) and add the
  task there.
""",
}

# --- finished before, for List and Statistics -----------------------------------------

# (project, title, how many days ago, minutes, cost, model), the oldest first.
ARCHIVED = [
    ("recipe-box", "Store recipes in a database", 58.2, 64, 9.8, "claude-opus-5-5"),
    ("invoice-tools", "Print an invoice as PDF", 55.6, 41, 5.9, "claude-opus-5-5"),
    ("trail-map", "Read tracks from several files", 53.3, 22, 2.8, "claude-sonnet-5-5"),
    ("recipe-box", "Upload a photo of a dish", 50.1, 35, 4.4, "claude-opus-5-5"),
    ("invoice-tools", "Number the invoices without gaps", 47.4, 29, 3.7, "claude-opus-5-5"),
    ("trail-map", "Colors for the difficulty of a route", 45.2, 18, 1.6,
     "claude-sonnet-5-5"),
    ("recipe-box", "Print a recipe on one page", 41.9, 24, 2.7, "claude-opus-5-5"),
    ("invoice-tools", "Customers in a file of their own", 38.5, 44, 6.3, "claude-opus-5-6"),
    ("trail-map", "Measure the length of a route", 36.3, 27, 3.1, "claude-opus-5-6"),
    ("recipe-box", "Tags for recipes", 33.1, 39, 5.0, "claude-opus-5-6"),
    ("trail-map", "Load the map only when it is seen", 30.6, 16, 1.4, "claude-sonnet-5-6"),
    ("invoice-tools", "Remind of invoices that are late", 28.4, 33, 4.1, "claude-opus-5-6"),
    ("recipe-box", "Back up all recipes to one file", 26.2, 21, 2.2, "claude-sonnet-5-6"),
    ("trail-map", "Points of interest along a route", 23.7, 52, 7.6, "claude-opus-5-6"),
    ("invoice-tools", "Discounts for single lines", 21.4, 26, 3.3, "claude-opus-5-6"),
    ("recipe-box", "A shopping list from several recipes", 18.8, 57, 8.4,
     "claude-opus-5-6"),
    ("trail-map", "Turn the map with two fingers", 16.3, 31, 3.9, "claude-opus-5-6"),
    ("invoice-tools", "Type hints for the whole package", 13.5, 48, 5.6,
     "claude-sonnet-5-6"),
    ("recipe-box", "Faster start page", 11.7, 25, 3.0, "claude-opus-5-6"),
    ("trail-map", "Export a route for a watch", 9.2, 36, 4.7, "claude-opus-5-6"),
    ("invoice-tools", "Invoices in two languages", 6.6, 45, 6.6, "claude-opus-5-6"),
    ("recipe-box", "Units: cups and grams", 4.3, 30, 3.8, "claude-opus-5-6"),
    ("trail-map", "Clean up the old build scripts", 2.6, 14, 1.1, "claude-haiku-5-5"),
]
