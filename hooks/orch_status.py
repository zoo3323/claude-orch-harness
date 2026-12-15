#!/usr/bin/env python3
"""오케스트레이터 세션 상태 훅. state/orchestrator.json 을 쓴다(docs/CONTRACT.md 8절).

UserPromptSubmit: 일하는 중. PostToolUse: 마지막 활동과 지금 하는 일 한 줄. Stop: 기다리는 중.
ORCH_RUN_DIR 이 있거나(작업 세션) ORCH_NOT_ORCHESTRATOR=1 이면(같은 폴더에서 도는 다른 세션)
아무것도 하지 않는다. 어떤 경우에도 0 으로 끝난다.

agy(.agents/hooks.json) 입력도 받는다. 입력에 camelCase hookEventName 이 있으면 agy 로 보고
SessionStart: 기다리는 중, PreInvocation: 일하는 중, PostToolUse: 한 줄 요약, Stop: 기다리는 중.
agy 는 stdout 을 protojson 으로 읽으므로, agy 입력이면 어느 분기로 끝나든 stdout 에 {} 한 줄을 낸다.
Claude 입력이면 stdout 에 아무것도 내지 않는다. ORCH_STATE_FILE 이 있으면 그 경로에 쓴다(시험용).
"""
import datetime
import json
import os
import sys
import tempfile

STATE_FILE = os.environ.get("ORCH_STATE_FILE") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state", "orchestrator.json")
MAX_LEN = 80

# 도구별로 대상으로 보여 줄 입력 필드(앞의 것부터)
TARGET_KEYS = ("description", "file_path", "notebook_path", "pattern", "url", "query",
               "skill", "prompt", "command")
# agy 도구 인자에서 대상으로 보여 줄 필드(앞의 것부터)
AGY_TARGET_KEYS = ("toolSummary", "Description", "AbsolutePath", "TargetFile", "Path",
                   "DirectoryPath", "SearchPath", "File", "Url", "query", "Query", "Prompt",
                   "CommandLine")


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def one_line(text, limit=MAX_LEN):
    s = " ".join(str(text).split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def short_path(p):
    home = os.path.expanduser("~")
    return "~" + p[len(home):] if p.startswith(home + "/") else p


def describe(data):
    name = data.get("tool_name") or "도구"
    ti = data.get("tool_input")
    if not isinstance(ti, dict):
        ti = {}
    if name == "Bash":
        desc = ti.get("description")
        if desc:
            return one_line(desc)
        return one_line("Bash: " + str(ti.get("command", "")))
    for k in TARGET_KEYS:
        v = ti.get(k)
        if v:
            v = short_path(v) if k.endswith("path") else v
            return one_line(f"{name}: {v}")
    return one_line(name)


def describe_agy(data):
    tc = data.get("toolCall")
    if not isinstance(tc, dict):
        tc = {}
    name = tc.get("name") or "도구"
    args = tc.get("args")
    if not isinstance(args, dict):
        args = {}
    for k in AGY_TARGET_KEYS:
        v = args.get(k)
        if v and isinstance(v, (str, int, float)):
            v = str(v)
            if k in ("toolSummary", "Description"):
                return one_line(short_path(v) if v.startswith("/") else v)
            if k == "CommandLine":
                return one_line(f"{name}: {v}")
            return one_line(f"{name}: {short_path(v)}")
    return one_line(name)


def load_prev():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write(obj):
    d = os.path.dirname(STATE_FILE)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".orchestrator-", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.chmod(tmp, 0o644)
        os.replace(tmp, STATE_FILE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def ignored():
    return bool(os.environ.get("ORCH_RUN_DIR")) or os.environ.get("ORCH_NOT_ORCHESTRATOR") == "1"


def record(state, current, session_id, prev):
    write({
        "state": state,
        "current": current,
        "last_activity_at": now(),
        "session_id": session_id or prev.get("session_id") or "",
    })


def handle_claude(data):
    if ignored():
        return
    event = data.get("hook_event_name", "")
    if event == "UserPromptSubmit":
        state, current = "working", "새 지시 처리 시작"
    elif event == "PostToolUse":
        state, current = "working", describe(data)
    elif event == "Stop":
        state, current = "waiting", "지시 기다림"
    else:
        return
    record(state, current, data.get("session_id"), load_prev())


def handle_agy(data):
    if ignored():
        return
    event = data.get("hookEventName", "")
    prev = load_prev()
    if event == "SessionStart":
        state, current = "waiting", "지시 기다림"
    elif event == "PreInvocation":
        # protojson 은 0 을 빼고 보내므로 없으면 0 으로 본다
        num = data.get("invocationNum") or 0
        if num != 0 and prev.get("state") == "working" and prev.get("current"):
            state, current = "working", prev["current"]
        else:
            state, current = "working", "새 지시 처리 시작"
    elif event == "PostToolUse":
        state, current = "working", describe_agy(data)
    elif event == "Stop":
        state, current = "waiting", "지시 기다림"
    else:
        return
    record(state, current, data.get("conversationId") or data.get("session_id"), prev)


def main():
    try:
        raw = sys.stdin.read()
    except (OSError, ValueError):
        raw = ""
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if "hookEventName" in data:
        try:
            handle_agy(data)
        except BaseException:
            pass
        sys.stdout.write("{}\n")
        sys.stdout.flush()
    else:
        handle_claude(data)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
