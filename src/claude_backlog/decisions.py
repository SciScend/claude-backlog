"""What a finished task decided: the section "Choices made" of its SUMMARY.md. In an
older report also "Decisions for me", questions that the user can only mark as settled
(design section 3, "The task's Choices tab")."""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from typing import NamedTuple

from markdown_it import MarkdownIt
from markdown_it.common.utils import escapeHtml
from markdown_it.renderer import RendererHTML

from claude_backlog import db

__all__ = ["Question", "Report", "is_old", "render", "settle", "settled", "split"]

QUESTIONS, CHOICES = "decisions for me", "choices made"


class _Renderer(RendererHTML):
    """A report neither leads away from the board nor loads anything (design section 3,
    Overview). Only the HTML differs: the tokens, and so the keys of
    the questions, stay as they are."""

    def link_open(self, tokens, idx, options, env):
        return _new_tab(tokens[idx].attrs) if _opens(tokens[idx].attrs["href"]) else ""

    def link_close(self, tokens, idx, options, env):
        start = _link_around(tokens, idx)
        href = tokens[start].attrs["href"]
        if _opens(href):
            return "</a>"
        return _pointing("".join(t.content for t in tokens[start:idx]), href)

    def image(self, tokens, idx, options, env):
        src = tokens[idx].attrs["src"]
        if src.startswith("data:"):  # it is in the report itself
            return super().image(tokens, idx, options, env)
        alt = self.renderInlineAsText(tokens[idx].children, options, env)
        around = _link_around(tokens, idx)
        if around is not None and _opens(tokens[around].attrs["href"]):
            return escapeHtml(alt or src)  # no link inside a link
        if _opens(src):
            return f"{_new_tab({'href': src})}{escapeHtml(alt or src)}</a>"
        return escapeHtml(alt) + _pointing(alt, src)


def _opens(href) -> bool:
    """Is it an address of its own, not one inside the board's?"""
    return href.lower().startswith(("http://", "https://", "mailto:"))


def _new_tab(attrs) -> str:
    attrs = {**attrs, "target": "_blank", "rel": "noopener noreferrer"}
    return "<a" + "".join(f' {k}="{escapeHtml(str(v))}"' for k, v in attrs.items()) + ">"


def _pointing(label, href) -> str:
    """Where a link that is only text points, unless its label says it."""
    href = _markdown.normalizeLinkText(href)
    return f" ({escapeHtml(href)})" if href and href != label else ""


def _link_around(tokens, idx) -> int | None:
    """The start of the link that the token is in, or that it closes."""
    for i in range(idx - 1, -1, -1):
        if tokens[i].type == "link_open":
            return i
        if tokens[i].type == "link_close":
            return None
    return None


_markdown = MarkdownIt("commonmark", {"html": False, "linkify": False},
                       renderer_cls=_Renderer).enable("table")

# A number or marks before the name of a section, and what else its heading says.
_HEADING = re.compile(rf"[\s*_`]*(?:\d+[.)]\s*)?[\s*_`]*({QUESTIONS}|{CHOICES})"
                      r"(?![^\W_])[\s*_`:.-]*(.*)", re.IGNORECASE | re.DOTALL)
# "None", "None needed.", "There are no open questions for you."
_NONE = re.compile(
    r"(?:there (?:is|are|was|were) )?"
    r"(?:none|nothing|n/?a|not applicable|no (?:open |other |further |more |new )?"
    r"(?:decisions?|questions?|choices?|actions?|answers?|input))"
    r"(?: (?:is|are|was|were|needed|required|necessary|open|left|pending|made|here|"
    r"for (?:you|me|the user|now)|from (?:you|me|the user)|"
    r"to (?:decide|make|note|report)|at (?:this|the) (?:time|moment)|this time))*"
    r"(?:[.,;:]? \(?see (?:the )?\W?choices made\W?(?: below)?\)?)?", re.IGNORECASE)


class Question(NamedTuple):
    key: str  # from its text: the same question has the same one in a new summary
    number: str  # in a numbered list, or ""
    html: str
    text: str = ""  # without its marks, on one line


class Report(NamedTuple):
    """A summary in parts. Everything in it is in one of them."""

    rest: str  # what is not in the sections
    lead: str  # text before the questions
    questions: tuple[Question, ...]
    choices: str


def render(text) -> str:
    return _markdown.render(text)


def _blocks(tokens) -> list[list]:
    """The tokens of each block (a heading, a paragraph, a whole list ...)."""
    blocks, level = [], 0
    for token in tokens:
        if level == 0:
            blocks.append([])
        blocks[-1].append(token)
        level += token.nesting
    return blocks


def _text(tokens) -> str:
    return " ".join(" ".join(t.content for t in tokens if t.content).split())


def _plain(tokens) -> str:
    """The text without the marks of its Markdown."""
    parts = []
    for token in tokens:
        if token.type in ("fence", "code_block"):
            parts.append(token.content)
        parts += [child.content if child.type in ("text", "code_inline") else " "
                  for child in token.children or ()
                  if child.type in ("text", "code_inline", "softbreak", "hardbreak")]
        parts.append(" ")
    return " ".join("".join(parts).split())


def _nothing(tokens) -> bool:
    text = _text(tokens).strip("*_`~ .!-")
    return not text or bool(_NONE.fullmatch(text))


def _section_of(block) -> tuple[str, str] | None:
    """Which of the two sections a heading opens, and what else it says."""
    found = block[0].type == "heading_open" and _HEADING.match(_text(block))
    return (found[1].lower(), found[2]) if found else None


def _items(blocks) -> tuple[list, list[tuple[str, list]]]:
    """The text before the first list, and the items: (number, tokens) each. Text
    between lists belongs to the item before it, from a heading on to the next."""
    lead, items, ahead = [], [], []
    for block in blocks:
        if block[0].type in ("bullet_list_open", "ordered_list_open"):
            for item in _blocks(block[1:-1]):
                if not _nothing(item[1:-1]):
                    items.append((item[0].info, ahead + item[1:-1]))
                    ahead = []
        elif ahead or block[0].type == "heading_open":
            ahead += block
        else:
            (items[-1][1] if items else lead).extend(block)
    if items:
        items[-1][1].extend(ahead)
        return lead, items
    alone = lead + ahead
    return [], [] if _nothing(alone) else [("", alone)]


def is_old(conn, task_id) -> bool:
    """Is the task's report an older one, which may have questions? It is when the last
    attempt is from before the modes of decision, or when there is no attempt."""
    row = conn.execute("SELECT decision_mode FROM runs WHERE task_id = ? "
                       "ORDER BY started_at DESC, id DESC LIMIT 1", (task_id,)).fetchone()
    return row is None or row["decision_mode"] is None


@lru_cache(maxsize=500)
def split(summary: str, old: bool = True) -> Report | None:
    """The parts of a summary, or None for one without "Choices made" and for one that
    cannot be split safely: it is shown whole. Only an ``old`` one has questions."""
    if CHOICES not in summary.lower():
        return None
    env: dict = {}
    rest = []
    found: dict[str, list] = {QUESTIONS: [], CHOICES: []}
    extra: dict[str, list] = {QUESTIONS: [], CHOICES: []}
    inside, depth, new = None, 0, False
    # The whole text is parsed at once, so that links find their references.
    for block in _blocks(_markdown.parse(summary, env)):
        if block[0].type == "heading_open":
            section, level = _section_of(block), int(block[0].tag[1])
            if section and section[0] == QUESTIONS and not old:
                section = None
            if section:
                inside, depth = section[0], level
                new = new or inside == CHOICES
                if not _nothing(block) and section[1] and not _NONE.fullmatch(
                        section[1].strip("*_`~ .!-()")):
                    extra[inside] += block
                continue
            if old and QUESTIONS in _text(block).lower():
                return None
            if level <= depth:
                inside, depth = None, 0
        if inside is None:
            rest += block
        elif block[0].type != "hr":
            found[inside].append(block)
    if not new:
        return None

    def html(tokens):
        return _markdown.renderer.render(tokens, _markdown.options, env)

    lead, items = _items(found[QUESTIONS])
    has_choices = bool(_items(found[CHOICES])[1])
    if (extra[QUESTIONS] and not items) or (extra[CHOICES] and not has_choices):
        return None  # the heading itself says something, and has no item to go with
    questions, seen = [], {}
    for number, tokens in items:
        text = _text(tokens)
        key = hashlib.sha256(text.encode()).hexdigest()[:20]
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            key += f"-{seen[key]}"
        questions.append(Question(key, number, html(tokens), _plain(tokens)))
    choices = [t for block in found[CHOICES] for t in block]
    return Report(html(rest), html(extra[QUESTIONS] + lead), tuple(questions),
                  html(extra[CHOICES] + choices) if has_choices else "")


def settled(conn, task_id) -> set[str]:
    """The keys of the task's settled questions, also of an earlier summary."""
    return {row["key"] for row in conn.execute(
        "SELECT key FROM settled_decisions WHERE task_id = ?", (task_id,))}


def settle(conn, task_id, key, value: bool) -> None:
    """Mark a question as settled, or as open again. Nothing else changes."""
    with db.transaction(conn):
        if value:
            conn.execute("INSERT OR IGNORE INTO settled_decisions (task_id, key, at) "
                         "VALUES (?, ?, ?)", (task_id, key, db.now()))
        else:
            conn.execute("DELETE FROM settled_decisions WHERE task_id = ? AND key = ?",
                         (task_id, key))
