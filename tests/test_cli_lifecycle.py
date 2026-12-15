"""orch 명령 시험: spawn, wait, send, stop, rm, review, task, 원격(가짜 ssh)."""
import json
import os
import subprocess
import sys
import time
import unittest

from test_cli_env import ORCH, EnvCase


def rf(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def wf(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class TestSpawnStates(EnvCase):
    def test_spawn_prints_only_id_and_returns_fast(self):
        b = self.e.brief("FAKE_MODE: long\n")
        t0 = time.time()
        p = self.e.orch("spawn", "gpu-c", "quick", "--brief", b, "--cwd", self.e.tmp + "/w")
        self.assertLess(time.time() - t0, 5)
        lines = p.stdout.splitlines()
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"^quick-[0-9a-f]{4}$")
        self.e.orch("stop", lines[0])

    def test_running_then_done(self):
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.3"
        rid = self.e.spawn("ok", name="good", extra=["--task", "0"])
        self.e.wait_for(lambda: self.e.status(rid)["state"] == "running")
        p = self.e.orch("wait", rid)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertTrue(st["result_present"])
        self.assertEqual(st["exit_code"], 0)
        self.assertEqual(st["turns"], 3)
        self.assertIn("완료", p.stdout)
        self.assertIn("가짜 세션이 쓴 보고서", p.stdout)
        kinds = [e["kind"] for e in self.e.events(rid)]
        for k in ("start", "text", "tool", "tool_result", "result"):
            self.assertIn(k, kinds)
        # 과제에 세션이 이어졌다
        tasks = self.e.orch_json("task", "ls")["tasks"]
        self.assertIn(rid, tasks[0]["runs"])

    def test_no_result_is_failed(self):
        rid = self.e.spawn("noresult")
        p = self.e.orch("wait", rid, check=False)
        self.assertEqual(p.returncode, 1)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "failed")
        self.assertFalse(st["result_present"])
        self.assertIn("result.md", st["current"])

    def test_permission_denied_then_continued_is_cleared(self):
        """거부 뒤 세션이 다음 도구 호출로 이어 가면 사람 확인에서 빠지고 events 에 기록만 남는다."""
        rid = self.e.spawn("deny")
        self.e.orch("wait", rid)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["needs_human"], [])
        self.assertEqual(len(st["human_acked"]), 1)  # 같은 거부가 세 곳에 찍혀도 하나로
        ev = self.e.events(rid)
        denied = [e for e in ev if e["kind"] == "denied"]
        self.assertEqual(len(denied), 1)
        self.assertIn("Bash", denied[0]["summary"])
        notes = [e["summary"] for e in ev if e["summary"].startswith("사람 확인에서 뺌")]
        self.assertEqual(len(notes), 1)
        self.assertIn("다음 도구 호출(Write)", notes[0])
        self.assertIn("Bash 거부됨", notes[0])

    def test_permission_denied_then_turn_success_is_cleared(self):
        rid = self.e.spawn("denylast", name="dl")
        self.e.orch("wait", rid)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["needs_human"], [])
        self.assertTrue(any("턴이 성공으로 끝남" in e["summary"] for e in self.e.events(rid)))

    def test_question_still_waits(self):
        rid = self.e.spawn("question", name="q")
        self.e.orch("wait", rid, check=False)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "waiting")
        self.assertEqual([h["kind"] for h in st["needs_human"]], ["question"])
        with open(os.path.join(self.e.env["ORCH_STATE_DIR"], "human.jsonl")) as f:
            rows = [json.loads(l) for l in f]
        self.assertEqual(rows[0]["run_id"], rid)
        self.assertEqual(rows[0]["kind"], "question")
        self.assertIsNone(rows[0]["resolved_at"])

    def test_crash_is_failed(self):
        rid = self.e.spawn("crash")
        self.e.orch("wait", rid, check=False)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "failed")
        self.assertEqual(st["exit_code"], 3)

    def test_bad_name_rejected(self):
        b = self.e.brief("x")
        p = self.e.orch("spawn", "gpu-c", "Bad_Name", "--brief", b, check=False)
        self.assertNotEqual(p.returncode, 0)
        p = self.e.orch("spawn", "nowhere", "ok", "--brief", b, check=False)
        self.assertNotEqual(p.returncode, 0)


class TestWait(EnvCase):
    def test_wait_prints_nothing_until_done(self):
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.25"
        rid = self.e.spawn("ok", name="slow")
        out = open(os.path.join(self.e.tmp, "wait.out"), "w+")
        err = open(os.path.join(self.e.tmp, "wait.err"), "w+")
        p = subprocess.Popen([sys.executable, ORCH, "wait", rid], env=self.e.env, stdout=out, stderr=err)
        time.sleep(1.0)
        self.assertIsNone(p.poll(), "wait 이 너무 일찍 끝남")
        self.assertEqual(os.path.getsize(out.name), 0)
        self.assertEqual(os.path.getsize(err.name), 0)
        p.wait(timeout=30)
        out.seek(0)
        text = out.read()
        out.close()
        err.close()
        self.assertEqual(p.returncode, 0)
        self.assertIn(rid, text)
        self.assertIn("완료", text)

    def test_wait_timeout_and_many(self):
        a = self.e.spawn("long", name="a")
        b = self.e.spawn("ok", name="b")
        p = self.e.orch("wait", a, b, "--timeout", "1", check=False)
        self.assertEqual(p.returncode, 3)
        self.assertIn("시간 안에 끝나지 않음", p.stdout)
        res = self.e.orch_json("wait", b)
        self.assertEqual(res[0]["state"], "done")
        self.e.orch("stop", a)

    def test_default_timeout_is_3000(self):
        sys.path.insert(0, os.path.dirname(ORCH) + "/..")
        from orchlib import cli
        self.assertEqual(cli.build_parser().parse_args(["wait", "x-0000"]).timeout, 3000)

    def start_wait(self, *ids):
        out = open(os.path.join(self.e.tmp, "wait.out"), "w+")
        p = subprocess.Popen([sys.executable, ORCH, "wait"] + list(ids), env=self.e.env,
                             stdout=out, stderr=subprocess.STDOUT, text=True)
        return p, out

    def test_rewoken_target_is_waited_again(self):
        """예전 결함: A 가 먼저 끝나 '끝남'으로 굳은 뒤 다시 깨워져도 B 가 끝나면 돌아왔다."""
        a = self.e.spawn("ok", name="a")
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.4"
        b = self.e.spawn("ok", name="b")        # 4초쯤 돈다
        self.e.wait_for(lambda: self.e.status(a)["state"] == "done")
        p, out = self.start_wait(a, b)
        time.sleep(0.5)
        env = dict(self.e.env, FAKE_CLAUDE_DELAY="2.5")   # 이어 받은 A 는 10초쯤 돈다
        subprocess.run([sys.executable, ORCH, "send", a, "더 해"], env=env, check=True, stdout=subprocess.PIPE)
        p.wait(timeout=60)
        st = self.e.status(a)
        self.assertEqual(st["state"], "done")       # 돌아왔을 때 A 는 이어 받은 일까지 끝나 있다
        self.assertIn("이어 받음", rf(os.path.join(self.e.run_dir(a), "result.md")))
        self.assertEqual(self.e.status(b)["state"], "done")
        self.assertEqual(p.returncode, 0)
        out.seek(0)
        text = out.read()
        out.close()
        self.assertEqual(text.count("세션  "), 1)     # 표 머리는 한 번
        self.assertNotIn("실행 중", text)

    def test_waiting_and_failed_count_as_end(self):
        a = self.e.spawn("question", name="q")
        b = self.e.spawn("noresult", name="n")
        p = self.e.orch("wait", a, b, "--timeout", "30", check=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("사람 확인 대기", p.stdout)
        self.assertIn("실패", p.stdout)
        self.assertIn("사람 확인 필요 [question]", p.stdout)

    def beat(self):
        os.makedirs(self.e.env["ORCH_STATE_DIR"], exist_ok=True)
        from datetime import datetime
        wf(os.path.join(self.e.env["ORCH_STATE_DIR"], "relay_beat.json"),
           json.dumps({"at": datetime.now().astimezone().isoformat(timespec="seconds"), "pid": 1}))

    def outbox_msg(self, sender, to):
        ob = os.path.join(self.e.run_dir(sender), "outbox")
        os.makedirs(ob, exist_ok=True)
        wf(os.path.join(ob, "001.json"), json.dumps({"to": to, "text": "확인 부탁", "kind": "msg",
                                                     "ts": "2026-12-10T00:00:00+09:00"}))

    def test_pending_message_holds_wait_while_relay_runs(self):
        a = self.e.spawn("ok", name="a")
        b = self.e.spawn("ok", name="b")
        self.e.orch("wait", a, b)
        self.outbox_msg(a, b)
        # 중계가 돌지 않으면(표시 없음) 전할 메시지를 기다리지 않는다
        self.assertEqual(self.e.orch("wait", b, "--timeout", "10").returncode, 0)
        self.beat()
        p, out = self.start_wait(b)
        time.sleep(1.5)
        self.assertIsNone(p.poll(), "중계가 아직 전하지 않은 메시지가 있는데 돌아옴")
        self.assertEqual(os.path.getsize(out.name), 0)
        self.beat()
        self.e.orch("relay", "--once")                # 중계가 B 에게 전하고 B 가 깨어 돈다
        p.wait(timeout=30)
        out.close()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(len([l for l in rf(os.path.join(self.e.run_dir(b), "fake_calls.jsonl")).splitlines()]), 2)
        self.assertEqual(self.e.status(b)["state"], "done")

    def test_open_review_loop_holds_wait(self):
        a = self.e.spawn("ok", name="w")
        self.e.orch("wait", a)
        self.beat()
        loops = os.path.join(self.e.env["ORCH_STATE_DIR"], "loops.json")
        wf(loops, json.dumps({"review-w-0000": {"writer": a, "state": "open", "phase": "reviewing"}}))
        p = self.e.orch("wait", a, "--timeout", "1.5", check=False)
        self.assertEqual(p.returncode, 3)
        self.assertIn("검토 왕복 진행 중", p.stdout)
        wf(loops, json.dumps({"review-w-0000": {"writer": a, "state": "passed", "phase": "reviewing"}}))
        self.assertEqual(self.e.orch("wait", a, "--timeout", "10").returncode, 0)


class TestAck(EnvCase):
    def add_human(self, rid, kind, text):
        p = subprocess.run([sys.executable, os.path.join(self.e.home, "bin", "orch-run"), "human", rid],
                           input=json.dumps({"kind": kind, "text": text}).encode(), env=self.e.env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_ack_finished_waiting_session(self):
        rid = self.e.spawn("question", name="q")
        self.e.orch("wait", rid, check=False)
        self.add_human(rid, "permission", "Bash 거부됨: 손으로 넣은 것")
        self.assertEqual(len(self.e.status(rid)["needs_human"]), 2)
        # 기본은 권한 거부만
        r = self.e.orch_json("ack", rid)
        self.assertEqual((r["cleared"], r["left"], r["state"]), (1, 1, "waiting"))
        self.assertEqual([h["kind"] for h in self.e.status(rid)["needs_human"]], ["question"])
        # --all 이면 전부, 남은 것이 없으니 끝날 때 규칙대로 done
        p = self.e.orch("ack", rid, "--all")
        self.assertIn("1개 비움, 0개 남음(완료)", p.stdout)
        st = self.e.status(rid)
        self.assertEqual((st["state"], st["needs_human"]), ("done", []))
        self.assertTrue(any(e["summary"].startswith("orch ack 로 사람 확인에서 뺌") for e in self.e.events(rid)))
        with open(os.path.join(self.e.env["ORCH_STATE_DIR"], "human.jsonl")) as f:
            rows = [json.loads(l) for l in f]
        self.assertTrue(rows and all(r.get("resolved_at") for r in rows))
        # 다시 해도 아무 일 없음
        self.assertEqual(self.e.orch_json("ack", rid, "--all")["cleared"], 0)

    def test_ack_while_running_is_not_overwritten(self):
        """실행기가 메모리의 needs_human 을 디스크에 다시 써도 비운 항목이 되살아나지 않는다."""
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.4"
        rid = self.e.spawn("ok", name="run")
        self.e.wait_for(lambda: self.e.status(rid)["state"] == "running")
        self.add_human(rid, "blocked", "잠깐 막힘")
        time.sleep(1.0)  # 실행기가 디스크 값을 한 번 이상 합쳐 메모리에 갖게 한다
        self.assertEqual(self.e.status(rid)["state"], "running")
        r = self.e.orch_json("ack", rid, "--all")
        self.assertEqual(r["cleared"], 1)
        self.e.orch("wait", rid)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")   # 되살아났으면 waiting
        self.assertEqual(st["needs_human"], [])

    def test_queued_send_clears_needs_human(self):
        """도는 세션에 줄 세운 지시가 처리될 때 needs_human 이 비고, 디스크와 합칠 때 되살아나지 않는다."""
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.4"
        rid = self.e.spawn("ok", name="qs")
        self.e.wait_for(lambda: self.e.status(rid)["state"] == "running")
        self.add_human(rid, "blocked", "줄 세운 지시로 풀릴 것")
        time.sleep(1.0)
        self.assertTrue(json.loads(self.e.orch("send", rid, "이어서", "--json").stdout)["queued"])
        self.e.orch("wait", rid)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["needs_human"], [])
        # 일하는 중에 보낸 지시는 그 턴 안에 들어가며(턴 도중 전달) 그때 사람 확인을 푼다
        self.assertTrue(any(e["summary"].startswith("사람 확인 1개를 비움(") and "001.md)" in e["summary"]
                            for e in self.e.events(rid)), [e["summary"] for e in self.e.events(rid)])


class TestOldRunnerPermissionFilter(EnvCase):
    """이미 도는 옛 실행기가 남긴 권한 거부는 보는 쪽(orch ls/show/wait)에서 거른다."""

    def plant(self, rid, state, activity):
        p = os.path.join(self.e.run_dir(rid), "status.json")
        st = self.e.status(rid)
        if not hasattr(self, "stand_in"):
            # 실행기로 보이는(cmdline 에 orch-run 이 든) 대역 프로세스. 없으면 load_status 가 failed 로 고친다
            self.stand_in = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "orch-run"])
            self.addCleanup(self.stand_in.wait)
            self.addCleanup(self.stand_in.kill)
        st.update({"state": state, "pid": self.stand_in.pid, "ended_at": None,
                   "updated_at": activity, "last_activity_at": activity,
                   "needs_human": [{"ts": "2026-12-10T10:00:00+09:00", "kind": "permission", "text": "Bash 거부됨: 옛 것"},
                                   {"ts": "2026-12-10T10:00:01+09:00", "kind": "blocked", "text": "진짜 막힘"}]})
        with open(p, "w") as f:
            json.dump(st, f)

    def test_running_and_moved_on_is_hidden(self):
        rid = self.e.spawn("ok", name="old")
        self.e.orch("wait", rid)
        self.plant(rid, "running", "2026-12-10T12:00:00+09:00")
        run = [r for s in self.e.orch_json("ls")["servers"] for r in s["runs"] if r["id"] == rid][0]
        self.assertEqual((run["state"], [h["kind"] for h in run["needs_human"]]), ("running", ["blocked"]))
        out = self.e.orch("show", rid).stdout
        self.assertIn("진짜 막힘", out)
        self.assertNotIn("옛 것", out)
        # 상태 파일은 그대로 둔다(보이는 것만 거름)
        self.assertEqual(len(self.e.status(rid)["needs_human"]), 2)

    def test_not_hidden_without_later_activity_or_when_not_running(self):
        rid = self.e.spawn("ok", name="old2")
        self.e.orch("wait", rid)
        self.plant(rid, "running", "2026-12-10T10:00:03+09:00")   # 거부를 적은 쓰기와 거의 같은 때
        self.assertIn("옛 것", self.e.orch("show", rid).stdout)
        self.plant(rid, "waiting", "2026-12-10T12:00:00+09:00")   # 멈춰 기다리면 남긴다
        self.assertIn("옛 것", self.e.orch("show", rid).stdout)


class TestElapsed(EnvCase):
    def test_elapsed_function(self):
        sys.path.insert(0, os.path.dirname(ORCH) + "/..")
        from orchlib import cli, config
        now = config.parse_ts("2026-12-10T10:00:00+09:00")
        # 끝난 세션: 시작부터 끝까지
        self.assertEqual(cli.elapsed_s({"state": "done", "started_at": "2026-12-10T09:00:00+09:00",
                                        "ended_at": "2026-12-10T09:10:00+09:00"}, now), 600)
        # 도는 세션: 시작부터 지금까지
        self.assertEqual(cli.elapsed_s({"state": "running", "started_at": "2026-12-10T09:59:00+09:00",
                                        "ended_at": None}, now), 60)
        # 깨워져 도는 세션: 앞서 돈 시간 + 이번 실행 시작부터 지금까지(쉬던 시간은 빼고)
        self.assertEqual(cli.elapsed_s({"state": "running", "started_at": "2026-12-10T08:00:00+09:00",
                                        "run_started_at": "2026-12-10T09:59:30+09:00", "active_s": 600,
                                        "ended_at": None}, now), 630)
        # 도는데 ended_at 이 남아 있어도 지금까지
        self.assertEqual(cli.elapsed_s({"state": "starting", "started_at": "2026-12-10T09:59:00+09:00",
                                        "ended_at": "2026-12-10T09:59:10+09:00"}, now), 60)
        self.assertIsNone(cli.elapsed_s({}, now))

    def test_woken_and_queued_sessions(self):
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.3"
        rid = self.e.spawn("ok", name="el")
        self.e.wait_for(lambda: self.e.status(rid)["state"] == "running")
        self.assertTrue(json.loads(self.e.orch("send", rid, "줄 세움", "--json").stdout)["queued"])
        self.e.orch("wait", rid)
        st1 = self.e.status(rid)
        first = json.loads(self.e.orch("ls", "--json").stdout)["servers"][0]["runs"][0]["elapsed_s"]
        self.assertGreaterEqual(first, 2)
        time.sleep(4)                                     # 쉬는 시간
        self.e.orch("send", rid, "깨움")
        st = self.e.status(rid)
        self.assertEqual(st["started_at"], st1["started_at"])
        self.assertNotEqual(st["run_started_at"], st1["started_at"])
        self.assertGreaterEqual(st["active_s"], first - 1)
        self.e.orch("wait", rid)
        st2 = self.e.status(rid)
        total = json.loads(self.e.orch("ls", "--json").stdout)["servers"][0]["runs"][0]["elapsed_s"]
        sys.path.insert(0, os.path.dirname(ORCH) + "/..")
        from orchlib import config
        span = (config.parse_ts(st2["ended_at"]) - config.parse_ts(st2["started_at"])).total_seconds()
        self.assertLessEqual(total, span - 3)              # 쉬던 4초는 넣지 않는다
        self.assertGreaterEqual(total, first)
        self.assertIn("이번 실행 시작", self.e.orch("show", rid).stdout)


class TestSend(EnvCase):
    def test_send_resumes_same_session(self):
        rid = self.e.spawn("ok", name="chat")
        self.e.orch("wait", rid)
        self.e.orch("send", rid, "다음", "일을", "해")
        self.e.orch("wait", rid)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["turns"], 4)  # 3 + 1
        with open(os.path.join(self.e.run_dir(rid), "fake_calls.jsonl")) as f:
            calls = [json.loads(l) for l in f]
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[0]["resume"])
        self.assertTrue(calls[1]["resume"])
        self.assertEqual(calls[0]["session_id"], calls[1]["session_id"])
        self.assertIn("--session-id", calls[0]["argv"])
        self.assertIn("--resume", calls[1]["argv"])
        self.assertIn("다음 일을 해", calls[1]["prompt_head"])
        self.assertTrue(os.path.exists(os.path.join(self.e.run_dir(rid), "inbox", "001.md")))
        self.assertIn("send", [e["kind"] for e in self.e.events(rid)])

    def test_send_clears_waiting_and_resolves_human(self):
        rid = self.e.spawn("question", name="ask")
        self.e.orch("wait", rid, check=False)
        self.assertEqual(self.e.status(rid)["state"], "waiting")
        self.e.orch("send", rid, "그건 하지 말고 끝내")
        self.e.orch("wait", rid)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["needs_human"], [])
        with open(os.path.join(self.e.env["ORCH_STATE_DIR"], "human.jsonl")) as f:
            rows = [json.loads(l) for l in f]
        self.assertIsNotNone(rows[0]["resolved_at"])

    def test_send_while_running_is_delivered_midturn(self):
        """일하는 중에 보낸 지시는 턴이 끝나기를 기다리지 않고 같은 claude 프로세스의 표준 입력으로 들어간다."""
        self.e.env["FAKE_CLAUDE_DELAY"] = "0.3"
        rid = self.e.spawn("ok", name="busy")
        self.e.wait_for(lambda: self.e.status(rid)["state"] == "running")
        p = self.e.orch("send", rid, "이것도")
        self.assertIn("턴 도중 전달함", p.stdout)
        self.e.orch("wait", rid)
        with open(os.path.join(self.e.run_dir(rid), "fake_calls.jsonl")) as f:
            calls = [json.loads(l) for l in f]
        self.assertEqual(len(calls), 1)                    # --resume 으로 새로 띄우지 않았다
        with open(os.path.join(self.e.run_dir(rid), "fake_steer.jsonl")) as f:
            got = [json.loads(l) for l in f]
        self.assertEqual([g["text"] for g in got], ["이것도"])


class TestStopRm(EnvCase):
    def test_stop_kills_process_group(self):
        rid = self.e.spawn("long", name="forever")
        rd = self.e.run_dir(rid)
        child = int(self.e.wait_for(lambda: rf(os.path.join(rd, "fake_child.pid")).strip()))
        runner = json.loads(rf(os.path.join(rd, "runner.json")))
        claude_pid = runner["claude_pid"]
        sup = self.e.status(rid)["pid"]
        for p in (child, claude_pid, sup):
            self.assertTrue(alive(p))
        res = self.e.orch_json("stop", rid)
        self.assertEqual(res["state"], "stopped")
        time.sleep(0.2)
        for p in (child, claude_pid, sup):
            self.assertFalse(alive(p), "pid %d 이 살아 있음" % p)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "stopped")
        self.assertIsNotNone(st["ended_at"])

    def test_gpu_second_is_rejected(self):
        a = self.e.spawn("long", name="g1", extra=["--gpu"])
        b = self.e.brief("FAKE_MODE: ok\n")
        p = self.e.orch("spawn", "gpu-c", "g2", "--brief", b, "--gpu", check=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("gpu", p.stderr)
        self.assertFalse(any(n.startswith("g2-") for n in os.listdir(os.path.join(self.e.home, "runs"))))
        # gpu 아닌 세션은 된다
        c = self.e.spawn("ok", name="cpu")
        self.e.orch("wait", c)
        # 끝나면 다시 gpu 세션을 받는다
        self.e.orch("stop", a)
        d = self.e.spawn("ok", name="g3", extra=["--gpu"])
        self.e.orch("wait", d)

    def test_rm_refuses_running_then_archives(self):
        rid = self.e.spawn("long", name="keep")
        self.e.wait_for(lambda: self.e.status(rid)["state"] == "running")
        p = self.e.orch("rm", rid, check=False)
        self.assertEqual(p.returncode, 5)
        self.assertTrue(os.path.isdir(self.e.run_dir(rid)))
        self.e.orch("stop", rid)
        self.e.orch("rm", rid)
        self.assertFalse(os.path.exists(self.e.run_dir(rid)))
        arc = os.path.join(self.e.env["ORCH_ARCHIVE_DIR"], rid)
        names = os.listdir(arc)
        for n in ("meta.json", "status.json", "events.jsonl", "brief.md", "settings.json"):
            self.assertIn(n, names)
        self.assertNotIn("raw.jsonl", names)
        meta = json.loads(rf(os.path.join(arc, "meta.json")))
        self.assertIn("archived_at", meta)
        # 보관본도 show 와 ls --all 로 보인다
        self.assertIn("보관본", self.e.orch("show", rid).stdout)
        self.assertEqual(self.e.orch_json("ls", "--all")["archived"][0]["id"], rid)


class TestRemoteAndReview(EnvCase):
    def test_remote_spawn_wait_rm_via_ssh(self):
        rid = self.e.spawn("ok", server="fake", name="far")
        self.assertTrue(os.path.isdir(self.e.run_dir(rid, "fake")))
        self.e.orch("wait", rid)
        self.assertEqual(self.e.status(rid, "fake")["state"], "done")
        calls = [json.loads(l) for l in rf(os.path.join(self.e.run_dir(rid, "fake"), "fake_calls.jsonl")).splitlines()]
        self.assertEqual(calls[0]["env"]["ORCH_SERVER"], "fake")
        ls = self.e.orch_json("ls")
        fake = [s for s in ls["servers"] if s["server"] == "fake"][0]
        self.assertEqual(fake["runs"][0]["id"], rid)
        self.e.orch("rm", rid)
        self.assertFalse(os.path.exists(self.e.run_dir(rid, "fake")))
        self.assertTrue(os.path.exists(os.path.join(self.e.env["ORCH_ARCHIVE_DIR"], rid, "meta.json")))
        log = rf(self.e.env["FAKE_SSH_LOG"])
        self.assertIn('$HOME/.orch/bin/orch-run', log)
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', log)

    def test_review_git_cwd(self):
        work = os.path.join(self.e.tmp, "repo")
        os.makedirs(work)
        g = ["git", "-C", work, "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", work], check=True)
        wf(os.path.join(work, "a.py"), "x = 1\n")
        subprocess.run(g + ["add", "."], check=True)
        subprocess.run(g + ["commit", "-qm", "init"], check=True)
        wf(os.path.join(work, "a.py"), "x = 2\n")
        wf(os.path.join(work, "new.txt"), "새 파일\n")
        rid = self.e.spawn("ok", name="feat", cwd=work, extra=["--task", "3"])
        self.e.orch("wait", rid)
        res = self.e.orch_json("review", rid)
        rv = res["id"]
        self.assertTrue(rv.startswith("review-feat-"))
        meta = json.loads(rf(os.path.join(self.e.run_dir(rv), "meta.json")))
        self.assertEqual(meta["kind"], "review")
        self.assertEqual(meta["review_of"], rid)
        self.assertEqual(meta["task"], "3")
        self.assertEqual(meta["cwd"], work)
        brief = rf(os.path.join(self.e.run_dir(rv), "brief.md"))
        self.assertIn("FAKE_MODE: ok", brief)          # 원래 지시서
        self.assertIn("가짜 세션이 쓴 보고서", brief)    # 결과 보고서
        self.assertIn("-x = 1", brief)                  # git diff
        self.assertIn("+x = 2", brief)
        self.assertIn("new.txt", brief)
        self.e.orch("wait", rv)

    def test_review_non_git_lists_files(self):
        work = os.path.join(self.e.tmp, "plain")
        os.makedirs(work)
        wf(os.path.join(work, "made.py"), "print(1)\n")
        rid = self.e.spawn("ok", name="plain", cwd=work)
        self.e.orch("wait", rid)
        with open(os.path.join(self.e.run_dir(rid), "result.md"), "a") as f:
            f.write("\n만든 파일: `made.py`, 그리고 없는 파일 ghost.py\n")
        rv = self.e.orch("review", rid).stdout.strip()
        brief = rf(os.path.join(self.e.run_dir(rv), "brief.md"))
        self.assertIn("결과 보고서가 말한 파일 목록", brief)
        self.assertIn(os.path.join(work, "made.py"), brief)
        self.assertNotIn(os.path.join(work, "ghost.py"), brief)
        self.e.orch("wait", rv)


class TestTaskJsonDoctor(EnvCase):
    def test_task_commands(self):
        self.e.orch("task", "add", "1", "연구", "폴더", "만들기")
        self.e.orch("task", "set", "1", "--state", "doing", "--note", "시작함", "--run", "x-0000")
        data = self.e.orch_json("task", "ls")
        t = data["tasks"][0]
        self.assertEqual((t["id"], t["title"], t["state"], t["note"], t["runs"]),
                         ("1", "연구 폴더 만들기", "doing", "시작함", ["x-0000"]))
        p = self.e.orch("task", "add", "1", "중복", check=False)
        self.assertNotEqual(p.returncode, 0)
        self.e.orch("task", "rm", "1")
        self.assertEqual(self.e.orch_json("task", "ls")["tasks"], [])

    def test_json_errors_and_codes(self):
        p = self.e.orch("show", "nothing-0000", "--json", check=False)
        self.assertEqual(p.returncode, 2)
        self.assertFalse(json.loads(p.stdout)["ok"])

    def test_doctor_with_fake(self):
        res = self.e.orch_json("doctor")
        keys = [r["server"] for r in res]
        self.assertEqual(keys, ["gpu-c", "fake"])
        for r in res:
            self.assertTrue(r["reachable"])
            self.assertTrue(r["login"]["logged_in"])
            self.assertEqual(r["claude_version"], "9.9.9")
            self.assertNotIn("email", json.dumps(r))


if __name__ == "__main__":
    unittest.main()
