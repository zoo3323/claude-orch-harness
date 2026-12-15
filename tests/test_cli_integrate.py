"""통합 손질 시험: 샌드박스 기본값, 설정 읽힘 확인, Stop 훅 포기 기록, 검토 양식."""
import json
import os
import sys
import unittest

from test_cli_env import EnvCase, REPO


def rf(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def set_sandbox(env, value):
    """시험용 servers.json 의 모든 서버에 sandbox 값을 둔다(None 이면 키를 뺀다)."""
    d = json.loads(rf(env.config))
    for s in d["servers"]:
        if value is None:
            s.pop("sandbox", None)
        else:
            s["sandbox"] = value
    with open(env.config, "w") as f:
        json.dump(d, f)


class TestSandboxChoice(EnvCase):
    """1. 서버의 sandbox 값, --gpu, --sandbox, --no-sandbox 로 실제 쓸 값을 정한다."""

    def spawned(self, name, extra=()):
        rid = self.e.spawn("ok", name=name, extra=list(extra))
        rd = self.e.run_dir(rid)
        meta = json.loads(rf(os.path.join(rd, "meta.json")))
        settings = json.loads(rf(os.path.join(rd, "settings.json")))
        self.e.orch("wait", rid)
        return meta["sandbox"], settings["sandbox"].get("enabled")

    def test_server_false_uses_nosandbox(self):
        set_sandbox(self.e, False)
        self.assertEqual(self.spawned("sb-off"), (False, False))
        # 강제로 켜기
        self.assertEqual(self.spawned("sb-force", ["--sandbox"]), (True, True))

    def test_missing_key_means_false(self):
        set_sandbox(self.e, None)
        self.assertEqual(self.spawned("sb-none"), (False, False))

    def test_server_true_and_overrides(self):
        set_sandbox(self.e, True)
        self.assertEqual(self.spawned("sb-on"), (True, True))
        self.assertEqual(self.spawned("sb-no", ["--no-sandbox"]), (False, False))
        self.assertEqual(self.spawned("sb-gpu", ["--gpu"]), (False, False))

    def test_sandbox_with_gpu_or_no_sandbox_rejected(self):
        b = self.e.brief("FAKE_MODE: ok\n")
        p = self.e.orch("spawn", "gpu-c", "bad", "--brief", b, "--gpu", "--sandbox", check=False)
        self.assertEqual(p.returncode, 2)
        self.assertIn("--gpu", p.stderr)
        p = self.e.orch("spawn", "gpu-c", "bad", "--brief", b, "--sandbox", "--no-sandbox", check=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual([n for n in os.listdir(os.path.join(self.e.home, "runs")) if n.startswith("bad-")], [])

    def test_example_config_has_sandbox_false(self):
        d = json.loads(rf(os.path.join(REPO, "config", "servers.example.json")))
        self.assertTrue(all(s.get("sandbox") is False for s in d["servers"]))


class TestSettingsCheck(EnvCase):
    """2. 채운 settings.json 이 claude 에 읽히지 않으면 띄우지 않는다."""

    def test_checked_before_launch(self):
        log = os.path.join(self.e.tmp, "automode.log")
        self.e.env["FAKE_AUTOMODE_LOG"] = log
        rid = self.e.spawn("ok", name="chk")
        self.e.orch("wait", rid)
        calls = [json.loads(l) for l in rf(log).splitlines()]
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["settings"].endswith("settings.json"))

    def check_refused(self, server):
        b = self.e.brief("FAKE_MODE: ok\n")
        p = self.e.orch("spawn", server, "ign", "--brief", b, check=False)
        self.assertEqual(p.returncode, 6, p.stderr)
        self.assertIn("읽히지 않음", p.stderr)
        runs = os.path.join(self.e.home if server == "gpu-c" else os.path.join(self.e.remote_home, ".orch"), "runs")
        self.assertEqual([n for n in os.listdir(runs) if n.startswith("ign-")], [])

    def test_ignored_settings_refused_local_and_remote(self):
        self.e.env["FAKE_SETTINGS_IGNORED"] = "1"
        self.check_refused("gpu-c")
        self.check_refused("fake")

    def test_invalid_template_refused(self):
        # 진짜 claude 처럼 틀린 값이 섞인 파일은 버려진다. 저장소 양식을 바꾸지 않으려고
        # ORCH_REPO 를 임시 사본으로 돌린다.
        import shutil
        repo = os.path.join(self.e.tmp, "repo")
        shutil.copytree(REPO, repo, ignore=shutil.ignore_patterns(".git", "state", "archive", "tests", "bootstrap", "docs"))
        p = os.path.join(repo, "templates", "worker-settings.nosandbox.json")
        d = json.loads(rf(p))
        d["sandbox"]["failIfUnavailable"] = "yes-please"
        with open(p, "w") as f:
            json.dump(d, f)
        self.e.env["ORCH_REPO"] = repo
        self.check_refused("gpu-c")


class TestStopGateGiveUp(EnvCase):
    """3. Stop 훅이 8번 돌려보내고 놓아 줄 때 남긴 blocked 를 실행기가 지킨다."""

    def test_blocked_kept_and_waiting(self):
        rid = self.e.spawn("giveup", name="gu")
        self.e.orch("wait", rid, check=False)
        st = self.e.status(rid)
        kinds = [h["kind"] for h in st["needs_human"]]
        self.assertEqual(kinds, ["blocked"])
        self.assertIn("8번", st["needs_human"][0]["text"])
        self.assertIn("보고서가 없음", st["needs_human"][0]["text"])
        self.assertEqual(st["state"], "waiting")
        hooks = [e for e in self.e.events(rid) if e["kind"] == "hook"]
        self.assertEqual(len(hooks), 8)
        # orch 가 human.jsonl 에도 옮긴다
        hl = [json.loads(l) for l in rf(os.path.join(self.e.env["ORCH_STATE_DIR"], "human.jsonl")).splitlines()]
        self.assertEqual([h["kind"] for h in hl if h["run_id"] == rid], ["blocked"])


class TestReviewTemplate(EnvCase):
    """5. orch review 가 templates/review-brief.md 를 채워 쓴다."""

    def test_template_filled(self):
        b = self.e.brief("시험 지시서 {{CWD}} 그대로 둠\nFAKE_MODE: ok\n", name="brief-tpl.md")
        rid = self.e.orch("spawn", "gpu-c", "tpl", "--brief", b, "--cwd", os.path.join(self.e.tmp, "work")).stdout.strip()
        self.e.orch("wait", rid)
        rv = self.e.orch("review", rid).stdout.strip()
        brief = rf(os.path.join(self.e.run_dir(rv), "brief.md"))
        self.assertTrue(brief.startswith("# 검토 지시서: %s\n" % rid), brief[:200])
        self.assertIn("판정: 반려", brief)                       # 양식 본문
        self.assertIn("작업 폴더는 `%s`" % os.path.join(self.e.tmp, "work"), brief)
        self.assertIn("가짜 세션이 쓴 보고서", brief)
        self.assertIn("시험 지시서 {{CWD}} 그대로 둠", brief)    # 채운 값 안의 자리표시는 그대로
        self.assertNotIn("<!--", brief)
        for k in ("RUN_ID", "BRIEF", "RESULT", "DIFF"):
            self.assertNotIn("{{%s}}" % k, brief)
        self.e.orch("wait", rv)

    def test_template_has_exact_placeholders(self):
        import re
        text = rf(os.path.join(REPO, "templates", "review-brief.md"))
        body = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        self.assertEqual(set(re.findall(r"\{\{([^}]*)\}\}", body)), {"RUN_ID", "CWD", "BRIEF", "RESULT", "DIFF"})


if __name__ == "__main__":
    unittest.main()
