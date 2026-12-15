"""오케스트레이터 상태 훅(hooks/orch_status.py) 시험.

훅은 저장소 기준 state/orchestrator.json 에 쓰므로, 훅 파일을 임시 폴더의 hooks/ 로
복사해서 돌린다(진짜 상태 파일을 건드리지 않게).
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "hooks", "orch_status.py")
SETTINGS = os.path.join(ROOT, ".claude", "settings.json")


class OrchStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.tmp.name, "hooks"))
        self.hook = os.path.join(self.tmp.name, "hooks", "orch_status.py")
        shutil.copy(HOOK, self.hook)
        self.state = os.path.join(self.tmp.name, "state", "orchestrator.json")

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, payload, env_extra=None, raw=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_")}
        env.update(env_extra or {})
        data = raw if raw is not None else json.dumps(payload).encode()
        t = time.monotonic()
        p = subprocess.run([sys.executable, self.hook], input=data, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        return p, time.monotonic() - t

    def read(self):
        with open(self.state) as f:
            return json.load(f)

    def check_format(self, d):
        self.assertEqual(set(d), {"state", "current", "last_activity_at", "session_id"})
        self.assertIn(d["state"], ("working", "waiting"))
        self.assertIsInstance(d["current"], str)
        self.assertLessEqual(len(d["current"]), 80)
        ts = datetime.datetime.fromisoformat(d["last_activity_at"])
        self.assertIsNotNone(ts.tzinfo)

    def test_prompt_then_tool_then_stop(self):
        p, _ = self.run_hook({"hook_event_name": "UserPromptSubmit", "session_id": "s1",
                              "prompt": "hello"})
        self.assertEqual(p.returncode, 0)
        d = self.read()
        self.check_format(d)
        self.assertEqual((d["state"], d["session_id"]), ("working", "s1"))

        self.run_hook({"hook_event_name": "PostToolUse", "session_id": "s1", "tool_name": "Bash",
                       "tool_input": {"command": "ls -la", "description": "파일 목록 보기"}})
        d = self.read()
        self.check_format(d)
        self.assertEqual(d["current"], "파일 목록 보기")

        self.run_hook({"hook_event_name": "PostToolUse", "session_id": "s1", "tool_name": "Read",
                       "tool_input": {"file_path": "/etc/hostname"}})
        self.assertEqual(self.read()["current"], "Read: /etc/hostname")

        self.run_hook({"hook_event_name": "Stop", "session_id": "s1"})
        d = self.read()
        self.check_format(d)
        self.assertEqual(d["state"], "waiting")

    def test_bash_without_description_and_long_text(self):
        self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                       "tool_input": {"command": "echo " + "x" * 300}})
        d = self.read()
        self.check_format(d)
        self.assertTrue(d["current"].startswith("Bash: echo"))

    def test_tool_without_target(self):
        self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "TodoWrite",
                       "tool_input": {"todos": []}})
        self.assertEqual(self.read()["current"], "TodoWrite")

    def test_worker_session_is_noop(self):
        p, _ = self.run_hook({"hook_event_name": "Stop"}, {"ORCH_RUN_DIR": "/tmp/x"})
        self.assertEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(self.state))

    def test_not_orchestrator_is_noop(self):
        p, _ = self.run_hook({"hook_event_name": "UserPromptSubmit", "session_id": "s"},
                             {"ORCH_NOT_ORCHESTRATOR": "1"})
        self.assertEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(self.state))
        # 1 이 아닌 값이면 평소처럼 쓴다
        self.run_hook({"hook_event_name": "UserPromptSubmit", "session_id": "s"}, {"ORCH_NOT_ORCHESTRATOR": "0"})
        self.assertTrue(os.path.exists(self.state))

    def test_bad_input_exits_zero(self):
        p, _ = self.run_hook(None, raw=b"{broken")
        self.assertEqual(p.returncode, 0)
        p, _ = self.run_hook(None, raw=b"")
        self.assertEqual(p.returncode, 0)

    def test_unwritable_state_exits_zero(self):
        open(os.path.join(self.tmp.name, "state"), "w").close()  # 폴더 자리에 파일
        p, _ = self.run_hook({"hook_event_name": "Stop"})
        self.assertEqual(p.returncode, 0)

    def test_fast(self):
        times = [self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                                "tool_input": {"description": "d"}})[1] for _ in range(5)]
        self.assertLess(min(times), 0.2, times)


class SettingsTest(unittest.TestCase):
    def test_strict_json_and_hooks(self):
        with open(SETTINGS) as f:
            d = json.loads(f.read())
        self.assertEqual(set(d), {"hooks"})
        self.assertEqual(set(d["hooks"]), {"UserPromptSubmit", "PostToolUse", "Stop"})
        for groups in d["hooks"].values():
            for g in groups:
                for h in g["hooks"]:
                    self.assertIn("orch_status.py", h["command"])


if __name__ == "__main__":
    unittest.main()
