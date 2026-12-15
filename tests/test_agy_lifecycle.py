"""agy 실행기·명령줄·화면 표시 시험(tests/fake_agy 사용)."""
import json
import os
import subprocess
import sys
import time
import unittest

from test_cli_env import OrchEnv, REPO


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


class AgyCase(unittest.TestCase):
    fake_delay = "0.02"

    def setUp(self):
        # 저장소 기본값(config/agent.json)은 2026-12-14 부터 claude 라서, agy 시험은 기본 실행기를 agy 로 직접 준다.
        self.e = OrchEnv(self.fake_delay, default_agent="agy")
        self.e.orch("deploy")

    def tearDown(self):
        self.e.close()

    def agy_calls(self, rid, server="gpu-c"):
        p = os.path.join(self.e.run_dir(rid, server), "fake_agy_calls.jsonl")
        return [json.loads(l) for l in rf(p).splitlines() if l.strip()]

    def meta(self, rid, server="gpu-c"):
        return json.loads(rf(os.path.join(self.e.run_dir(rid, server), "meta.json")))


class TestAgyDefaultsAndCli(AgyCase):
    def test_default_spawn_uses_agy_carbon_medium_and_prepends_rules(self):
        rid = self.e.spawn("ok", name="defagy")
        self.e.orch("wait", rid)
        m = self.meta(rid)
        self.assertEqual(m["agent"], "agy")
        self.assertEqual(m["model"], "gemini-4-carbon-medium")
        self.assertIsNone(m["effort"])
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertIsNone(st["cost_usd"])
        self.assertEqual(st["turns"], 1)

        calls = self.agy_calls(rid)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["model"], "gemini-4-carbon-medium")
        self.assertTrue(calls[0]["skip_perms"])
        self.assertFalse(calls[0]["resume"])
        self.assertNotIn("--effort", calls[0]["argv"])
        # 첫 프롬프트에 worker-rules.md 와 ORCH_RUN_DIR, 지시서가 모두 들어간다
        self.assertIn("작업 세션 규칙", calls[0]["prompt"])
        self.assertIn(self.e.run_dir(rid), calls[0]["prompt"])
        self.assertIn("FAKE_MODE: ok", calls[0]["prompt"])

        # raw.jsonl 에 agy 원본 stream-json 이 쌓인다
        raw = [json.loads(l) for l in rf(os.path.join(self.e.run_dir(rid), "raw.jsonl")).splitlines() if l.strip()]
        self.assertEqual([r["event"] for r in raw[:2]], ["init", "step_update"])
        self.assertEqual(raw[-1]["event"], "result")

        # events.jsonl 에 시작, 도구 호출/결과, 글, 턴 끝(성공 여부, 턴 수, 시간, 토큰)이 기록된다
        evs = self.e.events(rid)
        kinds = [e["kind"] for e in evs]
        for k in ("start", "note", "text", "tool", "tool_result", "result"):
            self.assertIn(k, kinds)
        tool_summs = [e["summary"] for e in evs if e["kind"] == "tool"]
        self.assertTrue(any(s.startswith("read_file: ") and "README.md" in s for s in tool_summs), tool_summs)
        self.assertTrue(any(s == "run_command: ls -la" for s in tool_summs), tool_summs)
        res_ev = [e for e in evs if e["kind"] == "result"][-1]
        for piece in ("SUCCESS", "1턴", "초", "토큰 1480"):
            self.assertIn(piece, res_ev["summary"])

        # orch ls 와 orch show 에서 agy/<모델> 로 구별되어 보인다
        ls_txt = self.e.orch("ls").stdout
        self.assertIn("agy/gemini-4-carbon-medium", ls_txt)
        ls_json = self.e.orch_json("ls")
        self.assertEqual(ls_json["servers"][0]["runs"][0]["agent"], "agy")
        show_txt = self.e.orch("show", rid).stdout
        self.assertIn("agy / gemini-4-carbon-medium", show_txt)
        self.assertNotIn("None 달러", show_txt)

    def test_effort_and_model_flags_and_claude_fallback(self):
        # --model 없이 --effort 만 주면 기본 모델의 끝 수준을 바꾼다
        r1 = self.e.spawn("ok", name="efflow", extra=["--effort", "low"])
        self.e.orch("wait", r1)
        self.assertEqual(self.meta(r1)["model"], "gemini-4-carbon-low")

        # --model 을 직접 주면 그대로 쓴다
        r2 = self.e.spawn("ok", name="custom", extra=["--model", "gemini-4-neon-high", "--effort", "low"])
        self.e.orch("wait", r2)
        self.assertEqual(self.meta(r2)["model"], "gemini-4-neon-high")

        # --agent claude 로 띄우는 길도 그대로 동작한다
        r3 = self.e.spawn("ok", name="cl", extra=["--agent", "claude", "--model", "haiku", "--effort", "low"])
        self.e.orch("wait", r3)
        m3 = self.meta(r3)
        self.assertEqual((m3["agent"], m3["model"], m3["effort"]), ("claude", "haiku", "low"))
        self.assertEqual(self.e.status(r3)["state"], "done")
        self.assertIn("haiku/low", self.e.orch("ls").stdout)

        # orch review 도 기본값(agy, gemini-4-carbon-medium)을 따른다
        rv = self.e.orch("review", r1).stdout.strip()
        self.e.orch("wait", rv)
        mrv = self.meta(rv)
        self.assertEqual((mrv["agent"], mrv["model"]), ("agy", "gemini-4-carbon-medium"))


class TestAgySendStopStagesLingerMsg(AgyCase):
    def test_send_resumes_with_conversation_id_and_queued_send(self):
        self.e.env["FAKE_AGY_DELAY"] = "0.15"
        rid = self.e.spawn("ok", name="chat")
        self.e.wait_for(lambda: self.e.status(rid)["state"] == "running")
        q = self.e.orch_json("send", rid, "줄 세운 추가 지시")
        self.assertTrue(q["queued"])
        self.e.orch("wait", rid)

        # 쉬는 상태에서 다시 send 하면 같은 conversation_id 로 --conversation 이어 실행
        w = self.e.orch_json("send", rid, "쉬다가 다시 잇기")
        self.assertTrue(w["woke"])
        self.e.orch("wait", rid)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["turns"], 3)

        calls = self.agy_calls(rid)
        self.assertEqual(len(calls), 3)
        cid = calls[0]["conversation_id"]
        self.assertTrue(cid.startswith("agy-conv-"))
        self.assertFalse(calls[0]["resume"])
        for idx in (1, 2):
            self.assertTrue(calls[idx]["resume"])
            self.assertEqual(calls[idx]["conversation_id"], cid)
            self.assertIn("--conversation", calls[idx]["argv"])
            self.assertEqual(calls[idx]["argv"][calls[idx]["argv"].index("--conversation") + 1], cid)

    def test_stop_kills_agy_process_group_and_rm_archives(self):
        rid = self.e.spawn("long", name="stopme")
        rd = self.e.run_dir(rid)
        child = int(self.e.wait_for(lambda: rf(os.path.join(rd, "fake_child.pid")).strip()))
        runner = json.loads(rf(os.path.join(rd, "runner.json")))
        agy_pid = runner["agent_pid"]
        sup = self.e.status(rid)["pid"]
        for p in (child, agy_pid, sup):
            self.assertTrue(alive(p))
        res = self.e.orch_json("stop", rid)
        self.assertEqual(res["state"], "stopped")
        time.sleep(0.2)
        for p in (child, agy_pid, sup):
            self.assertFalse(alive(p), "pid %d 가 남아 있음" % p)
        self.e.orch("rm", rid)
        arc_ls = self.e.orch_json("ls", "--all")
        self.assertEqual(arc_ls["archived"][0]["agent"], "agy")

    def test_stages_and_linger_reap_and_peer_messaging(self):
        # 단계 추정: 조사 -> 구현(edit_file) -> 테스트(run_command unittest)
        r_stg = self.e.spawn("stages", name="stgs")
        self.e.orch("wait", r_stg)
        self.assertEqual(self.e.status(r_stg)["stage"], "테스트")
        notes = [e["summary"] for e in self.e.events(r_stg) if e["summary"].startswith("단계: ")]
        self.assertEqual(notes, ["단계: 구현", "단계: 테스트"])

        # result 뒤 남는 프로세스 감시
        self.e.env["ORCH_RESULT_GRACE"] = "1"
        r_lg = self.e.spawn("linger", name="lg")
        self.e.orch("wait", r_lg, "--timeout", "30")
        self.assertEqual(self.e.status(r_lg)["state"], "done")
        lpid = int(rf(os.path.join(self.e.run_dir(r_lg), "fake_linger.pid")).strip())
        self.e.wait_for(lambda: not alive(lpid), timeout=5)
        self.assertTrue(any("agy 가 끝나지 않아 실행기가 끝냄" in e["summary"] for e in self.e.events(r_lg)))

        # 세션 간 메시지(orch-msg -> relay -> agy --conversation 깨우기)
        peer = self.e.spawn("ok", name="peer")
        self.e.orch("wait", peer)
        self.e.env["FAKE_MSG_TO"] = peer
        sender = self.e.spawn("msgpeer", name="sender")
        self.e.orch("wait", sender)
        self.e.env.pop("FAKE_MSG_TO", None)
        rel = self.e.orch_json("relay", "--once")
        self.assertEqual(len(rel["handled"]), 1)
        self.e.orch("wait", peer)
        self.assertEqual(len(self.agy_calls(peer)), 2)
        self.assertTrue(self.agy_calls(peer)[1]["resume"])


class TestAgyVerifyMissingDeniedWeb(AgyCase):
    def test_verify_fail_then_resumes_once_to_fix(self):
        vscript = self.e.brief('#!/bin/bash\nset -e\n[ "$(cat answer.txt 2>/dev/null)" = "fixed" ]\n', name="v.sh")
        work = os.path.join(self.e.tmp, "vwork")
        rid = self.e.spawn("verifyfix", name="vfix", cwd=work, extra=["--verify", vscript])
        p = self.e.orch("wait", rid)
        self.assertEqual(p.returncode, 0)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["verify"]["state"], "pass")
        self.assertEqual(st["bounces"], 1)
        self.assertEqual(st["stage"], "검증")
        self.assertEqual(rf(os.path.join(work, "answer.txt")).strip(), "fixed")

        calls = self.agy_calls(rid)
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[0]["resume"])
        self.assertTrue(calls[1]["resume"])
        self.assertEqual(calls[0]["conversation_id"], calls[1]["conversation_id"])
        self.assertIn("verify.sh", calls[1]["prompt"])
        evs = self.e.events(rid)
        self.assertTrue(any(e["kind"] == "hook" and "verify.sh" in e["summary"] for e in evs))
        self.assertTrue(any(e["kind"] == "note" and "검증(verify.sh) 통과" in e["summary"] for e in evs))

    def test_verify_bounce_limit_sets_blocked_waiting(self):
        self.e.env["ORCH_VERIFY_MAX_BOUNCES"] = "2"
        vscript = self.e.brief("#!/bin/bash\necho '항상 실패' && exit 1\n", name="vbad.sh")
        rid = self.e.spawn("verifyfail", name="vlim", extra=["--verify", vscript])
        p = self.e.orch("wait", rid, check=False)
        self.assertEqual(p.returncode, 1)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "waiting")
        self.assertEqual(st["verify"]["state"], "fail")
        self.assertEqual(st["bounces"], 2)
        self.assertEqual([h["kind"] for h in st["needs_human"]], ["blocked"])
        self.assertEqual(len(self.agy_calls(rid)), 3)  # 첫 실행 1 + 재시도 2

    def test_missing_agy_on_server_rejected_and_shown_in_doctor(self):
        self.e.env["ORCH_AGY_BIN"] = os.path.join(self.e.tmp, "no_such_agy")
        b = self.e.brief("FAKE_MODE: ok\n", name="b-miss.md")
        p = self.e.orch("spawn", "gpu-c", "miss", "--brief", b, check=False)
        self.assertEqual(p.returncode, 6)
        self.assertIn("agy", p.stderr)
        self.assertIn("설치", p.stderr)
        runs_dir = os.path.join(self.e.home, "runs")
        self.assertEqual([n for n in os.listdir(runs_dir) if n.startswith("miss-")], [])

        # doctor 에 agy 없음 표시(claude 는 로그인되어 있으므로 doctor 종료 코드는 0)
        doc_txt = self.e.orch("doctor").stdout
        self.assertIn("agy 로그인", doc_txt)
        doc_json = self.e.orch_json("doctor")
        self.assertIsNone(doc_json[0]["agy_version"])
        self.assertIsNone(doc_json[0]["agy_login"])

        # agy 가 깔려 있고 로그인된 서버 / 로그인 안 된 서버 점검
        self.e.env["ORCH_AGY_BIN"] = os.path.join(REPO, "tests", "fake_agy")
        doc_ok = self.e.orch_json("doctor")
        self.assertEqual(doc_ok[0]["agy_version"], "1.5.27")
        self.assertEqual(doc_ok[0]["agy_login"], {"logged_in": True})
        self.e.env["FAKE_AGY_UNAUTH"] = "1"
        p_unauth = self.e.orch("doctor", check=False)
        self.assertEqual(p_unauth.returncode, 1)
        self.assertIn("안 됨", p_unauth.stdout)

    def test_denied_actions_sets_needs_human_and_waiting(self):
        rid = self.e.spawn("denied", name="den")
        p = self.e.orch("wait", rid, check=False)
        self.assertEqual(p.returncode, 1)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "waiting")
        self.assertEqual(len(st["needs_human"]), 1)
        self.assertEqual(st["needs_human"][0]["kind"], "permission")
        self.assertIn("systemctl restart nginx", st["needs_human"][0]["text"])
        evs = [e for e in self.e.events(rid) if e["kind"] == "denied"]
        self.assertEqual(len(evs), 1)
        self.assertIn("run_command: systemctl restart nginx", evs[0]["summary"])

        # orch ack 로 권한 거부를 확인해 비우면 완료(done)로 바뀐다
        ack = self.e.orch_json("ack", rid)
        self.assertEqual((ack["cleared"], ack["state"]), (1, "done"))

    def test_web_state_and_app_js_expose_agy_model(self):
        rid = self.e.spawn("ok", name="webagy", extra=["--model", "gemini-4-carbon-low"])
        self.e.orch("wait", rid)
        if REPO not in sys.path:
            sys.path.insert(0, REPO)
        from web import server as ws
        srv_cfg = [{"key": "gpu-c", "label": "gpu-c", "host": None,
                    "agent": os.path.join(self.e.home, "bin", "orch-agent")}]
        old_home = os.environ.get("ORCH_HOME")
        os.environ["ORCH_HOME"] = self.e.home
        try:
            hub = ws.Hub(ws.Source(self.e.tmp, srv_cfg, ssh_dir=os.path.join(self.e.tmp, "wssh")), srv_cfg)
            hub.poll_server(srv_cfg[0])
            hub.assemble()
            run = hub.state["servers"][0]["runs"][0]
            self.assertEqual(run["meta"]["agent"], "agy")
            self.assertEqual(run["meta"]["model"], "gemini-4-carbon-low")
        finally:
            if old_home is None:
                os.environ.pop("ORCH_HOME", None)
            else:
                os.environ["ORCH_HOME"] = old_home
        js = rf(os.path.join(REPO, "web", "static", "app.js"))
        self.assertIn('m.agent === "agy"', js)
        self.assertIn('"agy/"', js)

    def test_agy_review_loop_and_stage_from_events(self):
        self.e.env["FAKE_REVIEW_VERDICTS"] = "반려,통과"
        writer = self.e.spawn("ok", name="writer")
        self.e.orch("wait", writer)
        rv = self.e.orch("review", writer, "--loop", "--rounds", "2").stdout.strip()
        self.assertEqual(self.meta(rv)["agent"], "agy")
        # 첫 검토(반려) -> 중계가 writer 깨움 -> writer 수정 완료 -> 중계가 rv 깨움 -> 두 번째 검토(통과)
        for _ in range(15):
            self.e.orch("relay", "--once")
            loops = self.e.orch_json("msgs", writer)["loops"]
            if loops.get(rv, {}).get("state") == "passed":
                break
            time.sleep(0.2)
        self.e.orch("wait", writer, rv)
        loops = self.e.orch_json("msgs", writer)["loops"]
        self.assertEqual(loops[rv]["state"], "passed")
        self.assertEqual(len(self.agy_calls(writer)), 2)
        self.assertEqual(len(self.agy_calls(rv)), 2)


class TestAgyErrorsOrphansAndRegressions(AgyCase):
    def test_error_crash_and_question_modes(self):
        # error: status=ERROR, 종료 코드 1 -> failed 이고 current 에 오류 요약 보존
        r_err = self.e.spawn("error", name="aerr")
        p_err = self.e.orch("wait", r_err, check=False)
        self.assertEqual(p_err.returncode, 1)
        st_err = self.e.status(r_err)
        self.assertEqual(st_err["state"], "failed")
        self.assertIn("API quota exceeded", st_err["current"])
        self.assertIn("error", [e["kind"] for e in self.e.events(r_err)])

        # crash: result 없이 종료 코드 3 -> failed
        r_cr = self.e.spawn("crash", name="acrash")
        p_cr = self.e.orch("wait", r_cr, check=False)
        self.assertEqual(p_cr.returncode, 1)
        st_cr = self.e.status(r_cr)
        self.assertEqual(st_cr["state"], "failed")
        self.assertEqual(st_cr["exit_code"], 3)
        self.assertIn("비정상 종료(종료 코드 3)", st_cr["current"])

        # question: ask_question 호출 -> result.md 가 없어도 돌려보내지 않고 waiting 으로 사람 확인 대기
        r_q = self.e.spawn("question", name="aq")
        p_q = self.e.orch("wait", r_q, check=False)
        self.assertEqual(p_q.returncode, 1)
        st_q = self.e.status(r_q)
        self.assertEqual(st_q["state"], "waiting")
        self.assertEqual(len(self.agy_calls(r_q)), 1)
        self.assertEqual(st_q["needs_human"][0]["kind"], "question")
        self.assertIn("어느 포트에 띄울까요?", st_q["needs_human"][0]["text"])

    def test_noresult_bounces_to_fix_or_fails_after_limit(self):
        # 첫 턴에 result.md 를 빠뜨렸어도 돌려보내진 2차 턴에 작성하면 done
        r_fix = self.e.spawn("noresultfix", name="nrfix")
        p_fix = self.e.orch("wait", r_fix)
        self.assertEqual(p_fix.returncode, 0)
        st_fix = self.e.status(r_fix)
        self.assertEqual(st_fix["state"], "done")
        self.assertTrue(st_fix["result_present"])
        self.assertEqual(st_fix["bounces"], 1)
        self.assertEqual(st_fix["turns"], 2)
        self.assertEqual(len(self.agy_calls(r_fix)), 2)
        self.assertTrue(any(e["kind"] == "hook" and "Stop result.md" in e["summary"] for e in self.e.events(r_fix)))

        # 한도만큼 돌려보내도 끝내 result.md 를 쓰지 않으면 failed
        self.e.env["ORCH_VERIFY_MAX_BOUNCES"] = "2"
        r_lim = self.e.spawn("noresult", name="nrlim")
        p_lim = self.e.orch("wait", r_lim, check=False)
        self.assertEqual(p_lim.returncode, 1)
        st_lim = self.e.status(r_lim)
        self.assertEqual(st_lim["state"], "failed")
        self.assertFalse(st_lim["result_present"])
        self.assertEqual(st_lim["bounces"], 2)
        self.assertIn("결과 보고서(result.md)가 없음", st_lim["current"])
        self.assertEqual(len(self.agy_calls(r_lim)), 3)  # 첫 실행 1 + 재시도 2

    def test_orphan_children_and_pipe_hang_and_verify_timeout_cleanup(self):
        # 1A: 입출력 분리된 자식을 띄운 채 429 오류(종료 코드 3)로 죽어도 고아 자식이 남지 않고 오류 요약이 남음
        r_1a = self.e.spawn("orphanerr", name="orph1a")
        self.e.orch("wait", r_1a, "--timeout", "15", check=False)
        st_1a = self.e.status(r_1a)
        self.assertEqual(st_1a["state"], "failed")
        self.assertIn("429 quota exceeded", st_1a["current"])
        c_1a = int(rf(os.path.join(self.e.run_dir(r_1a), "fake_child.pid")).strip())
        self.assertFalse(alive(c_1a), "1A 고아 자식 pid %d 가 남아 있음" % c_1a)

        # 1B: 표준 출력 파이프를 물려받은 자식을 둔 채 agy 본체가 죽어도 실행기가 멈추지 않고 자식을 정리함
        r_1b = self.e.spawn("pipehang", name="pipe1b")
        self.e.orch("wait", r_1b, "--timeout", "15", check=False)
        st_1b = self.e.status(r_1b)
        self.assertEqual(st_1b["state"], "failed")
        c_1b = int(rf(os.path.join(self.e.run_dir(r_1b), "fake_child.pid")).strip())
        self.assertFalse(alive(c_1b), "1B 파이프 상속 자식 pid %d 가 남아 있음" % c_1b)

        # 1C: verify.sh 시간 초과 시 bash 뿐 아니라 하위 자식 프로세스 묶음까지 종료함
        self.e.env["ORCH_VERIFY_TIMEOUT"] = "1"
        self.e.env["ORCH_VERIFY_MAX_BOUNCES"] = "0"
        vpid_file = os.path.join(self.e.tmp, "vchild_1c.pid")
        vscript = self.e.brief(
            "#!/bin/bash\nsleep 30 &\necho $! > %s\nwait\n" % vpid_file,
            name="vtimeout.sh",
        )
        r_1c = self.e.spawn("ok", name="vto1c", extra=["--verify", vscript])
        self.e.orch("wait", r_1c, "--timeout", "15", check=False)
        st_1c = self.e.status(r_1c)
        self.assertEqual(st_1c["verify"]["state"], "fail")
        self.assertIn("1초 안에 끝나지 않음", st_1c["verify"]["detail"])
        c_1c = int(rf(vpid_file).strip())
        self.assertFalse(alive(c_1c), "1C verify.sh 자식 pid %d 가 남아 있음" % c_1c)

    def test_done_false_positives_prevented(self):
        # 2A: 1차 완료(result.md 있음) 뒤 send 2차 실행에서 result 사건 없이 종료 코드 0 으로 끊기면 failed
        r_2a = self.e.spawn("dropzero", name="drop2a")
        self.e.orch("wait", r_2a)
        self.assertEqual(self.e.status(r_2a)["state"], "done")
        self.e.orch("send", r_2a, "2차 지시")
        p_2a = self.e.orch("wait", r_2a, check=False)
        self.assertEqual(p_2a.returncode, 1)
        st_2a = self.e.status(r_2a)
        self.assertEqual(st_2a["state"], "failed")
        self.assertIn("result 없이 종료됨", st_2a["current"])

        # 2B: result.status 가 비어 있고 error / finished_reason="error" 만 담겨 종료 코드 0 으로 끝나도 failed
        r_2b = self.e.spawn("emptystatuserr", name="empty2b")
        p_2b = self.e.orch("wait", r_2b, check=False)
        self.assertEqual(p_2b.returncode, 1)
        st_2b = self.e.status(r_2b)
        self.assertEqual(st_2b["state"], "failed")
        self.assertIn("429 quota exceeded", st_2b["current"])

        # 2C: 429(ERROR) 뒤 agy 가 남아 실행기가 수거(reap)할 때 줄 서 있던 inbox 가 오류를 덮어쓰지 않음
        self.e.env["ORCH_RESULT_GRACE"] = "1"
        r_2c = self.e.spawn("lingererr", name="lge2c")
        rd_2c = self.e.run_dir(r_2c)
        self.e.wait_for(lambda: os.path.exists(os.path.join(rd_2c, "fake_linger.pid")))
        q = self.e.orch_json("send", r_2c, "오류를 덮어쓰면 안 되는 후속 지시")
        self.assertTrue(q["queued"])
        p_2c = self.e.orch("wait", r_2c, "--timeout", "20", check=False)
        self.assertEqual(p_2c.returncode, 1)
        st_2c = self.e.status(r_2c)
        self.assertEqual(st_2c["state"], "failed")
        self.assertIn("429 quota exceeded", st_2c["current"])
        self.assertEqual(len(self.agy_calls(r_2c)), 1)
        lpid_2c = int(rf(os.path.join(rd_2c, "fake_linger.pid")).strip())
        self.e.wait_for(lambda: not alive(lpid_2c), timeout=5)

    def test_cumulative_num_turns_and_turn_end_summary(self):
        rid = self.e.spawn("ok", name="cumt")
        self.e.orch("wait", rid)
        self.assertEqual(self.e.status(rid)["turns"], 1)

        self.e.orch("send", rid, "두 번째 턴")
        self.e.orch("wait", rid)
        self.assertEqual(self.e.status(rid)["turns"], 2)

        self.e.orch("send", rid, "세 번째 턴")
        self.e.orch("wait", rid)
        self.assertEqual(self.e.status(rid)["turns"], 3)

        # raw.jsonl 의 실제 num_turns 가 1, 2, 3 누적값이었음을 확인
        raw_results = [
            json.loads(l)["result"]["num_turns"]
            for l in rf(os.path.join(self.e.run_dir(rid), "raw.jsonl")).splitlines()
            if l.strip() and json.loads(l).get("event") == "result"
        ]
        self.assertEqual(raw_results, [1, 2, 3])

        res_summs = [e["summary"] for e in self.e.events(rid) if e["kind"] == "result"]
        self.assertEqual(len(res_summs), 3)
        self.assertIn("1턴,", res_summs[0])
        self.assertIn("1턴(누적 2턴)", res_summs[1])
        self.assertIn("토큰 1480(입력 1200/출력 280, 누적 2960)", res_summs[1])
        self.assertIn("1턴(누적 3턴)", res_summs[2])
        self.assertIn("토큰 1480(입력 1200/출력 280, 누적 4440)", res_summs[2])

    def test_cron_schedule_killed_or_finished_does_not_block_linger_reap(self):
        # 단위 점검: schedule(CronExpression) -> manage_task(Action="kill") 시 crons 와 wake_at 즉시 해제
        import importlib.machinery
        import importlib.util
        import tempfile
        path = os.path.join(REPO, "remote", "orch-run")
        loader = importlib.machinery.SourceFileLoader("orch_run_agy_cron", path)
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("orch_run_agy_cron", loader))
        loader.exec_module(mod)
        tmp_rd = tempfile.mkdtemp(prefix="orchagycron.")
        self.addCleanup(__import__("shutil").rmtree, tmp_rd, True)
        mod.write_json(os.path.join(tmp_rd, "meta.json"), {"id": "cron-0001", "agent": "agy"})
        mod.write_json(os.path.join(tmp_rd, "status.json"), mod.new_status("cron-0001", agent="agy"))
        s = mod.Supervisor.__new__(mod.Supervisor)
        s.run_id, s.rdir, s.meta, s.agent = "cron-0001", tmp_rd, {"id": "cron-0001", "agent": "agy"}, "agy"
        s.conversation_id, s.agy_totals = None, {}
        s.denied_ids, s.tool_names = set(), {}
        s._agy_text_buf, s._agy_tools_seen, s._agy_emitted_text = {}, set(), False
        s.last_write, s.turns_base, s.saw_result, s.result_error = 0.0, 0, False, None
        s.result_at, s.last_line_at, s.reaped = None, None, False
        s.bg_tasks, s.wake_at, s.crons, s.idle_since, s.wait_note = {}, None, 0, None, None
        s._put_lock = __import__("threading").RLock()
        s.status = mod.new_status("cron-0001", agent="agy")

        s.handle_agy({"event": "step_update", "step_update": {
            "step_index": 1, "state": "ACTIVE", "step_type": "tool", "tool_name": "schedule",
            "tool_info": {"name": "schedule", "parameters": {"CronExpression": "*/5 * * * *", "Prompt": "p"}},
        }})
        self.assertEqual(s.crons, 1)
        self.assertIn("cron", s.wait_reason(children=False))
        s.handle_agy({"event": "step_update", "step_update": {
            "step_index": 2, "state": "ACTIVE", "step_type": "tool", "tool_name": "manage_task",
            "tool_info": {"name": "manage_task", "parameters": {"Action": "kill", "TaskId": "t1"}},
        }})
        self.assertEqual(s.crons, 0)
        self.assertIsNone(s.wait_reason(children=False))

        # 통합 점검: schedule 후 manage_task(kill) 또는 result 수신 뒤 남는 프로세스를 watch_after_result 가 정상 수거
        self.e.env["ORCH_RESULT_GRACE"] = "1"
        for mode, name in (("cronlinger", "cronlg1"), ("cronunmanaged", "cronlg2")):
            rid = self.e.spawn(mode, name=name)
            p = self.e.orch("wait", rid, "--timeout", "20")
            self.assertEqual(p.returncode, 0)
            self.assertEqual(self.e.status(rid)["state"], "done")
            lpid = int(rf(os.path.join(self.e.run_dir(rid), "fake_linger.pid")).strip())
            self.e.wait_for(lambda pid=lpid: not alive(pid), timeout=5)

    def test_prompt_passed_via_stdin_not_exposed_in_cmdline_or_runner_json_and_sandbox_flag(self):
        # 기본(--no-sandbox 서버 기본값)에서는 --sandbox 플래그를 넘기지 않음
        r_nosb = self.e.spawn("ok", name="nosb")
        self.e.orch("wait", r_nosb)
        self.assertFalse(self.meta(r_nosb)["sandbox"])
        self.assertNotIn("--sandbox", self.agy_calls(r_nosb)[0]["argv"])

        # --sandbox 지정 시 agy 에 --sandbox 전달 + 실행 중 /proc/<pid>/cmdline 에 프롬프트 미노출
        b = self.e.brief("FAKE_MODE: long\n비밀키=SECRET_BRIEF_TOKEN_987\n", name="b-sec.md")
        rid = self.e.orch("spawn", "gpu-c", "sec", "--brief", b, "--sandbox").stdout.strip()
        rd = self.e.run_dir(rid)
        self.e.wait_for(lambda: os.path.exists(os.path.join(rd, "fake_child.pid")))
        runner = json.loads(rf(os.path.join(rd, "runner.json")))
        agy_pid = runner["agent_pid"]
        with open("/proc/%d/cmdline" % agy_pid, "rb") as f:
            cmdline = f.read().decode("utf-8", "replace")
        for secret in ("-p=", "192.0.2.12", "FAKE_MODE", "SECRET_BRIEF_TOKEN_987"):
            self.assertNotIn(secret, cmdline)
        self.assertIn("--input-format", cmdline)
        self.assertIn("--sandbox", cmdline)
        self.assertTrue(self.meta(rid)["sandbox"])
        self.assertTrue(self.agy_calls(rid)[0]["sandbox"])

        self.e.orch("stop", rid)
        self.e.orch("send", rid, "임시토큰=SECRET_SEND_TOKEN_123")
        self.e.orch("wait", rid)
        runner_path = os.path.join(rd, "runner.json")
        runner_txt = rf(runner_path)
        for secret in ("SECRET_BRIEF_TOKEN_987", "SECRET_SEND_TOKEN_123", "192.0.2.12"):
            self.assertNotIn(secret, runner_txt)
        mode_bits = os.stat(runner_path).st_mode & 0o777
        self.assertEqual(mode_bits, 0o600)


if __name__ == "__main__":
    unittest.main()
