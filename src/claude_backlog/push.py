"""Messages on the phone through ntfy (design section 8, "Messages on the phone").

A message is an HTTP POST to the ntfy topic that the user set. Nothing is sent without
one. The address works like a password (who knows it can read the messages), so it is
in no log and in no error.
"""

from __future__ import annotations

import datetime
import http.client
import json
import logging
import queue
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from claude_backlog import system

__all__ = ["EVENTS", "DEFAULT_EVENTS", "PushError", "Pusher", "clean_url", "deliver",
           "at_time", "new_url", "topic_of", "phone_link"]

logger = logging.getLogger(__name__)

# What a message can be about, in the order of Settings.
EVENTS = ("done", "attention", "asked", "waits", "resumed", "started",
          "window_near", "window", "week_near", "week", "stopped", "usage")
DEFAULT_EVENTS = tuple(e for e in EVENTS if e != "started")
# These wait for the user: ntfy's "high" makes the phone say so.
URGENT = {"attention", "asked"}

SERVER = "https://ntfy.sh"
TIMEOUT = 10
# How long after a failed try the message is tried again.
RETRIES = (5, 30)
MAX_TITLE, MAX_MESSAGE = 200, 500
# With this many messages not sent yet, new ones are dropped.
MAX_WAITING = 100
# How long the board's address on the phone is used again.
LINK_SECONDS = 3600


class PushError(Exception):
    """The message was not sent; ``again``: another try may help."""

    def __init__(self, message, again=False):
        super().__init__(message)
        self.again = again


def clean_url(value: str) -> str:
    """The address of a topic, checked. Raises ValueError."""
    value = value.strip()
    if not value:
        return ""
    wrong = ("the ntfy address must be that of a topic, such as "
             "https://ntfy.sh/my-long-random-topic")
    try:
        parts = urllib.parse.urlsplit(value)
        parts.port  # noqa: B018 (it raises when it is no number)
    except ValueError:
        raise ValueError(wrong) from None
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.fragment
            or not value.isascii() or re.search(r"\s", value)
            or not re.fullmatch(r"/[-_A-Za-z0-9]{1,64}/?", parts.path)):
        raise ValueError(wrong)
    if "@" in parts.netloc:
        raise ValueError("the ntfy address cannot have a user name in it; add an access "
                         "token as ?auth=... (see the ntfy documentation)")
    return value


def at_time(at) -> str:
    """The unix time ``at`` as HH:MM, with the day when it is not today."""
    then = datetime.datetime.fromtimestamp(at)
    day = "" if then.date() == datetime.date.today() else f"{then:%a %d %b} "
    return f"{day}{then:%H:%M}"


def new_url(old="") -> str:
    """The address of a topic with a name that nobody can guess, on the server of the
    ``old`` address, with its token."""
    parts = urllib.parse.urlsplit(old or SERVER)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc,
                                    f"/backlog-{secrets.token_hex(12)}", parts.query, ""))


def topic_of(url) -> str:
    return urllib.parse.urlsplit(url).path.strip("/")


def phone_link(url) -> str:
    """What opens the topic in the ntfy app and subscribes to it (Android). Without the
    token of the address: a QR code is easily seen by others."""
    parts = urllib.parse.urlsplit(url)
    query = "display=claude-backlog" + ("&secure=false" if parts.scheme == "http" else "")
    return f"ntfy://{parts.netloc}/{topic_of(url)}?{query}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """After a redirect urllib would send a GET without the message, and call it sent."""

    def redirect_request(self, *args, **kwargs):
        return None


def deliver(url, event, title, message, link=None, timeout=TIMEOUT) -> None:
    """Send one message now. Raises PushError, whose text never has the address."""
    parts = urllib.parse.urlsplit(url)
    body = {"topic": topic_of(url), "title": _cut(title, MAX_TITLE),
            "message": _cut(message, MAX_MESSAGE),
            "priority": 4 if event in URGENT else 3}
    if link:
        body["click"] = link
    # As JSON to the server's root: a header could not carry every title.
    root = urllib.parse.urlunsplit((parts.scheme, parts.netloc, "/", parts.query, ""))
    request = urllib.request.Request(
        root, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "claude-backlog"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as r:
            r.read(1000)
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        why = " (is it https?)" if 300 <= code < 400 else ""
        raise PushError(f"the ntfy server answered with status {code}{why}",
                        again=code >= 500 or code == 429) from None
    except urllib.error.URLError as exc:
        raise PushError(f"the ntfy server cannot be reached: {exc.reason}",
                        again=True) from None
    except TimeoutError:
        raise PushError("the ntfy server did not answer in time", again=True) from None
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise PushError("the message could not be sent to the ntfy server "
                        f"({type(exc).__name__})", again=True) from None


def _cut(text, most) -> str:
    text = str(text).strip()
    return text if len(text) <= most else text[:most - 3] + "..."


class Pusher:
    """Sends the messages in a thread of its own, one after the other, so a server
    that is slow or down never holds up the queue."""

    def __init__(self, deliver=deliver, link=system.phone_url, retries=RETRIES):
        self._deliver = deliver
        self._link = link
        self._retries = retries
        self._waiting = queue.Queue(MAX_WAITING)
        self._lock = threading.Lock()
        self._thread = None
        self._board = (0.0, None)  # read at, the board's address on the phone

    def send(self, conf, event, title, message, task_id=None) -> None:
        """Hand a message over, if the settings ``conf`` want one for ``event``."""
        if not conf["push_url"] or event not in conf["push_events"]:
            return
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="push",
                                                daemon=True)
                self._thread.start()
        try:
            self._waiting.put_nowait((conf["push_url"], event, title, message, task_id,
                                      bool(conf["tailscale_login"])))
        except queue.Full:
            logger.warning("too many messages for the phone wait; one was dropped")

    def join(self) -> None:
        """Wait until all messages are sent or given up."""
        self._waiting.join()

    def _work(self) -> None:
        while True:
            url, event, title, message, task_id, phone = self._waiting.get()
            try:
                link = self._link_to(task_id) if phone else None
                self._try(url, event, title, message, link)
            except Exception as exc:  # no traceback: it could show the address
                logger.warning("no message on the phone: %s",
                               exc if isinstance(exc, PushError) else type(exc).__name__)
            finally:
                self._waiting.task_done()

    def _try(self, *message) -> None:
        for pause in (*self._retries, None):
            try:
                self._deliver(*message)
                return
            except PushError as exc:
                if pause is None or not exc.again:
                    raise
            time.sleep(pause)

    def _link_to(self, task_id) -> str | None:
        """The task on the board, as the phone opens it."""
        read_at, board = self._board
        if board is None or time.time() - read_at > LINK_SECONDS:
            board = self._link()
            self._board = (time.time(), board)
        if not board:
            return None
        return f"{board}/#/board/{urllib.parse.quote(task_id)}" if task_id else board
