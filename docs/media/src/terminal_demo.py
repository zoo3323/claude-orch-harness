"""터미널 움직이는 그림의 원본 기록. 가짜 claude(tests/fake_claude)와 가짜 ssh 로 실제 orch 명령을 돌린다.

    python3 docs/media/src/terminal_demo.py <출력 json>

서버 둘: gpu-a(로컬), gpu-b(가짜 ssh 가 다른 임시 HOME 에서 실행). 모두 임시 폴더 안에서 돌고 토큰을 쓰지 않는다.
출력은 [{"cmd": "...", "out": "...", "pause": 초}, ...] 이고 render_terminal.py 가 그림으로 그린다.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ORCH = os.path.join(REPO, "bin", "orch")

FAKE_SSH = r"""#!/bin/bash
while [ $# -gt 0 ]; do
  case "$1" in
    -o) shift 2 ;;
    -*) shift ;;
    *) shift; break ;;
  esac
done
export HOME="$FAKE_REMOTE_HOME"
unset ORCH_HOME
exec bash -c "$*"
"""


def main(out_path):
    tmp = tempfile.mkdtemp(prefix="orch-term-")
    home = os.path.join(tmp, "home")
    remote = os.path.join(tmp, "remote")
    os.makedirs(home)
    os.makedirs(remote)
    ssh = os.path.join(tmp, "ssh")
    with open(ssh, "w") as f:
        f.write(FAKE_SSH)
    os.chmod(ssh, 0o755)
    cfg = os.path.join(tmp, "servers.json")
    with open(cfg, "w") as f:
        json.dump({"servers": [{"key": "gpu-a", "label": "gpu-a", "ssh": None, "sandbox": False},
                               {"key": "gpu-b", "label": "gpu-b", "ssh": "user@192.0.2.12", "sandbox": False}]}, f)
    agent = os.path.join(tmp, "agent.json")
    with open(agent, "w") as f:
        json.dump({"agent": "claude", "claude_model": "opus", "claude_effort": "medium"}, f)
    env = dict(os.environ)
    for k in list(env):
        if k.startswith(("ORCH_", "FAKE_")):
            env.pop(k)
    env.update({"HOME": home, "ORCH_HOME": os.path.join(home, ".orch"), "ORCH_CONFIG": cfg,
                "ORCH_STATE_DIR": os.path.join(tmp, "state"), "ORCH_ARCHIVE_DIR": os.path.join(tmp, "archive"),
                "ORCH_AGENT_CONFIG": agent, "ORCH_CLAUDE_BIN": os.path.join(REPO, "tests", "fake_claude"),
                "ORCH_SSH": ssh, "ORCH_SSH_CONTROL_DIR": os.path.join(tmp, "cm"), "ORCH_WAIT_INTERVAL": "0.2",
                "FAKE_REMOTE_HOME": remote, "FAKE_CLAUDE_DELAY": "0.15",
                "FAKE_STEER_STEPS": "8", "FAKE_STEER_SLEEP": "1.0", "COLUMNS": "92"})
    env.pop("TMUX", None)
    os.chdir(tmp)
    with open("brief-api.md", "w") as f:
        f.write("# 과제: 날씨 API 응답에 캐시 붙이기\n\nFAKE_MODE: steer\n")
    with open("brief-ui.md", "w") as f:
        f.write("# 과제: 예보 화면을 좁은 창에 맞추기\n\nFAKE_MODE: ok\n")

    log = []

    def clean(s):
        s = s.replace(home, "~").replace(remote, "~").replace(tmp + "/", "")
        return re.sub(r"\x1b\[[0-9;]*m", "", s)

    def run(shown, args, pause=1.2):
        p = subprocess.run([sys.executable, ORCH] + args, env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=120)
        out = clean(p.stdout.rstrip())
        log.append({"cmd": shown, "out": out, "pause": pause})
        print("$ " + shown + "\n" + out + "\n", file=sys.stderr)
        return out

    run("orch deploy", ["deploy"], 1.0)
    a = run('orch spawn gpu-a api-cache --brief brief-api.md --cwd ~/work/weather-app',
            ["spawn", "gpu-a", "api-cache", "--brief", "brief-api.md", "--cwd", "~/work/weather-app"]).split()[-1]
    b = run('orch spawn gpu-b ui-forecast --brief brief-ui.md --cwd ~/work/weather-app',
            ["spawn", "gpu-b", "ui-forecast", "--brief", "brief-ui.md", "--cwd", "~/work/weather-app"]).split()[-1]
    time.sleep(2.5)
    run("orch ls", ["ls"], 2.0)
    run('orch send %s "만료 시간은 설정 파일로 빼 줘"' % a, ["send", a, "만료 시간은 설정 파일로 빼 줘"], 1.5)
    time.sleep(2.0)
    run("orch show %s --events 6" % a, ["show", a, "--events", "6"], 2.5)
    run("orch wait %s %s" % (a, b), ["wait", a, b], 2.0)
    run("orch rm %s" % a, ["rm", a], 0.8)
    run("orch rm %s" % b, ["rm", b], 2.5)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1]))
