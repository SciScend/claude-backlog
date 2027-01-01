"""The git side of a task: its repository, branch and worktree."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "GitError",
    "RepoInfo",
    "repo_info",
    "is_dirty",
    "is_tracked",
    "changed_files",
    "commit_changes",
    "resolve_commit",
    "is_ancestor",
    "branch_tips",
    "count",
    "merge_conflicts",
    "changed_names",
    "tracked_files",
    "has_commit",
    "ensure_worktree",
    "has_identity",
    "identity_env",
    "Unsaved",
    "unsaved",
    "commit_all",
    "beside",
    "is_scratch",
    "commits",
    "diff_stat",
    "diff",
    "only_in_history",
    "has_submodules",
    "is_locked",
    "ignored",
    "remove_worktree",
    "remove_clean_worktree",
    "delete_branch",
    "operation_in_progress",
    "tracked_changes",
    "merge_into_head",
]

# Used for commits only when the repository has no identity of its own.
FALLBACK_NAME = "claude-backlog"
FALLBACK_EMAIL = "claude-backlog@localhost"

MAX_DIFF_BYTES = 2_000_000


class GitError(RuntimeError):
    pass


def git(*args, cwd=None, check=True) -> str:
    # Without the option git writes a name that is not ASCII as octal codes.
    result = subprocess.run(
        ["git", "-c", "core.quotepath=false", *args], cwd=cwd, capture_output=True,
        text=True, errors="replace"
    )
    if check and result.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {result.stderr.strip() or result.stdout}")
    return result.stdout.strip()


@dataclass
class RepoInfo:
    root: str
    subdir: str  # the project folder relative to the root, "" for the root
    branch: str  # the branch checked out now, "" when detached


def repo_info(folder) -> RepoInfo | None:
    """The repository ``folder`` belongs to, or None when it is not in one."""
    folder = Path(folder)
    if not folder.is_dir():
        return None
    try:
        root = git("rev-parse", "--show-toplevel", cwd=folder)
        prefix = git("rev-parse", "--show-prefix", cwd=folder)
    except (GitError, FileNotFoundError):
        return None
    return RepoInfo(root=root, subdir=prefix.rstrip("/"), branch=current_branch(folder))


def is_tracked(path) -> bool:
    """Is this file in git?"""
    path = Path(path)
    return bool(git("ls-files", "--", path.name, cwd=path.parent, check=False))


def current_branch(folder) -> str:
    """The branch checked out in ``folder``, "" when HEAD is detached."""
    return git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=folder, check=False)


def is_dirty(folder) -> bool:
    """Are there uncommitted changes? Raises GitError when git cannot tell."""
    return bool(changed_files(folder))


# Status codes of files with unresolved merge conflicts.
UNMERGED = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}

IDENTITY_HELP = (
    "Git does not know who you are, so nothing was committed. Set your name and "
    "email once, in a terminal:\n"
    '  git config --global user.name "Your Name"\n'
    "  git config --global user.email you@example.com"
)


def changed_files(folder, *options) -> list[dict]:
    """The uncommitted changes of the repository, as ``git status --porcelain``.

    Each item has the two-letter status and the path from the repository root.
    Takes no optional lock, as a task may use git in the folder.
    """
    result = subprocess.run(["git", "--no-optional-locks", "status", "--porcelain", "-z",
                             *options], cwd=folder,
                            capture_output=True, text=True, errors="replace")
    if result.returncode != 0:
        raise GitError(f"git status: {result.stderr.strip()}")
    entries = result.stdout.split("\0")
    files = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        if "R" in status or "C" in status:
            i += 1  # the path it was renamed or copied from
        files.append({"status": status, "path": path})
    return files


def uncommitted_names(folder) -> list[str]:
    """The files with uncommitted changes, both names of a renamed one, without
    new scratch files. Empty when git cannot tell."""
    try:
        files = changed_files(folder, "--no-renames", "--untracked-files=all")
    except GitError:
        return []
    return [f["path"] for f in files
            if f["status"] != "??" or not is_scratch(f["path"])]


def _has_user_identity(folder) -> bool:
    """True when git knows the user's name and email, without guessing them."""
    for ident in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        result = subprocess.run(["git", "-c", "user.useConfigOnly=true", "var", ident],
                                cwd=folder, capture_output=True)
        if result.returncode != 0:
            return False
    return True


def commit_changes(folder, message) -> str:
    """Commit every change in the user's own checkout, on its current branch.

    Unlike commit_all(), which is for task worktrees, the repository's hooks
    run and there is no fallback identity. When the commit fails, the index is
    put back as it was. Returns the new commit's short hash.
    """
    info = repo_info(folder)
    if info is None:
        raise GitError("This folder is not a git repository.")
    root = info.root
    if not info.branch:
        raise GitError("The repository has no branch checked out (a detached HEAD), so "
                       "there is no branch to commit on. Check out a branch first.")
    if not _has_user_identity(root):
        raise GitError(IDENTITY_HELP)
    files = changed_files(root)
    if not files:
        raise GitError("There is nothing to commit any more.")
    if any(f["status"] in UNMERGED for f in files):
        raise GitError("The repository has unresolved merge conflicts; resolve them "
                       "first.")
    index = Path(root, git("rev-parse", "--git-path", "index", cwd=root))
    saved = index.read_bytes() if index.exists() else None
    result = subprocess.run(["git", "add", "-A"], cwd=root, capture_output=True,
                            text=True, errors="replace", stdin=subprocess.DEVNULL)
    if result.returncode == 0:
        result = subprocess.run(
            ["git", "-c", "user.useConfigOnly=true", "commit", "-q", "-m", message],
            cwd=root, capture_output=True, text=True, errors="replace",
            stdin=subprocess.DEVNULL,
        )
    if result.returncode != 0:
        if saved is not None:
            index.write_bytes(saved)
        else:
            index.unlink(missing_ok=True)
        output = "\n".join(s for s in (result.stdout.strip(), result.stderr.strip()) if s)
        if "auto-detection is disabled" in output:
            raise GitError(IDENTITY_HELP)
        raise GitError("The commit failed; your changes are still uncommitted."
                       + (f" Git said:\n{output}" if output else ""))
    return git("rev-parse", "--short", "HEAD", cwd=root)


def resolve_commit(repo_root, ref) -> str:
    if not Path(repo_root).is_dir():
        raise GitError(f"The repository {repo_root} does not exist any more.")
    return git("rev-parse", "--verify", f"{ref}^{{commit}}", cwd=repo_root)


def is_ancestor(repo_root, commit, other) -> bool:
    """True when ``commit`` is already part of ``other`` (merged into it)."""
    result = subprocess.run(["git", "merge-base", "--is-ancestor", commit, other],
                            cwd=repo_root, capture_output=True)
    return result.returncode == 0


def branch_tips(repo_root) -> dict[str, str]:
    """Every local branch and the commit it points to; none when the repository is gone."""
    if not Path(repo_root).is_dir():
        return {}
    out = git("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads",
              cwd=repo_root, check=False)
    return dict(line.rsplit(" ", 1) for line in out.splitlines() if " " in line)


def main_branch(repo_root, tips) -> str | None:
    """The main branch among the local branches ``tips``: the one that the remote
    "origin" names as its default, else "main", else "master"; None without any."""
    ref = git("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD",
              cwd=repo_root, check=False)
    names = (ref.removeprefix("origin/"), "main", "master")
    return next((name for name in names if name in tips), None)


def count(repo_root, base, tip) -> int:
    """How many commits ``tip`` has that ``base`` has not."""
    return int(git("rev-list", "--count", f"{base}..{tip}", cwd=repo_root))


def merge_conflicts(repo_root, ours, theirs) -> list[str] | None:
    """The files that would conflict when merging two commits; [] when none.

    Merges in memory with ``git merge-tree --write-tree`` (git 2.38 or later),
    so no file is touched. None when it cannot tell (an older git, a bad commit).
    """
    result = subprocess.run(
        ["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", ours,
         theirs],
        cwd=repo_root, capture_output=True, text=True, errors="replace",
    )
    lines = result.stdout.split("\0")
    if result.returncode == 0:
        return []
    if result.returncode == 1 and lines and len(lines[0]) >= 40 and all(
            c in "0123456789abcdef" for c in lines[0]):
        return [line for line in lines[1:] if line]
    return None


def changed_names(repo_root, base, tip) -> list[str]:
    """The files that differ between two commits."""
    out = git("diff", "--name-only", "--no-renames", "-z", base, tip, cwd=repo_root,
              check=False)
    return [name for name in out.split("\0") if name]


def tracked_files(repo_root, commit) -> list[str]:
    """Every file in ``commit``, relative to the repository root."""
    out = git("ls-tree", "-r", "-z", "--name-only", commit, cwd=repo_root, check=False)
    return [p for p in out.split("\0") if p]


def branch_exists(repo_root, branch) -> bool:
    if not Path(repo_root).is_dir():
        return False
    result = subprocess.run(
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=repo_root,
    )
    return result.returncode == 0


def has_commit(repo_root, commit) -> bool:
    """Is this commit, or what this name stands for, in the repository?"""
    try:
        resolve_commit(repo_root, commit)
    except GitError:
        return False
    return True


def ensure_worktree(repo_root, branch, path, base_commit) -> None:
    """Make sure ``path`` is a worktree of ``branch``, creating either as needed."""
    path = Path(path)
    if (path / ".git").exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    git("worktree", "prune", cwd=repo_root, check=False)
    if branch_exists(repo_root, branch):
        git("worktree", "add", str(path), branch, cwd=repo_root)
    else:
        git("worktree", "add", "-b", branch, str(path), base_commit, cwd=repo_root)


def has_identity(folder) -> bool:
    return bool(git("config", "user.email", cwd=folder, check=False))


def identity_env(folder) -> dict:
    """Environment that lets commits work in a repository without an identity."""
    if has_identity(folder):
        return {}
    return {
        "GIT_AUTHOR_NAME": FALLBACK_NAME,
        "GIT_AUTHOR_EMAIL": FALLBACK_EMAIL,
        "GIT_COMMITTER_NAME": FALLBACK_NAME,
        "GIT_COMMITTER_EMAIL": FALLBACK_EMAIL,
    }


# New files that commit_all() leaves out of the commit: scratch space (a path
# part named tmp or temp, or starting with .tmp, tmp- or tmp_) and big files.
# They stay in the worktree, so the next attempt still has them, but they do
# not end up in the branch's history, where deleting them later does not help.
SCRATCH_NAMES = {"tmp", "temp"}
SCRATCH_PREFIXES = (".tmp", "tmp-", "tmp_")
MAX_LEFTOVER_BYTES = 5_000_000


def is_scratch(path) -> bool:
    """Does this repository path look like temporary files?"""
    return any(part.lower() in SCRATCH_NAMES or part.lower().startswith(SCRATCH_PREFIXES)
               for part in Path(path).parts)


# How many files are named where work would be lost; the others are counted.
SHOWN_FILES = 10


@dataclass
class Unsaved:
    """The work that is only in a worktree, and gone when its folder is removed."""

    operation: str | None = None  # what is unfinished there ("a merge", ...)
    files: list[str] = field(default_factory=list)  # not committed, new ones too
    commits: int = 0  # of a detached HEAD, on no branch

    def __bool__(self) -> bool:
        return bool(self.operation or self.files or self.commits)

    def __str__(self) -> str:
        """In words, for the question before the folder is removed."""
        parts = []
        if self.operation:
            parts.append(f"{self.operation.capitalize()} is not finished.")
        if self.commits:
            parts.append(f"{_count(self.commits, 'commit')} on no branch.")
        if self.files:
            more = len(self.files) - SHOWN_FILES
            parts.append("\n".join([f"{_count(len(self.files), 'file')} not committed:",
                                    *self.files[:SHOWN_FILES],
                                    *([f"and {more} more"] if more > 0 else [])]))
        return "\n".join(parts)


def _count(n, what) -> str:
    return f"{n} {what} is" if n == 1 else f"{n} {what}s are"


def unsaved(worktree) -> Unsaved:
    """What of a worktree is not committed, whether a merge or the like is
    unfinished there, and the commits that are on no branch. What git ignores
    does not count. Raises GitError when git cannot tell."""
    path = Path(worktree)
    if not path.is_dir():
        return Unsaved()
    # In a folder that lost its .git, git would answer for a repository around it.
    top = git("rev-parse", "--show-toplevel", cwd=path)
    if Path(top).resolve() != path.resolve():
        raise GitError(f"{path} is not a git worktree any more")
    files = changed_files(path, "--untracked-files=all")
    operation = operation_in_progress(path)
    if not operation and any(f["status"] in UNMERGED for f in files):
        operation = "the resolution of conflicts"
    return Unsaved(operation, [f["path"] for f in files],
                   0 if current_branch(path) else _only_here(path))


def _only_here(worktree, *but) -> int:
    """How many commits of the worktree's HEAD are on no branch or tag, leaving the
    branches ``but`` (or patterns) out of account."""
    return int(git("rev-list", "--count", "HEAD", "--not",
                   *(f"--exclude={name}" for name in but),
                   "--branches", "--tags", "--remotes", cwd=worktree))


def commit_all(folder, message) -> tuple[bool, list[str]]:
    """Commit what was left in the worktree, except new scratch and big files.

    Returns whether a commit was made, and the new files left out of it.
    Commits nothing and raises GitError while a merge or the like is unfinished:
    the conflict markers would be committed as its result.
    """
    left_there = unsaved(folder)
    if left_there.operation:
        raise GitError(f"{left_there.operation} is not finished")
    if not left_there.files:
        return False, []
    git("add", "-A", cwd=folder)
    added = [p for p in git("diff", "--cached", "--name-only", "--diff-filter=A", "-z",
                            cwd=folder).split("\0") if p]
    left = [p for p in added if is_scratch(p) or _bigger_than(Path(folder) / p,
                                                               MAX_LEFTOVER_BYTES)]
    for start in range(0, len(left), 200):
        git("reset", "-q", "--", *left[start:start + 200], cwd=folder)
    if not git("diff", "--cached", "--name-only", cwd=folder):
        return False, left
    args = []
    if not has_identity(folder):
        args = ["-c", f"user.name={FALLBACK_NAME}", "-c", f"user.email={FALLBACK_EMAIL}"]
    # Not signed: nobody is there to type the passphrase of a key.
    git(*args, "commit", "--no-verify", "--no-gpg-sign", "-q", "-m", message, cwd=folder)
    return True, left


def beside(worktree, branch) -> str:
    """What was done in the worktree but not on its ``branch``, in words; "" when
    nothing was. Commits of a detached HEAD, which no branch has, get the branch
    ``<branch>-detached``."""
    current = current_branch(worktree)
    if current == branch:
        return ""
    if current:
        commits = _only_here(worktree, current)
        files = [f for f in unsaved(worktree).files if not is_scratch(f)]
        found = [f"{_count(commits, 'commit')} only there"] if commits else []
        found += [f"{_count(len(files), 'file')} not committed"] if files else []
        return (f"the worktree is on the branch {current}, not on {branch}: "
                + " and ".join(found)) if found else ""
    commits = _only_here(worktree, f"{branch}-detached*")
    if not commits:
        return ""
    # One that was kept before goes on, unless it has other work.
    kept, number = f"{branch}-detached", 1
    while branch_exists(worktree, kept) and not is_ancestor(worktree, kept, "HEAD"):
        number += 1
        kept = f"{branch}-detached-{number}"
    git("branch", "-f", kept, "HEAD", cwd=worktree)
    return (f"{_count(commits, 'commit')} on a detached HEAD, not on {branch}; "
            f"kept as the branch {kept}")


def _bigger_than(path, limit) -> bool:
    try:
        return path.stat().st_size > limit
    except OSError:
        return False


def commits(repo_root, base_commit, tip) -> list[dict]:
    """Commits up to ``tip`` (a commit or a branch) since ``base_commit``, newest first."""
    if not (base_commit and has_commit(repo_root, tip)):
        return []
    out = git("log", "--format=%H%x1f%h%x1f%ct%x1f%s", f"{base_commit}..{tip}",
              cwd=repo_root, check=False)
    result = []
    for line in out.splitlines():
        full, short, when, subject = line.split("\x1f", 3)
        result.append({"sha": full, "short": short, "time": int(when), "subject": subject})
    return result


def diff_stat(repo_root, base_commit, tip) -> list[dict]:
    if not (base_commit and has_commit(repo_root, tip)):
        return []
    out = git("diff", "--numstat", base_commit, tip, cwd=repo_root, check=False)
    files = []
    for line in out.splitlines():
        added, removed, name = line.split("\t", 2)
        files.append({
            "file": name,
            "added": None if added == "-" else int(added),
            "removed": None if removed == "-" else int(removed),
        })
    return files


def diff(repo_root, base_commit, tip) -> tuple[str, bool]:
    """What changed up to ``tip``, and whether that was cut because it is too long."""
    if not (base_commit and has_commit(repo_root, tip)):
        return "", False
    out = git("diff", base_commit, tip, cwd=repo_root, check=False)
    if len(out) <= MAX_DIFF_BYTES:
        return out, False
    return out[:out.rfind("\n", 0, MAX_DIFF_BYTES) + 1], True


def remove_worktree(repo_root, path) -> None:
    if Path(path).exists():
        git("worktree", "remove", "--force", str(path), cwd=repo_root, check=False)
    git("worktree", "prune", cwd=repo_root, check=False)


def remove_clean_worktree(repo_root, path) -> None:
    """Remove a worktree without --force, so git refuses when there are changes in it.
    Raises GitError when the folder is not gone. What git ignores goes too."""
    if os.path.lexists(path):
        git("worktree", "remove", str(path), cwd=repo_root)
    if os.path.lexists(path):
        raise GitError(f"{path} could not be removed")
    git("worktree", "prune", cwd=repo_root, check=False)


def only_in_history(worktree, branch) -> int:
    """How many commits are only in the worktree's own history (the reflog of its HEAD),
    which goes with it: on no branch or tag, nor in the history of ``branch``."""
    seen = git("reflog", "show", "--format=%H", "HEAD", "--", cwd=worktree).split()
    kept = git("reflog", "show", "--format=%H", f"refs/heads/{branch}", "--",
               cwd=worktree).split()
    only = sorted(set(seen) - set(kept))
    if not only:
        return 0
    # Through stdin: there can be more of them than a command line takes.
    result = subprocess.run(
        ["git", "rev-list", "--count", "--ignore-missing", "--stdin"], cwd=worktree,
        input="\n".join([*only, "--not", "--branches", "--tags", "--remotes",
                         *sorted(set(kept))]),
        capture_output=True, text=True, errors="replace")
    if result.returncode != 0:
        raise GitError(f"git rev-list: {result.stderr.strip()}")
    return int(result.stdout)


def has_submodules(worktree) -> bool:
    return any(line.startswith("160000 ") for line in
               git("ls-files", "--stage", cwd=worktree).splitlines())


def is_locked(worktree) -> bool:
    """Did somebody lock it with ``git worktree lock``?"""
    return Path(worktree, git("rev-parse", "--git-path", "locked", cwd=worktree)).exists()


def ignored(worktree) -> list[str]:
    """What git ignores in the worktree; a folder that is ignored whole is one entry,
    with a "/" at its end."""
    result = subprocess.run(
        ["git", "ls-files", "--others", "--ignored", "--exclude-standard", "--directory",
         "-z"], cwd=worktree, capture_output=True, text=True, errors="replace")
    if result.returncode != 0:
        raise GitError(f"git ls-files: {result.stderr.strip()}")
    return [name for name in result.stdout.split("\0") if name]


def delete_branch(repo_root, branch) -> None:
    if branch_exists(repo_root, branch):
        git("branch", "-D", branch, cwd=repo_root)


# Files git keeps while a merge, cherry-pick, revert or rebase is unfinished.
OPERATIONS = {
    "MERGE_HEAD": "a merge",
    "CHERRY_PICK_HEAD": "a cherry-pick",
    "REVERT_HEAD": "a revert",
    "rebase-merge": "a rebase",
    "rebase-apply": "a rebase or git am",
}

MERGE_TIMEOUT = 600  # seconds, for the repository's hooks
MERGE_GRACE = 10  # seconds that git and a hook get to end after that


def operation_in_progress(repo_root) -> str | None:
    """What is unfinished in the user's checkout ("a merge", ...), or None."""
    for name, what in OPERATIONS.items():
        path = Path(repo_root, git("rev-parse", "--git-path", name, cwd=repo_root))
        if path.exists():
            return what
    return None


def tracked_changes(repo_root) -> int:
    """How many tracked files have uncommitted changes, staged or not.

    Untracked files do not count: a merge never changes them, and git
    refuses to merge when it would overwrite one.
    """
    out = git("status", "--porcelain", "--untracked-files=no", cwd=repo_root,
              check=False)
    return len([line for line in out.splitlines() if line.strip()])


def merge_into_head(repo_root, branch, message) -> str:
    """Merge ``branch`` into the branch checked out in the user's own checkout.

    Always with a merge commit (``--no-ff``), with the repository's hooks and
    the user's git identity, never a fallback one. The checkout must have no
    tracked changes. When the merge fails for any reason it is undone, and the
    error says so only when the checkout is as it was. Returns the short hash of
    the merge commit.
    """
    if not _has_user_identity(repo_root):
        raise GitError(IDENTITY_HELP)
    head, tip = resolve_commit(repo_root, "HEAD"), resolve_commit(repo_root, branch)
    before = changed_files(repo_root, "--untracked-files=all")
    done, output = _run_in_time(
        ["git", "-c", "user.useConfigOnly=true", "merge", "--no-ff", "--no-edit",
         "-m", message, branch], repo_root)
    if done:
        return git("rev-parse", "--short", "HEAD", cwd=repo_root)
    said = f" Git said:\n{output}" if output else ""
    if operation_in_progress(repo_root) == "a merge":
        git("merge", "--abort", cwd=repo_root, check=False)
    if (resolve_commit(repo_root, "HEAD") != head
            and git("rev-parse", "HEAD^1", "HEAD^2", cwd=repo_root,
                    check=False).split() == [head, tip]):
        short = git("rev-parse", "--short", "HEAD", cwd=repo_root)
        raise GitError(f"{branch} is merged ({short}), but what runs after a merge did "
                       f"not end well.{said}")
    _unstage_merge(repo_root, head, tip)
    changed = [f["path"] for f in changed_files(repo_root, "--untracked-files=all")
               if f not in before]
    if changed or resolve_commit(repo_root, "HEAD") != head:
        names = ", ".join(changed[:SHOWN_FILES]) + (" ..." if len(changed) > SHOWN_FILES
                                                    else "")
        raise GitError(f"The merge failed, and {repo_root} is not as it was before. Look "
                       "at git status there" + (f"; changed: {names}" if names else "")
                       + f".{said}")
    if "auto-detection is disabled" in output:
        raise GitError(IDENTITY_HELP)
    raise GitError(f"The merge failed and was undone; nothing changed.{said}")


def _unstage_merge(repo_root, head, tip) -> None:
    """Take the merge of ``tip`` out of the index and the files again, when git was
    stopped after it staged the merge and before it noted that one is under way. Only
    when just the merge is staged; git refuses it for a file that was edited since."""
    merged = git("merge-tree", "--write-tree", head, tip, cwd=repo_root,
                 check=False).split("\n")[0]
    if merged and git("write-tree", cwd=repo_root, check=False) == merged:
        git("reset", "-q", "--merge", head, cwd=repo_root, check=False)


def _run_in_time(command, cwd) -> tuple[bool, str]:
    """Run ``command`` for up to MERGE_TIMEOUT seconds, then end it and all that it
    started. Returns whether it succeeded, and what it said."""
    # A file and not a pipe: what a hook leaves running would keep a pipe open.
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, start_new_session=True)
        late = ""
        try:
            proc.wait(MERGE_TIMEOUT)
        except subprocess.TimeoutExpired:
            late = f"git merge did not finish in {MERGE_TIMEOUT} seconds."
            _end_group(proc)
        out.seek(0)
        said = out.read().decode(errors="replace").strip()
    return proc.returncode == 0 and not late, "\n".join(filter(None, [late, said]))


def _end_group(proc) -> None:
    """End a process and its group: first by asking, so that git removes its locks."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
        end = time.monotonic() + MERGE_GRACE
        while time.monotonic() < end:
            proc.poll()
            os.killpg(proc.pid, 0)  # is anyone left?
            time.sleep(0.05)
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()
