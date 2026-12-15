"""세션 간 메시지(orch-msg, 중계, orch msgs)와 작성·검토 왕복(orch review --loop) 시험.

진짜 서버와 claude 는 쓰지 않는다. gpu-c(로컬)과 fake(가짜 ssh) 두 서버, 가짜 claude.
"""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from test_cli_env import EnvCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from orchlib import messages as M  # noqa: E402
from orchlib import relay as RL  # noqa: E402
from orchlib.transport import RemoteError  # noqa: E402


def rf(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class MsgCase(EnvCase):
    def setUp(self):
        super().setUp()
        self.e.env["ORCH_MSG_CONFIG"] = os.path.join(self.e.tmp, "messaging.json")
        self.limits({})

    def limits(self, d):
        with open(self.e.env["ORCH_MSG_CONFIG"], "w") as f:
            json.dump(d, f)

    def done(self, *rids):
        self.e.orch("wait", *rids, "--timeout", "30", check=False)

    def server_of(self, rid):
        return "gpu-c" if os.path.isdir(self.e.run_dir(rid, "gpu-c")) else "fake"

    def msg(self, sender, to, text, check=True):
        """sender 세션 안에서 orch-msg 를 부른 것처럼."""
        srv = self.server_of(sender)
        rdir = self.e.run_dir(sender, srv)
        home = self.e.home if srv == "gpu-c" else os.path.join(self.e.remote_home, ".orch")
        env = dict(self.e.env, ORCH_RUN_ID=sender, ORCH_RUN_DIR=rdir, ORCH_SERVER=srv, ORCH_HOME=home)
        p = subprocess.run([sys.executable, os.path.join(home, "bin", "orch-msg"), to, text], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if check and p.returncode != 0:
            raise AssertionError("orch-msg 실패: %s" % p.stderr)
        return p

    def relay(self):
        return self.e.orch_json("relay", "--once")

    def rows(self):
        return M.load(self.e.env["ORCH_STATE_DIR"])

    def msg_events(self, rid):
        return [e for e in self.e.events(rid, self.server_of(rid)) if e["kind"] == "msg"]

    def inbox(self, rid):
        d = os.path.join(self.e.run_dir(rid, self.server_of(rid)), "inbox")
        return {n: rf(os.path.join(d, n)) for n in sorted(os.listdir(d)) if n.endswith(".md")}

    def calls(self, rid):
        p = os.path.join(self.e.run_dir(rid, self.server_of(rid)), "fake_calls.jsonl")
        with open(p) as f:
            return [json.loads(l) for l in f if l.strip()]

    def pump(self, cond, timeout=40):
        """조건이 될 때까지 중계를 돌린다."""
        def step():
            self.relay()
            return cond()
        return self.e.wait_for(step, timeout=timeout, interval=0.2)


class TestDelivery(MsgCase):
    def test_same_server_wakes_idle_and_records_three_places(self):
        a = self.e.spawn("ok", name="ask")
        b = self.e.spawn("ok", name="answer")
        self.done(a, b)
        p = self.msg(a, b, "질문: torch 판이 몇이야?\n둘째 줄")
        self.assertIn("보냄", p.stdout)
        ob = json.loads(rf(os.path.join(self.e.run_dir(a), "outbox", "001.json")))
        self.assertEqual((ob["to"], ob["from"], ob["text"].splitlines()[0]), (b, a, "질문: torch 판이 몇이야?"))
        self.assertIn("ts", ob)
        res = self.relay()
        self.assertEqual(len(res["handled"]), 1)
        # 받는 쪽 inbox: 머리말(보낸 세션과 답하는 법) + 본문
        body = list(self.inbox(b).values())[0]
        self.assertIn("보낸 세션: %s" % a, body)
        self.assertIn("orch-msg %s" % a, body)
        self.assertTrue(body.rstrip().endswith("둘째 줄"))
        # 쉬던 세션이 깨어 같은 세션으로 이어진다
        self.e.wait_for(lambda: len(self.calls(b)) == 2 and self.e.status(b)["state"] == "done", timeout=20)
        self.assertTrue(self.calls(b)[1]["resume"])
        # 기록 세 곳: 보낸 쪽 events(out), 받는 쪽 events(in), messages.jsonl
        out = self.msg_events(a)
        self.assertEqual([(e["dir"], e["peer"]) for e in out], [("out", b)])
        self.assertEqual(out[0]["summary"], "보냄 %s: 질문: torch 판이 몇이야?" % b)
        inn = self.msg_events(b)
        self.assertEqual([(e["dir"], e["peer"]) for e in inn], [("in", a)])
        self.assertTrue(inn[0]["summary"].startswith("받음 %s: 질문" % a))
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["from"], rows[0]["to"], rows[0]["state"], rows[0]["woke"]), (a, b, "delivered", True))
        self.assertEqual((rows[0]["from_server"], rows[0]["to_server"]), ("gpu-c", "gpu-c"))
        # outbox 파일에는 중계가 처리했다는 표시가 붙고 다시 가져가지 않는다
        ob = json.loads(rf(os.path.join(self.e.run_dir(a), "outbox", "001.json")))
        self.assertEqual(ob["relay"]["state"], "delivered")
        self.assertEqual(self.relay()["handled"], [])
        self.assertEqual(len(self.rows()), 1)
        # orch msgs
        text = self.e.orch("msgs", a).stdout
        self.assertIn(b, text)
        self.assertIn("전달 깨움", text)
        self.assertEqual(len(self.e.orch_json("msgs", b)["messages"]), 1)
        self.assertEqual(self.e.orch_json("msgs", "nobody-0000")["messages"], [])

    def test_cross_server_both_ways(self):
        a = self.e.spawn("ok", name="here")
        b = self.e.spawn("ok", name="there", server="fake")
        self.done(a, b)
        self.msg(a, b, "gpu-a 쪽 CUDA 판 알려 줘")
        self.relay()
        self.e.wait_for(lambda: len(self.calls(b)) == 2 and self.e.status(b, "fake")["state"] == "done", timeout=20)
        self.assertIn("보낸 세션: %s (서버 gpu-c)" % a, list(self.inbox(b).values())[0])
        # 원격 세션이 답한다(자기 서버의 outbox 에만 쓴다)
        self.msg(b, a, "cu128")
        self.assertTrue(os.path.exists(os.path.join(self.e.run_dir(b, "fake"), "outbox", "001.json")))
        self.relay()
        self.e.wait_for(lambda: len(self.calls(a)) == 2 and self.e.status(a)["state"] == "done", timeout=20)
        self.assertIn("orch-msg %s" % b, list(self.inbox(a).values())[0])
        rows = self.rows()
        self.assertEqual([(r["from"], r["from_server"], r["to"], r["to_server"]) for r in rows],
                         [(a, "gpu-c", b, "fake"), (b, "fake", a, "gpu-c")])
        self.assertEqual([(e["dir"], e["peer"]) for e in self.msg_events(a)], [("out", b), ("in", b)])
        self.assertEqual([(e["dir"], e["peer"]) for e in self.msg_events(b)], [("in", a), ("out", a)])
        # 원격 접속은 중계(gpu-c)에서만: 가짜 ssh 기록에 deliver 가 있다
        self.assertIn("deliver", rf(self.e.env["FAKE_SSH_LOG"]))

    def test_running_receiver_is_queued_then_continues(self):
        a = self.e.spawn("ok", name="ask")
        self.done(a)
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.4"
        b = self.e.spawn("ok", name="busy")
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.02"
        self.e.wait_for(lambda: self.e.status(b)["state"] == "running")
        self.msg(a, b, "끝나면 이것도 봐 줘")
        self.relay()
        row = self.rows()[0]
        self.assertEqual((row["state"], row["queued"], row["woke"], row["midturn"]), ("delivered", True, False, True))
        self.assertEqual(self.e.status(b)["state"], "running")
        self.e.wait_for(lambda: self.e.status(b)["state"] == "done", timeout=30)
        self.assertEqual(len(self.calls(b)), 1)          # 같은 턴(같은 claude 프로세스)에서 받았다
        steer = [json.loads(l) for l in rf(os.path.join(self.e.run_dir(b), "fake_steer.jsonl")).splitlines()]
        self.assertEqual(len(steer), 1)
        self.assertIn("보낸 세션: %s" % a, steer[0]["text"])
        sends = [e for e in self.e.events(b) if e["kind"] == "send"]
        self.assertIn(a, sends[0]["summary"])
        self.assertEqual(self.e.status(b)["needs_human"], [])

    def test_missing_and_archived_receiver_tells_sender(self):
        a = self.e.spawn("ok", name="ask")
        c = self.e.spawn("ok", name="gone")
        self.done(a, c)
        self.e.orch("rm", c)
        self.msg(a, "nobody-0000", "있어?")
        self.msg(a, c, "너는?")
        self.relay()
        rows = self.rows()
        peer = [r for r in rows if r["from"] == a]
        self.assertEqual([(r["to"], r["state"], r["detail"]) for r in peer],
                         [("nobody-0000", "rejected", "없는 세션"), (c, "rejected", "보관된 세션")])
        notices = [r for r in rows if r["kind"] == "notice"]
        self.assertEqual([r["to"] for r in notices], [a, a])
        box = list(self.inbox(a).values())
        self.assertIn("nobody-0000", box[0])
        self.assertIn("전달하지 못함", box[0])
        self.assertIn("보관된 세션", box[1])
        self.assertIn(("in", "orchestrator"), [(e["dir"], e["peer"]) for e in self.msg_events(a)])
        # 첫 알림이 쉬던 a 를 깨우고, 둘째는 그 실행이 도는 동안 같은 턴 안으로 들어간다(턴 도중 전달)
        rd = self.e.run_dir(a)
        self.e.wait_for(lambda: self.e.status(a)["state"] == "done"
                        and set(json.loads(rf(os.path.join(rd, "runner.json")))["inbox_done"]) >= {"001.md", "002.md"},
                        timeout=20)
        self.assertIn(len(self.calls(a)), (2, 3))

    def test_orch_msg_refuses_bad_use(self):
        a = self.e.spawn("ok", name="ask")
        self.done(a)
        self.assertNotEqual(self.msg(a, a, "나에게", check=False).returncode, 0)
        self.assertNotEqual(self.msg(a, "Bad_ID", "x", check=False).returncode, 0)
        self.assertNotEqual(self.msg(a, "other-1234", "   ", check=False).returncode, 0)
        env = dict(self.e.env)
        p = subprocess.run([sys.executable, os.path.join(self.e.home, "bin", "orch-msg"), "other-1234", "x"],
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ORCH_RUN_ID", p.stderr)

    def test_orch_send_is_logged_as_orchestrator(self):
        a = self.e.spawn("ok", name="t")
        self.done(a)
        self.e.orch("send", a, "보고서에 표 하나 더")
        rows = self.rows()
        self.assertEqual((rows[0]["from"], rows[0]["to"], rows[0]["kind"], rows[0]["woke"]),
                         ("orchestrator", a, "orchestrator", True))
        ev = self.msg_events(a)
        self.assertEqual((ev[0]["dir"], ev[0]["peer"]), ("in", "orchestrator"))
        self.done(a)
        # 오케스트레이터의 지시는 머리말 없이 그대로 들어간다
        self.assertEqual(list(self.inbox(a).values())[0], "보고서에 표 하나 더")


class TestLimits(MsgCase):
    def test_pair_limit_blocks_and_asks_human(self):
        self.limits({"pair_max_rounds": 1})
        a = self.e.spawn("ok", name="a")
        b = self.e.spawn("ok", name="b")
        self.done(a, b)
        self.msg(a, b, "하나")
        self.relay()
        self.msg(b, a, "둘")
        self.relay()
        self.msg(a, b, "셋")
        self.relay()
        rows = [r for r in self.rows() if r["kind"] == "msg"]
        self.assertEqual([r["state"] for r in rows], ["delivered", "delivered", "blocked"])
        self.assertEqual(rows[2]["detail"], "한 쌍 한도")
        for rid in (a, b):
            nh = self.e.status(rid)["needs_human"]
            self.assertTrue(any(h["kind"] == "blocked" and "한도(왕복 1번)" in h["text"] for h in nh), nh)
        # 세 번째는 b 의 inbox 에 들어가지 않았다
        self.assertEqual(len(self.inbox(b)), 1)
        ob = json.loads(rf(os.path.join(self.e.run_dir(a), "outbox", "002.json")))
        self.assertEqual(ob["relay"]["state"], "blocked")
        # 링크의 왕복 수
        links = M.build_links(self.rows(), {}, pair_max=1)
        self.assertEqual((links[a][0]["kind"], links[a][0]["rounds"], links[a][0]["max_rounds"]), ("msg", 1, 1))

    def test_wake_limit(self):
        self.limits({"wake_max": 1})
        a = self.e.spawn("ok", name="a")
        b = self.e.spawn("ok", name="b")
        self.done(a, b)
        self.msg(a, b, "하나")
        self.relay()
        self.e.wait_for(lambda: len(self.calls(b)) == 2 and self.e.status(b)["state"] == "done", timeout=20)
        self.msg(a, b, "둘")
        self.relay()
        rows = self.rows()
        self.assertEqual([r["state"] for r in rows], ["delivered", "blocked"])
        self.assertEqual(rows[1]["detail"], "깨우기 한도")
        st = self.e.status(b)
        self.assertEqual(st["state"], "waiting")
        self.assertTrue(any("깨워진 횟수가 한도(1번)" in h["text"] for h in st["needs_human"]))
        self.assertEqual(len(self.calls(b)), 2)


class TestReviewLoop(MsgCase):
    def loop_of(self, rv):
        return M.loops_load(self.e.env["ORCH_STATE_DIR"]).get(rv) or {}

    def test_loop_reject_fix_pass(self):
        self.e.env["FAKE_REVIEW_VERDICTS"] = "반려,통과"
        w = self.e.spawn("ok", name="writer")
        self.done(w)
        rv = self.e.orch("review", w, "--loop", "--rounds", "3").stdout.strip()
        lp = self.loop_of(rv)
        self.assertEqual((lp["writer"], lp["round"], lp["max_rounds"], lp["state"]), (w, 1, 3, "open"))
        self.assertIn("왕복 검토", rf(os.path.join(self.e.run_dir(rv), "brief.md")))
        self.pump(lambda: self.loop_of(rv).get("state") == "passed", timeout=60)
        lp = self.loop_of(rv)
        self.assertEqual(lp["round"], 2)
        # 작성 세션은 반려 근거를, 검토 세션은 고친 답을 이어 받았다
        wbox = list(self.inbox(w).values())
        self.assertEqual(len(wbox), 1)
        self.assertIn("[검토 왕복 1/3]", wbox[0])
        self.assertIn("판정: 반려", wbox[0])
        rbox = list(self.inbox(rv).values())
        self.assertEqual(len(rbox), 1)
        self.assertIn("[검토 왕복 2/3]", rbox[0])
        self.assertIn("작성 세션의 결과 보고서", rbox[0])
        self.assertTrue(self.calls(rv)[1]["resume"])
        self.assertTrue(rf(os.path.join(self.e.run_dir(rv), "result.md")).startswith("판정: 통과"))
        rows = [r for r in self.rows() if r["kind"] == "review_loop"]
        self.assertEqual([(r["from"], r["to"]) for r in rows], [(rv, w), (w, rv)])
        self.assertEqual([(e["dir"], e["peer"]) for e in self.msg_events(w)], [("in", rv), ("out", rv)])
        self.assertEqual([(e["dir"], e["peer"]) for e in self.msg_events(rv)], [("out", w), ("in", w)])
        for rid in (w, rv):
            self.assertEqual(self.e.status(rid)["needs_human"], [])
        links = M.build_links(self.rows(), M.loops_load(self.e.env["ORCH_STATE_DIR"]))
        lw = links[w][0]
        self.assertEqual((lw["kind"], lw["peer"], lw["rounds"], lw["max_rounds"], lw["state"], lw["last_dir"]),
                         ("review_loop", rv, 2, 3, "passed", "out"))
        self.assertIn("검토 왕복", self.e.orch("msgs", w).stdout)

    def test_loop_over_rounds_goes_to_human(self):
        self.e.env["FAKE_REVIEW_VERDICTS"] = "반려"
        w = self.e.spawn("ok", name="writer")
        self.done(w)
        rv = self.e.orch("review", w, "--loop", "--rounds", "2").stdout.strip()
        self.pump(lambda: self.loop_of(rv).get("state") == "stopped", timeout=60)
        lp = self.loop_of(rv)
        self.assertEqual(lp["round"], 2)
        self.assertIn("검토 왕복 2번에도 통과하지 못함", lp["note"])
        for rid in (w, rv):
            self.e.wait_for(lambda rid=rid: self.e.status(rid)["state"] in ("waiting", "done"))
            nh = self.e.status(rid)["needs_human"]
            self.assertTrue(any(h["kind"] == "blocked" and "검토 왕복 2번에도 통과하지 못함" in h["text"] for h in nh), nh)
        self.assertEqual(self.e.status(w)["state"], "waiting")
        self.assertEqual(len(self.inbox(w)), 1)   # 반려 근거는 한 번만 갔다(두 번째 반려에서 멈춤)
        # 더 돌려도 아무 일도 없다
        self.relay()
        self.assertEqual(len([r for r in self.rows() if r["kind"] == "review_loop"]), 2)

    def test_review_without_loop_is_single(self):
        w = self.e.spawn("ok", name="writer")
        self.done(w)
        rv = self.e.orch("review", w).stdout.strip()
        self.assertEqual(self.loop_of(rv), {})
        self.assertNotIn("왕복 검토", rf(os.path.join(self.e.run_dir(rv), "brief.md")))
        self.assertNotEqual(self.e.orch("review", w, "--rounds", "2", check=False).returncode, 0)


class TestLinksShape(unittest.TestCase):
    def test_build_links(self):
        rows = [
            {"ts": "2026-12-09T10:00:00+09:00", "from": "a-0001", "from_server": "gpu-b", "to": "b-0002",
             "to_server": "gpu-a", "kind": "msg", "text": "질문\n본문", "state": "delivered"},
            {"ts": "2026-12-09T10:01:00+09:00", "from": "b-0002", "from_server": "gpu-a", "to": "a-0001",
             "to_server": "gpu-b", "kind": "answer", "text": "답", "state": "delivered"},
            {"ts": "2026-12-09T10:02:00+09:00", "from": "a-0001", "from_server": "gpu-b", "to": "b-0002",
             "to_server": "gpu-a", "kind": "msg", "text": "고마워", "state": "delivered"},
            {"ts": "2026-12-09T10:03:00+09:00", "from": "orchestrator", "to": "a-0001", "kind": "orchestrator",
             "text": "x", "state": "delivered"},
        ]
        loops = {"rv-0004": M.loop_new("w-0003", "gpu-c", "rv-0004", "gpu-c", 3)}
        links = M.build_links(rows, loops, pair_max=6)
        la = links["a-0001"]
        self.assertEqual(len(la), 1)
        self.assertEqual(la[0], {"peer": "b-0002", "peer_name": "b", "peer_server": "gpu-a", "kind": "msg",
                                 "rounds": 2, "max_rounds": 6, "state": "open", "last_dir": "out",
                                 "last_ts": "2026-12-09T10:02:00+09:00", "last_text": "고마워"})
        self.assertEqual(links["b-0002"][0]["last_dir"], "in")
        lw = links["w-0003"][0]
        self.assertEqual((lw["kind"], lw["peer"], lw["rounds"], lw["max_rounds"], lw["state"], lw["last_dir"]),
                         ("review_loop", "rv-0004", 1, 3, "open", "out"))
        self.assertEqual(links["rv-0004"][0]["last_dir"], "in")
        self.assertNotIn("orchestrator", links)


class TestNoDuplicates(MsgCase):
    """중계가 전달 뒤 기록 전에 죽거나, 원격에는 넣었는데 ssh 가 끊겨도 한 번만 들어간다."""

    def relay_inproc(self):
        with mock.patch.dict(os.environ, self.e.env, clear=True):
            return RL.relay_once()

    def test_crash_after_deliver_before_record(self):
        a = self.e.spawn("ok", name="a")
        b = self.e.spawn("ok", name="b")
        self.done(a, b)
        self.msg(a, b, "한 번만 가야 함")
        orig = RL.Relay.record

        def crash(self_, **entry):
            raise RuntimeError("중계가 여기서 죽음")
        with mock.patch.object(RL.Relay, "record", crash):
            with self.assertRaises(RuntimeError):
                self.relay_inproc()
        self.assertEqual(len(self.inbox(b)), 1)           # 원격에는 이미 들어갔다
        self.assertEqual(self.rows(), [])                 # 기록은 못 했다
        self.assertNotIn("relay", json.loads(rf(os.path.join(self.e.run_dir(a), "outbox", "001.json"))))
        self.assertIs(RL.Relay.record, orig)
        self.relay_inproc()                               # 다시 돈다
        self.assertEqual(len(self.inbox(b)), 1)
        rows = self.rows()
        self.assertEqual([(r["id"], r["state"]) for r in rows], [("%s/001" % a, "delivered")])
        self.assertEqual(len([e for e in self.msg_events(b) if e["dir"] == "in"]), 1)
        self.assertEqual(json.loads(rf(os.path.join(self.e.run_dir(a), "outbox", "001.json")))["relay"]["state"],
                         "delivered")
        self.relay_inproc()
        self.assertEqual(len(self.inbox(b)), 1)
        self.assertEqual(len(self.rows()), 1)

    def test_ssh_timeout_after_remote_delivered(self):
        a = self.e.spawn("ok", name="a")
        b = self.e.spawn("ok", name="b", server="fake")
        self.done(a, b)
        self.msg(a, b, "원격에는 들어갔는데 응답이 끊김")
        orig = RL.Relay.deliver
        calls = []

        def flaky(self_, *args, **kw):
            res = orig(self_, *args, **kw)
            calls.append(res)
            if len(calls) == 1:
                raise RemoteError("fake", "시간 초과(60초)", 124)
            return res
        with mock.patch.dict(os.environ, self.e.env, clear=True), mock.patch.object(RL.Relay, "deliver", flaky):
            RL.relay_once()
            self.assertEqual(len(self.inbox(b)), 1)
            self.assertEqual(self.rows(), [])             # 오류로 보였으니 다음 회차에 다시
            RL.relay_once()
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1].get("dup"))
        self.assertEqual(calls[1]["inbox"], calls[0]["inbox"])
        self.assertEqual(len(self.inbox(b)), 1)
        self.assertEqual([r["state"] for r in self.rows()], ["delivered"])
        self.assertEqual(len([e for e in self.msg_events(b) if e["dir"] == "in"]), 1)

    def test_rejected_notice_once_after_crash(self):
        a = self.e.spawn("ok", name="a")
        self.done(a)
        self.msg(a, "nobody-0000", "있어?")

        def crash(self_, **entry):
            raise RuntimeError("죽음")
        with mock.patch.object(RL.Relay, "record", crash):
            with self.assertRaises(RuntimeError):
                self.relay_inproc()
        self.assertEqual(len(self.inbox(a)), 1)           # 알림은 들어갔다
        self.relay_inproc()
        self.relay_inproc()
        self.assertEqual(len(self.inbox(a)), 1)
        self.assertEqual(sorted(r["kind"] for r in self.rows()), ["msg", "notice"])

    def test_loop_crash_mid_step_delivers_once(self):
        self.e.env["FAKE_REVIEW_VERDICTS"] = "반려,통과"
        w = self.e.spawn("ok", name="writer")
        self.done(w)
        rv = self.e.orch("review", w, "--loop", "--rounds", "3").stdout.strip()
        self.done(rv)
        orig = RL.Relay.record
        crashed = []

        def crash_once(self_, **entry):
            if entry.get("kind") == "review_loop" and not crashed:
                crashed.append(entry["id"])
                raise RuntimeError("왕복 전달 뒤 죽음")
            return orig(self_, **entry)
        with mock.patch.object(RL.Relay, "record", crash_once):
            with self.assertRaises(RuntimeError):
                self.relay_inproc()
        self.assertEqual(crashed, ["loop/%s/1/r" % rv])
        lp = M.loops_load(self.e.env["ORCH_STATE_DIR"])[rv]
        self.assertEqual((lp["phase"], lp["round"]), ("reviewing", 1))   # loops.json 은 그대로
        self.assertEqual(len(self.inbox(w)), 1)
        self.pump(lambda: M.loops_load(self.e.env["ORCH_STATE_DIR"])[rv]["state"] == "passed", timeout=60)
        self.assertEqual(len(self.inbox(w)), 1)                # 반려 근거는 한 번만
        self.assertEqual(len(self.inbox(rv)), 1)
        ids = [r["id"] for r in self.rows() if r["kind"] == "review_loop"]
        self.assertEqual(ids, ["loop/%s/1/r" % rv, "loop/%s/1/w" % rv])
        outs = [e for e in self.msg_events(rv) if e["dir"] == "out"]
        self.assertEqual(len(outs), 1)                        # 보낸 쪽 msg 줄도 한 번


class FakeRelay(RL.Relay):
    """원격 없이 step_loop 만 시험한다. view 와 보고서, 전달 결과를 손으로 준다."""

    def __init__(self, runs, results):
        self.view = {"gpu-c": {"ok": True}}
        self.log = lambda m: None
        self.where = {k: "gpu-c" for k in runs}
        self.runs = runs
        self.limits = {"pair_max_rounds": 6, "wake_max": 10, "review_rounds": 3, "relay_interval": 3}
        self.rows = []
        self.done = []
        self.results = results
        self.sent = []

    def detail(self, rid):
        return {"result": self.results[rid]}

    def deliver(self, to, sender, sender_server, kind, text, body, allow_wake=True, msg_id=None):
        self.sent.append((to, msg_id))
        return {"ok": True, "inbox": "%03d.md" % sum(1 for t, _ in self.sent if t == to), "woke": True}

    def msg_event(self, *a, **k):
        pass

    def human(self, rid, text):
        self.done.append("human %s" % rid)

    def record(self, **entry):
        self.rows.append(entry)


class TestLoopSameSecond(unittest.TestCase):
    """두 턴이 같은 초에 끝나도(ended_at 이 같아도) 왕복이 멈추지 않는다."""

    T = "2026-12-09T19:13:38+09:00"

    def setUp(self):
        # 저장소의 config/servers.json 에 기대지 않는다(받은 사람은 아직 없을 수 있다)
        import json as _json
        import tempfile as _tf
        self._tmp = _tf.mkdtemp(prefix="orchtest.")
        cfg = os.path.join(self._tmp, "servers.json")
        with open(cfg, "w") as f:
            _json.dump({"servers": [{"key": "gpu-c", "label": "gpu-c", "ssh": None}]}, f)
        self._old = os.environ.get("ORCH_CONFIG")
        os.environ["ORCH_CONFIG"] = cfg

    def tearDown(self):
        import shutil as _sh
        if self._old is None:
            os.environ.pop("ORCH_CONFIG", None)
        else:
            os.environ["ORCH_CONFIG"] = self._old
        _sh.rmtree(self._tmp, ignore_errors=True)

    def info(self, done):
        return {"state": "done", "alive": False, "ended_at": self.T, "inbox_done": list(done)}

    def test_same_second_turns_progress(self):
        lp = M.loop_new("w-0001", "gpu-c", "rv-0002", "gpu-c", 3)
        runs = {"w-0001": self.info([]), "rv-0002": self.info([])}
        r = FakeRelay(runs, {"rv-0002": "판정: 반려\n틀림", "w-0001": "고침"})
        r.step_loop(lp)
        self.assertEqual((lp["phase"], lp["await_writer"]), ("fixing", "001.md"))
        # 작성 세션이 아직 그 inbox 를 처리하지 않았으면(끝난 상태가 예전 것) 기다린다
        r.step_loop(lp)
        self.assertEqual(lp["phase"], "fixing")
        # 처리하고 같은 초에 끝남
        runs["w-0001"] = self.info(["001.md"])
        r.step_loop(lp)
        self.assertEqual((lp["phase"], lp["round"], lp["await_review"]), ("reviewing", 2, "001.md"))
        # 검토 세션의 다음 턴도 같은 초에 끝났지만 inbox 를 처리했으니 판정을 읽는다
        r.step_loop(lp)
        self.assertEqual(lp["state"], "open")               # 아직 001.md 를 처리 안 함
        runs["rv-0002"] = self.info(["001.md"])
        r.results["rv-0002"] = "판정: 통과"
        r.step_loop(lp)
        self.assertEqual((lp["state"], lp["round"]), ("passed", 2))
        self.assertEqual(r.sent, [("w-0001", "loop/rv-0002/1/r"), ("rv-0002", "loop/rv-0002/1/w")])

    def test_alive_or_running_waits(self):
        lp = M.loop_new("w-0001", "gpu-c", "rv-0002", "gpu-c", 3)
        runs = {"w-0001": self.info([]), "rv-0002": dict(self.info([]), alive=True)}
        r = FakeRelay(runs, {"rv-0002": "판정: 반려"})
        r.step_loop(lp)
        self.assertEqual((lp["phase"], r.sent), ("reviewing", []))
        runs["rv-0002"] = dict(self.info([]), state="running", alive=False)
        r.step_loop(lp)
        self.assertEqual(r.sent, [])

    def test_over_rounds_same_second(self):
        lp = M.loop_new("w-0001", "gpu-c", "rv-0002", "gpu-c", 2)
        runs = {"w-0001": self.info([]), "rv-0002": self.info([])}
        r = FakeRelay(runs, {"rv-0002": "판정: 반려", "w-0001": "고침"})
        r.step_loop(lp)
        runs["w-0001"] = self.info(["001.md"])
        r.step_loop(lp)
        runs["rv-0002"] = self.info(["001.md"])
        r.step_loop(lp)
        self.assertEqual((lp["state"], lp["round"]), ("stopped", 2))
        self.assertIn("검토 왕복 2번에도 통과하지 못함", lp["note"])
        self.assertEqual(sorted(x for x in r.done if x.startswith("human")), ["human rv-0002", "human w-0001"])

    def test_loop_respects_wake_limit(self):
        lp = M.loop_new("w-0001", "gpu-c", "rv-0002", "gpu-c", 3)
        runs = {"w-0001": self.info([]), "rv-0002": self.info([])}
        r = FakeRelay(runs, {"rv-0002": "판정: 반려"})
        r.limits["wake_max"] = 1
        r.rows = [{"to": "w-0001", "woke": True, "kind": "msg", "from": "x-0003"}]
        seen = []

        def deliver(to, sender, ss, kind, text, body, allow_wake=True, msg_id=None):
            seen.append(allow_wake)
            return {"ok": False, "reason": "wake_limit"}
        r.deliver = deliver
        r.step_loop(lp)
        self.assertEqual(seen, [False])
        self.assertEqual(lp["state"], "stopped")
        self.assertIn("깨우기 한도", lp["note"])


class TestFinishingRunnerGap(MsgCase):
    """실행기가 끝 상태를 적은 뒤 프로세스가 아직 살아 있는 틈에 온 메시지도 읽힌다."""

    def test_done_but_pid_alive_is_woken_not_queued(self):
        a = self.e.spawn("ok", name="a")
        b = self.e.spawn("ok", name="b")
        self.done(a, b)
        # 끝 상태가 적혔지만 pid 는 살아 있는 orch-run 처럼 보이는 프로세스
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "orch-run"])
        try:
            path = os.path.join(self.e.run_dir(b), "status.json")
            st = json.loads(rf(path))
            st["pid"] = p.pid
            with open(path, "w") as f:
                json.dump(st, f)
            self.msg(a, b, "틈에 온 메시지")
            self.relay()
            row = self.rows()[0]
            self.assertEqual((row["queued"], row["woke"]), (False, True))
            self.e.wait_for(lambda: len(self.calls(b)) == 2 and self.e.status(b)["state"] == "done", timeout=20)
            self.assertIn("틈에 온 메시지", self.calls(b)[1]["prompt_head"] + list(self.inbox(b).values())[0])
        finally:
            p.kill()
            p.wait()


if __name__ == "__main__":
    unittest.main()
