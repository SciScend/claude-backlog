"""The parts that depend on the operating system: keeping awake and notifying.

Away detection lives in :mod:`claude_backlog.presence`. Each part is small so
another platform can be added next to the Linux one.
"""

from __future__ import annotations

import json
import shutil
import subprocess

__all__ = ["Inhibitor", "notify", "tailscale_status", "phone_url"]


class Inhibitor:
    """Hold a systemd-inhibit lock against sleep and idle while the queue runs."""

    def __init__(self):
        self.proc = None
        self.available = shutil.which("systemd-inhibit") is not None

    def start(self, why: str) -> bool:
        if self.proc or not self.available:
            return False
        self.proc = subprocess.Popen(
            ["systemd-inhibit", "--what=sleep:idle", "--who=claude-backlog",
             f"--why={why}", "--mode=block", "sleep", "infinity"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True

    def stop(self) -> None:
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None


def notify(title: str, body: str) -> None:
    """A desktop notification, when notify-send is there."""
    if shutil.which("notify-send"):
        subprocess.run(
            ["notify-send", "--app-name=claude-backlog", title, body],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )


def tailscale_status() -> dict | None:
    """What ``tailscale status`` says, or None without Tailscale or an answer."""
    if not shutil.which("tailscale"):
        return None
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True,
                             text=True, timeout=5)
        found = json.loads(out.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    return found if isinstance(found, dict) else None


def phone_url(status=None) -> str | None:
    """The board's address on the phone, or None when it is not known."""
    status = status or tailscale_status() or {}
    name = ((status.get("Self") or {}).get("DNSName") or "").rstrip(".")
    return f"https://{name}" if name else None
