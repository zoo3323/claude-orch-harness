"""web/server.py 시험. python3 -m unittest discover -s tests -p 'test_web_*.py'"""

import http.client
import json
import os
import queue
import shutil
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from web import server as ws  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures_web")


class Running:
    """시험용 서버를 빈 포트에 띄운다."""

    def __init__(self, **kw):
        kw.setdefault("interval", 0.2)
        self.httpd, self.hub = ws.make_server("127.0.0.1", 0, **kw)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1},
                                       daemon=True)
        self.thread.start()
        # 서버마다 한 번은 수집되기를 기다린다(되면 바로 나온다. 부하에서도 넉넉하게)
        deadline = time.time() + 20
        while time.time() < deadline:
            if all(e["agent"] != "unknown" or e["error"] for e in self.hub.entries.values()):
                break
            time.sleep(0.05)
        self.hub.assemble()

    def url(self, path):
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def get(self, path):
        try:
            with urllib.request.urlopen(self.url(path), timeout=5) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def json(self, path):
        code, body, _ = self.get(path)
        return code, json.loads(body)

    def close(self):
        self.hub.stop()
        self.httpd.shutdown()
        self.httpd.server_close()


def by_key(state):
    return {s["key"]: s for s in state["servers"]}


class StateFormatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Running(fixture=os.path.join(FIX, "busy"))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def test_top_level_keys(self):
        code, st = self.srv.json("/api/state")
        self.assertEqual(code, 200)
        for k in ("ts", "orchestrator", "needs_human", "tasks", "servers", "archived"):
            self.assertIn(k, st)
        self.assertEqual(set(st["orchestrator"]), {"state", "current", "last_activity_at"})
        self.assertEqual(st["orchestrator"]["state"], "working")
        self.assertEqual(len(st["tasks"]), 5)

    def test_servers(self):
        _, st = self.srv.json("/api/state")
        self.assertEqual([s["key"] for s in st["servers"]], ["gpu-c", "gpu-b", "gpu-a"])
        for s in st["servers"]:
            for k in ("key", "label", "reachable", "last_seen", "claude_version", "resources", "runs"):
                self.assertIn(k, s)
        srv = by_key(st)
        self.assertTrue(srv["gpu-c"]["reachable"])
        self.assertEqual(srv["gpu-c"]["agent"], "ok")
        self.assertEqual(len(srv["gpu-b"]["runs"]), 3)
        self.assertEqual(srv["gpu-b"]["resources"]["gpu"]["util_pct"], 87)
        # 닿지 않는 서버는 reachable false 이고 마지막 값을 유지한다
        self.assertFalse(srv["gpu-a"]["reachable"])
        self.assertIn("timed out", srv["gpu-a"]["error"])
        self.assertEqual(len(srv["gpu-a"]["runs"]), 1)
        self.assertTrue(srv["gpu-a"]["last_seen"])

    def test_needs_human(self):
        _, st = self.srv.json("/api/state")
        nh = st["needs_human"]
        self.assertEqual(len(nh), 2)
        for item in nh:
            for k in ("server", "run_id", "name", "ts", "kind", "text"):
                self.assertIn(k, item)
            self.assertEqual(item["server"], "gpu-b")
            self.assertEqual(item["run_id"], "bench-eval-3d07")
        self.assertEqual([x["kind"] for x in nh], ["permission", "question"])

    def test_archived(self):
        _, st = self.srv.json("/api/state")
        ids = [a["id"] for a in st["archived"]]
        self.assertEqual(ids, ["runner-3fa2", "probe-gpu-b-77de", "lit-survey-1a2b", "bench-old-0001"])
        for a in st["archived"]:
            for k in ("id", "server", "name", "task", "kind", "state", "ended_at"):
                self.assertIn(k, a)

    def test_relative_times_resolved(self):
        code, body, _ = self.srv.get("/api/state")
        self.assertNotIn(b'"@-', body)
        _, st = self.srv.json("/api/state")
        self.assertRegex(st["orchestrator"]["last_activity_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")

    def test_index_and_static(self):
        code, body, headers = self.srv.get("/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn(b"/static/app.js", body)
        for name in ("app.js", "app.css"):
            code, body, _ = self.srv.get("/static/" + name)
            self.assertEqual(code, 200, name)
        self.assertEqual(self.srv.get("/static/../server.py")[0], 404)
        self.assertEqual(self.srv.get("/nope")[0], 404)

    def test_font_served_cacheable(self):
        code, body, headers = self.srv.get("/static/fonts/PretendardVariable.woff2")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Content-Type"], "font/woff2")
        self.assertIn("max-age", headers["Cache-Control"])
        self.assertEqual(body[:4], b"wOF2")
        _, _, h = self.srv.get("/static/app.css")
        self.assertEqual(h["Cache-Control"], "no-store")
        for bad in ("/static/fonts/../app.css", "/static/fonts/.x", "/static/other/app.css",
                    "/static/fonts/fonts/x.woff2"):
            self.assertEqual(self.srv.get(bad)[0], 404, bad)

    def test_no_external_assets(self):
        for name in os.listdir(os.path.join(ROOT, "web", "static")):
            if not os.path.isfile(os.path.join(ROOT, "web", "static", name)):
                continue   # fonts/ 는 내려받은 글꼴과 그 라이선스
            with open(os.path.join(ROOT, "web", "static", name), encoding="utf-8") as f:
                text = f.read()
            self.assertNotRegex(text, r"https?://", name)
            self.assertNotIn("\u2014", text, name)  # em dash


class RunEndpointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Running(fixture=os.path.join(FIX, "busy"))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def test_live_run(self):
        code, d = self.srv.json("/api/run?server=gpu-b&id=bench-eval-3d07")
        self.assertEqual(code, 200)
        self.assertEqual(set(d) >= {"meta", "status", "brief", "result", "events"}, True)
        self.assertEqual(d["meta"]["id"], "bench-eval-3d07")
        self.assertEqual(d["status"]["state"], "waiting")
        self.assertIn("mAP", d["result"])
        self.assertTrue(any(e["kind"] == "denied" for e in d["events"]))

    def test_archived_run(self):
        code, d = self.srv.json("/api/run?server=gpu-c&id=runner-3fa2")
        self.assertEqual(code, 200)
        self.assertTrue(d.get("archived"))
        self.assertEqual(d["meta"]["id"], "runner-3fa2")
        self.assertIn("archived_at", d["meta"])
        self.assertIn("과제 A", d["brief"])
        self.assertIn("24건", d["result"])
        self.assertEqual([e["kind"] for e in d["events"]], ["start", "result"])

    def test_archived_run_without_result(self):
        code, d = self.srv.json("/api/run?server=gpu-b&id=probe-gpu-b-77de")
        self.assertEqual(code, 200)
        self.assertEqual(d["result"], "")
        self.assertEqual(d["status"]["state"], "stopped")

    def test_errors(self):
        self.assertEqual(self.srv.get("/api/run?server=gpu-c&id=no-such-0000")[0], 404)
        self.assertEqual(self.srv.get("/api/run?server=9999&id=runner-3fa2")[0], 404)
        self.assertEqual(self.srv.get("/api/run?server=gpu-c&id=../etc")[0], 400)
        self.assertEqual(self.srv.get("/api/run?server=gpu-c")[0], 400)


class PartialFailureTest(unittest.TestCase):
    """도구 미배포, 응답 오류가 있어도 나머지 서버는 나온다."""

    def test_nodeploy_fixture(self):
        srv = Running(fixture=os.path.join(FIX, "nodeploy"))
        try:
            _, st = srv.json("/api/state")
        finally:
            srv.close()
        s = by_key(st)
        self.assertTrue(s["gpu-c"]["reachable"])
        self.assertEqual(s["gpu-c"]["agent"], "missing")
        self.assertEqual(s["gpu-c"]["runs"], [])
        self.assertTrue(s["gpu-b"]["reachable"])
        self.assertEqual(s["gpu-b"]["agent"], "error")
        self.assertIn("KeyError", s["gpu-b"]["error"])
        self.assertEqual(s["gpu-a"]["agent"], "ok")
        self.assertEqual(s["gpu-a"]["claude_version"], "2.1.339")

    def test_slow_old_assemble_does_not_overwrite_new(self):
        """부하에서 드물게 실패하던 원인: 먼저 시작한 느린 assemble 이 나중에 저장되어 새 수집 결과를 덮었다."""
        httpd, hub = ws.make_server("127.0.0.1", 0, fixture=os.path.join(FIX, "nodeploy"), start=False)
        try:
            orig = hub.build
            copied = threading.Event()

            def build():
                s = orig()
                if threading.current_thread().name == "slow":
                    copied.set()
                    time.sleep(0.5)  # entries 를 복사한 뒤 느려진 build(부하)
                return s
            hub.build = build
            slow = threading.Thread(target=hub.assemble, name="slow")
            slow.start()
            # 느린 build 가 entries 를 복사한 뒤에 수집이 끝나 새 assemble 을 부른다
            self.assertTrue(copied.wait(5))
            hub.poll_server(hub.find_server("gpu-a"))
            hub.assemble()
            slow.join(5)
            s = by_key(json.loads(hub.snapshot_json()[1]))
            self.assertEqual(s["gpu-a"]["agent"], "ok")
        finally:
            hub.stop()
            httpd.server_close()

    def test_empty_fixture(self):
        srv = Running(fixture=os.path.join(FIX, "empty"))
        try:
            _, st = srv.json("/api/state")
        finally:
            srv.close()
        self.assertEqual(st["needs_human"], [])
        self.assertEqual(st["tasks"], [])
        self.assertEqual(st["archived"], [])
        self.assertTrue(all(s["agent"] == "ok" and s["runs"] == [] for s in st["servers"]))


def _write_exec(path, text):
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


FAKE_AGENT = """#!%s
import json, sys
if sys.argv[1] == "snapshot":
    print(json.dumps({"server": "x", "host": "x", "ts": "2026-12-09T17:00:00+09:00", "agent_version": 1,
                      "claude_version": "9.9.9", "resources": {"cpu_pct": 1.0},
                      "runs": [{"meta": {"id": "job-0001", "name": "job"},
                                "status": {"id": "job-0001", "state": "running", "needs_human": []},
                                "recent_events": []}]}))
elif sys.argv[1] == "run":
    print(json.dumps({"meta": {"id": sys.argv[2]}, "status": {}, "brief": "b", "result": "", "events": []}))
else:
    sys.exit(2)
""" % sys.executable

# 옵션은 무시하고 마지막 인자(원격 명령)를 bash 로 돌리는 가짜 ssh.
FAKE_SSH_OK = """#!/bin/bash
for a in "$@"; do case "$a" in -N|-O) exit 0;; esac; done
export HOME="$FAKE_HOME"
exec bash -c "${@: -1}"
"""
FAKE_SSH_DOWN = """#!/bin/bash
echo "ssh: connect to host 192.0.2.99 port 22: No route to host" >&2
exit 255
"""


FAKE_AGENT_HUMAN = """#!%s
import json, sys
nh = [{"ts": "2026-12-09T17:01:00+09:00", "kind": "blocked", "text": "Stop 훅이 8번 돌려보냄"},
      {"ts": "2026-12-09T17:02:00+09:00", "kind": "permission", "text": "Bash 거부됨"}]
print(json.dumps({"server": "x", "ts": "2026-12-09T17:03:00+09:00", "agent_version": 1, "resources": {},
                  "runs": [{"meta": {"id": "job-0002", "name": "job"},
                            "status": {"id": "job-0002", "state": "waiting", "needs_human": nh},
                            "recent_events": []}]}))
""" % sys.executable


FAKE_AGENT_OLD_PERMISSION = """#!%s
import json, sys
def nh():
    return [{"ts": "2026-12-10T10:00:00+09:00", "kind": "permission", "text": "Bash 거부됨: 옛 것"},
            {"ts": "2026-12-10T10:00:05+09:00", "kind": "blocked", "text": "진짜 막힘"}]
def run(rid, state, act):
    return {"meta": {"id": rid, "name": rid},
            "status": {"id": rid, "state": state, "updated_at": act, "last_activity_at": act, "needs_human": nh()},
            "recent_events": []}
runs = [run("moved", "running", "2026-12-10T12:00:00+09:00"),     # 거부 뒤 계속 일함: 권한은 뺌
        run("fresh", "running", "2026-12-10T10:00:02+09:00"),     # 거부와 같은 때의 쓰기뿐: 남김
        run("stuck", "waiting", "2026-12-10T12:00:00+09:00")]     # 멈춰 기다림: 남김
if sys.argv[1] == "snapshot":
    print(json.dumps({"server": "x", "ts": "2026-12-10T12:00:01+09:00", "agent_version": 1, "resources": {},
                      "runs": runs}))
elif sys.argv[1] == "run":
    r = [x for x in runs if x["meta"]["id"] == sys.argv[2]][0]
    print(json.dumps({"meta": r["meta"], "status": r["status"], "brief": "b", "result": "", "events": []}))
else:
    sys.exit(2)
""" % sys.executable


class OldRunnerPermissionTest(unittest.TestCase):
    """이미 도는 옛 실행기가 남긴 권한 거부를 모으는 쪽에서 거른다(running 이고 그 뒤에 일한 흔적이 있으면)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="orchweb-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.agent = os.path.join(self.tmp, "orch-agent")
        _write_exec(self.agent, FAKE_AGENT_OLD_PERMISSION)
        self.servers = [{"key": "a", "label": "a", "host": None, "agent": self.agent}]
        self.hub = ws.Hub(ws.Source(self.tmp, self.servers, ssh_dir=os.path.join(self.tmp, "ssh")), self.servers)
        self.hub.poll_server(self.servers[0])
        self.hub.assemble()

    def test_needs_list_and_run_status(self):
        st = self.hub.state
        got = sorted((n["run_id"], n["kind"]) for n in st["needs_human"])
        self.assertEqual(got, [("fresh", "blocked"), ("fresh", "permission"), ("moved", "blocked"),
                               ("stuck", "blocked"), ("stuck", "permission")])
        runs = {r["meta"]["id"]: r for r in by_key(st)["a"]["runs"]}
        self.assertEqual([h["kind"] for h in runs["moved"]["status"]["needs_human"]], ["blocked"])
        self.assertEqual(len(runs["stuck"]["status"]["needs_human"]), 2)
        # 수집한 원본(entries)은 그대로 둔다
        raw = {r["meta"]["id"]: r for r in self.hub.entries["a"]["runs"]}
        self.assertEqual(len(raw["moved"]["status"]["needs_human"]), 2)

    def test_run_detail_same(self):
        code, data = self.hub.run_detail("a", "moved")
        self.assertEqual(code, 200)
        self.assertEqual([h["kind"] for h in data["status"]["needs_human"]], ["blocked"])
        code, data = self.hub.run_detail("a", "stuck")
        self.assertEqual(len(data["status"]["needs_human"]), 2)

    def test_store_rule(self):
        from orchlib import store
        it = {"ts": "2026-12-10T10:00:00+09:00", "kind": "permission", "text": "x"}
        later = {"state": "running", "updated_at": "2026-12-10T10:01:00+09:00"}
        self.assertTrue(store.permission_moved_on(later, it))
        self.assertTrue(store.permission_moved_on({"state": "running", "last_activity_at": "2026-12-10T01:00:06+00:00"}, it))
        self.assertFalse(store.permission_moved_on({"state": "running", "updated_at": "2026-12-10T10:00:05+09:00"}, it))
        self.assertFalse(store.permission_moved_on(dict(later, state="waiting"), it))
        self.assertFalse(store.permission_moved_on(later, dict(it, kind="question")))
        self.assertFalse(store.permission_moved_on(later, dict(it, ts=None)))
        self.assertFalse(store.permission_moved_on({"state": "running"}, it))


class HumanLogTest(unittest.TestCase):
    """수집기가 needs_human 을 state/human.jsonl 에 orch 와 같은 기준으로 겹치지 않게 덧붙인다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="orchweb-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.agent = os.path.join(self.tmp, "orch-agent")
        _write_exec(self.agent, FAKE_AGENT_HUMAN)
        self.servers = [{"key": "a", "label": "a", "host": None, "agent": self.agent}]
        self.path = os.path.join(self.tmp, "state", "human.jsonl")

    def lines(self):
        with open(self.path) as f:
            return [json.loads(l) for l in f if l.strip()]

    def test_append_once_and_shared_key(self):
        from orchlib import store
        hub = ws.Hub(ws.Source(self.tmp, self.servers, ssh_dir=os.path.join(self.tmp, "ssh")), self.servers)
        hub.poll_server(self.servers[0])
        hub.poll_server(self.servers[0])
        rows = self.lines()
        self.assertEqual([(r["server"], r["run_id"], r["kind"]) for r in rows],
                         [("a", "job-0002", "blocked"), ("a", "job-0002", "permission")])
        self.assertTrue(all(r["resolved_at"] is None for r in rows))
        # 새 수집기(기억 없음)도, orch 쪽 코드도 겹쳐 쓰지 않는다
        hub2 = ws.Hub(ws.Source(self.tmp, self.servers, ssh_dir=os.path.join(self.tmp, "ssh")), self.servers)
        hub2.poll_server(self.servers[0])
        st = {"needs_human": [{"ts": "2026-12-09T17:01:00+09:00", "kind": "blocked", "text": "Stop 훅이 8번 돌려보냄"}]}
        self.assertEqual(store.human_sync("a", "job-0002", st, state_dir=os.path.join(self.tmp, "state")), 0)
        self.assertEqual(len(self.lines()), 2)

    def test_fixture_mode_writes_nothing(self):
        folder = os.path.join(self.tmp, "fx")
        shutil.copytree(os.path.join(FIX, "busy"), folder)
        servers = ws.load_servers(os.path.join(folder, "servers.json"))
        hub = ws.Hub(ws.FixtureSource(folder, servers), servers)
        for s in servers:
            hub.poll_server(s)
        hub.assemble()
        self.assertTrue(hub.state["needs_human"])
        for root, _, files in os.walk(folder):
            self.assertNotIn("human.jsonl", files)


class LiveCollectorTest(unittest.TestCase):
    """픽스처 없이 실제 수집 경로(로컬 실행, ssh)를 가짜 도구로 시험한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="orchweb-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.agent = os.path.join(self.tmp, "orch-agent")
        _write_exec(self.agent, FAKE_AGENT)
        self.home_with = os.path.join(self.tmp, "home-with")
        self.home_without = os.path.join(self.tmp, "home-without")
        os.makedirs(os.path.join(self.home_with, ".orch", "bin"))
        os.makedirs(self.home_without)
        _write_exec(os.path.join(self.home_with, ".orch", "bin", "orch-agent"), FAKE_AGENT)
        self.ssh_ok = os.path.join(self.tmp, "ssh-ok")
        self.ssh_down = os.path.join(self.tmp, "ssh-down")
        _write_exec(self.ssh_ok, FAKE_SSH_OK)
        _write_exec(self.ssh_down, FAKE_SSH_DOWN)

    def make_hub(self, servers):
        src = ws.Source(self.tmp, servers, ssh_dir=os.path.join(self.tmp, "ssh"))
        return ws.Hub(src, servers, interval=0.2)

    def poll_all(self, hub):
        for s in hub.servers:
            hub.poll_server(s)
        hub.assemble()
        return by_key(hub.state)

    def test_local_ok_and_missing(self):
        servers = [
            {"key": "a", "label": "a", "host": None, "agent": self.agent},
            {"key": "b", "label": "b", "host": None, "agent": os.path.join(self.tmp, "nope", "orch-agent")},
        ]
        s = self.poll_all(self.make_hub(servers))
        self.assertTrue(s["a"]["reachable"])
        self.assertEqual(s["a"]["agent"], "ok")
        self.assertEqual(s["a"]["claude_version"], "9.9.9")
        self.assertEqual(len(s["a"]["runs"]), 1)
        self.assertTrue(s["b"]["reachable"])
        self.assertEqual(s["b"]["agent"], "missing")

    def test_remote_ok_missing_unreachable(self):
        os.environ["FAKE_HOME"] = self.home_with
        servers = [{"key": "ok", "label": "ok", "host": "u@h1"}]
        src = ws.Source(self.tmp, servers, ssh_bin=self.ssh_ok, ssh_dir=os.path.join(self.tmp, "ssh"))
        kind, data, err = src.snapshot(servers[0])
        self.assertEqual(kind, ws.AGENT_OK, err)
        self.assertEqual(data["claude_version"], "9.9.9")
        kind, data, err = src.run_detail(servers[0], "job-0001")
        self.assertEqual(kind, ws.AGENT_OK, err)
        self.assertEqual(data["meta"]["id"], "job-0001")

        os.environ["FAKE_HOME"] = self.home_without
        kind, data, err = src.snapshot(servers[0])
        self.assertEqual(kind, ws.AGENT_MISSING, err)

        down = ws.Source(self.tmp, servers, ssh_bin=self.ssh_down, ssh_dir=os.path.join(self.tmp, "ssh"))
        kind, data, err = down.snapshot(servers[0])
        self.assertEqual(kind, ws.UNREACHABLE)
        self.assertIn("No route", err)

    def test_one_server_down_others_shown_and_last_value_kept(self):
        servers = [
            {"key": "a", "label": "a", "host": None, "agent": self.agent},
            {"key": "c", "label": "c", "host": "u@h2"},
        ]
        hub = self.make_hub(servers)
        hub.source.ssh_bin = self.ssh_ok
        os.environ["FAKE_HOME"] = self.home_with
        s = self.poll_all(hub)
        self.assertTrue(s["c"]["reachable"])
        self.assertEqual(len(s["c"]["runs"]), 1)
        # 이제 c 가 끊긴다
        hub.source.ssh_bin = self.ssh_down
        s = self.poll_all(hub)
        self.assertEqual(s["a"]["agent"], "ok")
        self.assertTrue(s["a"]["reachable"])
        self.assertFalse(s["c"]["reachable"])
        self.assertEqual(len(s["c"]["runs"]), 1, "마지막 값을 유지해야 함")
        self.assertEqual(s["c"]["last_seen"], "2026-12-09T17:00:00+09:00")

    def test_agent_bad_output(self):
        bad = os.path.join(self.tmp, "bad-agent")
        _write_exec(bad, "#!/bin/sh\necho not-json\n")
        failing = os.path.join(self.tmp, "fail-agent")
        _write_exec(failing, "#!/bin/sh\necho boom >&2\nexit 1\n")
        servers = [{"key": "x", "label": "x", "host": None, "agent": bad},
                   {"key": "y", "label": "y", "host": None, "agent": failing}]
        s = self.poll_all(self.make_hub(servers))
        self.assertEqual(s["x"]["agent"], "error")
        self.assertEqual(s["y"]["agent"], "error")
        self.assertIn("boom", s["y"]["error"])

    def test_live_run_endpoint_and_state_files(self):
        os.makedirs(os.path.join(self.tmp, "state"))
        with open(os.path.join(self.tmp, "state", "orchestrator.json"), "w") as f:
            json.dump({"state": "waiting", "current": "대기", "last_activity_at": "2026-12-09T17:00:00+09:00",
                       "session_id": "s"}, f)
        with open(os.path.join(self.tmp, "state", "tasks.json"), "w") as f:
            json.dump({"tasks": [{"id": "0", "title": "t", "state": "doing", "note": "", "runs": []}]}, f)
        cfg = os.path.join(self.tmp, "servers.json")
        with open(cfg, "w") as f:
            json.dump({"servers": [{"key": "a", "host": "localhost", "agent": self.agent}]}, f)
        srv = Running(root=self.tmp, config=cfg)
        try:
            code, st = srv.json("/api/state")
            self.assertEqual(st["orchestrator"]["current"], "대기")
            self.assertEqual(st["tasks"][0]["title"], "t")
            self.assertEqual(st["servers"][0]["agent"], "ok")
            code, d = srv.json("/api/run?server=a&id=job-0001")
            self.assertEqual(code, 200)
            self.assertEqual(d["brief"], "b")
        finally:
            srv.close()


class ArchiveTest(unittest.TestCase):
    def test_read_archive(self):
        tmp = tempfile.mkdtemp(prefix="orchweb-")
        self.addCleanup(shutil.rmtree, tmp, True)
        d = os.path.join(tmp, "archive", "big-0001")
        os.makedirs(d)
        with open(os.path.join(d, "meta.json"), "w") as f:
            json.dump({"id": "big-0001", "server": "gpu-a", "name": "big", "task": "1", "kind": "work",
                       "archived_at": "2026-12-09T10:00:00+09:00"}, f)
        with open(os.path.join(d, "status.json"), "w") as f:
            json.dump({"id": "big-0001", "state": "done", "ended_at": "2026-12-09T09:00:00+09:00"}, f)
        with open(os.path.join(d, "events.jsonl"), "w") as f:
            for i in range(350):
                f.write(json.dumps({"ts": "t", "kind": "note", "summary": "n%d" % i}) + "\n")
            f.write("깨진 줄\n")
        # 내용이 없는 폴더도 목록에서 죽지 않는다
        os.makedirs(os.path.join(tmp, "archive", "broken-0002"))
        src = ws.Source(tmp, ws.DEFAULT_SERVERS)
        lst = ws.list_archived(src)
        self.assertEqual(lst[0]["id"], "big-0001")
        self.assertEqual(lst[0]["state"], "done")
        self.assertEqual(lst[0]["ended_at"], "2026-12-09T09:00:00+09:00")
        self.assertEqual({x["id"] for x in lst}, {"big-0001", "broken-0002"})
        run = ws.read_archived_run(src, "big-0001")
        self.assertEqual(len(run["events"]), 299)  # 마지막 300줄 중 깨진 줄 하나 빠짐
        self.assertEqual(run["events"][-1]["summary"], "n349")
        self.assertEqual(run["brief"], "")
        self.assertIsNone(ws.read_archived_run(src, "nope-0000"))


class FingerprintTest(unittest.TestCase):
    def test_clock_only_change_is_same(self):
        a = {"ts": "1", "servers": [{"key": "x", "last_seen": "1", "runs": []}], "tasks": []}
        b = {"ts": "2", "servers": [{"key": "x", "last_seen": "2", "runs": []}], "tasks": []}
        c = {"ts": "2", "servers": [{"key": "x", "last_seen": "2", "runs": [1]}], "tasks": []}
        self.assertEqual(ws.fingerprint(a), ws.fingerprint(b))
        self.assertNotEqual(ws.fingerprint(a), ws.fingerprint(c))


def read_sse(port, out, stop):
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    s.sendall(b"GET /api/stream HTTP/1.1\r\nHost: x\r\n\r\n")
    buf = b""
    s.settimeout(0.2)
    while not stop.is_set():
        try:
            chunk = s.recv(65536)
        except socket.timeout:
            continue
        if not chunk:
            break
        buf += chunk
        while b"\n\n" in buf:
            block, buf = buf.split(b"\n\n", 1)
            out.put((time.time(), block.decode("utf-8")))
    s.close()


class StreamTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="orchweb-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fx = os.path.join(self.tmp, "fx")
        shutil.copytree(os.path.join(FIX, "busy"), self.fx)
        self.srv = Running(fixture=self.fx, interval=0.1, keepalive=0.6)
        self.addCleanup(self.srv.close)

    def collect(self, q, seconds):
        out = []
        end = time.time() + seconds
        while time.time() < end:
            try:
                out.append(q.get(timeout=0.05)[1])
            except queue.Empty:
                pass
        return out

    def test_sends_only_on_change(self):
        q, stop = queue.Queue(), threading.Event()
        t = threading.Thread(target=read_sse, args=(self.srv.port, q, stop), daemon=True)
        t.start()
        self.addCleanup(stop.set)
        first = self.collect(q, 1.0)
        head = [b for b in first if b.startswith("HTTP/")]
        self.assertTrue(head and "text/event-stream" in head[0])
        states = [b for b in first if "event: state" in b]
        self.assertEqual(len(states), 1, "처음 한 번만 보내야 함")
        data = json.loads(states[0].split("data: ", 1)[1])
        self.assertEqual(data["orchestrator"]["current"], "과제 A 결과 검토 세션 띄우는 중")

        # 수집은 0.1초마다 돌지만 내용이 같으면 보내지 않고, 연결 유지 주석만 간다
        quiet = self.collect(q, 1.5)
        self.assertEqual([b for b in quiet if "event: state" in b], [])
        self.assertTrue(any(b.startswith(": keepalive") for b in quiet))

        # 상태 파일을 바꾸면 보낸다
        p = os.path.join(self.fx, "state-files", "orchestrator.json")
        with open(p, encoding="utf-8") as f:
            o = json.load(f)
        o["current"] = "새로운 일"
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(o, f, ensure_ascii=False)
        os.replace(tmp, p)
        changed = self.collect(q, 1.5)
        states = [b for b in changed if "event: state" in b]
        self.assertEqual(len(states), 1)
        data = json.loads(states[0].split("data: ", 1)[1])
        self.assertEqual(data["orchestrator"]["current"], "새로운 일")

        # 서버 자료가 바뀌어도 보낸다(gpu-a 이 다시 닿음)
        p = os.path.join(self.fx, "snapshots", "gpu-a.json")
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        d.pop("_fixture")
        d.pop("_error")
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(p + ".tmp", p)
        changed = self.collect(q, 1.5)
        states = [b for b in changed if "event: state" in b]
        self.assertGreaterEqual(len(states), 1)
        data = json.loads(states[-1].split("data: ", 1)[1])
        self.assertTrue(by_key(data)["gpu-a"]["reachable"])


class ProjectsTest(unittest.TestCase):
    """일 묶음 셋, 과제 없는 세션, desc 없는 예전 세션(multi 픽스처)."""

    @classmethod
    def setUpClass(cls):
        cls.srv = Running(fixture=os.path.join(FIX, "multi"))
        # desc 없는 세션의 지시서 첫 제목은 수집한 다음 번에 채워진다(되면 바로 나온다)
        deadline = time.time() + 20
        while time.time() < deadline:
            _, st = cls.srv.json("/api/state")
            rs = {r["meta"]["id"]: r for s in st["servers"] for r in s["runs"]}
            if all(r.get("desc") for r in rs.values()) and rs.get("score-table-88c0", {}).get("stage") == "수용":
                break
            time.sleep(0.1)
        cls.st = st

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def runs(self):
        return {r["meta"]["id"]: r for s in self.st["servers"] for r in s["runs"]}

    def test_projects_summary(self):
        ps = self.st["projects"]
        self.assertEqual([p["name"] for p in ps], ["하네스", "모델 연구", "발표 준비"])
        p = {x["name"]: x for x in ps}
        self.assertEqual((p["하네스"]["tasks"], p["하네스"]["done"], p["하네스"]["doing"]), (2, 1, 1))
        self.assertEqual((p["모델 연구"]["tasks"], p["모델 연구"]["hold"]), (3, 1))
        self.assertEqual(p["모델 연구"]["live"], 5)
        self.assertEqual(p["발표 준비"]["waiting"], 1)
        for x in ps:
            for k in ("name", "tasks", "todo", "doing", "done", "hold", "live", "waiting", "runs"):
                self.assertIn(k, x)

    def test_run_fields(self):
        r = self.runs()
        self.assertEqual(r["general-ui-0293"]["desc"], "관제 화면을 여러 일에 쓰게 범용으로 바꾸기")
        self.assertEqual(r["general-ui-0293"]["project"], "하네스")
        self.assertEqual(r["general-ui-0293"]["task_title"], "관제 화면 범용화")
        # desc 없는 예전 세션은 지시서 첫 제목(머리말 뗌)
        self.assertEqual(r["scorer-8f0b"]["desc"], "연구 폴더 뼈대와 채점기")
        self.assertEqual(r["cases-6e33"]["desc"], "v1·v2 오류 사례 묶음")
        self.assertEqual(r["scorer-8f0b"]["project"], "모델 연구")
        # 과제 없는 세션
        self.assertEqual(r["cuda-probe-77e2"]["project"], "")
        self.assertEqual(r["cuda-probe-77e2"]["task_title"], "")
        self.assertEqual(r["cuda-probe-77e2"]["desc"], "gpu-a CUDA 와 torch 판이 맞는지 확인")

    def test_archived_fields(self):
        a = {x["id"]: x for x in self.st["archived"]}
        self.assertEqual(a["runner-3fa2"]["desc"], "실행기와 명령줄 도구")
        self.assertEqual(a["runner-3fa2"]["project"], "하네스")
        self.assertEqual(a["outline-0c1d"]["desc"], "발표 목차 세 가지 안 만들기")
        self.assertEqual(a["outline-0c1d"]["project"], "발표 준비")

    def test_stages(self):
        r = self.runs()
        def st(i):
            return (r[i]["stage"], r[i]["bounces"], r[i]["verdict"])
        self.assertEqual(st("general-ui-0293"), ("테스트", 0, ""))
        self.assertEqual(st("head-upper-a2f1"), ("구현", 2, ""))
        self.assertEqual(st("slides-9e0a"), ("검증", 0, ""))
        self.assertTrue(r["scorer-8f0b"]["stage_guessed"])
        self.assertIsNone(r["cases-6e33"]["stage"])          # 예전 세션, 단계 모름
        self.assertEqual(st("disk-check-41b0")[0], "검토")    # 끝났고 검토가 안 붙음
        self.assertEqual(st("parser-fix-5d21"), ("검토", 1, "반려"))   # 보관된 검토가 반려
        self.assertEqual(st("score-table-88c0"), ("수용", 0, "통과"))  # 살아 있는 검토가 통과
        self.assertEqual(st("review-score-table-91aa"), ("판정", 0, "통과"))
        self.assertEqual(r["review-scorer-1c4d"]["stages"], ["조사", "확인", "판정"])
        self.assertEqual(r["general-ui-0293"]["stages"], ["조사", "구현", "테스트", "검증", "검토", "수용"])
        a = {x["id"]: x for x in self.st["archived"]}
        self.assertEqual(a["runner-3fa2"]["stage"], "수용")        # 보관된 완료 세션
        self.assertEqual(a["review-parser-fix-0b3e"]["verdict"], "반려")

    def test_links_from_message_log(self):
        r = self.runs()
        lk = r["loader-fix-7a10"]["links"][0]
        for k in ("peer", "peer_name", "peer_server", "kind", "rounds", "max_rounds", "state",
                  "last_dir", "last_ts", "last_text"):
            self.assertIn(k, lk)
        self.assertEqual((lk["kind"], lk["rounds"], lk["last_dir"]), ("review_loop", 2, "in"))
        self.assertEqual(r["head-upper-a2f1"]["links"][0]["peer"], "cuda-probe-77e2")
        self.assertNotIn("links", r["general-ui-0293"])     # 없으면 없는 대로
        # links 는 스냅숏이 아니라 state-files/messages.jsonl 과 loops.json 에서 수집기가 만든다
        sl = r["head-upper-a2f1"]["links"][0]
        self.assertEqual((sl["kind"], sl["peer_server"], sl["rounds"], sl["last_dir"], sl["state"]),
                         ("msg", "gpu-a", 2, "in", "open"))
        cl = r["cuda-probe-77e2"]["links"][0]
        self.assertEqual((cl["peer"], cl["peer_server"], cl["last_dir"]), ("head-upper-a2f1", "gpu-b", "out"))
        self.assertEqual(r["review-loader-fix-7a11"]["links"][0]["last_dir"], "out")
        self.assertEqual(r["loader-fix-7a10"]["links"][0]["max_rounds"], 3)
        self.assertFalse(sl["last_ts"].startswith("@"))

    def test_verdict_of(self):
        self.assertEqual(ws.verdict_of("판정: 통과\n"), "통과")
        self.assertEqual(ws.verdict_of("\n# 검토\n\n**판정: 반려**\n"), "반려")
        self.assertEqual(ws.verdict_of("판정 없음"), "")

    def test_no_project_tasks(self):
        # project 가 없는 예전 과제 목록에서도 묶음은 비고 세션은 그대로 보인다
        srv = Running(fixture=os.path.join(FIX, "busy"))
        try:
            _, st = srv.json("/api/state")
            self.assertEqual(st["projects"], [])
            for s in st["servers"]:
                for r in s["runs"]:
                    self.assertEqual(r["project"], "")
                    self.assertIn("desc", r)
        finally:
            srv.close()


class ServersConfigTest(unittest.TestCase):
    def test_shapes(self):
        tmp = tempfile.mkdtemp(prefix="orchweb-")
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "s.json")

        def load(obj):
            with open(p, "w") as f:
                json.dump(obj, f)
            return ws.load_servers(p)

        s = load({"servers": [{"key": "gpu-c", "host": "localhost"},
                              {"key": "gpu-b", "host": "192.0.2.12", "user": "user"}]})
        self.assertIsNone(s[0]["host"])
        self.assertEqual(s[1]["host"], "user@192.0.2.12")
        s = load({"gpu-c": {"local": True}, "gpu-a": {"ssh": "user@192.0.2.11", "label": "gpu-a 박스"}})
        self.assertIsNone(s[0]["host"])
        self.assertEqual(s[1]["label"], "gpu-a 박스")
        self.assertEqual(ws.load_servers(os.path.join(tmp, "none.json")), ws.DEFAULT_SERVERS)



class StaticRouteTest(unittest.TestCase):
    """/ 와 /static/ 이 새 디자인(web/static)을 내고, 옛 시안 주소 /v2/ 는 / 로 돌린다."""

    @classmethod
    def setUpClass(cls):
        cls.srv = Running(fixture=os.path.join(FIX, "multi"))

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def raw(self, path, method="GET"):
        """돌림(302)을 따라가지 않고 그대로 받는다."""
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        try:
            conn.request(method, path)
            r = conn.getresponse()
            return r.status, r.read(), r.getheader("Location")
        finally:
            conn.close()

    def test_index_and_assets_are_new_design(self):
        for path in ("/", "/index.html"):
            code, body, hdr = self.srv.get(path)
            self.assertEqual(code, 200, path)
            self.assertIn("text/html", hdr["Content-Type"])
            with open(os.path.join(ROOT, "web", "static", "index.html"), "rb") as f:
                self.assertEqual(body, f.read(), path)
            self.assertIn(b'"/static/app.js"', body)
            self.assertIn(b'"/static/app.css"', body)
            self.assertNotIn(b"/v2/", body)
        for name, ctype in (("app.js", "javascript"), ("app.css", "text/css")):
            code, body, hdr = self.srv.get("/static/" + name)
            self.assertEqual(code, 200, name)
            self.assertIn(ctype, hdr["Content-Type"])
            with open(os.path.join(ROOT, "web", "static", name), "rb") as f:
                self.assertEqual(body, f.read())
            self.assertNotIn(b'"/v2/', body)

    def test_v2_redirects_to_root(self):
        for path in ("/v2", "/v2/", "/v2/index.html"):
            code, body, loc = self.raw(path)
            self.assertEqual(code, 302, path)
            self.assertEqual(loc, "/", path)
            self.assertEqual(body, b"", path)
        self.assertEqual(self.raw("/v2/", "HEAD")[:1], (302,))
        # urllib 은 돌림을 따라가 새 화면에 닿는다
        code, body, _ = self.srv.get("/v2/")
        self.assertEqual(code, 200)
        with open(os.path.join(ROOT, "web", "static", "index.html"), "rb") as f:
            self.assertEqual(body, f.read())

    def test_old_v2_static_route_gone_and_bad_names_rejected(self):
        for path in ("/v2/static/app.js", "/v2/static/app.css", "/v2/x",
                     "/static/../server.py", "/static/.hidden", "/static/nope.js"):
            self.assertEqual(self.srv.get(path)[0], 404, path)
        self.assertFalse(hasattr(ws, "STATIC_V2_DIR"))
        self.assertFalse(os.path.exists(os.path.join(ROOT, "web", "static_v2")))
        self.assertFalse(os.path.exists(os.path.join(ROOT, "web", "shots_v2")))

    def test_new_design_markers(self):
        # 새 화면의 뼈대(사람 차례 띠, 일 묶음 칩, 나무, 연결선)를 그리는 코드가 들어 있다
        with open(os.path.join(ROOT, "web", "static", "app.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("/api/state", js)
        self.assertIn("/api/stream", js)
        with open(os.path.join(ROOT, "web", "static", "index.html"), encoding="utf-8") as f:
            html = f.read()
        for marker in ('id="attn"', 'id="legend"', 'id="tree"', 'id="wires"'):
            self.assertIn(marker, html)
        # 테마: 기본 어두운 화면, CSS 보다 먼저 붙이고, 고른 값은 localStorage 에 남긴다
        self.assertIn('id="themeBtn"', html)
        self.assertLess(html.index("orch-theme"), html.index("/static/app.css"))
        self.assertIn("localStorage.setItem(THEME_KEY", js)
        with open(os.path.join(ROOT, "web", "static", "app.css"), encoding="utf-8") as f:
            css = f.read()
        self.assertIn(":root[data-theme=light]", css)


if __name__ == "__main__":
    unittest.main()
