"""Stands in for `claude -p` when drafting a prompt, and when the board asks for the
list of models (an "initialize" request).

FAKE_CLAUDE_MODE: "ok" (default), "blocking" (one question blocks the
task), "error" (an error result), "limit" (Claude's usage limit message,
FAKE_CLAUDE_LIMIT, as the error result), "garbage" (output that is not JSON),
"old" (an answer to "initialize" without models), "hang" (no answer at all).
FAKE_CLAUDE_MODELS: a JSON list of models for that answer, instead of MODELS.
FAKE_CLAUDE_USAGE: the "modelUsage" of an "ok" answer as JSON, instead of USAGE;
"none" leaves it out.
FAKE_CLAUDE_PID: a file to write the process id to.
FAKE_CLAUDE_ARGS: a file to write the arguments, the working folder and
the request (standard input) to, as JSON.
FAKE_CLAUDE_WAIT: a file to wait for (up to 20 seconds) before answering.
"""

import json
import os
import sys
import time

MODELS = [
    {"value": "default", "resolvedModel": "claude-opus-5-6", "displayName": "Default",
     "description": "The recommended one"},
    {"value": "opus", "resolvedModel": "claude-opus-5-6", "displayName": "Opus 5.6",
     "description": "For complex work", "supportedEffortLevels": ["low", "high"]},
    {"value": "haiku", "resolvedModel": "claude-haiku-5-5", "displayName": "Haiku 5.5",
     "description": "Fastest"},
    {"value": "claude-opus-5-5", "resolvedModel": "claude-opus-5-5",
     "displayName": "Opus 5.5", "description": "For complex work", "overflow": True},
]

USAGE = {"claude-sonnet-5-6": {"outputTokens": 900}}

args = sys.argv[1:]
if os.environ.get("FAKE_CLAUDE_PID"):
    with open(os.environ["FAKE_CLAUDE_PID"], "w") as f:
        f.write(str(os.getpid()))
request = sys.stdin.read()
record = os.environ.get("FAKE_CLAUDE_ARGS")
if record:
    with open(record, "w") as f:
        json.dump({"args": args, "cwd": os.getcwd(), "request": request}, f)
wait = os.environ.get("FAKE_CLAUDE_WAIT")
deadline = time.time() + 20
while wait and not os.path.exists(wait) and time.time() < deadline:
    time.sleep(0.05)
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
if mode == "hang":
    time.sleep(60)
if mode == "garbage":
    print("something went wrong", file=sys.stderr)
    sys.exit(1)
if '"initialize"' in request:
    answer = {"account": {"email": "secret@example.com"}, "commands": []}
    if mode != "old":
        answer["models"] = json.loads(os.environ.get("FAKE_CLAUDE_MODELS") or "null") \
            or MODELS
    for line in (
        {"type": "system", "subtype": "hook_started"},
        {"type": "control_response",
         "response": {"subtype": "success", "request_id": "models", "response": answer}},
    ):
        print(json.dumps(line))
    sys.exit(0)
if mode == "error":
    print(json.dumps({"is_error": True, "subtype": "error", "result": "usage limit"}))
    sys.exit(0)
if mode == "limit":
    message = os.environ.get("FAKE_CLAUDE_LIMIT", "You've hit your session limit")
    print(json.dumps({"is_error": True, "subtype": "success", "result": message}))
    sys.exit(0)
questions = []
if "<description>" in request:
    questions = [
        {"question": "Keep the old format?", "assumption": "Yes, it stays.",
         "blocking": False},
        {"question": " ", "assumption": "", "blocking": False},
        "not a question",
        *({"question": f"Q{i}", "assumption": f"A{i}", "blocking": False}
          for i in range(2, 7)),
    ]
if mode == "blocking":
    questions = [{"question": "Which database?", "assumption": "SQLite.",
                  "blocking": True}]
usage = os.environ.get("FAKE_CLAUDE_USAGE")
print(json.dumps({
    **({} if usage == "none" else {"modelUsage": json.loads(usage) if usage else USAGE}),
    "is_error": False,
    "subtype": "success",
    "structured_output": {
        "prompt": f"## Goal\nDone in {os.getcwd()}.\n",
        "title": "Speed up imports",
        "questions": questions,
    },
}))
