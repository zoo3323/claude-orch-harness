"""턴 도중 전달 시험(가짜 claude, 임시 ORCH_HOME).

claude 실행기는 표준 입력을 stream-json 으로 열어 두고, 일하는 중에 inbox 에 들어온 것을 그 턴 안에 써 넣는다.
가짜 claude 는 진짜(2.1.347)처럼 도구 결과 뒤에 받아 같은 턴에서 처리한다(tests/fake_claude 설명).
"""
import json
import os
import subprocess
import sys
import unittest

from test_cli_env import EnvCase

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from orchlib import relay as RL  # noqa: E402


def rf(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class MidturnCase(EnvCase):
    def setUp(self):
        super().setUp()
        self.e.env["FAKE_STEER_STEPS"] = "8"
        self.e.env["FAKE_STEER_SLEEP"] = "0.5"

    def rd(self, rid):
        return self.e.run_dir(rid)

    def steer(self, rid):
        p = os.path.join(self.rd(rid), "fake_steer.jsonl")
        if not os.path.exists(p):
            return []
        return [json.loads(l) for l in rf(p).splitlines() if l.strip()]

    def calls(self, rid):
        return [json.loads(l) for l in rf(os.path.join(self.rd(rid), "fake_calls.jsonl")).splitlines()]

    def runner(self, rid):
        return json.loads(rf(os.path.join(self.rd(rid), "runner.json")))

    def sends(self, rid):
        return [e for e in self.e.events(rid) if e["kind"] == "send"]

    def first_tool(self, rid):
        self.e.wait_for(lambda: any(e["kind"] == "tool" for e in self.e.events(rid)), timeout=15)

    def deliver(self, rid, payload):
        p = subprocess.run([sys.executable, os.path.join(self.e.home, "bin", "orch-run"), "deliver", rid],
                           input=json.dumps(payload, ensure_ascii=False).encode(), env=self.e.env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def add_human(self, rid, kind, text):
        p = subprocess.run([sys.executable, os.path.join(self.e.home, "bin", "orch-run"), "human", rid],
                           input=json.dumps({"kind": kind, "text": text}).encode(), env=self.e.env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 0, p.stderr)


class TestMidturn(MidturnCase):
    def test_delivered_inside_running_turn(self):
        rid = self.e.spawn("steer", name="st")
        self.first_tool(rid)
        res = self.e.orch_json("send", rid, "계획 바꿔: 한 시간만 확인해")
        self.assertEqual((res["queued"], res["woke"], res["midturn"]), (True, False, True))
        self.e.orch("wait", rid, "--timeout", "40")
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(len(self.calls(rid)), 1)                       # --resume 없이 같은 프로세스
        got = self.steer(rid)
        self.assertEqual([(g["where"], g["text"]) for g in got], [("midturn", "계획 바꿔: 한 시간만 확인해")])
        ev = self.e.events(rid)
        snd = [e for e in ev if e["kind"] == "send"]
        self.assertEqual(len(snd), 1)
        self.assertTrue(snd[0]["midturn"])
        self.assertEqual(snd[0]["inbox"], "001.md")
        self.assertIn("턴 도중 전달된 지시(001.md)", snd[0]["summary"])
        self.assertTrue(any(e["summary"] == "턴 도중 지시가 세션에 들어감(001.md)" for e in ev))
        # 전달은 턴이 끝나기(result) 전에 일어났다
        kinds = [e["kind"] for e in ev]
        self.assertLess(kinds.index("send"), kinds.index("result"))
        self.assertFalse(self.runner(rid)["stdin_open"])
        self.assertEqual(self.runner(rid)["inbox_done"], ["001.md"])

    def test_many_in_order_once_each(self):
        self.e.env["FAKE_STEER_STEPS"] = "10"
        self.e.env["FAKE_STEER_SLEEP"] = "0.4"
        rid = self.e.spawn("steer", name="many")
        self.first_tool(rid)
        texts = ["첫째 지시", "둘째 지시", "셋째 지시"]
        for t in texts:
            self.assertTrue(self.e.orch_json("send", rid, t)["midturn"])
        self.e.orch("wait", rid, "--timeout", "40")
        got = self.steer(rid)
        self.assertEqual([g["text"] for g in got], texts)                # 보낸 순서, 한 번씩
        self.assertTrue(all(g["where"] == "midturn" for g in got))
        self.assertEqual(len(self.calls(rid)), 1)
        self.assertEqual(self.runner(rid)["inbox_done"], ["001.md", "002.md", "003.md"])
        self.assertEqual([e["inbox"] for e in self.sends(rid)], ["001.md", "002.md", "003.md"])

    def test_same_msg_id_twice_goes_in_once(self):
        rid = self.e.spawn("steer", name="dup")
        self.first_tool(rid)
        payload = {"from": "peer-aaaa", "text": "한 번만", "body": "[세션 간 메시지]\n한 번만", "msg_id": "peer-aaaa/001.md"}
        r1 = self.deliver(rid, payload)
        r2 = self.deliver(rid, payload)
        self.assertTrue(r1["midturn"])
        self.assertTrue(r2["dup"])
        self.assertEqual(r2["inbox"], r1["inbox"])
        self.e.orch("wait", rid, "--timeout", "40")
        self.assertEqual(len(self.steer(rid)), 1)
        self.assertEqual(len([n for n in os.listdir(os.path.join(self.rd(rid), "inbox")) if n.endswith(".md")]), 1)
        self.assertIn("peer-aaaa 가 보냄", self.sends(rid)[0]["summary"])

    def test_idle_session_is_still_woken(self):
        rid = self.e.spawn("ok", name="idle")
        self.e.orch("wait", rid)
        res = self.e.orch_json("send", rid, "쉬다가 이어서")
        self.assertEqual((res["queued"], res["woke"], res["midturn"]), (False, True, False))
        self.e.orch("wait", rid, "--timeout", "30")
        self.assertEqual(self.e.status(rid)["state"], "done")
        c = self.calls(rid)
        self.assertEqual(len(c), 2)
        self.assertTrue(c[1]["resume"])
        self.assertEqual(c[1]["prompt_head"], "쉬다가 이어서")
        self.assertEqual(self.runner(rid)["inbox_done"], ["001.md"])

    def test_idle_send_output_says_started(self):
        rid = self.e.spawn("ok", name="idle2")
        self.e.orch("wait", rid)
        p = self.e.orch("send", rid, "깨워")
        self.assertIn("쉬고 있어 이어서 시작함", p.stdout)
        self.e.orch("wait", rid, "--timeout", "30")

    def test_inbox_done_marked_at_delivery_but_turn_not_done_until_end(self):
        rid = self.e.spawn("steer", name="idone")
        self.first_tool(rid)
        self.e.orch("send", rid, "중간 지시")
        self.e.wait_for(lambda: "001.md" in self.runner(rid).get("inbox_done", []), timeout=10)
        st = self.e.status(rid)
        info = {"alive": True, "state": st["state"], "inbox_done": self.runner(rid)["inbox_done"]}
        self.assertEqual(st["state"], "running")
        # 중계의 왕복 판단: inbox 를 처리했어도 세션이 아직 일하면 턴이 끝난 것이 아니다
        self.assertFalse(RL.Relay.turn_done(info, "001.md"))
        self.e.orch("wait", rid, "--timeout", "40")
        st = self.e.status(rid)
        info = {"alive": False, "state": st["state"], "inbox_done": self.runner(rid)["inbox_done"]}
        self.assertTrue(RL.Relay.turn_done(info, "001.md"))

    def test_peer_message_midturn_does_not_clear_human(self):
        rid = self.e.spawn("steer", name="peer")
        self.first_tool(rid)
        self.add_human(rid, "blocked", "동료 말로는 풀리지 않을 것")
        self.deliver(rid, {"from": "peer-bbbb", "text": "참고", "body": "[세션 간 메시지]\n참고", "msg_id": "peer-bbbb/001.md"})
        self.e.orch("wait", rid, "--timeout", "40", check=False)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "waiting")
        self.assertEqual([h["text"] for h in st["needs_human"]], ["동료 말로는 풀리지 않을 것"])

    def test_orchestrator_midturn_clears_human(self):
        rid = self.e.spawn("steer", name="orchclr")
        self.first_tool(rid)
        self.add_human(rid, "blocked", "지시로 풀릴 것")
        self.e.orch("send", rid, "이렇게 해")
        self.e.orch("wait", rid, "--timeout", "40")
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["needs_human"], [])
        self.assertTrue(any(e["summary"] == "사람 확인 1개를 비움(턴 도중 지시 001.md)" for e in self.e.events(rid)))


class TestTurnEndRace(MidturnCase):
    """턴이 끝나는 순간과 겹친 지시는 빠지지도 두 번 들어가지도 않는다."""

    def at_end(self, rid):
        self.e.wait_for(lambda: os.path.exists(os.path.join(self.rd(rid), "fake_at_end")), timeout=15)

    def test_written_just_before_result_runs_as_next_turn_same_process(self):
        # 실행기는 넣었지만 claude 는 이미 마지막 result 를 내는 중: 같은 프로세스가 새 턴으로 처리한다
        self.e.env["FAKE_END_PAUSE"] = "2"
        rid = self.e.spawn("slowend", name="race1")
        self.at_end(rid)
        self.assertTrue(self.e.orch_json("send", rid, "끝날 때 온 지시")["midturn"])
        self.e.wait_for(lambda: "001.md" in self.runner(rid).get("inbox_done", []), timeout=5)
        self.e.orch("wait", rid, "--timeout", "30")
        self.assertEqual(self.e.status(rid)["state"], "done")
        self.assertEqual([(g["where"], g["text"]) for g in self.steer(rid)], [("next_turn", "끝날 때 온 지시")])
        self.assertEqual(len(self.calls(rid)), 1)
        self.assertEqual(self.runner(rid)["inbox_done"], ["001.md"])
        self.assertEqual(len(self.sends(rid)), 1)
        self.assertEqual(len([e for e in self.e.events(rid) if e["kind"] == "result"]), 2)

    def test_pending_at_result_is_flushed_not_lost(self):
        # 주입 스레드가 보기 전에 result 가 오면 result 처리에서 바로 넣는다
        self.e.env["ORCH_INJECT_INTERVAL"] = "30"
        self.e.env["FAKE_END_PAUSE"] = "1.5"
        rid = self.e.spawn("slowend", name="race2")
        self.at_end(rid)
        self.assertTrue(self.e.orch_json("send", rid, "결과 직전 지시")["midturn"])
        self.e.orch("wait", rid, "--timeout", "40")
        self.assertEqual(self.e.status(rid)["state"], "done")
        self.assertEqual([(g["where"], g["text"]) for g in self.steer(rid)], [("next_turn", "결과 직전 지시")])
        self.assertEqual(len(self.calls(rid)), 1)
        snd = self.sends(rid)
        self.assertEqual(len(snd), 1)
        self.assertIn("턴 끝에 이어 넣은 지시(001.md)", snd[0]["summary"])
        self.assertFalse(snd[0]["midturn"])
        self.assertEqual(self.runner(rid)["inbox_done"], ["001.md"])

    def test_after_stdin_closed_falls_back_to_resume(self):
        # result 뒤 표준 입력을 닫은 다음(여기서는 끝나지 않고 남은 claude)에 온 것은 예전처럼 끝난 뒤 --resume
        self.e.env["ORCH_RESULT_GRACE"] = "2"
        rid = self.e.spawn("linger", name="late")
        self.e.wait_for(lambda: os.path.exists(os.path.join(self.rd(rid), "fake_linger.pid")))
        self.e.wait_for(lambda: self.runner(rid).get("stdin_open") is False, timeout=5)
        res = self.e.orch_json("send", rid, "늦게 온 지시")
        self.assertEqual((res["queued"], res["midturn"]), (True, False))
        p = self.e.orch("wait", rid, "--timeout", "30")
        self.assertEqual(self.e.status(rid)["state"], "done", p.stdout)
        c = self.calls(rid)
        self.assertEqual(len(c), 2)
        self.assertTrue(c[1]["resume"])
        self.assertEqual(c[1]["prompt_head"], "늦게 온 지시")
        self.assertEqual(self.steer(rid), [])
        self.assertEqual(self.runner(rid)["inbox_done"], ["001.md"])

    def test_written_but_never_received_is_put_back(self):
        # 넣었는데 claude 가 받지 않고(replay 없음) result 없이 죽으면 inbox_done 에서 빼서 다음에 보낸다
        self.e.env["FAKE_END_PAUSE"] = "2"
        rid = self.e.spawn("deaf", name="deaf")
        self.at_end(rid)
        self.e.orch("send", rid, "받지 못할 지시")
        self.e.wait_for(lambda: any(e["kind"] == "send" for e in self.e.events(rid)), timeout=5)
        self.e.orch("wait", rid, "--timeout", "30", check=False)
        self.assertEqual(self.e.status(rid)["state"], "failed")
        self.assertNotIn("001.md", self.runner(rid).get("inbox_done", []))
        self.assertTrue(any("되돌림" in e["summary"] for e in self.e.events(rid)))
        # 다시 보내면 되돌린 것부터 차례로 들어간다
        self.e.orch("send", rid, "FAKE_MODE: ok 다음 지시")
        self.e.orch("wait", rid, "--timeout", "30", check=False)
        c = self.calls(rid)
        self.assertEqual(len(c), 2)
        self.assertEqual(c[1]["prompt_head"], "받지 못할 지시")
        self.assertEqual(set(self.runner(rid)["inbox_done"]), {"001.md", "002.md"})


if __name__ == "__main__":
    unittest.main()
