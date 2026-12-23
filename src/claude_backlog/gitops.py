"""The git side of a task: its repository, branch and worktree."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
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
    "merge_conflicts",
    "changed_names",
    "tracked_files",
    "ensure_worktree",
    "has_identity",
    "identity_env",
    "commit_all",
    "is_scratch",
    "commits",
    "diff_stat",
    "diff",
    "remove_worktree",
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
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace"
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
    branch = git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=folder, check=False)
    return RepoInfo(root=root, subdir=prefix.rstrip("/"), branch=branch)


def is_tracked(path) -> bool:
    """Is this file in git?"""
    path = Path(path)
    return bool(git("ls-files", "--", path.name, cwd=path.parent, check=False))


def is_dirty(folder) -> bool:
    return bool(git("status", "--porcelain", cwd=folder, check=False))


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
    return git("rev-parse", "--verify", f"{ref}^{{commit}}", cwd=repo_root)


def is_ancestor(repo_root, commit, other) -> bool:
    """True when ``commit`` is already part of ``other`` (merged into it)."""
    result = subprocess.run(["git", "merge-base", "--is-ancestor", commit, other],
                            cwd=repo_root, capture_output=True)
    return result.returncode == 0


def branch_tips(repo_root) -> dict[str, str]:
    """Every local branch and the commit it points to."""
    out = git("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads",
              cwd=repo_root, check=False)
    return dict(line.rsplit(" ", 1) for line in out.splitlines() if " " in line)


def merge_conflicts(repo_root, ours, theirs) -> list[str] | None:
    """The files that would conflict when merging two commits; [] when none.

    Merges in memory with ``git merge-tree --write-tree`` (git 2.38 or later),
    so no file is touched. None when it cannot tell (an older git, a bad commit).
    """
    result = subprocess.run(
        ["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", ours, theirs],
        cwd=repo_root, capture_output=True, text=True, errors="replace",
    )
    lines = result.stdout.splitlines()
    if result.returncode == 0:
        return []
    if result.returncode == 1 and lines and len(lines[0]) >= 40 and all(
            c in "0123456789abcdef" for c in lines[0]):
        return [line for line in lines[1:] if line]
    return None


def changed_names(repo_root, base, tip) -> list[str]:
    """The files that differ between two commits."""
    out = git("diff", "--name-only", "--no-renames", base, tip, cwd=repo_root, check=False)
    return [line for line in out.splitlines() if line]


def tracked_files(repo_root, commit) -> list[str]:
    """Every file in ``commit``, relative to the repository root."""
    out = git("ls-tree", "-r", "-z", "--name-only", commit, cwd=repo_root, check=False)
    return [p for p in out.split("\0") if p]


def branch_exists(repo_root, branch) -> bool:
    result = subprocess.run(
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=repo_root,
    )
    return result.returncode == 0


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


def commit_all(folder, message) -> tuple[bool, list[str]]:
    """Commit what was left in the worktree, except new scratch and big files.

    Returns whether a commit was made, and the new files left out of it.
    """
    if not is_dirty(folder):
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
    git(*args, "commit", "--no-verify", "-q", "-m", message, cwd=folder)
    return True, left


def _bigger_than(path, limit) -> bool:
    try:
        return path.stat().st_size > limit
    except OSError:
        return False


def commits(repo_root, base_commit, branch) -> list[dict]:
    """Commits on ``branch`` since ``base_commit``, newest first."""
    if not (base_commit and branch_exists(repo_root, branch)):
        return []
    out = git("log", "--format=%H%x1f%h%x1f%ct%x1f%s", f"{base_commit}..{branch}",
              cwd=repo_root, check=False)
    result = []
    for line in out.splitlines():
        full, short, when, subject = line.split("\x1f", 3)
        result.append({"sha": full, "short": short, "time": int(when), "subject": subject})
    return result


def diff_stat(repo_root, base_commit, branch) -> list[dict]:
    if not (base_commit and branch_exists(repo_root, branch)):
        return []
    out = git("diff", "--numstat", base_commit, branch, cwd=repo_root, check=False)
    files = []
    for line in out.splitlines():
        added, removed, name = line.split("\t", 2)
        files.append({
            "file": name,
            "added": None if added == "-" else int(added),
            "removed": None if removed == "-" else int(removed),
        })
    return files


def diff(repo_root, base_commit, branch) -> str:
    if not (base_commit and branch_exists(repo_root, branch)):
        return ""
    out = git("diff", base_commit, branch, cwd=repo_root, check=False)
    if len(out) > MAX_DIFF_BYTES:
        out = out[:MAX_DIFF_BYTES] + "\n\n[diff truncated]\n"
    return out


def remove_worktree(repo_root, path) -> None:
    if Path(path).exists():
        git("worktree", "remove", "--force", str(path), cwd=repo_root, check=False)
    git("worktree", "prune", cwd=repo_root, check=False)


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
    the user's git identity, never a fallback one. When the merge fails for
    any reason it is aborted, so the checkout is left as it was. Returns the
    short hash of the merge commit.
    """
    if not _has_user_identity(repo_root):
        raise GitError(IDENTITY_HELP)
    try:
        result = subprocess.run(
            ["git", "-c", "user.useConfigOnly=true", "merge", "--no-ff", "--no-edit",
             "-m", message, branch],
            cwd=repo_root, capture_output=True, text=True, errors="replace",
            stdin=subprocess.DEVNULL, timeout=MERGE_TIMEOUT,
        )
        failed = result.returncode != 0
        output = "\n".join(s for s in (result.stdout.strip(), result.stderr.strip()) if s)
    except subprocess.TimeoutExpired:
        failed, output = True, f"git merge did not finish in {MERGE_TIMEOUT} seconds."
    if failed:
        if operation_in_progress(repo_root) == "a merge":
            git("merge", "--abort", cwd=repo_root, check=False)
        if "auto-detection is disabled" in output:
            raise GitError(IDENTITY_HELP)
        raise GitError("The merge failed and was undone; nothing changed."
                       + (f" Git said:\n{output}" if output else ""))
    return git("rev-parse", "--short", "HEAD", cwd=repo_root)
