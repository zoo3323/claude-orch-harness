#!/usr/bin/env python3
"""작업 세션 Stop 훅.

결과 보고서($ORCH_RUN_DIR/result.md)가 없거나 비었으면 종료 코드 2 로 돌려보낸다.
verify.sh 가 있으면 돌려서 실패하면 출력 끝부분을 stderr 로 내고 종료 코드 2.
검증 결과는 status.json 의 verify 필드에 적는다. 8번 돌려보낸 뒤 놓아 줄 때는
needs_human 에 blocked 를 하나 덧붙인다. status.json 은 실행기와 같이 쓰므로 .status.lock 을 잡는다.
ORCH_RUN_DIR 이 없으면 아무것도 하지 않는다.
"""
import datetime
import fcntl
import json
import os
import subprocess
import sys
import tempfile

MAX_BLOCKS = 8          # 연속으로 돌려보내는 최대 횟수
VERIFY_TIMEOUT = 600    # verify.sh 제한 시간(초). 훅 timeout 은 이보다 길게 잡는다
TAIL_CHARS = 3000       # stderr 로 돌려줄 검증 출력 길이
DETAIL_CHARS = 500      # status.json 에 남길 검증 출력 길이
COUNT_FILE = ".stop_gate_count"
STATUS_LOCK = ".status.lock"


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def read_input():
    try:
        data = json.loads(sys.stdin.read() or "{}")
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def write_json_atomic(path, obj):
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def edit_status(run_dir, fn):
    """status.json 을 잠그고 읽어 fn 으로 고쳐 쓴다. 파일이 없으면 만들지 않는다."""
    path = os.path.join(run_dir, "status.json")
    try:
        lfd = os.open(os.path.join(run_dir, STATUS_LOCK), os.O_RDWR | os.O_CREAT, 0o644)
    except OSError:
        lfd = None
    try:
        if lfd is not None:
            fcntl.flock(lfd, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                status = json.load(f)
            if not isinstance(status, dict):
                return
        except (OSError, ValueError):
            return
        fn(status)
        try:
            write_json_atomic(path, status)
        except OSError:
            pass
    finally:
        if lfd is not None:
            fcntl.flock(lfd, fcntl.LOCK_UN)
            os.close(lfd)


def set_verify(run_dir, state, detail):
    """status.json 의 verify 만 고친다."""
    def fn(status):
        status["verify"] = {"state": state, "at": now(), "detail": detail[-DETAIL_CHARS:]}
    edit_status(run_dir, fn)


def add_blocked(run_dir, text):
    """needs_human 에 blocked 하나를 덧붙인다."""
    def fn(status):
        nh = status.get("needs_human")
        if not isinstance(nh, list):
            nh = []
        nh.append({"ts": now(), "kind": "blocked", "text": text})
        status["needs_human"] = nh
    edit_status(run_dir, fn)


def has_result(run_dir):
    try:
        with open(os.path.join(run_dir, "result.md"), encoding="utf-8", errors="replace") as f:
            return bool(f.read().strip())
    except OSError:
        return False


def block_count(run_dir, active):
    """stop_hook_active 가 참이면 이어진 횟수를 늘리고, 거짓이면 0 부터 다시 센다."""
    path = os.path.join(run_dir, COUNT_FILE)
    n = 0
    if active:
        try:
            with open(path, encoding="utf-8") as f:
                n = int(f.read().strip() or 0)
        except (OSError, ValueError):
            n = 0
    return n, path


def save_count(path, n):
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(n))
    except OSError:
        pass


def work_dir(run_dir, data):
    try:
        with open(os.path.join(run_dir, "meta.json"), encoding="utf-8") as f:
            cwd = json.load(f).get("cwd")
        if cwd and os.path.isdir(cwd):
            return cwd
    except (OSError, ValueError, AttributeError):
        pass
    cwd = data.get("cwd")
    if cwd and os.path.isdir(cwd):
        return cwd
    return run_dir


def block(msg, count_path, n):
    save_count(count_path, n + 1)
    sys.stderr.write(msg.rstrip() + "\n")
    sys.exit(2)


def main():
    run_dir = os.environ.get("ORCH_RUN_DIR")
    if not run_dir or not os.path.isdir(run_dir):
        return 0
    data = read_input()
    n, count_path = block_count(run_dir, bool(data.get("stop_hook_active")))
    if n >= MAX_BLOCKS:
        # 같은 이유로 계속 막히면 더 돌려보내지 않고 끝내게 둔다. verify 는 마지막 결과 그대로.
        # 사람이 봐야 하므로 needs_human 에 blocked 를 남긴다.
        why = "결과 보고서가 없음" if not has_result(run_dir) else "검증(verify.sh)이 계속 실패함"
        add_blocked(run_dir, "Stop 훅이 %d번 돌려보냈지만 풀리지 않아 놓아 줌: %s" % (MAX_BLOCKS, why))
        save_count(count_path, 0)
        return 0

    result = os.path.join(run_dir, "result.md")
    if not has_result(run_dir):
        block(
            f"결과 보고서가 없습니다. 끝내기 전에 {result} 에 보고서를 쓰세요. "
            "한 일, 실제로 실행한 명령과 그 출력, 안 된 것을 적습니다. "
            "하네스가 모든 작업 세션에 요구하는 것이라, 지시서가 파일을 쓰지 말라고 했어도 이 보고서는 씁니다.",
            count_path, n,
        )

    verify = os.path.join(run_dir, "verify.sh")
    if os.path.isfile(verify):
        try:
            p = subprocess.run(
                ["bash", verify], cwd=work_dir(run_dir, data),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=VERIFY_TIMEOUT,
            )
            out = p.stdout.decode("utf-8", "replace")
            code = p.returncode
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode("utf-8", "replace") + f"\n[{VERIFY_TIMEOUT}초 안에 끝나지 않음]"
            code = -1
        if code != 0:
            set_verify(run_dir, "fail", f"종료 코드 {code}\n{out}")
            block(
                f"검증 명령(verify.sh)이 실패했습니다(종료 코드 {code}). 고친 뒤 다시 끝내세요. "
                f"보고서에도 반영하세요.\n--- 출력 끝부분 ---\n{out[-TAIL_CHARS:]}",
                count_path, n,
            )
        set_verify(run_dir, "pass", out)

    save_count(count_path, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
