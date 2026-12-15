"""hooks/orch_status.py 의 Claude/agy 겸용 동작 시험.

ORCH_STATE_FILE 로 임시 상태 파일을 가리켜 진짜 state/orchestrator.json 을 건드리지 않는다.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "hooks", "orch_status.py")
AGY_HOOKS = os.path.join(ROOT, ".agents", "hooks.json")
REAL_STATE = os.path.join(ROOT, "state", "orchestrator.json")


def real_state_stamp():
    try:
        st = os.stat(REAL_STATE)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


class OrchStatusDualTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state", "orchestrator.json")
        self.real_before = real_state_stamp()

    def tearDown(self):
        self.tmp.cleanup()
        self.assertEqual(real_state_stamp(), self.real_before, "진짜 상태 파일이 바뀌었다")

    def run_hook(self, payload=None, env_extra=None, raw=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_")}
        env["ORCH_STATE_FILE"] = self.state
        env.update(env_extra or {})
        data = raw if raw is not None else json.dumps(payload).encode()
        p = subprocess.run([sys.executable, HOOK], input=data, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        self.assertEqual(p.returncode, 0)
        return p

    def read(self):
        with open(self.state, encoding="utf-8") as f:
            return json.load(f)

    def assert_agy_out(self, p):
        self.assertEqual(p.stdout, b"{}\n")
        self.assertEqual(json.loads(p.stdout), {})

    # Claude 입력
    def test_claude_user_prompt_submit(self):
        p = self.run_hook({"hook_event_name": "UserPromptSubmit", "session_id": "c1"})
        self.assertEqual(p.stdout, b"")
        d = self.read()
        self.assertEqual((d["state"], d["current"], d["session_id"]),
                         ("working", "새 지시 처리 시작", "c1"))

    def test_claude_post_tool_use(self):
        p = self.run_hook({"hook_event_name": "PostToolUse", "session_id": "c1",
                           "tool_name": "Read",
                           "tool_input": {"file_path": os.path.expanduser("~/a/b.py")}})
        self.assertEqual(p.stdout, b"")
        d = self.read()
        self.assertEqual((d["state"], d["current"]), ("working", "Read: ~/a/b.py"))

    def test_claude_stop(self):
        p = self.run_hook({"hook_event_name": "Stop", "session_id": "c1"})
        self.assertEqual(p.stdout, b"")
        d = self.read()
        self.assertEqual((d["state"], d["current"]), ("waiting", "지시 기다림"))

    def test_claude_worker_ignored(self):
        p = self.run_hook({"hook_event_name": "Stop", "session_id": "c1"},
                          {"ORCH_RUN_DIR": self.tmp.name})
        self.assertEqual(p.stdout, b"")
        self.assertFalse(os.path.exists(self.state))

    # agy 입력
    def test_agy_session_start(self):
        p = self.run_hook({"hookEventName": "SessionStart", "conversationId": "g1",
                           "cwd": ROOT})
        self.assert_agy_out(p)
        d = self.read()
        self.assertEqual((d["state"], d["current"], d["session_id"]),
                         ("waiting", "지시 기다림", "g1"))

    def test_agy_pre_invocation(self):
        # protojson 은 invocationNum 0 을 뺄 수 있다
        p = self.run_hook({"hookEventName": "PreInvocation", "conversationId": "g1",
                           "lastUserInput": "hi"})
        self.assert_agy_out(p)
        d = self.read()
        self.assertEqual((d["state"], d["current"]), ("working", "새 지시 처리 시작"))
        # 이어지는 호출은 지금 하는 일을 유지한다
        self.run_hook({"hookEventName": "PostToolUse", "conversationId": "g1",
                       "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}})
        p = self.run_hook({"hookEventName": "PreInvocation", "conversationId": "g1",
                           "invocationNum": 2})
        self.assert_agy_out(p)
        d = self.read()
        self.assertEqual((d["state"], d["current"]), ("working", "run_command: ls"))
        p = self.run_hook({"hookEventName": "PreInvocation", "conversationId": "g1",
                           "invocationNum": 0})
        self.assertEqual(self.read()["current"], "새 지시 처리 시작")

    def test_agy_post_tool_use(self):
        home = os.path.expanduser("~")
        p = self.run_hook({"hookEventName": "PostToolUse", "conversationId": "g1",
                           "toolCall": {"id": "t1", "name": "view_file",
                                        "args": {"AbsolutePath": home + "/x/y.md"}}})
        self.assert_agy_out(p)
        d = self.read()
        self.assertEqual((d["state"], d["current"], d["session_id"]),
                         ("working", "view_file: ~/x/y.md", "g1"))
        self.run_hook({"hookEventName": "PostToolUse", "conversationId": "g1",
                       "toolCall": {"name": "run_command",
                                    "args": {"CommandLine": "echo " + "a" * 200,
                                             "toolSummary": "긴 명령 실행"}}})
        self.assertEqual(self.read()["current"], "긴 명령 실행")
        self.run_hook({"hookEventName": "PostToolUse", "conversationId": "g1",
                       "toolCall": {"name": "run_command",
                                    "args": {"CommandLine": "echo " + "a" * 200}}})
        cur = self.read()["current"]
        self.assertEqual(len(cur), 80)
        self.assertTrue(cur.startswith("run_command: echo a") and cur.endswith("…"))
        self.run_hook({"hookEventName": "PostToolUse", "conversationId": "g1",
                       "toolCall": {"name": "search_web", "args": {"query": "agy hooks"}}})
        self.assertEqual(self.read()["current"], "search_web: agy hooks")
        self.run_hook({"hookEventName": "PostToolUse", "conversationId": "g1",
                       "toolCall": {"name": "list_dir", "args": {}}})
        self.assertEqual(self.read()["current"], "list_dir")

    def test_agy_stop(self):
        self.run_hook({"hookEventName": "PreInvocation", "conversationId": "g1"})
        p = self.run_hook({"hookEventName": "Stop", "conversationId": "g1"})
        self.assert_agy_out(p)
        d = self.read()
        self.assertEqual((d["state"], d["current"]), ("waiting", "지시 기다림"))

    def test_agy_ignored_still_prints_empty_object(self):
        for env in ({"ORCH_RUN_DIR": self.tmp.name}, {"ORCH_NOT_ORCHESTRATOR": "1"}):
            p = self.run_hook({"hookEventName": "Stop", "conversationId": "g1"}, env)
            self.assert_agy_out(p)
            self.assertFalse(os.path.exists(self.state))

    def test_agy_unwritable_still_prints_empty_object(self):
        blocker = os.path.join(self.tmp.name, "state")
        with open(blocker, "w") as f:
            f.write("x")
        p = self.run_hook({"hookEventName": "Stop", "conversationId": "g1"})
        self.assert_agy_out(p)

    def test_bad_json_exits_zero_silently(self):
        p = self.run_hook(raw=b"{not json")
        self.assertEqual(p.stdout, b"")
        self.assertFalse(os.path.exists(self.state))
        p = self.run_hook(raw=b"[1, 2]")
        self.assertEqual(p.stdout, b"")
        self.assertFalse(os.path.exists(self.state))

    def test_agy_hooks_json(self):
        with open(AGY_HOOKS, encoding="utf-8") as f:
            cfg = json.load(f)
        spec = cfg["orch-status"]
        cmd = "/usr/bin/python3 ../hooks/orch_status.py"
        for ev in ("SessionStart", "PreInvocation", "Stop"):
            self.assertEqual(spec[ev], [{"type": "command", "command": cmd, "timeout": 5}])
        self.assertEqual(spec["PostToolUse"][0]["matcher"], "*")
        self.assertEqual(spec["PostToolUse"][0]["hooks"],
                         [{"type": "command", "command": cmd, "timeout": 5}])
        # 실행 디렉터리(.agents/) 기준 상대 경로가 훅 파일을 가리킨다
        self.assertTrue(os.path.samefile(
            os.path.join(ROOT, ".agents", "../hooks/orch_status.py"), HOOK))


if __name__ == "__main__":
    unittest.main()
