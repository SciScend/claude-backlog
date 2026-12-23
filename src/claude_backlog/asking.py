"""A task that stops to ask the user (design section 6, "Deciding or asking"): the
questions file it writes, and the file with the user's answers it goes on from."""

from __future__ import annotations

import json
from pathlib import Path

__all__ = ["ANSWERS_FILE", "AUTO", "ASK", "MODES", "QUESTIONS_FILE", "QuestionsError",
           "answer_lines", "open_round", "read", "write_answers"]

# Who decides in a task: the task itself, or the user when it matters.
AUTO, ASK = "auto", "ask"
MODES = (AUTO, ASK)

QUESTIONS_FILE = "QUESTIONS.json"
ANSWERS_FILE = "ANSWERS.md"
MAX_BYTES = 100_000
FEWEST, MOST = 2, 4  # answers to choose from


class QuestionsError(ValueError):
    """The questions file cannot be used; the message says why."""


def _text(item, field, where) -> str:
    value = item.get(field)
    if not isinstance(value, str) or not value.strip():
        raise QuestionsError(f"{where} has no \"{field}\"")
    return value.strip()


def _question(item, number, asked) -> dict:
    where = f"question {number}"
    if not isinstance(item, dict):
        raise QuestionsError(f"{where} is not an object")
    question = _text(item, "question", where)
    answers = item.get("answers")
    if (not isinstance(answers, list)
            or not all(isinstance(a, str) and a.strip() for a in answers)
            or not FEWEST <= len({a.strip() for a in answers}) == len(answers) <= MOST):
        raise QuestionsError(f"{where} needs {FEWEST} to {MOST} different answers")
    recommended = item.get("recommended")
    if type(recommended) is not int or not 1 <= recommended <= len(answers):
        raise QuestionsError(f"{where} does not say which answer it recommends")
    return {"question": question, "answers": [a.strip() for a in answers],
            "recommended": recommended, "why": _text(item, "why", where),
            "blocking": True, "answer": "", "asked": asked}


def read(task_dir: Path, asked: float) -> list[dict]:
    """The questions the task left in its folder, as they go into ``tasks.questions``;
    empty when there is no file. ``asked`` is the time that marks them as one stop."""
    path = Path(task_dir) / QUESTIONS_FILE
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise QuestionsError(exc.strerror or "the file cannot be read") from None
    if len(data) > MAX_BYTES:
        raise QuestionsError("the file is too long")
    if not data.strip():
        raise QuestionsError("the file is empty")
    try:
        found = json.loads(data)
    except (ValueError, RecursionError):
        raise QuestionsError("the file is not valid JSON") from None
    if not isinstance(found, list) or not found:
        raise QuestionsError("the file has no list of questions")
    return [_question(item, n, asked) for n, item in enumerate(found, 1)]


def open_round(questions: list[dict]) -> float | None:
    """When the task stopped with the questions that still wait for an answer; None
    when all are answered."""
    return next((q["asked"] for q in questions
                 if q.get("asked") and not q.get("answer")), None)


def answer_lines(questions: list[dict]) -> list[str]:
    """The answered questions as a Markdown list."""
    lines = []
    for q in questions:
        if (q.get("answer") or "").strip():
            answer = "\n  ".join(q["answer"].strip().splitlines())
            lines += [f"- {q['question']}", f"  Answer: {answer}"]
    return lines


def write_answers(task_dir: Path, questions: list[dict]) -> None:
    """Write the user's answers to the questions the task itself asked, for its next
    attempt. No file when there are none."""
    lines = answer_lines([q for q in questions if q.get("asked")])
    path = Path(task_dir) / ANSWERS_FILE
    if lines:
        path.write_text("\n".join(["# Answers from the user", "", *lines, ""]),
                        encoding="utf-8")
    else:
        path.unlink(missing_ok=True)
