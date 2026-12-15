#!/usr/bin/env python3
"""작업 세션 PostToolUse(Edit|Write) 훅.

고친 파일이 .py 면 문법 검사(py_compile 과 같은 검사, __pycache__ 는 만들지 않음),
.json 이면 파싱, .sh 면 bash -n. 실패하면 종료 코드 2 와 stderr 로 알린다.
ORCH_RUN_DIR 이 없으면 아무것도 하지 않는다.
"""
import json
import os
import subprocess
import sys


def check_py(path):
    with open(path, "rb") as f:
        src = f.read()
    try:
        compile(src, path, "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as e:
        return f"{type(e).__name__}: {e}"
    return None


def check_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            json.load(f)
    except ValueError as e:
        return f"JSON 파싱 실패: {e}"
    return None


def check_sh(path):
    try:
        p = subprocess.run(["bash", "-n", path], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None if isinstance(e, OSError) else "bash -n 시간 초과"
    if p.returncode != 0:
        return p.stdout.decode("utf-8", "replace").strip() or f"bash -n 종료 코드 {p.returncode}"
    return None


CHECKS = {".py": check_py, ".json": check_json, ".sh": check_sh}


def main():
    if not os.environ.get("ORCH_RUN_DIR"):
        return 0
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except (ValueError, OSError):
        return 0
    if not isinstance(data, dict):
        return 0
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("notebook_path") or ""
    if not path:
        return 0
    if not os.path.isabs(path):
        path = os.path.join(data.get("cwd") or os.getcwd(), path)
    check = CHECKS.get(os.path.splitext(path)[1].lower())
    if check is None or not os.path.isfile(path):
        return 0
    try:
        err = check(path)
    except OSError:
        return 0
    if err:
        sys.stderr.write(f"{path} 검사 실패. 고친 뒤 계속하세요.\n{err[-2000:]}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
