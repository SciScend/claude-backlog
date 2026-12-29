import pytest

from claude_backlog import settings, tasks
from claude_backlog.presence import (
    DETECTORS,
    Detector,
    FreedesktopDetector,
    LogindDetector,
    ScreenSaverDetector,
    Watcher,
    find_detector,
)


class FakeDetector(Detector):
    name = "fake"

    def __init__(self):
        self.value = 0

    def away_seconds(self):
        return self.value


class FakeRunner:
    def __init__(self):
        self.state = "idle"
        self.trigger = None
        self.stop_mode = self.stop_cause = None
        self.starts = []
        self.can_start = True
        self.stops = []
        self.last_stop = None

    def status(self):
        return {"state": self.state, "trigger": self.trigger,
                "stop_mode": self.stop_mode, "stop_cause": self.stop_cause,
                "last_stop": self.last_stop}

    def start(self, trigger="run-now", until=None):
        self.starts.append(trigger)
        if not self.can_start:
            return False
        self.state = "running"
        self.trigger = trigger
        return True

    def stop(self, now=False, cause="you"):
        self.stops.append((now, cause))
        self.state = "stopping"
        self.stop_mode = "now" if now else (self.stop_mode or "after")
        self.stop_cause = cause
        return True


@pytest.fixture
def setup(conn, plain_dir):
    detector = FakeDetector()
    runner = FakeRunner()
    watcher = Watcher(runner, detector=detector, find=lambda: detector)
    tasks.create(conn, "x", plain_dir)
    return detector, runner, watcher


def test_starts_after_the_away_delay(conn, setup):
    detector, runner, watcher = setup
    detector.value = 14 * 60
    watcher.tick(conn)
    assert runner.starts == []
    detector.value = 15 * 60
    watcher.tick(conn)
    assert runner.starts == ["away"]


def test_starts_only_once_per_absence(conn, setup):
    detector, runner, watcher = setup
    detector.value = 20 * 60
    watcher.tick(conn)
    runner.state = "idle"  # the queue ran empty or hit the limit
    detector.value = 30 * 60
    watcher.tick(conn)
    assert runner.starts == ["away"]
    detector.value = 0
    watcher.tick(conn)
    detector.value = 20 * 60
    watcher.tick(conn)
    assert runner.starts == ["away", "away"]


@pytest.fixture
def used_up(conn, setup):
    """I am away, and the queue started and stopped at time 1000."""
    detector, runner, watcher = setup
    watcher.now = lambda: watcher.time
    watcher.time = 1000
    watcher.asked = []
    watcher.answers = {"claude": {"weekly_resets": 5000}}

    def ask(args):
        agent = args[args.index("--agent") + 1] if "--agent" in args else "claude"
        assert args[-2:] == ["--usage-request", "never"]
        watcher.asked.append(agent)
        return watcher.answers.get(agent)

    watcher.ask = ask
    detector.value = 20 * 60
    watcher.tick(conn)

    def stop(at=1000, agents=("claude",)):
        runner.state = "idle"
        runner.last_stop = {"reason": "the week is used up", "at": at,
                            "used_up": list(agents)}
    runner.ends = stop
    stop()
    return detector, runner, watcher


def test_starts_again_after_the_weekly_reset(conn, used_up):
    _detector, runner, watcher = used_up
    for watcher.time in (1030, 4999, 5060):
        watcher.tick(conn)
    assert runner.starts == ["away"]
    assert watcher.asked == ["claude"], "the time is asked for once"
    watcher.time = 5120
    watcher.tick(conn)
    assert runner.starts == ["away", "away"]
    # It stops at once again, and the reading is still the old one: no loop.
    runner.ends(at=5125)
    for watcher.time in range(5130, 9000, 30):
        watcher.tick(conn)
    assert runner.starts == ["away", "away"]
    assert len(watcher.asked) < 10


def test_the_first_reset_of_two_agents_counts(conn, used_up):
    _detector, runner, watcher = used_up
    runner.ends(agents=("claude", "codex"))
    watcher.answers["codex"] = {"weekly_resets": 3000}
    watcher.time = 3120
    watcher.tick(conn)
    assert runner.starts == ["away", "away"]


def test_no_new_start_after_the_reset_for_another_stop(conn, used_up):
    _detector, runner, watcher = used_up
    runner.ends(agents=())
    watcher.time = 9000
    watcher.tick(conn)
    assert runner.starts == ["away"] and watcher.asked == []


def test_the_time_of_the_reset_is_asked_for_again(conn, used_up):
    _detector, runner, watcher = used_up
    answers, watcher.answers = watcher.answers, {}
    watcher.tick(conn)
    watcher.answers = answers
    watcher.tick(conn)
    watcher.time = 5120
    watcher.tick(conn)
    assert runner.starts == ["away", "away"]


def test_a_start_that_failed_is_tried_again(conn, setup):
    detector, runner, watcher = setup
    detector.value = 20 * 60
    runner.can_start = False
    watcher.tick(conn)
    runner.can_start = True
    watcher.tick(conn)
    runner.state = "idle"
    watcher.tick(conn)
    assert runner.starts == ["away", "away"]


def test_does_not_start_when_switched_off_or_empty(conn, setup, plain_dir):
    detector, runner, watcher = setup
    settings.update(conn, {"away_enabled": False})
    detector.value = 60 * 60
    watcher.tick(conn)
    assert runner.starts == []
    settings.update(conn, {"away_enabled": True})
    for t in tasks.queue(conn):
        tasks.move(conn, t["id"], "hold")
    watcher.tick(conn)
    assert runner.starts == []


def test_stops_an_away_run_when_i_come_back(conn, setup):
    detector, runner, watcher = setup
    detector.value = 20 * 60
    watcher.tick(conn)
    detector.value = 0
    watcher.tick(conn)
    assert runner.stops == [(True, "back")]


def test_lets_the_task_finish_when_set_so(conn, setup):
    detector, runner, watcher = setup
    settings.update(conn, {"on_return": "finish"})
    detector.value = 20 * 60
    watcher.tick(conn)
    detector.value = 0
    watcher.tick(conn)
    assert runner.stops == [(False, "back")]


@pytest.mark.parametrize("on_return, now", [("stop", True), ("finish", False)])
def test_coming_back_counts_also_after_stop_after_this_task(conn, setup, on_return, now):
    detector, runner, watcher = setup
    settings.update(conn, {"on_return": on_return})
    detector.value = 20 * 60
    watcher.tick(conn)
    runner.stop()  # "Stop after this task", from the phone
    detector.value = 0
    watcher.tick(conn)
    watcher.tick(conn)
    assert runner.stops == [(False, "you"), (now, "back")]


def test_a_task_that_may_finish_is_not_stopped_by_a_new_setting(conn, setup):
    detector, runner, watcher = setup
    settings.update(conn, {"on_return": "finish"})
    detector.value = 20 * 60
    watcher.tick(conn)
    detector.value = 0
    watcher.tick(conn)
    settings.update(conn, {"on_return": "stop"})
    watcher.tick(conn)
    assert runner.stops == [(False, "back")]


def test_coming_back_does_not_soften_stop_now(conn, setup):
    detector, runner, watcher = setup
    settings.update(conn, {"on_return": "finish"})
    detector.value = 20 * 60
    watcher.tick(conn)
    runner.stop(now=True)
    detector.value = 0
    watcher.tick(conn)
    assert runner.stops == [(True, "you")]


def test_it_knows_when_i_came_back(conn, setup):
    detector, _runner, watcher = setup
    detector.value = 0
    watcher.tick(conn)
    assert watcher.came_back_at is None, "I was here all the time"
    detector.value = 60
    watcher.tick(conn)
    assert watcher.came_back_at is None
    detector.value = 0
    watcher.tick(conn)
    back = watcher.came_back_at
    assert back == watcher.read_at
    watcher.tick(conn)
    detector.value = None
    watcher.tick(conn)
    assert watcher.came_back_at == back


def test_does_not_stop_a_run_i_started(conn, setup):
    detector, runner, watcher = setup
    runner.start("run-now")
    detector.value = 0
    watcher.tick(conn)
    assert runner.stops == []


def test_unknown_reading_does_nothing(conn, setup):
    detector, runner, watcher = setup
    detector.value = None
    watcher.tick(conn)
    assert runner.starts == [] and runner.stops == []


def test_screensaver_detector_parses_gdbus(monkeypatch):
    from claude_backlog import presence

    monkeypatch.setattr(presence.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(presence, "_run", lambda cmd, timeout=5: "(uint32 754,)")
    d = ScreenSaverDetector("x", "org.x", "/org/x", "org.x")
    assert d.away_seconds() == 754
    monkeypatch.setattr(presence, "_run", lambda cmd, timeout=5: None)
    assert d.away_seconds() is None


def test_logind_detector_counts_from_the_first_hint(monkeypatch):
    from claude_backlog import presence

    now = [1000.0]
    answers = {"show-user": "c2", "show-session": "no\nno"}
    monkeypatch.setattr(presence.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(presence, "_run", lambda cmd, timeout=5: answers[cmd[1]])
    d = LogindDetector(clock=lambda: now[0])
    assert d.away_seconds() == 0
    answers["show-session"] = "yes\nno"
    assert d.away_seconds() == 0
    now[0] += 90
    assert d.away_seconds() == 90
    answers["show-session"] = "no\nno"
    assert d.away_seconds() == 0


def test_the_freedesktop_detector_counts_itself(monkeypatch):
    """KDE gives GetActiveTime in milliseconds: after 15 minutes "(uint32 900000,)"."""
    from claude_backlog import presence

    locked = [True]

    def desktop(cmd, timeout=5):
        if cmd[-1].endswith(".GetActiveTime"):
            return "(uint32 900000,)"
        return "(true,)" if locked[0] else "(false,)"

    now = [1000.0]
    monkeypatch.setattr(presence.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(presence, "_run", desktop)
    kde = next(d for d in DETECTORS if d.name == "freedesktop screensaver")
    assert isinstance(kde, FreedesktopDetector)
    monkeypatch.setattr(kde, "clock", lambda: now[0])
    monkeypatch.setattr(kde, "since", None)
    assert kde.away_seconds() == 0
    now[0] += 90
    assert kde.away_seconds() == 90
    locked[0] = False
    assert kde.away_seconds() == 0
    locked[0] = True
    assert kde.away_seconds() == 0
    monkeypatch.setattr(presence, "_run", lambda cmd, timeout=5: None)
    assert kde.away_seconds() is None


def test_find_detector_takes_the_first_that_answers():
    class Silent(Detector):
        def away_seconds(self):
            return None

    working = FakeDetector()
    assert find_detector([Silent(), working]) is working
    assert find_detector([Silent()]) is None
