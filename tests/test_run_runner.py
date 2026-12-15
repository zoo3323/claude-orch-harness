"""orch-run 실행기 시험(가짜 claude, 임시 ORCH_HOME)."""
import io
import json
import os
import subprocess
import sys
import tarfile
import unittest

from test_cli_env import EnvCase


def rf(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def make_tar(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, text in files.items():
            data = text.encode()
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


class RunCase(EnvCase):
    def run_tool(self, *args, data=None):
        return subprocess.run([sys.executable, os.path.join(self.e.home, "bin", "orch-run")] + list(args),
                              input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.e.env)

    def calls(self, rid):
        return [json.loads(l) for l in rf(os.path.join(self.e.run_dir(rid), "fake_calls.jsonl")).splitlines()]


class TestRunnerLaunch(RunCase):
    def test_claude_options_env_and_detach(self):
        rid = self.e.spawn("long", name="opts", extra=["--model", "sonnet", "--effort", "low"])
        rd = self.e.run_dir(rid)
        self.e.wait_for(lambda: os.path.exists(os.path.join(rd, "fake_child.pid")))
        c = self.calls(rid)[0]
        a = c["argv"]
        self.assertEqual(a[0], "-p")
        for flag, val in (("--model", "sonnet"), ("--effort", "low"), ("--permission-mode", "auto"),
                          ("--output-format", "stream-json"), ("--permission-prompts", "none"),
                          ("--settings", os.path.join(rd, "settings.json"))):
            self.assertEqual(a[a.index(flag) + 1], val)
        self.assertIn("--verbose", a)
        self.assertIn("--include-hook-events", a)
        self.assertIn("--append-system-prompt", a)
        meta = json.loads(rf(os.path.join(rd, "meta.json")))
        self.assertEqual(a[a.index("--session-id") + 1], meta["session_id"])
        self.assertEqual(c["session_id"], meta["session_id"])
        # TMUX 는 지우고, 하네스 변수는 넣는다
        self.assertIsNone(c["env"]["TMUX"])
        self.assertIsNone(c["env"]["TMUX_PANE"])
        self.assertEqual(c["env"]["ORCH_RUN_DIR"], rd)
        self.assertEqual(c["env"]["ORCH_RUN_ID"], rid)
        self.assertEqual(c["env"]["ORCH_SERVER"], "gpu-c")
        self.assertEqual(c["cwd"], os.path.join(self.e.tmp, "work"))
        self.assertIn("FAKE_MODE: long", c["prompt_head"])  # 지시서가 첫 프롬프트
        # 실행기는 자기 세션의 우두머리이고 표준 입력은 /dev/null(터미널과 떨어짐)
        sup = self.e.status(rid)["pid"]
        stat = rf("/proc/%d/stat" % sup).rsplit(")", 1)[1].split()
        self.assertEqual(int(stat[3]), sup)  # sid == pid
        self.assertEqual(os.readlink("/proc/%d/fd/0" % sup), "/dev/null")
        self.assertEqual(int(stat[4]), 0)  # 제어 터미널 없음 (tty_nr)
        self.e.orch("stop", rid)

    def test_raw_and_events_written(self):
        rid = self.e.spawn("ok", name="files")
        self.e.orch("wait", rid)
        rd = self.e.run_dir(rid)
        raw = rf(os.path.join(rd, "raw.jsonl")).splitlines()
        self.assertTrue(any('"type": "result"' in l for l in raw))
        for e in self.e.events(rid):
            self.assertLessEqual(len(e["summary"]), 200)
            self.assertLessEqual(len(e.get("detail", "")), 4000)
            self.assertRegex(e["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        st = self.e.status(rid)
        for k in ("id", "state", "pid", "started_at", "updated_at", "ended_at", "last_activity_at", "current",
                  "turns", "cost_usd", "exit_code", "result_present", "verify", "needs_human"):
            self.assertIn(k, st)
        self.assertLessEqual(len(st["current"]), 80)
        self.assertEqual(st["cost_usd"], 0.05)

    def test_placeholders_filled_on_server(self):
        rid = "ph-0a0a"
        meta = {"id": rid, "server": "gpu-c", "name": "ph", "task": None, "kind": "work", "model": "opus",
                "effort": "medium", "gpu": False, "cwd": os.path.join(self.e.tmp, "w2"),
                "session_id": "00000000-0000-4000-8000-000000000000", "sandbox": True,
                "review_of": None, "created_at": "2026-12-09T00:00:00+09:00"}
        settings = ('{"x": "{{HOME}}/.orch/hooks/a.py", "w": ["{{CWD}}", "{{RUN_DIR}}"], "s": "{{SERVER}}", '
                    '"autoMode": {"hard_deny": ["$defaults", "표식 {{SERVER}}"]}}')
        p = self.run_tool("spawn", rid, data=make_tar({"meta.json": json.dumps(meta), "brief.md": "FAKE_MODE: ok",
                                                       "settings.json": settings, "rules.md": "규칙 {{RUN_ID}}"}))
        self.assertEqual(p.returncode, 0, p.stderr)
        rd = self.e.run_dir(rid)
        s = json.loads(rf(os.path.join(rd, "settings.json")))
        self.assertEqual(s["x"], os.path.expanduser("~") + "/.orch/hooks/a.py")
        self.assertEqual(s["w"], [meta["cwd"], rd])
        self.assertEqual(s["s"], "gpu-c")
        self.assertEqual(rf(os.path.join(rd, "rules.md")), "규칙 ph-0a0a")
        self.e.orch("wait", rid)

    def test_bad_input_rejected(self):
        self.assertNotEqual(self.run_tool("spawn", "Bad_ID", data=b"").returncode, 0)
        self.assertNotEqual(self.run_tool("status", "../etc-0000").returncode, 0)
        evil = make_tar({"../evil.txt": "x"})
        p = self.run_tool("spawn", "evil-0000", data=evil)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.e.home, "evil.txt")))
        rid = self.e.spawn("ok", name="dup")
        self.e.orch("wait", rid)
        p = self.run_tool("spawn", rid, data=make_tar({"meta.json": "{}"}))
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("이미 있는", p.stderr.decode())


class TestRunnerStates(RunCase):
    def test_question_is_waiting(self):
        rid = self.e.spawn("question", name="q")
        self.e.orch("wait", rid, check=False)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "waiting")
        self.assertEqual(st["needs_human"][0]["kind"], "question")
        self.assertIn("어느 서버", st["needs_human"][0]["text"])

    def test_hook_block_is_recorded(self):
        rid = self.e.spawn("hook", name="h")
        self.e.orch("wait", rid)
        hooks = [e for e in self.e.events(rid) if e["kind"] == "hook"]
        self.assertEqual(len(hooks), 1)
        self.assertIn("Stop", hooks[0]["summary"])
        self.assertIn("result.md 가 없습니다", hooks[0]["summary"])

    def test_error_result_is_failed(self):
        rid = self.e.spawn("error", name="err")
        self.e.orch("wait", rid, check=False)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "failed")
        self.assertIn("error", [e["kind"] for e in self.e.events(rid)])

    def test_verify_written_by_hook_is_kept_and_fails(self):
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.3"
        rid = self.e.spawn("ok", name="ver")
        path = os.path.join(self.e.run_dir(rid), "status.json")
        self.e.wait_for(lambda: self.e.status(rid)["state"] == "running")
        # 훅처럼 verify 만 고친다
        st = self.e.status(rid)
        st["verify"] = {"state": "fail", "at": "2026-12-09T00:00:00+09:00", "detail": "테스트 실패"}
        tmp = path + ".hook"
        with open(tmp, "w") as f:
            json.dump(st, f)
        os.replace(tmp, path)
        self.e.orch("wait", rid, check=False)
        st = self.e.status(rid)
        self.assertEqual(st["verify"]["state"], "fail")
        self.assertEqual(st["state"], "failed")
        self.assertIn("검증", st["current"])

    def test_stop_then_send_restarts(self):
        rid = self.e.spawn("long", name="again")
        self.e.wait_for(lambda: os.path.exists(os.path.join(self.e.run_dir(rid), "fake_child.pid")))
        self.e.orch("stop", rid)
        self.e.orch("send", rid, "다시 해")
        self.e.orch("wait", rid)
        self.assertEqual(self.e.status(rid)["state"], "done")


def pid_gone(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return True
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


class TestRunnerLingerAfterResult(RunCase):
    """result 를 낸 뒤 끝나지 않는 claude 는 ORCH_RESULT_GRACE 초 뒤 실행기가 끝내고 result 로 상태를 정한다."""

    def setUp(self):
        super().setUp()
        self.e.env["ORCH_RESULT_GRACE"] = "1"

    def pids(self, rid):
        return [int(rf(os.path.join(self.e.run_dir(rid), "fake_linger.pid")))]

    def test_linger_success_is_done(self):
        rid = self.e.spawn("linger", name="lg")
        p = self.e.orch("wait", rid, "--timeout", "30")
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done", p.stdout)
        self.assertEqual(st["exit_code"], 0)
        self.assertTrue(st["result_present"])
        summ = [e["summary"] for e in self.e.events(rid)]
        self.assertTrue(any("끝나지 않아 실행기가 끝냄" in s for s in summ), summ)
        for pid in self.pids(rid):
            self.e.wait_for(lambda pid=pid: pid_gone(pid), timeout=5)

    def test_linger_error_result_is_failed(self):
        rid = self.e.spawn("lingererr", name="lge")
        self.e.orch("wait", rid, "--timeout", "30", check=False)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "failed")
        self.assertIn("오류", st["current"])

    def test_linger_then_queued_message_runs(self):
        self.e.env["ORCH_RESULT_GRACE"] = "2"
        rid = self.e.spawn("linger", name="lgq")
        rd = self.e.run_dir(rid)
        self.e.wait_for(lambda: os.path.exists(os.path.join(rd, "fake_linger.pid")))
        r = json.loads(self.e.orch("send", rid, "이어서", "--json").stdout)
        self.assertTrue(r["queued"])
        self.e.orch("wait", rid, "--timeout", "30")
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(len(self.calls(rid)), 2)  # 남은 claude 를 끝낸 뒤 줄 세운 메시지로 이어 돎
        self.assertTrue(self.calls(rid)[1]["resume"])

    def test_no_reap_before_grace(self):
        self.e.env["ORCH_RESULT_GRACE"] = "60"
        rid = self.e.spawn("linger", name="lgn")
        rd = self.e.run_dir(rid)
        self.e.wait_for(lambda: os.path.exists(os.path.join(rd, "fake_linger.pid")))
        import time
        time.sleep(1.5)
        self.assertEqual(self.e.status(rid)["state"], "running")
        self.assertFalse(any("끝나지 않아" in e["summary"] for e in self.e.events(rid)))
        self.e.orch("stop", rid)
        self.assertEqual(self.e.status(rid)["state"], "stopped")

    def run_waiting(self, mode, expect_current):
        """result 뒤 조용히 기다리는 정상 세션은 한도(1초)를 넘겨도 죽이지 않고 끝까지 간다."""
        self.e.env["FAKE_BG_SECONDS"] = "4"
        rid = self.e.spawn(mode, name=mode)
        rd = self.e.run_dir(rid)
        self.e.wait_for(lambda: os.path.exists(os.path.join(rd, "fake_bg.pid")))
        # 대기 중: state 는 running 그대로, 지금 칸에 대기 까닭
        cur = self.e.wait_for(lambda: (lambda s: s["state"] == "running" and expect_current in (s.get("current") or "")
                                       and s.get("current"))(self.e.status(rid)), timeout=4)
        self.assertIn("턴 끝", cur)
        self.e.orch("wait", rid, "--timeout", "30")
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["exit_code"], 0)
        self.assertIn("다시 깨어나", rf(os.path.join(rd, "result.md")))
        summ = [e["summary"] for e in self.e.events(rid)]
        self.assertFalse(any("실행기가 끝냄" in s for s in summ), summ)
        self.assertEqual(len([s for s in summ if s.startswith("턴 끝")]), 2)   # result 두 번
        self.assertEqual(len(self.calls(rid)), 1)                              # 같은 claude 프로세스 하나
        return summ

    def test_background_task_wait_is_not_killed(self):
        summ = self.run_waiting("bgwait", "백그라운드 대기")
        self.assertTrue(any(s.startswith("백그라운드 작업 1개") for s in summ), summ)
        self.assertTrue(any(s.startswith("백그라운드 작업 0개") for s in summ), summ)

    def test_child_process_without_events_is_not_killed(self):
        self.run_waiting("bgquiet", "자식 프로세스")

    def test_scheduled_wakeup_is_not_killed(self):
        # 여유 0초: 요청한 1초가 아니라 결과 글의 "(in 4s)" 를 믿어야 죽이지 않는다
        self.e.env["ORCH_WAKE_MARGIN"] = "0"
        self.run_waiting("wakeup", "예약 깨우기 대기")


class TestWaitReasonUnit(unittest.TestCase):
    """진짜 claude 2.1.341 에서 받아 적은 사건 모양으로 대기 판단을 확인한다."""

    def sup(self):
        import importlib.machinery
        import importlib.util
        import tempfile
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "remote", "orch-run")
        loader = importlib.machinery.SourceFileLoader("orch_run_t", path)
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("orch_run_t", loader))
        loader.exec_module(mod)
        s = mod.Supervisor.__new__(mod.Supervisor)
        s.rdir = tempfile.mkdtemp(prefix="orchwr.")
        self.addCleanup(__import__("shutil").rmtree, s.rdir, True)
        s.bg_tasks, s.wake_at, s.crons = {}, None, 0
        return s

    def test_real_event_shapes(self):
        s = self.sup()
        self.assertIsNone(s.wait_reason(children=False))
        s.track_background("background_tasks_changed", {"tasks": [
            {"task_id": "bzccijotc", "run_id": "0mxgpphom-6257b324", "task_type": "local_bash",
             "description": "Run sleep 25 then echo bgdone in background", "start_time": 1796856065734}]})
        s.track_background("task_started", {"task_id": "bzccijotc", "is_backgrounded": True,
                                            "description": "Run sleep 25 then echo bgdone in background",
                                            "task_type": "local_bash"})
        self.assertIn("백그라운드 대기(1개", s.wait_reason(children=False))
        s.track_background("task_updated", {"task_id": "bzccijotc", "patch": {"status": "completed"}})
        self.assertIsNone(s.wait_reason(children=False))
        # 목록이 오면 목록이 우선(비면 끝)
        s.track_background("task_started", {"task_id": "a5f8393cb43b02cff", "is_backgrounded": True,
                                            "description": "Background sleep 30 check", "task_type": "local_agent"})
        s.track_background("background_tasks_changed", {"tasks": []})
        self.assertIsNone(s.wait_reason(children=False))
        # 예약 깨우기: 결과 글의 실제 남은 초를 믿는다
        s.note_schedule_result("ScheduleWakeup", "Next wakeup scheduled for 08:10:00 (in 94s). If you owe ...")
        self.assertIn("예약 깨우기 대기", s.wait_reason(children=False))
        s.wake_at = 0
        self.assertIsNone(s.wait_reason(children=False))
        # cron 은 지울 때까지 대기
        s.note_schedule_result("CronCreate", "Scheduled job abc")
        self.assertIn("cron", s.wait_reason(children=False))
        s.note_schedule_result("CronDelete", "Deleted")
        self.assertIsNone(s.wait_reason(children=False))


if __name__ == "__main__":
    unittest.main()
