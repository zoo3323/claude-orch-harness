"""단계 추정 시험: next_stage 규칙, events.jsonl 로 다시 추정, 가짜 claude 흐름."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import unittest

from test_cli_env import EnvCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


R = load("orch_run_stage", os.path.join(ROOT, "remote", "orch-run"))


def walk(kind, evs, rdir="/r/run"):
    stage, seen, bounces = None, [], 0
    for ev in evs:
        stage, b = R.next_stage(kind, stage, ev, rdir)
        bounces += b
        seen.append(stage)
    return seen, bounces


class TestNextStage(unittest.TestCase):
    def test_work_flow(self):
        seen, b = walk("work", [
            ("tool", "Read", {"file_path": "a.py"}),
            ("tool", "Bash", {"command": "grep -rn x ."}),
            ("tool", "Edit", {"file_path": "/w/a.py"}),
            ("tool", "Bash", {"command": "uv run pytest -q"}),
            ("tool", "Bash", {"command": "cat a.py"}),
            ("tool", "Write", {"file_path": "/r/run/result.md"}),
            ("stop",),
            ("bounce",),
            ("tool", "Write", {"file_path": "/w/b.py"}),
            ("tool", "Bash", {"command": "bash $ORCH_RUN_DIR/verify.sh"}),
            ("stop",),
        ])
        self.assertEqual(seen, ["조사", "조사", "구현", "테스트", "테스트", "테스트", "검증",
                                "구현", "구현", "테스트", "검증"])
        self.assertEqual(b, 1)

    def test_test_commands(self):
        for cmd in ("python3 -m unittest discover -s tests", "pytest", "npm test", "npm run test",
                    "go test ./...", "cargo test", "make test", "npx vitest run", "bash verify.sh",
                    "python tests/test_add.py", "/usr/bin/python3 -m pytest x_test.py"):
            self.assertTrue(R.is_test_command(cmd), cmd)
        for cmd in ("ls", "cat README.md", "git status", "grep -rn test_ src", "pip install requests"):
            self.assertFalse(R.is_test_command(cmd), cmd)

    def test_shell_edits(self):
        for cmd in ("sed -i 's/a/b/' x.py", "cat > add.py <<'EOF'", "printf 'x' > src/a.py",
                    "python3 - <<'EOF'\nopen(p,'w').write(s)\nEOF", "echo hi | tee notes.md", "git apply fix.patch"):
            self.assertTrue(R.is_edit_command(cmd), cmd)
        for cmd in ("ls > /dev/null", "cat a.py", "grep -n x > /tmp/out", 'cat > "$ORCH_RUN_DIR/result.md" <<EOF',
                    "cat > /r/run/result.md"):
            self.assertFalse(R.is_edit_command(cmd, "/r/run"), cmd)
        self.assertEqual(R.next_stage("work", "조사", ("tool", "Bash", {"command": "cat > add.py <<EOF"}))[0], "구현")
        # 쓰기와 테스트가 같이 있으면 테스트
        self.assertEqual(R.next_stage("work", "조사", ("tool", "Bash",
                                                       {"command": "cat > test_add.py <<EOF && python3 -m unittest"}))[0], "테스트")

    def test_review_flow(self):
        seen, b = walk("review", [
            ("tool", "Read", {"file_path": "/w/brief"}),
            ("tool", "Bash", {"command": "python3 -m unittest"}),
            ("tool", "Edit", {"file_path": "/tmp/x.py"}),
            ("tool", "Write", {"file_path": "/r/run/result.md"}),
            ("stop",),
        ])
        self.assertEqual(seen, ["조사", "확인", "확인", "판정", "판정"])
        self.assertEqual(b, 0)

    def test_send_restarts(self):
        self.assertEqual(R.next_stage("work", "검증", ("send",))[0], "조사")

    def test_from_events(self):
        evs = [
            {"ts": "t0", "kind": "start", "summary": "시작"},
            {"ts": "t1", "kind": "tool", "summary": "Read: a.py", "detail": json.dumps({"file_path": "a.py"})},
            {"ts": "t2", "kind": "tool", "summary": "Write: /w/a.py", "detail": json.dumps({"file_path": "/w/a.py"})},
            {"ts": "t3", "kind": "tool", "summary": "Bash: pytest -q", "detail": json.dumps({"command": "pytest -q"})},
            {"ts": "t4", "kind": "hook", "summary": "Stop 훅이 돌려보냄(종료 코드 2): x"},
            {"ts": "t5", "kind": "tool", "summary": "Bash: ls", "detail": "{}"},
        ]
        self.assertEqual(R.stage_from_events("work", evs, "/r"), ("구현", "t4", 1))
        self.assertEqual(R.stage_from_events("work", evs[:4], "/r"), ("테스트", "t3", 0))
        self.assertEqual(R.stage_from_events("work", evs[:2], "/r"), ("조사", "t0", 0))


class TestRunnerStages(EnvCase):
    def test_fake_flow(self):
        rid = self.e.spawn("stages", name="stg")
        self.e.orch("wait", rid)
        st = self.e.status(rid)
        self.assertEqual(st["state"], "done")
        self.assertEqual(st["stage"], "검증")
        self.assertEqual(st["bounces"], 1)
        self.assertTrue(st["stage_since"])
        changes = [e["summary"] for e in self.e.events(rid) if e["summary"].startswith("단계: ")]
        self.assertEqual(changes, ["단계: " + x for x in ("구현", "테스트", "검증", "구현", "테스트", "검증")])
        # SessionStart 훅의 exit_code "0"(문자열)은 돌려보냄이 아니다
        self.assertFalse([e for e in self.e.events(rid) if e["kind"] == "hook" and "SessionStart" in e["summary"]])

    def test_old_session_guessed_by_agent(self):
        rid = self.e.spawn("stages", name="old")
        self.e.orch("wait", rid)
        p = os.path.join(self.e.run_dir(rid), "status.json")
        with open(p) as f:
            st = json.load(f)
        for k in ("stage", "stage_since", "bounces"):
            st.pop(k, None)
        with open(p, "w") as f:
            json.dump(st, f)
        p = subprocess.run([sys.executable, os.path.join(self.e.home, "bin", "orch-agent"), "snapshot"],
                           stdout=subprocess.PIPE, env=self.e.env, check=True)
        snap = json.loads(p.stdout)
        run = [r for r in snap["runs"] if r["meta"]["id"] == rid][0]
        self.assertEqual(run["status"]["stage"], "테스트")
        self.assertEqual(run["status"]["bounces"], 1)
        self.assertTrue(run["status"]["stage_guessed"])


if __name__ == "__main__":
    unittest.main()
