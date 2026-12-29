"""Away detection: is the screensaver on, and for how long?

"Away" means the screensaver has been on for a set number of minutes. Each
desktop exposes that differently, so there is one small detector per desktop.
Adding a desktop means adding a detector to :data:`DETECTORS`.
"""

from __future__ import annotations

import getpass
import logging
import re
import shutil
import subprocess
import threading
import time

from claude_backlog import db, settings, tasks
from claude_backlog.usage import ask_usage

__all__ = [
    "Detector",
    "ScreenSaverDetector",
    "CountingDetector",
    "FreedesktopDetector",
    "LogindDetector",
    "DETECTORS",
    "find_detector",
    "Watcher",
]

logger = logging.getLogger(__name__)

POLL_SECONDS = 30
# After the weekly reset the queue starts this much later: the reset times that are
# read differ by seconds.
AFTER_RESET_SECONDS = 120
# How often the time of the reset is asked for when there is no answer.
RESET_TRIES = 5


def _run(cmd, timeout=5) -> str | None:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


class Detector:
    name = "none"

    def away_seconds(self) -> int | None:
        """Seconds the screensaver has been on: 0 when off, None when unknown."""
        raise NotImplementedError


class ScreenSaverDetector(Detector):
    """A screensaver with a ``GetActiveTime`` method on the session D-Bus."""

    def __init__(self, name, dest, path, interface):
        self.name = name
        self.dest = dest
        self.path = path
        self.interface = interface

    def away_seconds(self):
        if not shutil.which("gdbus"):
            return None
        out = _run(["gdbus", "call", "--session", "--dest", self.dest,
                    "--object-path", self.path,
                    "--method", f"{self.interface}.GetActiveTime"])
        if out is None:
            return None
        # gdbus prints "(uint32 754,)"; the value is the last number.
        numbers = re.findall(r"\d+", out)
        return int(numbers[-1]) if numbers else None


class CountingDetector(Detector):
    """For a desktop that says whether I am away, but not since when: away is
    counted from the first poll that saw it."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.since = None

    def _is_away(self) -> bool | None:
        """None when unknown."""
        raise NotImplementedError

    def away_seconds(self):
        away = self._is_away()
        if away is None:
            return None
        if not away:
            self.since = None
            return 0
        if self.since is None:
            self.since = self.clock()
        return int(self.clock() - self.since)


class FreedesktopDetector(CountingDetector):
    """KDE Plasma, Xfce and others. Their ``GetActiveTime`` is no use: KDE answers
    in milliseconds, others in seconds, and nothing in the answer tells which."""

    name = "freedesktop screensaver"

    def _is_away(self):
        if not shutil.which("gdbus"):
            return None
        out = _run(["gdbus", "call", "--session",
                    "--dest", "org.freedesktop.ScreenSaver",
                    "--object-path", "/org/freedesktop/ScreenSaver",
                    "--method", "org.freedesktop.ScreenSaver.GetActive"])
        # gdbus prints "(true,)" or "(false,)".
        return {"(true,)": True, "(false,)": False}.get(out)


class LogindDetector(CountingDetector):
    """logind's hints, which some desktops set with their lock or idle state."""

    name = "logind"

    def _session(self):
        return _run(["loginctl", "show-user", getpass.getuser(), "-p", "Display",
                     "--value"])

    def _is_away(self):
        if not shutil.which("loginctl"):
            return None
        session = self._session()
        if not session:
            return None
        out = _run(["loginctl", "show-session", session, "-p", "LockedHint",
                    "-p", "IdleHint", "--value"])
        return None if out is None else "yes" in out.split()


DETECTORS = [
    ScreenSaverDetector("Cinnamon screensaver", "org.cinnamon.ScreenSaver",
                        "/org/cinnamon/ScreenSaver", "org.cinnamon.ScreenSaver"),
    ScreenSaverDetector("GNOME screensaver", "org.gnome.ScreenSaver",
                        "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver"),
    FreedesktopDetector(),
    LogindDetector(),
]


def find_detector(candidates=None) -> Detector | None:
    """The first detector that gives an answer on this desktop."""
    for detector in candidates if candidates is not None else DETECTORS:
        if detector.away_seconds() is not None:
            return detector
    return None


class Watcher:
    """Starts the runner when I am away and stops it when I am back."""

    def __init__(self, runner, db_path=None, detector=None, find=find_detector,
                 on_change=None, ask=ask_usage, now=time.time):
        self.runner = runner
        self.ask = ask
        self.now = now
        self.db_path = db_path
        self.detector = detector
        self.find = find
        self.on_change = on_change or (lambda: None)
        self.away = None  # last reading, seconds
        self.read_at = None
        self.came_back_at = None  # when the screensaver last went off
        self.started_this_time = False
        self._reset = None  # of the last stop: {"stop", "tries", "at"}
        self._stop = threading.Event()
        self._thread = None

    def status(self) -> dict:
        return {
            "detector": self.detector.name if self.detector else None,
            "away_seconds": self.away,
            "read_at": self.read_at,
        }

    def tick(self, conn) -> None:
        if self.detector is None:
            self.detector = self.find()
        before = self.away
        away = self.detector.away_seconds() if self.detector else None
        if away is None and self.detector is not None:
            self.detector = self.find()  # the desktop changed, or a service died
            away = self.detector.away_seconds() if self.detector else None
        self.away = away
        self.read_at = time.time()
        if before and away == 0:
            self.came_back_at = self.read_at
        if (before is None) != (away is None) or bool(before) != bool(away):
            self.on_change()
        if away is None:
            return

        conf = settings.get_all(conn)
        status = self.runner.status()
        if away == 0:
            self.started_this_time = False
            # Also after "Stop after this task", which must not make the run stay
            # longer than it would without it. Once for each time I come back.
            going_on = status["state"] == "running" or (
                status["stop_mode"] == "after" and status["stop_cause"] != "back")
            if status["trigger"] == "away" and going_on:
                now = conf["on_return"] == "stop"
                logger.info("you are back; stopping the run %s",
                            "now" if now else "after this task")
                self.runner.stop(now=now, cause="back")
            return

        if (conf["away_enabled"] and away >= conf["away_minutes"] * 60
                and status["state"] == "idle"
                and tasks.next_queued(conn) is not None
                and (not self.started_this_time or self._week_reset(status))):
            logger.info("away for %ss; starting the queue", away)
            # When nightshift does not answer now, the next poll tries again.
            self.started_this_time = self.runner.start(trigger="away")

    def _week_reset(self, status) -> bool:
        """Did the queue stop because the week was used up, and has that week reset
        since? The time of the reset is in nightshift's last reading: no request."""
        last = status.get("last_stop") or {}
        if not last.get("used_up"):
            return False
        if self._reset is None or self._reset["stop"] != last["at"]:
            self._reset = {"stop": last["at"], "tries": 0, "at": None}
        known = self._reset
        if known["at"] is None and known["tries"] < RESET_TRIES:
            known["tries"] += 1
            found = []
            for agent in last["used_up"]:
                args = [] if agent == "claude" else ["--agent", agent]
                data = self.ask([*args, "--usage-request", "never"]) or {}
                # A reset before the stop is not the one that the queue waits for.
                if (data.get("weekly_resets") or 0) > last["at"]:
                    found.append(data["weekly_resets"])
            if found:
                known["at"] = min(found)
                logger.info("the week is used up; the queue starts again after the "
                            "reset at %s if you are still away",
                            time.strftime("%a %H:%M", time.localtime(known["at"])))
        return known["at"] is not None and self.now() >= known["at"] + AFTER_RESET_SECONDS

    def _loop(self) -> None:
        conn = db.connect(self.db_path)
        try:
            while not self._stop.is_set():
                try:
                    self.tick(conn)
                except Exception:
                    logger.exception("away detection failed")
                self._stop.wait(POLL_SECONDS)
        finally:
            conn.close()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="backlog-presence",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
