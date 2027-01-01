"""Tasks on the same project: the merge check, the overlap hint, and the
follow-up tasks that resolve a conflict.

For every finished task whose branch is not merged yet, the board checks the
branch against its base branch and against the branches of the other
finished tasks of the same repository. ``git merge-tree`` does this in
memory, and the answers are cached by the commits involved, so they are only
computed again when a branch moves.

Before a task starts, the files its prompt names are compared with the files
of the unmerged tasks that run before it (section 6 of the design, "Tasks on
the same project"). The same files decide which tasks run at the same time
(class ``Running``). No model is involved in any of it.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from typing import NamedTuple

from claude_backlog import catalog, gitops, pack, paths, settings, tasks

__all__ = ["Running", "Tips", "Work", "annotate", "commit_count", "deleted_branch",
           "follow_up", "is_merged", "keep_all", "keep_work", "merged_into", "work"]

logger = logging.getLogger(__name__)

CHECKED = ("done", "attention")
# A task that has not started yet is compared with tasks in these states.
BEFORE = ("running", "done", "attention")
# More than one answer for the board needs: it asks about every pair of the finished
# tasks that are not merged. With fewer the cache would be emptied in each one.
CACHE_LIMIT = 50_000

_cache: dict[tuple, object] = {}
_lock = threading.Lock()


def _cached(key, compute):
    with _lock:
        if key in _cache:
            return _cache[key]
    value = compute()
    with _lock:
        if len(_cache) >= CACHE_LIMIT:
            _cache.clear()
        _cache[key] = value
    return value


class Tips(dict):
    """The branches of each repository (gitops.branch_tips), read once for all that
    asks for them while one answer is worked out."""

    def __missing__(self, root):
        self[root] = found = gitops.branch_tips(root)
        return found


class Work(NamedTuple):
    """What a task did: from which commit to which one. ``deleted``: its branch is not
    there any more, and this is what was recorded of it."""

    base: str | None
    tip: str
    deleted: bool


def work(task, tips) -> Work | None:
    """The work of a task: its branch as long as that exists, else what is recorded
    (design section 6, "A deleted branch"). ``tips``: the branches of its repository.
    None when there is nothing, or when the repository cannot be read."""
    tip = tips.get(task.get("branch") or "")
    if tip:
        return Work(task.get("base_commit"), tip, False)
    if tips and task.get("kept_base") and task.get("kept_tip"):
        return Work(task["kept_base"], task["kept_tip"], True)
    return None


def keep_work(conn, some_tasks, tips) -> int:
    """Record the commits of the tasks whose branch is not where it was recorded. Returns
    of how many. What was read is shown also when it cannot be recorded."""
    written = 0
    for task in some_tasks:
        found = work(task, tips[task["repo_root"]]) if task["repo_root"] else None
        if found is None or found.deleted or not found.base:
            continue
        try:
            written += tasks.keep_work(conn, task, found.base, found.tip)
        except sqlite3.Error:
            logger.exception("could not record the commits of %s", task["id"])
            break
    return written


def keep_all(conn) -> None:
    """Record the commits of all tasks that have a branch, when the service starts. A
    repository that is missing or broken does not stop the others."""
    tips, kept, new, missing = Tips(), 0, 0, 0
    for task in tasks.list_tasks(conn, include_archived=True):
        if not (task["repo_root"] and task["branch"]):
            continue
        try:
            new += keep_work(conn, [task], tips)
            kept += bool(task["kept_tip"])
            missing += task["branch"] not in tips[task["repo_root"]]
        except Exception:
            logger.exception("could not read the branch of %s", task["id"])
            tips[task["repo_root"]] = {}
            missing += 1
    logger.info("the commits of %d tasks are recorded, %d of them now; the branches of %d "
                "tasks were not found", kept, new, missing)


def deleted_branch(task, tips) -> str | None:
    """What became of the commits of a task whose branch is deleted: "merged" (into its
    base branch), "unmerged", "empty" (it had none), "unknown" (not recorded) or "lost"
    (not in git any more); "no-repository" when that cannot be read. None while the task
    has a branch, and when it never had one or began anew without its old work."""
    root = task["repo_root"]
    if not (root and (task["branch"] or task["kept_tip"])):
        return None
    if not tips[root]:
        return "no-repository"
    if task["branch"] in tips[root]:
        return None
    found = work(task, tips[root])
    if found is None:
        return "unknown"
    if not (gitops.has_commit(root, found.base) and gitops.has_commit(root, found.tip)):
        return "lost"
    if found.base == found.tip:
        return "empty"
    return "merged" if is_merged(task, tips) else "unmerged"


def commit_count(task, tips) -> int:
    """How many commits a task has made since its branch began."""
    root = task["repo_root"]
    found = work(task, tips[root]) if root else None
    if found is None or not found.base or found.tip == found.base:
        return 0
    base, tip, _ = found
    try:
        return _cached(("count", root, base, tip), lambda: gitops.count(root, base, tip))
    except gitops.GitError:  # not kept: the next look asks again
        return 0


def _merged(root, tip, base) -> bool:
    return _cached(("merged", root, tip, base), lambda: gitops.is_ancestor(root, tip, base))


def _conflicts(root, a, b) -> list[str] | None:
    a, b = sorted((a, b))
    return _cached(("conflicts", root, a, b), lambda: gitops.merge_conflicts(root, a, b))


def _changed(root, base, tip) -> frozenset:
    return _cached(("changed", root, base, tip),
                   lambda: frozenset(gitops.changed_names(root, base, tip)))


def _named(root, head, prompt) -> frozenset:
    def compute():
        files = _cached(("tracked", root, head), lambda: gitops.tracked_files(root, head))
        return frozenset(pack.named_files(prompt, files))
    return _cached(("named", root, head, hash(prompt)), compute)


def _files_of(root, head, tips, task) -> frozenset:
    """The files a task changes, as far as known: those its branch changed,
    unless it has finished also those its prompt names, and while it runs the
    uncommitted ones in its worktree."""
    files = frozenset()
    tip = tips.get(task.get("branch") or "")
    if tip and task.get("base_commit") and tip != task["base_commit"]:
        files = _changed(root, task["base_commit"], tip)
    if task["status"] in CHECKED:
        return files
    if task["status"] == "running" and os.path.isdir(task.get("worktree") or ""):
        files |= frozenset(gitops.uncommitted_names(task["worktree"]))
    return files | _named(root, head, task.get("prompt") or "")


class Running:
    """The running tasks (``busy``) and their files, as they are now, to check
    whether another task may run next to them (section 4 of the design,
    "Several tasks at once"). git is asked once per repository."""

    def __init__(self, busy):
        self.busy = list(busy)
        self._repos = {}

    def _repo(self, root):
        if root not in self._repos:
            tips = gitops.branch_tips(root)
            try:
                head = gitops.resolve_commit(root, "HEAD")
            except gitops.GitError:  # a repository without commits
                self._repos[root] = (None, tips, {})
            else:
                self._repos[root] = (head, tips, {
                    other["id"]: _files_of(root, head, tips, other)
                    for other in self.busy if other["repo_root"] == root})
        return self._repos[root]

    def overlaps(self, task) -> list[dict]:
        """The running tasks of the same repository that share a file with
        ``task``, or of which that is unknown: {"with", "task_id", "files"},
        without files when it is unknown. Empty when it may run."""
        root = task["repo_root"]
        others = [other for other in self.busy
                  if root and other["repo_root"] == root and other["id"] != task["id"]]
        if not others:
            return []
        head, tips, known = self._repo(root)
        mine = _files_of(root, head, tips, task) if head else frozenset()
        found = []
        for other in others:
            theirs = known.get(other["id"], frozenset())
            # A new file of one task that the prompt of the other one names.
            shared = (mine & theirs
                      | pack.named_files(task.get("prompt") or "", theirs)
                      | pack.named_files(other.get("prompt") or "", mine))
            if shared or not mine or not theirs:
                found.append({"with": other["title"], "task_id": other["id"],
                              "files": sorted(shared)})
        return found


def annotate(cards: list[dict], tips=None) -> None:
    """Add the merge check and the overlap hint to the cards.

    ``merged``: the branch is in its base branch, also when it is deleted;
    ``merged_into``: the name of the branch it is in (see merged_into()).
    ``included_in``: the branch is contained in the branch of another done task that is
    merged into the same place ({"task_id", "with"}), so it is not checked on its own; of
    a stack it is the last one. ``unchecked``: git cannot tell whether it can be merged,
    or there is no base branch to merge it into. ``conflicts``: a list of
    {"with", "task_id", "files"}, the base branch (task_id None) or another task,
    and the files that would conflict. ``overlaps``: for a task that has not started, the
    unmerged tasks before it that change files its prompt names, in the same
    form. ``followers``: the tasks that start after this one.
    """
    tips = Tips() if tips is None else tips
    by_id = {card["id"]: card for card in cards}
    by_repo: dict[str, list[dict]] = {}
    for card in cards:
        card.setdefault("merged", False)
        card.setdefault("merged_into", None)
        card.setdefault("conflicts", [])
        card.setdefault("included_in", None)
        card.setdefault("unchecked", False)
        card.setdefault("overlaps", [])
        card.setdefault("followers", [])
        if card.get("repo_root"):
            by_repo.setdefault(card["repo_root"], []).append(card)
    for card in cards:
        before = by_id.get(card.get("after_task"))
        if before is not None:
            before["followers"].append({"task_id": card["id"], "with": card["title"],
                                        "status": card["status"]})
    for root, group in by_repo.items():
        _merge_check(root, group, tips[root])
        _overlap_hint(root, group, tips[root], by_id)


def _tip_and_base(root, card, tips) -> tuple[str, str, str] | None:
    """The last commit of a card's work and that of its base branch, and the name of that
    one. None without work, or while it has no commits of its own."""
    found = work(card, tips)
    if found is None or found.tip == found.base:
        return None
    tip = found.tip
    base_name = card.get("base_branch") or "HEAD"
    base = tips.get(base_name)
    if base is None:
        try:
            base = gitops.resolve_commit(root, base_name)
        except gitops.GitError:
            return None
    return tip, base, base_name


def merged_into(task, tips) -> str | None:
    """The branch that has the task's work: its base branch, or the main branch when the
    base branch is not there any more (design section 6, "A deleted base branch"). None
    when the work is not merged. Also for a task that is archived, and when its own
    branch is deleted."""
    root = task["repo_root"]
    if not root:
        return None
    found = _tip_and_base(root, task, tips[root])
    if found:
        tip, base, base_name = found
        return base_name if _merged(root, tip, base) else None
    return _merged_into_main(root, task, tips[root])


def _merged_into_main(root, card, tips) -> str | None:
    """The main branch, when it has the work of a card whose base branch is gone."""
    found = work(card, tips)
    if found is None or found.tip == found.base:
        return None
    main = gitops.main_branch(root, tips)
    return main if main and _merged(root, found.tip, tips[main]) else None


def is_merged(task, tips) -> bool:
    """Is the task's work merged? See merged_into()."""
    return merged_into(task, tips) is not None


def _merge_check(root, group, tips) -> None:
    finished = []
    for card in group:
        found = _tip_and_base(root, card, tips) if card["status"] in CHECKED else None
        if found is None:
            if card["status"] in CHECKED:
                card["merged_into"] = _merged_into_main(root, card, tips)
                card["merged"] = card["merged_into"] is not None
                own = work(card, tips)
                card["unchecked"] = bool(not card["merged"] and card.get("branch") in tips
                                         and own and own.tip != own.base)
            continue
        tip, base, base_name = found
        if _merged(root, tip, base):
            card.update(merged=True, merged_into=base_name)
            continue
        if card.get("branch") not in tips:
            continue  # deleted: there is nothing to merge
        finished.append((card, tip, base, base_name))
    # A branch that another finished branch contains is merged with that one.
    for card, tip, _, base_name in finished:
        last = None
        for other, other_tip, _, other_base in finished:
            if (other["status"] == "done" and other_base == base_name
                    and other_tip != tip and _merged(root, tip, other_tip)
                    and (last is None or _merged(root, last[1], other_tip))):
                last = (other, other_tip)
        if last:
            card["included_in"] = {"task_id": last[0]["id"], "with": last[0]["title"]}
    open_ = [(card, tip) for card, tip, base, base_name in finished
             if not card["included_in"]]
    for card, tip, base, base_name in finished:
        if card["included_in"]:
            continue
        files = _conflicts(root, base, tip)
        card["unchecked"] = files is None or base_name == "HEAD"
        if files:
            card["conflicts"].append({"with": base_name, "task_id": None, "files": files})
    for i, (card, tip) in enumerate(open_):
        for other, other_tip in open_[i + 1:]:
            files = _conflicts(root, tip, other_tip)
            if files:
                card["conflicts"].append({"with": other["title"],
                                          "task_id": other["id"], "files": files})
                other["conflicts"].append({"with": card["title"],
                                           "task_id": card["id"], "files": files})


def _not_started(card) -> bool:
    return (card["status"] in ("queued", "hold") and not card.get("fixed")
            and not card.get("after_task") and bool((card.get("prompt") or "").strip()))


def _leads_to(card, target_id, by_id) -> bool:
    """Whether ``card`` starts after ``target_id``, directly or through others."""
    seen = set()
    while card is not None and card.get("after_task") and card["id"] not in seen:
        if card["after_task"] == target_id:
            return True
        seen.add(card["id"])
        card = by_id.get(card["after_task"])
    return False


def _overlap_hint(root, group, tips, by_id) -> None:
    waiting = [card for card in group if _not_started(card)]
    if not waiting:
        return
    try:
        head = gitops.resolve_commit(root, "HEAD")
    except gitops.GitError:
        return  # a repository without commits

    queued = [card["id"] for card in group if card["status"] == "queued"]
    for card in waiting:
        mine = _named(root, head, card["prompt"])
        if not mine:
            continue
        for other in group:
            if other is card or other["merged"] or other["included_in"]:
                continue
            if other["status"] == "queued":
                if card["status"] == "queued" and (
                        queued.index(other["id"]) > queued.index(card["id"])):
                    continue
            elif other["status"] not in BEFORE:
                continue
            if _leads_to(other, card["id"], by_id):
                continue
            shared = sorted(mine & _files_of(root, head, tips, other))
            if shared:
                card["overlaps"].append({"with": other["title"], "task_id": other["id"],
                                         "files": shared})


# --- follow-up tasks ("Update with Claude", "Combine with Claude") --------------

FOLLOW_UP_PROMPT = """\
## Goal
Make the work of the task "{title}" merge cleanly with {what}. This
worktree's branch starts from the end of {branch}, that task's branch.
Merge {merge_ref} into it and resolve the conflicts, so that both sides
keep what they meant to do.

## Context
- Merging them conflicts in: {files}.
- What the task "{title}" did: {summary}{other_summary}
- `git log` and `git diff` on each side show what changed and why.

## Constraints
- Do not drop or undo the work of either side. Where both changed the same
  lines, combine the changes; where they really contradict each other,
  keep the intent of both as far as possible and explain the choice in
  SUMMARY.md under "Choices made".
- No changes beyond what the merge needs: no new features or refactoring.

## Done when
- `git merge {merge_ref}` is committed on this branch, and
  `git merge-base --is-ancestor {merge_ref} HEAD` succeeds.
- No conflict markers are left (`git grep -n -e '^<<<<<<<' -e '^>>>>>>>'`
  finds nothing).
- The project's tests and checks pass, as before the merge.

## When unsure
If the merge has nothing to do (the branch already contains {merge_ref}),
say so in SUMMARY.md and finish.
"""


def follow_up(conn, task_id, other_id=None) -> dict:
    """Queue a task that merges the base branch (or the branch of ``other_id``)
    into a branch that starts from the done task ``task_id``. Claude does it, whoever
    did the first task."""
    task = tasks.get(conn, task_id)
    root = task["repo_root"]
    if task["status"] != "done":
        raise tasks.TaskError("only a done task's branch can be updated or combined")
    if not (root and task["branch"] and gitops.branch_exists(root, task["branch"])):
        raise tasks.TaskError("this task has no branch")
    for other in tasks.list_tasks(conn):
        if other["after_task"] == task_id:
            raise tasks.TaskError(f'"{other["title"]}" already builds on this branch')
    other_summary = ""
    if other_id:
        other = tasks.get(conn, other_id)
        if other["repo_root"] != root:
            raise tasks.TaskError("the other task is in another repository")
        if other["status"] != "done":
            raise tasks.TaskError("only the branch of a done task can be combined")
        if not (other["branch"] and gitops.branch_exists(root, other["branch"])):
            raise tasks.TaskError("the other task has no branch")
        merge_ref = other["branch"]
        what = f'the work of the task "{other["title"]}" (its branch {merge_ref})'
        title = f'Combine "{task["title"]}" with "{other["title"]}"'
        other_summary = (f'\n- What the task "{other["title"]}" did: '
                         f"{_summary_ref(other['id'])}")
    else:
        merge_ref = task["base_branch"] or ""
        if not merge_ref or merge_ref == "HEAD":
            raise tasks.TaskError("this task has no base branch to update from")
        what = merge_ref
        title = f'Update "{task["title"]}" with {merge_ref}'
    files = gitops.merge_conflicts(root, task["branch"], merge_ref) or []
    prompt = FOLLOW_UP_PROMPT.format(
        title=task["title"], what=what, branch=task["branch"], merge_ref=merge_ref,
        files=", ".join(files) if files else "(none found now; check again)",
        summary=_summary_ref(task["id"]), other_summary=other_summary)
    model = task["model"]
    chosen_for = (task["agent"] or task["current_agent"]
                  or settings.get(conn, "default_agent"))
    if model and not catalog.belongs(model, "claude", chosen_for):
        model = None
    return tasks.create(conn, prompt, task["project_dir"], title=title, agent="claude",
                        priority=task["priority"], model=model,
                        effort=task["effort"], base_branch=task["base_branch"],
                        after_task=task_id, merge_ref=merge_ref)


def _summary_ref(task_id) -> str:
    path = paths.task_dir(task_id) / "SUMMARY.md"
    return f"its summary is in {path}." if path.exists() else "see its commits."
