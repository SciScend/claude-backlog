import datetime
import sys

from claude_backlog.usage import (
    NEEDED_OPTIONS,
    SESSION_OPTIONS,
    knows_options,
    missing_options,
    read_wait,
)


def epoch(stamp):
    return datetime.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").timestamp()


def log(tmp_path, *lines):
    path = tmp_path / "1.log"
    path.write_text("\n".join(lines) + "\n\n", encoding="utf-8")
    return path


def test_waiting_for_the_weekly_reset(tmp_path):
    path = log(tmp_path,
               "2026-11-25 02:51:10,343 - WARNING - 5-hour limit reached. Resuming at "
               "2026-11-25 07:00:00 (~249.3 minutes).",
               "2026-11-25 07:00:30,356 - WARNING - Not starting another session yet: "
               "another window would reach ~31.0% (23.0% + 8.0%), past the threshold "
               "30.0%; waiting for the weekly reset at 2026-12-01 08:00:00, then going "
               "on up to 30% of the new week (--next-threshold) (~145.0 hours).")
    wait = read_wait(path)
    assert wait["reason"] == "weekly"
    assert wait["until"] == epoch("2026-12-01 08:00:00")
    assert "weekly reset" in wait["line"]


def test_waiting_for_the_five_hour_reset(tmp_path):
    path = log(tmp_path, "-- session ended: success (43 turns, 3032s)",
               "2026-11-25 02:51:10,343 - WARNING - 5-hour limit reached. Resuming at "
               "2026-11-25 07:00:00 (~249.3 minutes).")
    assert read_wait(path)["until"] == epoch("2026-11-25 07:00:00")
    path = log(tmp_path, "2026-11-25 02:51:10,343 - WARNING - 5-hour window is 92% spent. "
               "Waiting for it to reset at 2026-11-25 07:00:00 (~249.3 minutes) rather "
               "than spending a window on it.")
    assert read_wait(path) == {"until": epoch("2026-11-25 07:00:00"), "reason": "5-hour",
                               "line": path.read_text().strip()}


def test_waiting_at_the_window_limit(tmp_path):
    path = log(tmp_path, "2026-11-25 02:51:10,343 - WARNING - 5-hour window limit "
               "reached. Resuming at 2026-11-25 07:00:00 (~249.3 minutes).")
    assert read_wait(path)["reason"] == "window-limit"
    path = log(tmp_path, "2026-11-25 02:51:10,343 - WARNING - 5-hour window is 52% spent, "
               "the window limit is 50% (0% left, need 5%). Waiting for it to reset at "
               "2026-11-25 07:00:00 (~249.3 minutes) rather than spending a window on it.")
    wait = read_wait(path)
    assert (wait["reason"], wait["until"]) == ("window-limit", epoch("2026-11-25 07:00:00"))


def test_waiting_after_the_limits_changed(tmp_path):
    # The board changed the task's window limit while nightshift slept.
    path = log(tmp_path, "2026-12-04 16:24:00,273 - WARNING - 5-hour window limit "
               "reached. Resuming at 2026-12-04 21:00:00 (~276.5 minutes).",
               "2026-12-04 18:02:12,425 - INFO - [limits] from /tmp/limits.json: "
               "window_threshold 80.0",
               "2026-12-04 18:05:00,000 - WARNING - [limits] could not read "
               "/tmp/limits.json: bad JSON")
    wait = read_wait(path)
    assert (wait["reason"], wait["until"]) == ("window-limit", epoch("2026-12-04 21:00:00"))
    assert "Resuming at" in wait["line"]


def test_waiting_minutes_after_the_line(tmp_path):
    path = log(tmp_path, "2026-11-25 10:00:00,000 - WARNING - Weekly usage could not be "
               "read: the usage endpoint is rate limited (HTTP 429). Asking again in ~5 "
               "minutes (wait 1, gives up after 60 minutes).")
    wait = read_wait(path)
    assert wait["reason"] == "usage-endpoint"
    assert wait["until"] == epoch("2026-11-25 10:05:00")


def test_waiting_for_the_network(tmp_path):
    path = log(tmp_path, "2026-11-27 15:57:28,000 - WARNING - Weekly usage could not be "
               "read: the usage endpoint could not be reached (network). Asking again in "
               "~10 minutes (wait 2, gives up after 60 minutes).")
    wait = read_wait(path)
    assert wait["reason"] == "usage-endpoint"
    assert wait["until"] == epoch("2026-11-27 16:07:28")


def test_waiting_for_the_part_kept_for_me(tmp_path):
    path = log(tmp_path, "2026-12-02 10:00:00,000 - WARNING - Not starting another "
               "session yet: 7-day usage 53.0% would reach the 42.9% kept for you (never "
               "above 95%, you spent 3.0% of your 50%). Looking again at "
               "2026-12-02 11:00:00.")
    wait = read_wait(path)
    assert wait["reason"] == "reserve"
    assert wait["until"] == epoch("2026-12-02 11:00:00")


def test_not_waiting(tmp_path):
    path = log(tmp_path,
               "2026-11-25 02:51:10,343 - WARNING - 5-hour limit reached. Resuming at "
               "2026-11-25 07:00:00 (~249.3 minutes).",
               "2026-11-25 07:00:31,000 - INFO - Gate open: 23.0% is below 30.0%")
    assert read_wait(path) is None
    assert read_wait(log(tmp_path, "Reading the files")) is None
    assert read_wait(log(tmp_path, "2026-12-04 18:02:12,425 - INFO - [limits] from "
                         "/tmp/limits.json: window_threshold 80.0")) is None
    assert read_wait(tmp_path / "missing.log") is None
    assert read_wait(None) is None


def fake_help(tmp_path, text, code=0):
    script = tmp_path / "ns.py"
    script.write_text(f"import sys\nprint({text!r})\nsys.exit({code})\n")
    return (sys.executable, str(script))


def test_an_older_nightshift_is_missing_options(tmp_path):
    old = "usage: claude-nightshift [-t T] [--reserve PCT] [--run-id ID] [--status-file F]"
    assert missing_options(fake_help(tmp_path, old)) == (
        "--task-key", "--task-budget", "--use-leftover", "--window-threshold",
        "--limits-file")


def test_a_current_nightshift_misses_nothing(tmp_path):
    text = "usage: claude-nightshift " + " ".join(f"[{o} X]" for o in NEEDED_OPTIONS)
    assert missing_options(fake_help(tmp_path, text)) == ()


def test_an_unreadable_help_blocks_nothing(tmp_path):
    assert missing_options(fake_help(tmp_path, "boom", code=1)) == ()


def test_the_session_options_need_a_nightshift_that_lists_them(tmp_path):
    text = "usage: claude-nightshift " + " ".join(f"[{o} X]" for o in SESSION_OPTIONS)
    assert knows_options(SESSION_OPTIONS, fake_help(tmp_path, text))
    (tmp_path / "old").mkdir()
    assert not knows_options(SESSION_OPTIONS,
                             fake_help(tmp_path / "old", "usage: claude-nightshift [-f F]"))
    # When nightshift cannot tell, an option it may not know is not passed.
    (tmp_path / "bad").mkdir()
    assert not knows_options(SESSION_OPTIONS, fake_help(tmp_path / "bad", "boom", code=1))
