"""Says when the usage reaches what is kept for the user, in the 5 hours or the week
(design section 8, "Messages on the phone")."""

from __future__ import annotations

from claude_backlog import push, settings

__all__ = ["Reached"]

# Reset times of one window (or week) differ by seconds between readings.
SAME_SECONDS = 1800


class Reached:
    """Compares each new reading of the usage with the one before it. ``conf`` gives the
    settings, ``send`` takes them and a message (push.Pusher.send).

    Only a rise of the usage over the line is told: not a line that I moved, and not what
    was over it already when the service started. Once for each window or week, and again
    when the line was raised since (each day, on automatic) and is reached too."""

    def __init__(self, conf, send):
        self.conf = conf
        self.send = send
        self._last = {}  # (agent, event) -> {"at", "pct", "resets", "told"}

    def note(self, agent, data) -> None:
        """A reading (nightshift's --usage-json), new or known already."""
        data, conf = data or {}, self.conf()
        ceiling = settings.window_ceiling(conf)
        line = ceiling - conf["window_margin"] if ceiling < 100 else 100.0
        self._look(conf, agent, "window", data, "five_hour", line, 100 - ceiling)
        shares = data.get("shares") or {}
        if shares.get("ceiling") is not None:
            line = shares["ceiling"] - conf["week_margin"]
            self._look(conf, agent, "week", data, "weekly", line, 100 - shares["ceiling"])

    def _look(self, conf, agent, event, data, name, line, kept) -> None:
        pct, at, resets = (data.get(f"{name}_{part}") for part in ("pct", "at", "resets"))
        if None in (pct, at, resets):
            return
        last = self._last.get((agent, event))
        if last and at <= last["at"]:
            return
        same = last and abs(resets - last["resets"]) <= SAME_SECONDS
        before = last["pct"] if same else 0.0
        told = last["told"] if same else None
        reached = (last is not None and before < line <= pct
                   and (told is None or line > told))
        self._last[agent, event] = {"at": at, "pct": pct, "resets": resets,
                                    "told": line if reached else told}
        if reached:
            what = "5 hours" if event == "window" else "Week"
            who = "" if agent == "claude" else f" ({agent.capitalize()})"
            keeps = f"{kept:.0f}% is" if kept > 0 else "nothing is"
            self.send(conf, event, f"{what}{who}: {pct:.0f}% used",
                      f"The tasks stop at {line:.0f}%; {keeps} kept for you. "
                      f"It resets at about {push.at_time(resets)}.")
