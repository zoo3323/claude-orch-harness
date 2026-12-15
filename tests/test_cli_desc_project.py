"""세션 설명(desc)과 일 묶음(project) 시험."""
import json
import os
import sys
import unittest

from test_cli_env import EnvCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from orchlib.store import desc_from_brief  # noqa: E402


def meta_of(e, rid, server="gpu-c"):
    with open(os.path.join(e.run_dir(rid, server), "meta.json"), encoding="utf-8") as f:
        return json.load(f)


class TestDescFromBrief(unittest.TestCase):
    def test_prefixes(self):
        self.assertEqual(desc_from_brief("# 과제: 관제 화면 범용화\n본문"), "관제 화면 범용화")
        self.assertEqual(desc_from_brief("# 과제 1a: 연구 폴더 뼈대와 채점기\n"), "연구 폴더 뼈대와 채점기")
        self.assertEqual(desc_from_brief("# 과제 B: 웹 서버"), "웹 서버")
        self.assertEqual(desc_from_brief("# 지시서: 채점기 고치기"), "채점기 고치기")
        self.assertEqual(desc_from_brief("머리말\n## 둘째 제목\n# 첫 제목\n"), "첫 제목")
        self.assertEqual(desc_from_brief("# 과제를 나누는 법\n"), "과제를 나누는 법")
        self.assertEqual(desc_from_brief("제목 없는 지시서\n"), "")
        self.assertEqual(desc_from_brief(""), "")


class TestDesc(EnvCase):
    def test_desc_given(self):
        b = self.e.brief("# 과제 1a: 지시서 제목\nFAKE_MODE: ok\n", name="b1.md")
        rid = self.e.orch("spawn", "gpu-c", "withdesc", "--brief", b, "--cwd", self.e.tmp + "/w",
                          "--desc", "  채점기   만들기 ").stdout.strip()
        self.assertEqual(meta_of(self.e, rid)["desc"], "채점기 만들기")
        self.e.orch("wait", rid)
        runs = self.e.orch_json("ls", "--all")
        arch = [a for a in runs["archived"] if a["id"] == rid]
        live = [r for s in runs["servers"] for r in s["runs"] if r["id"] == rid]
        self.assertEqual((live or arch)[0]["desc"], "채점기 만들기")

    def test_desc_from_brief_title(self):
        b = self.e.brief("# 과제 1a: 연구 폴더 뼈대와 채점기\n\nFAKE_MODE: ok\n", name="b2.md")
        rid = self.e.orch("spawn", "gpu-c", "nodesc", "--brief", b, "--cwd", self.e.tmp + "/w").stdout.strip()
        self.assertEqual(meta_of(self.e, rid)["desc"], "연구 폴더 뼈대와 채점기")
        self.e.orch("wait", rid)

    def test_desc_empty_without_title(self):
        rid = self.e.spawn("ok", name="plain")
        self.assertEqual(meta_of(self.e, rid)["desc"], "")
        self.e.orch("wait", rid)

    def test_review_desc(self):
        rid = self.e.spawn("ok", name="feat")
        self.e.orch("wait", rid)
        rv = self.e.orch("review", rid).stdout.strip()
        self.assertEqual(meta_of(self.e, rv)["desc"], "feat 결과 검토")
        self.e.orch("wait", rv)


class TestProject(EnvCase):
    def test_add_and_set(self):
        self.e.orch("task", "add", "0", "하네스", "구축", "--project", "하네스")
        self.e.orch("task", "add", "1", "채점기")
        t = self.e.orch_json("task", "ls")["tasks"]
        self.assertEqual(t[0]["project"], "하네스")
        self.assertEqual(t[1]["project"], "")
        self.e.orch("task", "set", "1", "--project", "모델 연구")
        t = self.e.orch_json("task", "ls")["tasks"]
        self.assertEqual([x["project"] for x in t], ["하네스", "모델 연구"])
        self.assertIn("모델 연구", self.e.orch("task", "ls").stdout)
        # 다른 필드를 고쳐도 project 는 그대로
        self.e.orch("task", "set", "1", "--state", "doing")
        self.assertEqual(self.e.orch_json("task", "ls")["tasks"][1]["project"], "모델 연구")
        # 빈 문자열로 떼기
        self.e.orch("task", "set", "1", "--project", "")
        self.assertEqual(self.e.orch_json("task", "ls")["tasks"][1]["project"], "")


if __name__ == "__main__":
    unittest.main()
