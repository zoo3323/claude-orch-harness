"""작업 세션 훅(remote/hooks) 시험. 훅을 실제 프로세스로 띄워 stdin JSON 을 넣는다."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STOP = os.path.join(ROOT, "remote", "hooks", "stop_gate.py")
EDIT = os.path.join(ROOT, "remote", "hooks", "post_edit_check.py")


def run_hook(script, payload, run_dir=None, extra_env=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_")}
    if run_dir is not None:
        env["ORCH_RUN_DIR"] = run_dir
    env.update(extra_env or {})
    return subprocess.run([sys.executable, script], input=json.dumps(payload).encode(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=60)


class RunDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = os.path.join(self.tmp.name, "run")
        self.cwd = os.path.join(self.tmp.name, "work")
        os.makedirs(self.run_dir)
        os.makedirs(self.cwd)
        with open(os.path.join(self.run_dir, "meta.json"), "w") as f:
            json.dump({"id": "t-0001", "cwd": self.cwd}, f)
        self.status = {"id": "t-0001", "state": "running", "turns": 3,
                       "verify": {"state": "none", "at": None, "detail": ""},
                       "needs_human": []}
        self.write("status.json", json.dumps(self.status))

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text, mode=None):
        p = os.path.join(self.run_dir, name)
        with open(p, "w") as f:
            f.write(text)
        if mode:
            os.chmod(p, mode)
        return p

    def read_status(self):
        with open(os.path.join(self.run_dir, "status.json")) as f:
            return json.load(f)

    def stop(self, active=False):
        return run_hook(STOP, {"hook_event_name": "Stop", "stop_hook_active": active,
                               "cwd": self.cwd}, self.run_dir)


class StopGateTest(RunDirCase):
    def test_no_run_dir_is_noop(self):
        p = run_hook(STOP, {"hook_event_name": "Stop"})
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stderr, b"")

    def test_missing_result_blocks(self):
        p = self.stop()
        self.assertEqual(p.returncode, 2)
        self.assertIn("result.md", p.stderr.decode())

    def test_empty_result_blocks(self):
        self.write("result.md", "  \n\n")
        self.assertEqual(self.stop().returncode, 2)

    def test_result_present_passes(self):
        self.write("result.md", "# 결과\n완료\n")
        p = self.stop()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.read_status()["verify"]["state"], "none")

    def test_verify_fail_blocks_and_records(self):
        self.write("result.md", "# 결과\n")
        self.write("verify.sh", "echo 검사-시작\necho 테스트3개중1개실패 >&2\nexit 3\n")
        p = self.stop()
        self.assertEqual(p.returncode, 2)
        err = p.stderr.decode()
        self.assertIn("테스트3개중1개실패", err)
        self.assertIn("종료 코드 3", err)
        st = self.read_status()
        self.assertEqual(st["verify"]["state"], "fail")
        self.assertIn("테스트3개중1개실패", st["verify"]["detail"])
        self.assertTrue(st["verify"]["at"])
        # 다른 필드는 그대로
        self.assertEqual(st["turns"], 3)
        self.assertEqual(st["state"], "running")

    def test_verify_pass_records(self):
        self.write("result.md", "# 결과\n")
        self.write("verify.sh", "test \"$(pwd)\" = \"%s\" && echo ok\n" % os.path.realpath(self.cwd))
        p = self.stop()
        self.assertEqual(p.returncode, 0, p.stderr)
        st = self.read_status()
        self.assertEqual(st["verify"]["state"], "pass")
        self.assertIn("ok", st["verify"]["detail"])

    def test_loop_guard_stops_after_8(self):
        codes = [self.stop(active=(i > 0)).returncode for i in range(10)]
        self.assertEqual(codes[:8], [2] * 8)
        self.assertEqual(codes[8], 0)

    def test_give_up_leaves_one_blocked(self):
        for i in range(9):
            self.stop(active=(i > 0))
        nh = self.read_status()["needs_human"]
        self.assertEqual([h["kind"] for h in nh], ["blocked"])
        self.assertIn("보고서가 없음", nh[0]["text"])
        self.assertTrue(nh[0]["ts"])
        # 다른 필드는 그대로
        self.assertEqual(self.read_status()["turns"], 3)

    def test_give_up_on_verify_says_verify(self):
        self.write("result.md", "보고서")
        self.write("verify.sh", "exit 1\n")
        for i in range(9):
            self.stop(active=(i > 0))
        nh = self.read_status()["needs_human"]
        self.assertEqual(len(nh), 1)
        self.assertIn("검증", nh[0]["text"])

    def test_loop_count_resets_when_not_active(self):
        for i in range(5):
            self.stop(active=(i > 0))
        self.assertEqual(self.stop(active=False).returncode, 2)

    def test_status_missing_is_not_created(self):
        os.unlink(os.path.join(self.run_dir, "status.json"))
        self.write("result.md", "x")
        self.write("verify.sh", "exit 0\n")
        self.assertEqual(self.stop().returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "status.json")))

    def test_bad_stdin_still_works(self):
        env = dict(os.environ, ORCH_RUN_DIR=self.run_dir)
        p = subprocess.run([sys.executable, STOP], input=b"not json", env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 2)


class PostEditTest(RunDirCase):
    def edit(self, path, tool="Edit", run_dir="__default__"):
        rd = self.run_dir if run_dir == "__default__" else run_dir
        return run_hook(EDIT, {"hook_event_name": "PostToolUse", "tool_name": tool,
                               "tool_input": {"file_path": path}, "cwd": self.cwd}, rd)

    def src(self, name, text):
        p = os.path.join(self.cwd, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_broken_py_blocks(self):
        p = self.edit(self.src("a.py", "def f(:\n    pass\n"))
        self.assertEqual(p.returncode, 2)
        self.assertIn("a.py", p.stderr.decode())
        self.assertFalse(os.path.exists(os.path.join(self.cwd, "__pycache__")))

    def test_good_py_passes(self):
        self.assertEqual(self.edit(self.src("a.py", "x = 1\n"), tool="Write").returncode, 0)

    def test_relative_path_uses_cwd(self):
        self.src("b.py", "if True\n")
        self.assertEqual(self.edit("b.py").returncode, 2)

    def test_broken_json_blocks(self):
        self.assertEqual(self.edit(self.src("a.json", '{"a": 1,}')).returncode, 2)

    def test_good_json_passes(self):
        self.assertEqual(self.edit(self.src("a.json", '{"a": 1}')).returncode, 0)

    def test_broken_sh_blocks(self):
        self.assertEqual(self.edit(self.src("a.sh", "if true; then\n echo x\n")).returncode, 2)

    def test_good_sh_passes(self):
        self.assertEqual(self.edit(self.src("a.sh", "echo hi\n")).returncode, 0)

    def test_other_ext_ignored(self):
        self.assertEqual(self.edit(self.src("a.md", "def f(:")).returncode, 0)

    def test_no_run_dir_is_noop(self):
        p = self.edit(self.src("a.py", "def f(:\n"), run_dir=None)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stderr, b"")


if __name__ == "__main__":
    unittest.main()
