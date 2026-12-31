"""Who spent what: the weekly pool split between runs that share it.

Several nightshift processes can run at the same time. They all draw on the
same 5-hour window and the same weekly pool, and the usage figures only ever
say how much the account as a whole has spent. To give each run its own
budget (``--spend``), every run with a ``--run-id`` keeps these numbers in a
shared ledger file:

- its *weight*: the tokens it has used, priced per model in approximate
  US dollars (replaced by the exact cost, from Claude's own count, when a
  session ends; see :meth:`Ledger.begin`), and
- its *spent* share of the weekly pool, in weekly percent, and the part of
  it spent since the last weekly reset (*week_spent*), and
- its *window_spent* share of the current 5-hour window, in percent of the
  window, split the same way and counted from 0 after every reset, with
  *window_total*, the same added up over all the windows it worked in, and
- the *model* its sessions reported, and
- the 5-hour *windows* it counted against ``-w``, with the state of the one
  it is in (:mod:`claude_nightshift.windows`).

Runs can share a *key* (``--task-key``): the runs of one task, whose
``--task-budget`` counts what all of them spent this week and whose
``--window-budget`` what they spent in this 5-hour window.

Whenever a run sees the weekly figure rise, the rise is split between the
runs by how much weight each gained since the last split. When no run
gained any weight, the rise goes in equal parts to the runs that are in a
session; with none in a session it is nobody's (the user's own use).

The ledger also keeps the 5-hour readings of the last 20 minutes and since
when sessions have been going on, for the rate at which the window fills
(:mod:`claude_nightshift.extra`).

All of this is an estimate: usage readings come in whole percent, and use
outside nightshift during a session is charged to the runs in it.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import threading
import time

try:
    import fcntl
except ImportError:  # pragma: no cover - not on POSIX
    fcntl = None

from claude_nightshift.extra import RATE_SECONDS
from claude_nightshift.logsetup import get_logger

__all__ = [
    "LEDGER_PATH_ENV",
    "Ledger",
    "ledger_path",
    "message_cost",
    "read_runs",
    "week_summary",
]

logger = get_logger(__name__)

DEFAULT_LEDGER_PATH = "~/.claude/nightshift-ledger.json"
LEDGER_PATH_ENV = "NIGHTSHIFT_LEDGER_PATH"

# Finished runs stay in the ledger this long, so a wrapper can still read
# what they spent.
KEEP_FINISHED_SECONDS = 7 * 24 * 3600

# A figure that is lower than the last one, in a week or window that is still open,
# by at most this is two sources disagreeing and is ignored. A larger drop is a reset
# before its time (Claude lets a user reset the usage; the reset time stays), or a
# wrong figure.
RESET_DROP = 5.0
# So a larger drop counts only when two requests for the usage in a row give it, at
# least this many seconds apart. Until then the higher figure holds: a task that
# waits a little longer does less harm than one that spends the user's week.
CONFIRM_SECONDS = 300

# Reset times of one window differ by seconds between sources; the resets of
# two windows are hours apart.
SAME_WINDOW_SECONDS = 1800
SAME_WEEK_SECONDS = 3600

# From one session to the next within this long the runs count as working on.
BREAK_SECONDS = 120

# Weight is written to the ledger at most this often while tokens stream in.
FLUSH_SECONDS = 20

# US dollars per million tokens: input, cache write for 5 minutes, cache write
# for 1 hour, cache read, output. From
# https://platform.claude.com/docs/en/about-claude/pricing. The first version of a
# family is the newest: it also prices the bare name and versions not listed.
MODEL_PRICES = {
    "opus": {
        "5.6": (4.0, 5.0, 8.0, 0.20, 20.0),
        "5.5": (4.0, 5.0, 8.0, 0.20, 20.0),
        "5": (5.0, 6.25, 10.0, 0.50, 25.0),
        "4.8": (5.0, 6.25, 10.0, 0.50, 25.0),
        "4.7": (5.0, 6.25, 10.0, 0.50, 25.0),
        "4.6": (5.0, 6.25, 10.0, 0.50, 25.0),
        "4.5": (5.0, 6.25, 10.0, 0.50, 25.0),
    },
    "sonnet": {
        "5.6": (2.0, 2.50, 4.0, 0.10, 10.0),
        "5.5": (2.0, 2.50, 4.0, 0.10, 10.0),
        "5": (2.0, 2.50, 4.0, 0.20, 10.0),
        "4.6": (3.0, 3.75, 6.0, 0.30, 15.0),
        "4.5": (3.0, 3.75, 6.0, 0.30, 15.0),
    },
    "haiku": {
        "5.5": (0.10, 0.125, 0.20, 0.01, 0.50),
        "4.5": (1.0, 1.25, 2.0, 0.10, 5.0),
    },
    "fable": {
        "5.2": (8.0, 10.0, 16.0, 0.20, 40.0),
        "5.1": (10.0, 12.50, 20.0, 0.25, 50.0),
        "5": (10.0, 12.50, 20.0, 1.0, 50.0),
    },
}
# Prices of a request whose whole prompt (cached or not) has more tokens than this.
LONG_PROMPT_PRICES = {
    ("haiku", "5.5"): (100_000, (0.50, 0.625, 1.0, 0.05, 2.50)),
}
# Codex names no model. Its weight only compares Codex runs with each other, so this
# must stay as it is, or new runs no longer compare with recorded ones.
CODEX_PRICES = (3.0, 3.75, 6.0, 0.30, 15.0)
DEFAULT_FAMILY = "sonnet"  # for a name of no known family

# "claude-opus-5-6", "claude-haiku-4-5-20251001", "opus": the family and, if it is
# there, the version, but not the date.
_MODEL_RE = re.compile("(" + "|".join(MODEL_PRICES) + ")"
                       r"(?:-(\d{1,2})(?:[-.](\d{1,2}))?(?!\d))?")


def ledger_path(agent=None) -> str:
    """Where the shared ledger of ``agent``'s pool lives (default: the current
    agent's; ``$NIGHTSHIFT_LEDGER_PATH`` overrides Claude's, and the others
    are named after it, e.g. ``nightshift-ledger-codex.json``)."""
    from claude_nightshift.agents import pool_path

    base = os.path.expanduser(os.environ.get(LEDGER_PATH_ENV) or DEFAULT_LEDGER_PATH)
    return pool_path(base, agent)


def _prices(model, prompt_tokens) -> tuple:
    """The prices of ``model`` for a request with ``prompt_tokens`` in all."""
    name = (model or "").lower()
    if name == "codex":
        return CODEX_PRICES
    found = _MODEL_RE.search(name)
    family = found[1] if found else DEFAULT_FAMILY
    version = ".".join(filter(None, found.groups()[1:])) if found else ""
    versions = MODEL_PRICES[family]
    if version not in versions:
        version = next(iter(versions))
    limit, long_prices = LONG_PROMPT_PRICES.get((family, version), (None, None))
    if limit is not None and prompt_tokens > limit:
        return long_prices
    return versions[version]


def message_cost(model, usage) -> float:
    """Approximate cost in US dollars of one assistant message's ``usage``."""
    usage = usage if isinstance(usage, dict) else {}
    split = usage.get("cache_creation")
    split = split if isinstance(split, dict) else {}

    def tokens(key, source=usage):
        try:
            return float(source.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    fresh, read = tokens("input_tokens"), tokens("cache_read_input_tokens")
    hour = tokens("ephemeral_1h_input_tokens", split)
    # What the split does not name, or all without a split, was for 5 minutes.
    minutes = max(tokens("ephemeral_5m_input_tokens", split),
                  tokens("cache_creation_input_tokens") - hour)
    counts = (fresh, minutes, hour, read, tokens("output_tokens"))
    prices = _prices(model, fresh + minutes + hour + read)
    return sum(n * price for n, price in zip(counts, prices, strict=True)) / 1e6


def _saved_cost(session_id) -> float | None:
    """The agent's own count of what the conversation has cost, or None."""
    from claude_nightshift import agents

    return agents.current().saved_cost(session_id)


def _pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except (OSError, TypeError, ValueError):
        return False
    return True


@contextlib.contextmanager
def _locked(path):
    """Hold an exclusive lock on the ledger, across processes."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".lock", "a") as lock:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(lock, fcntl.LOCK_UN)


def _load(path) -> dict:
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {"runs": {}, "last": None}
    if not isinstance(data, dict) or not isinstance(data.get("runs"), dict):
        return {"runs": {}, "last": None}
    data.setdefault("last", None)
    return data


def _save(path, data) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _split_rise(data, attributed) -> dict:
    """How a rise in usage is split between the runs: ``{run_id: share}``, by
    the weight each gained since the last split (kept in the run's field
    ``attributed``, which this brings up to date)."""
    runs = data["runs"]
    gains = {rid: max(0.0, r.get("weight", 0.0) - r.get(attributed, 0.0))
             for rid, r in runs.items() if not r.get("finished")}
    total = sum(gains.values())
    if total > 0:
        shares = {rid: gain / total for rid, gain in gains.items() if gain > 0}
    else:
        active = [rid for rid, r in runs.items()
                  if r.get("active") and not r.get("finished") and _pid_alive(r.get("pid"))]
        shares = {rid: 1.0 / len(active) for rid in active}
    for rid in gains:
        runs[rid][attributed] = runs[rid].get("weight", 0.0)
    return shares


def _start_over(data, spent, attributed) -> None:
    """A new week or window: every run's ``spent`` counts from 0 again."""
    for run in data["runs"].values():
        run[attributed] = run.get("weight", 0.0)
        run[spent] = 0.0


def _keep_reading(data, pct, now, new_window) -> None:
    """Add to the 5-hour readings of the current window: those of the last 20
    minutes and the one before them. Of equal ones in a row the first and the
    last are enough."""
    kept = [] if new_window else data.get("window_readings") or []
    if len(kept) > 1 and kept[-2][1] == kept[-1][1] == pct:
        kept.pop()
    kept.append([now, pct])
    start = now - RATE_SECONDS
    while len(kept) > 1 and kept[1][0] <= start:
        kept.pop(0)
    data["window_readings"] = kept


def _others_working(data, run_id) -> bool:
    return any(r.get("active") and not r.get("finished") and _pid_alive(r.get("pid"))
               for rid, r in data["runs"].items() if rid != run_id)


def _session_begins(data, run_id, now) -> None:
    """Note since when sessions have been going on, of any run."""
    if _others_working(data, run_id):
        return
    ended = data.pop("idle_since", None)
    if ended is None or now - ended > BREAK_SECONDS:
        data["busy_since"] = now


def _session_ends(data, run_id, now) -> None:
    if not _others_working(data, run_id):
        data["idle_since"] = now


def _drop_confirmed(data, name, pct, last_pct, now, source) -> float | None:
    """``pct`` of the open window ``name`` came after ``last_pct``. The figure
    that holds from now on when it is a reset before its time, else None: see
    ``CONFIRM_SECONDS``. Claude's own stream can lag, so it neither begins nor
    confirms a drop."""
    drops = data.setdefault("drops", {})
    if last_pct - pct <= RESET_DROP:
        drops.pop(name, None)  # the higher figure is still said: no reset
        return None
    if source == "stream":
        return None
    seen = drops.get(name)
    if not seen or seen["at"] > now:
        drops[name] = {"at": now, "pct": pct}
        return None
    seen["pct"] = max(seen["pct"], pct)
    if now - seen["at"] < CONFIRM_SECONDS:
        return None
    del drops[name]
    data["last"]["early_reset_at"] = now
    logger.info(f"[ledger] the {name} usage fell from {last_pct:.0f}% to "
                f"{seen['pct']:.0f}% before its reset time: counting from there")
    return seen["pct"]


def _attribute_window(data, five, resets, now, source=None) -> None:
    """Take a 5-hour figure into account: keep it with the last reading and
    split its rise between the runs (``--window-budget``).

    Within one window the highest reading counts, as Claude's stream can lag
    behind a reading that was asked for, until a reset before its time is confirmed.
    A reading of a window that is already over says nothing about the current one and
    is left out.
    """
    last = data.get("last")
    if five is None or not last or (resets and resets <= now):
        return
    old, old_resets = last.get("five_hour_pct"), last.get("five_hour_resets")
    if old is None or (old_resets and old_resets <= now):
        new_window = True
    elif old_resets and resets:
        new_window = abs(resets - old_resets) > SAME_WINDOW_SECONDS
    else:
        new_window = False  # as far as is known the old window is still open
    if not new_window:
        lower = _drop_confirmed(data, "5-hour", five, old, now, source)
        if lower is not None:
            new_window, five, resets = True, lower, resets or old_resets
    else:
        data.get("drops", {}).pop("5-hour", None)
    last["five_hour_at"] = now
    _keep_reading(data, five if new_window else max(old, five), now, new_window)
    if new_window:
        last["five_hour_pct"], last["five_hour_resets"] = five, resets
        _start_over(data, "window_spent", "window_attributed_weight")
        return
    last["five_hour_resets"] = resets or old_resets
    if five <= old:
        return
    last["five_hour_pct"] = five
    for rid, part in _split_rise(data, "window_attributed_weight").items():
        run = data["runs"][rid]
        run["window_spent"] = run.get("window_spent", 0.0) + (five - old) * part
        if "window_total" in run:  # not in a run from before it was kept
            run["window_total"] += (five - old) * part


def _attribute(data, pct, resets, now, five=None, five_resets=None, run_id=None,
               source=None) -> None:
    """Split the rise in usage since the last reading between the runs."""
    last = data.get("last")
    old_resets = (last or {}).get("weekly_resets")
    if not last or (not resets and old_resets and old_resets <= now):
        new_week = True
    else:
        new_week = bool(resets and old_resets
                        and abs(resets - old_resets) > SAME_WEEK_SECONDS)
    if new_week:
        data.get("drops", {}).pop("weekly", None)
    else:
        lower = _drop_confirmed(data, "weekly", pct, last["weekly_pct"], now, source)
        if lower is not None:
            new_week, pct, resets = True, lower, resets or old_resets
    delta = 0.0 if new_week else pct - last["weekly_pct"]
    reading = dict(last or {})  # keeps the 5-hour figure
    # Within one week the higher figure counts.
    reading.update(at=now, run=run_id, weekly_pct=pct if new_week or delta > 0
                   else last["weekly_pct"],
                   weekly_resets=resets or (None if new_week else last["weekly_resets"]))
    if source != "stream":  # Claude's own stream comes for free
        reading["asked_at"] = now
    data["last"] = reading
    _attribute_window(data, five, five_resets, now, source)
    if new_week:
        _start_over(data, "week_spent", "attributed_weight")
        return
    if delta <= 0:
        return
    for rid, part in _split_rise(data, "attributed_weight").items():
        run = data["runs"][rid]
        run["spent"] = run.get("spent", 0.0) + delta * part
        run["week_spent"] = run.get("week_spent", 0.0) + delta * part


def _window_open(data, now) -> bool:
    """Is the 5-hour window of the last reading still the current one?"""
    resets = (data.get("last") or {}).get("five_hour_resets")
    return not resets or resets > now


def _prune(data, now) -> None:
    for rid, run in list(data["runs"].items()):
        done = run.get("finished") or not _pid_alive(run.get("pid"))
        if done and now - run.get("updated", 0) > KEEP_FINISHED_SECONDS:
            del data["runs"][rid]


def week_summary(data, now=None) -> dict:
    """What the runs spent this week: in all, per key, and past the keys'
    own budgets.

    ``{"tasks": pct, "overspent": pct, "keys": {key: {"spent", "window_spent",
    "budget"}}}``; a key's budget is the one its most recently updated run
    gave, ``window_spent`` what it spent of the current 5-hour window.
    """
    keys = {}
    window_open = _window_open(data, time.time() if now is None else now)
    for rid, run in sorted(data["runs"].items(), key=lambda kv: kv[1].get("updated", 0)):
        key = run.get("key") or rid
        entry = keys.setdefault(key, {"spent": 0.0, "window_spent": 0.0, "budget": None})
        entry["spent"] += run.get("week_spent", 0.0)
        if window_open:
            entry["window_spent"] += run.get("window_spent", 0.0)
        if "budget" in run:
            entry["budget"] = run.get("budget")
    tasks = sum(k["spent"] for k in keys.values())
    overspent = sum(max(0.0, k["spent"] - k["budget"])
                    for k in keys.values() if k["budget"] is not None)
    return {"tasks": tasks, "overspent": overspent, "keys": keys}


def read_runs(path=None, agent=None) -> dict:
    """The runs in the ledger: ``{run_id: {spent, week_spent, window_spent,
    window_total, weight, model, windows, cap, key, budget, window_budget,
    use_leftover, retry_at, active, finished, agent}}``; ``windows`` are the
    5-hour windows the run counted and ``window_total`` the percent it spent
    in all of them (None for a run from before they were recorded), ``model``
    is what its sessions reported, or None.

    Without ``path`` or ``agent``: the runs of every agent's pool together;
    ``agent`` says which pool a run's figures belong to (runs from before
    there were several pools are Claude's).
    """
    if path is None and agent is None:
        from claude_nightshift.agents import AGENTS

        out = {}
        for name in AGENTS:
            for rid, run in read_runs(agent=name).items():
                out.setdefault(rid, run)
        return out
    data = _load(path or ledger_path(agent))
    window_open = _window_open(data, time.time())
    out = {}
    for rid, run in data["runs"].items():
        alive = not run.get("finished") and _pid_alive(run.get("pid"))
        out[rid] = {
            "spent": round(run.get("spent", 0.0), 2),
            "week_spent": round(run.get("week_spent", 0.0), 2),
            "window_spent": (round(run.get("window_spent", 0.0), 2) if window_open
                             else 0.0),
            "window_total": (None if run.get("window_total") is None
                             else round(run["window_total"], 2)),
            "weight": round(run.get("weight", 0.0), 4),
            "model": run.get("model"),
            "windows": run.get("windows"),
            "cap": run.get("cap"),
            "key": run.get("key") or rid,
            "budget": run.get("budget"),
            "window_budget": run.get("window_budget"),
            "use_leftover": bool(run.get("use_leftover")),
            "retry_at": run.get("retry_at"),
            "active": bool(run.get("active")) and alive,
            "finished": not alive,
            "agent": agent or "claude",
        }
    return out


def _within(then, now, seconds) -> bool:
    """Was ``then`` less than ``seconds`` ago? A time that is still to come was
    noted while the clock was wrong and says nothing."""
    return then is not None and 0 <= now - then < seconds


def reading_as_usage(last, now, max_age, with_window=False):
    """A ledger's last reading as a Usage, or None when it is older than
    ``max_age`` seconds, from a time that is still to come, or about a week or window that is over.
    ``with_window``: it must have a 5-hour figure as well."""
    from claude_nightshift.usage import Usage

    if not last or not 0 <= now - last["at"] <= max_age:
        return None
    five_at = last.get("five_hour_at")
    five = last.get("five_hour_pct")
    if five is not None and not 0 <= now - five_at <= max_age:
        five = None
    for resets in (last.get("weekly_resets"), five is not None
                   and last.get("five_hour_resets")):
        if resets and resets <= now:
            return None
    if with_window and five is None:
        return None
    return Usage(weekly_pct=last["weekly_pct"], weekly_resets=last.get("weekly_resets"),
                 five_hour_pct=five,
                 five_hour_resets=last.get("five_hour_resets") if five is not None else None,
                 source="ledger",
                 observed_at=time.time() - max(0.0, now - min(last["at"],
                                                              five_at or last["at"])))


class Ledger:
    """This run's entry in the shared ledger. With ``entry=False`` nothing is
    kept about it: it only reads, asks and records readings for the runs."""

    def __init__(self, run_id, path=None, clock=time.time, key=None, entry=True):
        self.run_id = run_id
        self.entry = entry
        self.key = key or run_id
        self.budget = None  # the key's weekly budget, in weekly percent
        self.window_budget = None  # its 5-hour budget, in percent of the window
        self.use_leftover = False
        self.retry_at = None
        # The 5-hour windows this run counted, and what the task's next run
        # needs to go on with the count (windows.WindowCount).
        self.windows = 0
        self.window_state = None
        self.path = path or ledger_path()
        self.clock = clock
        self._lock = threading.Lock()
        self._base = 0.0  # weight of the sessions that have ended
        self._messages = {}  # message id -> cost, for the session running now
        # Of the session running now: its id, whether it continues an earlier one,
        # and Claude's count of the cost when it began (None: not known) and last.
        self._session_id = None
        self._resumed = False
        self._cost_before = 0.0
        self._cost_now = None
        self._costs = {}  # session id -> Claude's count, when nothing came after it
        self._flushed_at = 0.0
        self.cap = None
        self.model = None  # what the sessions reported
        self.spent = 0.0

    @property
    def weight(self) -> float:
        return self._base + sum(self._messages.values())

    def _update(self, change) -> None:
        """Apply ``change(data, run)`` to this run's entry under the file lock."""
        with self._lock, _locked(self.path):
            data = _load(self.path)
            now = self.clock()
            if not self.entry:
                change(data, {})
                _prune(data, now)
                _save(self.path, data)
                return
            run = data["runs"].setdefault(self.run_id, {"spent": 0.0, "weight": 0.0,
                                                        "window_total": 0.0,
                                                        "attributed_weight": 0.0,
                                                        "window_attributed_weight": 0.0})
            run["pid"] = os.getpid()
            run["updated"] = now
            run["weight"] = self.weight
            run["cap"] = self.cap
            run["key"] = self.key
            run["budget"] = self.budget
            run["window_budget"] = self.window_budget
            run["use_leftover"] = self.use_leftover
            run["retry_at"] = self.retry_at
            run["model"] = self.model or run.get("model")
            run["windows"] = self.windows
            run["window_state"] = self.window_state
            change(data, run)
            _prune(data, now)
            _save(self.path, data)
            self.spent = run.get("spent", 0.0)

    def _safe_update(self, change) -> None:
        try:
            self._update(change)
        except OSError as exc:
            logger.warning(f"[ledger] could not update {self.path}: {exc}")

    def start(self, cap=None) -> None:
        """Register the run. ``cap`` is its spend budget in weekly percent."""
        self.cap = cap

        def change(data, run):
            run.pop("finished", None)
            run["active"] = False

        self._safe_update(change)

    def set_cap(self, cap) -> None:
        self.cap = cap
        self._safe_update(lambda data, run: None)

    def set_task(self, budget, use_leftover, window_budget=None) -> None:
        """Record the key's budgets and whether it may use the user's
        released share, for the other runs' sums."""
        self.budget = budget
        self.window_budget = window_budget
        self.use_leftover = bool(use_leftover)
        self._safe_update(lambda data, run: None)

    def set_retry_at(self, when) -> None:
        """When this run's task may try again (its budget is spent)."""
        self.retry_at = when
        self._safe_update(lambda data, run: None)

    def set_windows(self, counted, state) -> None:
        """Record the 5-hour windows this run counted and the state of the
        unfinished one."""
        self.windows = counted
        self.window_state = state
        self._safe_update(lambda data, run: None)

    def last_windows(self):
        """The ``window_state`` that the key's last run left, or None."""
        runs = [run for rid, run in _load(self.path)["runs"].items()
                if rid != self.run_id and (run.get("key") or rid) == self.key]
        if not runs:
            return None
        return max(runs, key=lambda run: run.get("updated", 0)).get("window_state")

    def week(self) -> dict:
        """:func:`week_summary` of the ledger as it is now."""
        return week_summary(_load(self.path), self.clock())

    def session(self, active, resumed=False) -> None:
        """Mark the start or the end of a Claude session. ``resumed``: it
        continues an earlier one, so Claude's count of its cost goes on too."""
        if active:
            self._session_id = None
            self._resumed = resumed
            self._cost_before = None if resumed else 0.0
            self._cost_now = None
        else:
            self._session_over()

        def change(data, run):
            if active and not run.get("active"):
                _session_begins(data, self.run_id, self.clock())
            elif run.get("active") and not active:
                _session_ends(data, self.run_id, self.clock())
            run["active"] = active

        self._safe_update(change)

    def begin(self, session_id) -> None:
        """The id of the session that is starting; repeats are ignored.

        Claude restores the cost of a conversation when it is resumed, so
        ``total_cost_usd`` covers all of it since its first start, also what
        earlier runs used. Only the difference to the count from before this
        session is this run's: the one Claude saved in the conversation, else
        the one this run saw last. With neither, the estimates stay.
        """
        if not session_id or self._session_id:
            return
        self._session_id = session_id
        seen = self._costs.pop(session_id, None)
        saved = _saved_cost(session_id)
        if saved is not None:
            self._cost_before = saved
        elif self._resumed:
            self._cost_before = seen

    def _session_over(self) -> None:
        """Add the session to the weight, with its exact cost when Claude saved it:
        a session that was stopped sends no result, but saves its count."""
        if self._session_id:
            saved = _saved_cost(self._session_id)
            if saved is not None and saved > (self._cost_now or self._cost_before or 0.0):
                self._count(saved)
        self._base += sum(self._messages.values())
        self._messages = {}
        self._session_id = None

    def _count(self, cost) -> None:
        """Claude's count of the conversation's cost is now ``cost``: what it rose
        by in this session replaces the estimates."""
        self._cost_now = cost
        if self._session_id:
            self._costs[self._session_id] = cost
        if self._cost_before is None:
            # The estimates stay for what came so far; from here on it is exact.
            self._base += sum(self._messages.values())
            self._cost_before = cost
        if cost >= self._cost_before:
            self._messages = {"result": cost - self._cost_before}

    def set_model(self, model) -> None:
        """The model a session says it runs on; written with the next update."""
        if isinstance(model, str) and model:
            self.model = model

    def message(self, message) -> None:
        """Count one stream-json assistant message (repeats of an id replace it)."""
        usage = message.get("usage")
        if not usage:
            return
        key = message.get("id") or f"anon-{len(self._messages)}"
        cost = message_cost(message.get("model"), usage)
        self._messages[key] = max(cost, self._messages.get(key, 0.0))
        self._costs.pop(self._session_id, None)  # no longer all of its cost
        if self.clock() - self._flushed_at >= FLUSH_SECONDS:
            self._flushed_at = self.clock()
            self._safe_update(lambda data, run: None)

    def result(self, result) -> None:
        """A session's result: its exact cost replaces the estimates. There can be
        several in one session, also one at its start with only the restored cost."""
        try:
            cost = float(result.get("total_cost_usd"))
        except (TypeError, ValueError):
            return
        if cost > 0:
            self.begin(result.get("session_id"))
            self._count(cost)

    def observe(self, usage) -> float:
        """Take a usage reading into account. Returns this run's spend so far."""
        if usage is None:
            return self.spent
        source = getattr(usage, "source", None)
        if source == "ledger":  # it is in there, and no newer for being read again
            return self.refresh()
        five = getattr(usage, "five_hour_pct", None)
        five_resets = getattr(usage, "five_hour_resets", None)
        if usage.weekly_pct is None:
            if five is not None:
                self._safe_update(lambda data, run: _attribute_window(
                    data, five, five_resets, self.clock(), source))
            return self.spent
        self._safe_update(lambda data, run: _attribute(
            data, usage.weekly_pct, usage.weekly_resets, self.clock(),
            five, five_resets, self.run_id, source))
        return self.spent

    def refresh(self) -> float:
        """Re-read this run's spend, which other runs' readings may have changed."""
        run = _load(self.path)["runs"].get(self.run_id) or {}
        self.spent = run.get("spent", self.spent)
        return self.spent

    def last_reading(self):
        """The last usage reading any run recorded: ``{weekly_pct,
        weekly_resets, at}`` and, when it had one, ``five_hour_pct,
        five_hour_resets, five_hour_at``; or None."""
        return _load(self.path).get("last")

    def drop_wait(self) -> float | None:
        """The seconds until a much lower weekly figure, which a request for
        the usage gave once, can be confirmed (``CONFIRM_SECONDS``); None
        without one."""
        seen = (_load(self.path).get("drops") or {}).get("weekly")
        if not seen:
            return None
        return min(CONFIRM_SECONDS, max(0.0, seen["at"] + CONFIRM_SECONDS - self.clock()))

    def window_readings(self) -> tuple:
        """The 5-hour readings of the last 20 minutes in the current window,
        ``[[at, percent], ...]``, and since when sessions have been going on
        (or None)."""
        data = _load(self.path)
        return data.get("window_readings") or [], data.get("busy_since")

    def claim_request(self, interval) -> bool:
        """May this run ask for the usage now? Only one run does per
        ``interval`` seconds, and only when none got an answer since: Claude
        Code answers from its saved figures for about a minute, and each request
        for Codex starts an app-server. A reading from Claude's stream alone
        does not do, as it can lag."""
        claimed = False

        def change(data, run):
            nonlocal claimed
            now = self.clock()
            last = data.get("last") or {}
            if (_within(last.get("at"), now, interval)
                    and _within(last.get("asked_at"), now, interval)):
                return
            if _within(data.get("claimed_at"), now, interval):
                return
            data["claimed_at"] = now
            claimed = True

        self._safe_update(change)
        return claimed

    def recent_reading(self, max_age, with_window=False):
        """The last reading as a Usage when *another* run got it less than
        ``max_age`` seconds ago and its windows are still open, else None:
        runs that start together then ask only once."""
        last = self.last_reading()
        now = self.clock()
        if not last or last.get("run") in (None, self.run_id):
            return None
        return reading_as_usage(last, now, max_age, with_window)

    def finish(self) -> None:
        def change(data, run):
            if run.get("active"):
                _session_ends(data, self.run_id, self.clock())
            run["active"] = False
            run["finished"] = True

        self._safe_update(change)
