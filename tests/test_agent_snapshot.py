"""orch-agent 시험: snapshot, run, doctor, 죽은 실행기 보정."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import time
import unittest

from test_cli_env import EnvCase


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(data if isinstance(data, str) else json.dumps(data))


def dead_pid():
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


class AgentCase(EnvCase):
    def agent(self, *args, env=None):
        p = subprocess.run([sys.executable, os.path.join(self.e.home, "bin", "orch-agent")] + list(args),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env or self.e.env, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def fake_run(self, rid, state="running", pid=None, n_events=3, updated_at=None):
        rd = os.path.join(self.e.home, "runs", rid)
        write(os.path.join(rd, "meta.json"), {"id": rid, "server": "gpu-c", "name": rid[:-5], "gpu": False})
        write(os.path.join(rd, "status.json"), {
            "id": rid, "state": state, "pid": pid, "started_at": "2026-12-09T10:00:00+09:00",
            "updated_at": updated_at or "2026-12-09T10:00:00+09:00", "ended_at": None,
            "last_activity_at": None, "current": "x", "turns": 0, "cost_usd": 0, "exit_code": None,
            "result_present": False, "verify": {"state": "none", "at": None, "detail": ""}, "needs_human": []})
        write(os.path.join(rd, "events.jsonl"), "".join(
            json.dumps({"ts": "2026-12-09T10:00:00+09:00", "kind": "note", "summary": "e%d" % i}) + "\n"
            for i in range(n_events)))
        write(os.path.join(rd, "brief.md"), "지시")
        return rd


class TestSnapshot(AgentCase):
    def test_shape(self):
        rid = self.e.spawn("ok", name="snap")
        self.e.orch("wait", rid)
        s = self.agent("snapshot")
        for k in ("server", "host", "ts", "agent_version", "claude_version", "resources", "runs"):
            self.assertIn(k, s)
        self.assertEqual(s["server"], "gpu-c")
        self.assertEqual(s["agent_version"], 1)
        self.assertEqual(s["claude_version"], "9.9.9")
        r = s["resources"]
        for k in ("cpu_pct", "load1", "cores", "mem_used_gb", "mem_total_gb", "disk_free_gb", "disk_total_gb", "gpu"):
            self.assertIn(k, r)
        self.assertTrue(0 <= r["cpu_pct"] <= 100)
        self.assertGreater(r["mem_total_gb"], 0)
        self.assertEqual(len(s["runs"]), 1)
        run = s["runs"][0]
        self.assertEqual(run["meta"]["id"], rid)
        self.assertEqual(run["status"]["state"], "done")
        self.assertEqual(len(run["recent_events"]), 5)
        self.assertEqual(run["recent_events"][-1]["kind"], "note")

    def test_no_nvidia_smi(self):
        env = dict(self.e.env, PATH="/nonexistent")
        s = self.agent("snapshot", env=env)
        self.assertIsNone(s["resources"]["gpu"])

    def test_gpu_when_present(self):
        if not any(os.path.exists(os.path.join(d, "nvidia-smi")) for d in os.environ.get("PATH", "").split(":")):
            self.skipTest("nvidia-smi 없음")
        g = self.agent("snapshot")["resources"]["gpu"]
        for k in ("name", "util_pct", "mem_used_mb", "mem_total_mb", "temp_c", "procs"):
            self.assertIn(k, g)

    def test_run_detail_limits_events(self):
        self.fake_run("many-0001", state="done", n_events=400)
        d = self.agent("run", "many-0001")
        self.assertEqual(sorted(d), ["brief", "events", "meta", "result", "status"])
        self.assertEqual(len(d["events"]), 300)
        self.assertEqual(d["events"][-1]["summary"], "e399")
        self.assertEqual(d["brief"], "지시")
        self.assertIsNone(d["result"])

    def test_doctor_hides_account(self):
        d = self.agent("doctor")
        self.assertEqual(d["login"], {"logged_in": True, "method": "fake"})
        self.assertTrue(d["deployed"]["bin/orch-run"])


class TestDeadRunnerFix(AgentCase):
    def test_dead_pid_becomes_failed(self):
        rd = self.fake_run("dead-0001", pid=dead_pid())
        s = self.agent("snapshot")
        st = [r for r in s["runs"] if r["meta"]["id"] == "dead-0001"][0]["status"]
        self.assertEqual(st["state"], "failed")
        self.assertIsNotNone(st["ended_at"])
        with open(os.path.join(rd, "status.json")) as f:
            self.assertEqual(json.load(f)["state"], "failed")  # 파일도 고침

    def test_reused_pid_not_runner_becomes_failed(self):
        # 살아 있지만 orch-run 이 아닌 프로세스(이 시험 프로세스)
        self.fake_run("reuse-0001", pid=os.getpid())
        self.assertEqual(self.agent("run", "reuse-0001")["status"]["state"], "failed")

    def test_just_spawned_without_pid_is_left_alone(self):
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        now = now[:-2] + ":" + now[-2:]
        self.fake_run("fresh-0001", state="starting", pid=None, updated_at=now)
        self.assertEqual(self.agent("run", "fresh-0001")["status"]["state"], "starting")

    def test_live_runner_untouched_and_killed_runner_fixed(self):
        rid = self.e.spawn("long", name="live")
        rd = self.e.run_dir(rid)
        self.e.wait_for(lambda: os.path.exists(os.path.join(rd, "fake_child.pid")))
        self.assertEqual(self.agent("run", rid)["status"]["state"], "running")
        sup = self.e.status(rid)["pid"]
        os.kill(sup, 9)
        self.e.wait_for(lambda: not os.path.exists("/proc/%d" % sup) or
                        open("/proc/%d/stat" % sup).read().rsplit(")", 1)[1].split()[0] == "Z")
        self.assertEqual(self.agent("run", rid)["status"]["state"], "failed")
        self.assertIn("실행기", self.e.events(rid)[-1]["summary"])
        self.e.kill_leftovers()


class TestOurs(AgentCase):
    def test_proc_is_ours_by_env(self):
        path = os.path.join(self.e.home, "bin", "orch-agent")
        loader = importlib.machinery.SourceFileLoader("orch_agent_t", path)
        spec = importlib.util.spec_from_loader("orch_agent_t", loader)
        mod = importlib.util.module_from_spec(spec)
        old = os.environ.get("ORCH_HOME")
        os.environ["ORCH_HOME"] = self.e.home
        try:
            loader.exec_module(mod)
            env = dict(self.e.env, ORCH_RUN_DIR=os.path.join(self.e.home, "runs", "x-0000"))
            p = subprocess.Popen(["sleep", "5"], env=env)
            q = subprocess.Popen(["sleep", "5"], env={"PATH": "/usr/bin:/bin"})
            try:
                self.assertTrue(mod.proc_is_ours(p.pid))
                self.assertFalse(mod.proc_is_ours(q.pid))
            finally:
                p.kill()
                q.kill()
                p.wait()
                q.wait()
        finally:
            if old is None:
                os.environ.pop("ORCH_HOME", None)
            else:
                os.environ["ORCH_HOME"] = old


if __name__ == "__main__":
    unittest.main()
