"""Builds the live demo of the board: static files for any web server.

    uv run python demo/build.py [FOLDER]

It takes the page as it is (src/claude_backlog/static), makes its links relative and puts
mock.js in front of it, which answers in place of the service. FOLDER is
demo/dist/claude-backlog without an argument, and is made anew.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from claude_backlog.server import STATIC
from claude_backlog.usage import PROTOCOL

DEMO = Path(__file__).resolve().parent
OUT = DEMO / "dist" / "claude-backlog"
INSTALL = "https://github.com/SciScend/claude-backlog#install"

NOTE = f"""
<aside class="demo-note" id="demo-note" aria-label="About this demo">
  <p><strong>Demo</strong> with sample tasks, faster than in life. No agent runs, and a
    reload starts again. <a href="{INSTALL}" target="_blank"
    rel="noopener">Install it</a></p>
  <button type="button" id="demo-note-close" aria-label="Hide this note">&times;</button>
</aside>
"""


def sample_answers() -> str:
    """What sample.py saves, as JSON. It runs in a temporary home folder and with an
    environment of its own, so nothing of this computer gets into the demo."""
    with tempfile.TemporaryDirectory(prefix="claude-backlog-demo-") as folder:
        root = Path(folder).resolve()
        home, out = root / "home" / "demo", root / "answers.json"
        (home / ".claude").mkdir(parents=True)
        # Stands in for nightshift, which is asked only what it is.
        nightshift = ('import json; print(json.dumps({"name": "claude-nightshift", '
                      f'"version": "demo", "protocol": {PROTOCOL}, "agents": '
                      '{"claude": {"cli": True}, "codex": {"cli": False}}}))')
        env = {
            "PATH": os.environ.get("PATH", os.defpath), "HOME": str(home), "TZ": "UTC",
            "LC_ALL": "C.UTF-8", "PYTHONPATH": str(DEMO),
            "CLAUDE_BACKLOG_HOME": str(home / ".local" / "share" / "claude-backlog"),
            "CLAUDE_CONFIG_DIR": str(home / ".claude"), "CODEX_HOME": str(home / ".codex"),
            "CLAUDE_BACKLOG_NIGHTSHIFT": shlex.join([sys.executable, "-c", nightshift]),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            **{f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER")
               for what, value in (("NAME", "Demo"), ("EMAIL", "demo@example.com"),
                                   ("DATE", "1781103600 +0000"))},
        }
        subprocess.run([sys.executable, str(DEMO / "sample.py"), str(home), str(out)],
                       env=env, cwd=root, check=True)
        return out.read_text()


def make_page(html: str) -> str:
    """index.html of the board, with the mock and the note."""
    def once(old, new):
        nonlocal html
        if html.count(old) != 1:
            raise SystemExit(f"index.html has {html.count(old)} times {old!r}: "
                             "demo/build.py must follow the change")
        html = html.replace(old, new)

    # Before everything else: the first script of the page reads what is remembered.
    once('<meta charset="utf-8">\n',
         '<meta charset="utf-8">\n<script src="/static/demo/mock.js"></script>\n')
    once("</head>", '<link rel="stylesheet" href="/static/demo/demo.css">\n</head>')
    once('<script src="/static/core.js"></script>',
         '<script src="/static/demo/answers.js"></script>\n'
         '<script src="/static/core.js"></script>')
    once("</body>", f"{NOTE}</body>")
    return html


def versioned(html: str, out: Path) -> str:
    """The links to scripts and style sheets with a hash of their content, as serve
    gives them, so that no browser mixes two versions."""
    def link(match):
        digest = hashlib.sha256((out / match[1]).read_bytes()).hexdigest()[:12]
        return f'"{match[1]}?v={digest}"'
    return re.sub(r'"(static/[\w/.-]+\.(?:js|css))"', link, html)


def build(out: Path = OUT) -> Path:
    if out.exists():
        # Never somebody's folder with something else.
        if any(out.iterdir()) and not (out / "static" / "demo" / "mock.js").exists():
            raise SystemExit(f"{out} is not empty and is no demo; choose another folder")
        shutil.rmtree(out)
    shutil.copytree(STATIC, out / "static")
    demo = out / "static" / "demo"
    demo.mkdir()
    for name in ("mock.js", "demo.css"):
        shutil.copy(DEMO / name, demo / name)
    (demo / "answers.js").write_text(f"window.DEMO_ANSWERS = {sample_answers()};\n")

    page = out / "static" / "index.html"
    html = make_page(page.read_text(encoding="utf-8")).replace('"/static/', '"static/')
    (out / "index.html").write_text(versioned(html, out), encoding="utf-8")
    page.unlink()
    # The addresses in a manifest start from the manifest.
    manifest = out / "static" / "manifest.json"
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(text.replace('"/static/', '"').replace('"start_url": "/"',
                                                              '"start_url": "../"'),
                        encoding="utf-8")
    return out


def main() -> None:
    out = build(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)
    print(f"The demo is in {out}. To see it under a sub-path, as on GitHub Pages:\n"
          f"  python3 -m http.server --directory {out.parent} 8000\n"
          f"  http://localhost:8000/{out.name}/")


if __name__ == "__main__":
    main()
