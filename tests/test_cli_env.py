"""시험 공통 준비. 진짜 서버에 접속하지 않는다.

서버는 둘: gpu-c(로컬, ORCH_HOME 이 임시 폴더)과 fake(가짜 ssh 가 HOME 을 다른 임시 폴더로 바꿔 로컬에서 실행).
claude 는 tests/fake_claude 로 바꾼다.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS)
ORCH = os.path.join(REPO, "bin", "orch")
FAKE_CLAUDE = os.path.join(TESTS, "fake_claude")
FAKE_AGY = os.path.join(TESTS, "fake_agy")

FAKE_SSH = r"""#!/bin/bash
# 가짜 ssh: 옵션과 호스트를 건너뛰고, HOME 을 가짜 원격 폴더로 바꿔 로컬에서 실행한다.
while [ $# -gt 0 ]; do
  case "$1" in
    -o) shift 2 ;;
    -*) shift ;;
    *) shift; break ;;
  esac
done
echo "$*" >> "$FAKE_SSH_LOG"
export HOME="$FAKE_REMOTE_HOME"
unset ORCH_HOME
exec bash -c "$*"
"""


class OrchEnv:
    def __init__(self, fake_delay="0.02", default_agent="claude"):
        self.tmp = tempfile.mkdtemp(prefix="orchtest.")
        self.home = os.path.join(self.tmp, "homelocal", ".orch")
        self.remote_home = os.path.join(self.tmp, "homefake")
        os.makedirs(self.remote_home)
        self.ssh = os.path.join(self.tmp, "fake_ssh")
        with open(self.ssh, "w") as f:
            f.write(FAKE_SSH)
        os.chmod(self.ssh, 0o755)
        self.config = os.path.join(self.tmp, "servers.json")
        with open(self.config, "w") as f:
            json.dump({"servers": [{"key": "gpu-c", "label": "gpu-c", "ssh": None},
                                   {"key": "fake", "label": "fake", "ssh": "nobody@fake-host"}]}, f)
        self.env = dict(os.environ)
        self.env.update({
            "ORCH_HOME": self.home,
            "ORCH_STATE_DIR": os.path.join(self.tmp, "state"),
            "ORCH_ARCHIVE_DIR": os.path.join(self.tmp, "archive"),
            "ORCH_CONFIG": self.config,
            "ORCH_CLAUDE_BIN": FAKE_CLAUDE,
            "ORCH_AGY_BIN": FAKE_AGY,
            "ORCH_SSH": self.ssh,
            "ORCH_SSH_CONTROL_DIR": os.path.join(self.tmp, "cm"),
            "ORCH_WAIT_INTERVAL": "0.1",
            "FAKE_CLAUDE_DELAY": fake_delay,
            "FAKE_AGY_DELAY": fake_delay,
            "FAKE_REMOTE_HOME": self.remote_home,
            "FAKE_SSH_LOG": os.path.join(self.tmp, "ssh.log"),
            "TMUX": "/tmp/tmux-fake,1,0", "TMUX_PANE": "%9",
        })
        # 이 시험을 하네스 작업 세션 안에서 돌려도 바깥 세션 값이 새지 않게
        for k in ("FAKE_CLAUDE_MODE", "FAKE_AGY_MODE", "FAKE_AGY_UNAUTH", "FAKE_SETTINGS_IGNORED",
                  "ORCH_AGENT_CONFIG", "ORCH_REPO", "ORCH_RUN_DIR", "ORCH_RUN_ID",
                  "ORCH_SERVER", "ORCH_NOT_ORCHESTRATOR"):
            self.env.pop(k, None)
        if default_agent is not None:
            self.agent_config = os.path.join(self.tmp, "agent.json")
            with open(self.agent_config, "w") as f:
                json.dump({"agent": default_agent, "agy_model": "gemini-4-carbon-medium",
                           "claude_model": "opus", "claude_effort": "medium"}, f)
            self.env["ORCH_AGENT_CONFIG"] = self.agent_config

    def orch(self, *args, check=True, timeout=60, input=None):
        p = subprocess.run([sys.executable, ORCH] + list(args), env=self.env, input=input,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, text=True)
        if check and p.returncode != 0:
            raise AssertionError("orch %s 실패(%d)\nstdout=%s\nstderr=%s" % (args, p.returncode, p.stdout, p.stderr))
        return p

    def orch_json(self, *args, **kw):
        return json.loads(self.orch(*(list(args) + ["--json"]), **kw).stdout)

    def brief(self, text, name="brief.md"):
        p = os.path.join(self.tmp, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def spawn(self, mode="ok", server="gpu-c", name="t", extra=(), cwd=None):
        b = self.brief("시험 지시서\nFAKE_MODE: %s\n" % mode, name="brief-%s-%s.md" % (name, mode))
        args = ["spawn", server, name, "--brief", b, "--cwd", cwd or os.path.join(self.tmp, "work")] + list(extra)
        return self.orch(*args).stdout.strip()

    def run_dir(self, rid, server="gpu-c"):
        base = self.home if server == "gpu-c" else os.path.join(self.remote_home, ".orch")
        return os.path.join(base, "runs", rid)

    def status(self, rid, server="gpu-c"):
        with open(os.path.join(self.run_dir(rid, server), "status.json")) as f:
            return json.load(f)

    def events(self, rid, server="gpu-c"):
        with open(os.path.join(self.run_dir(rid, server), "events.jsonl")) as f:
            return [json.loads(l) for l in f if l.strip()]

    def wait_for(self, fn, timeout=15, interval=0.05):
        end = time.time() + timeout
        while time.time() < end:
            try:
                v = fn()
                if v:
                    return v
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(interval)
        raise AssertionError("시간 안에 조건이 되지 않음")

    def kill_leftovers(self):
        """시험이 남긴 프로세스 정리(ORCH_RUN_DIR 이 이 임시 폴더인 것만)."""
        me = os.getpid()
        for name in os.listdir("/proc"):
            if not name.isdigit() or int(name) == me:
                continue
            try:
                with open("/proc/%s/environ" % name, "rb") as f:
                    env = f.read()
            except OSError:
                continue
            if self.tmp.encode() in env:  # 이 시험이 띄운 것만 환경 변수에 임시 폴더가 있다
                try:
                    os.kill(int(name), 9)
                except OSError:
                    pass

    def close(self):
        self.kill_leftovers()
        shutil.rmtree(self.tmp, ignore_errors=True)


class EnvCase(unittest.TestCase):
    fake_delay = "0.02"

    def setUp(self):
        self.e = OrchEnv(self.fake_delay)
        self.e.orch("deploy")

    def tearDown(self):
        self.e.close()


class TestEnv(EnvCase):
    def test_deploy_puts_files_only_under_orch_home(self):
        for base in (self.e.home, os.path.join(self.e.remote_home, ".orch")):
            self.assertTrue(os.path.exists(os.path.join(base, "bin", "orch-run")))
            self.assertTrue(os.path.exists(os.path.join(base, "bin", "orch-agent")))
            self.assertTrue(os.path.isdir(os.path.join(base, "runs")))
        with open(os.path.join(self.e.home, "server.json")) as f:
            self.assertEqual(json.load(f)["key"], "gpu-c")
        with open(os.path.join(self.e.remote_home, ".orch", "server.json")) as f:
            self.assertEqual(json.load(f)["key"], "fake")
        # 원격 HOME 에는 .orch 말고 아무것도 만들지 않는다
        self.assertEqual(sorted(os.listdir(self.e.remote_home)), [".orch"])


if __name__ == "__main__":
    unittest.main()
