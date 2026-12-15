"""README 그림용 가짜 자료를 만든다. 모든 이름과 과제는 지어낸 것이다.

    python3 docs/media/src/demo_data.py <폴더> <장면> [단계]

장면: overview(세션 많음, 사람 확인, 주고받기), messages(주고받기와 검토 왕복), attention(사람 확인),
      life(단계 0~11, 세션이 생기고 끝나는 흐름)
만든 폴더는 web/server.py --fixture 로 읽는다(형식은 web/server.py 의 FixtureSource 설명).
"""
import json
import os
import shutil
import sys
import zlib


def w(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if isinstance(obj, str):
            f.write(obj)
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.write("\n")


def gpu(name, util, used, total, temp):
    return {"name": name, "util_pct": util, "mem_used_mb": used, "mem_total_mb": total, "temp_c": temp, "procs": []}


def res(cpu, mem, gpu_):
    return {"cpu_pct": cpu, "load1": 1.0, "cores": 16, "mem_used_gb": mem, "mem_total_gb": 64.0,
            "disk_free_gb": 500.0, "disk_total_gb": 1000.0, "gpu": gpu_}


RES = {
    "gpu-a": res(12.0, 9.0, gpu("GPU A", 5, 800, 24576, 40)),
    "gpu-b": res(40.0, 20.0, gpu("GPU B", 88, 14000, 24576, 70)),
    "gpu-c": res(8.0, 6.0, gpu("GPU C", 0, 10, 16384, 35)),
}
SERVERS = [{"key": "gpu-a", "label": "gpu-a", "host": None},
           {"key": "gpu-b", "label": "gpu-b", "host": "user@192.0.2.12"},
           {"key": "gpu-c", "label": "gpu-c", "host": "user@192.0.2.13"}]
CWD = "~/work/weather-app"
DOCS = "~/work/docs-site"


def ev(ts, kind, summary, detail=None, **extra):
    e = {"ts": ts, "kind": kind, "summary": summary}
    if detail:
        e["detail"] = detail
    e.update(extra)
    return e


def msg(ts, dir_, peer, text):
    first = text.splitlines()[0]
    return {"ts": ts, "kind": "msg", "dir": dir_, "peer": peer,
            "summary": "%s %s: %s" % ("보냄" if dir_ == "out" else "받음", peer, first),
            "detail": text if len(text) > len(first) else None}


class Scene:
    def __init__(self, folder):
        self.f = folder
        if os.path.exists(folder):
            shutil.rmtree(folder)
        w(os.path.join(folder, "servers.json"), {"servers": SERVERS})
        self.runs = {s["key"]: [] for s in SERVERS}
        self.msgs = []
        self.loops = {}
        self.archived = []

    def run(self, rid, server, desc, task, state, started, current, stage=None, since=None, kind="work",
            review_of=None, ended=None, needs=(), gpu=False, cwd=CWD, bounces=0, result="", events=(),
            model="opus", effort="medium"):
        name = rid.rsplit("-", 1)[0]
        m = {"desc": desc, "id": rid, "server": server, "name": name, "task": task, "kind": kind,
             "agent": "claude", "model": model, "effort": effort, "gpu": gpu, "cwd": cwd,
             "session_id": "00000000-0000-4000-8000-%012d" % zlib.crc32(rid.encode()),
             "sandbox": False, "review_of": review_of, "created_at": started}
        s = {"id": rid, "state": state, "pid": None if ended else 41000 + len(rid),
             "started_at": started, "updated_at": ended or "@-5", "ended_at": ended,
             "last_activity_at": ended or "@-5", "current": current, "turns": 9, "cost_usd": 0.0,
             "exit_code": 0 if ended else None, "result_present": bool(ended),
             "verify": {"state": "pass" if (ended and state == "done") else "none", "at": ended, "detail": ""},
             "needs_human": list(needs)}
        if stage:
            s.update(stage=stage, stage_since=since or started, bounces=bounces)
        evs = [ev(started, "start", "세션 시작: opus, effort medium")] + list(events)
        evs.sort(key=lambda x: int(x["ts"][1:]))
        w(os.path.join(self.f, "runs", server, rid + ".json"),
          {"meta": m, "status": s, "brief": "# 과제: %s\n" % desc, "result": result, "events": evs})
        self.runs[server].append({"meta": m, "status": s, "recent_events": evs[-5:]})

    def message(self, ts, frm, fs, to, ts_, text, kind="msg"):
        self.msgs.append({"ts": ts, "id": "%s/%s" % (frm, ts), "from": frm, "from_server": fs, "to": to,
                          "to_server": ts_, "kind": kind, "text": text, "state": "delivered",
                          "woke": False, "queued": True, "detail": ""})

    def loop(self, writer, ws, reviewer, rs, rnd, phase="fixing"):
        self.loops[reviewer] = {"writer": writer, "writer_server": ws, "reviewer": reviewer, "reviewer_server": rs,
                                "max_rounds": 3, "round": rnd, "state": "open", "phase": phase,
                                "created_at": "@-1500", "updated_at": "@-60", "await_review": None,
                                "await_writer": "001.md", "note": ""}

    def archive(self, rid, server, desc, task, started, ended, result="# 결과\n\n완료.\n", kind="work", review_of=None):
        d = os.path.join(self.f, "archive-runs", rid)
        m = {"desc": desc, "id": rid, "server": server, "name": rid.rsplit("-", 1)[0], "task": task, "kind": kind,
             "agent": "claude", "model": "opus", "effort": "medium", "gpu": False, "cwd": CWD, "session_id": None,
             "sandbox": False, "review_of": review_of, "created_at": started, "archived_at": "@-2"}
        s = {"id": rid, "state": "done", "started_at": started, "ended_at": ended, "updated_at": ended,
             "current": "끝", "turns": 9, "cost_usd": 0.0, "exit_code": 0, "result_present": True,
             "verify": {"state": "pass", "at": ended, "detail": ""}, "needs_human": []}
        w(os.path.join(d, "meta.json"), m)
        w(os.path.join(d, "status.json"), s)
        w(os.path.join(d, "brief.md"), "# 과제: %s\n" % desc)
        w(os.path.join(d, "result.md"), result)
        w(os.path.join(d, "events.jsonl"), json.dumps(ev(started, "start", "세션 시작"), ensure_ascii=False) + "\n")
        self.archived.append(rid)

    def save(self, orch_state, orch_current, tasks):
        for k, runs in self.runs.items():
            w(os.path.join(self.f, "snapshots", k + ".json"),
              {"server": k, "host": k, "ts": "@0", "agent_version": 1, "claude_version": "2.1.0",
               "resources": RES[k], "runs": runs})
        sf = os.path.join(self.f, "state-files")
        w(os.path.join(sf, "orchestrator.json"),
          {"state": orch_state, "current": orch_current, "last_activity_at": "@-3", "session_id": "x"})
        w(os.path.join(sf, "tasks.json"), {"tasks": tasks})
        w(os.path.join(sf, "messages.jsonl"), "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in self.msgs))
        w(os.path.join(sf, "loops.json"), self.loops)
        os.makedirs(os.path.join(self.f, "archive-runs"), exist_ok=True)


def task(id_, title, project, state, runs):
    return {"id": id_, "title": title, "project": project, "state": state, "note": "", "runs": runs}


# ---------------------------------------------------------------- 장면

def add_pair_messages(sc, ui_server="gpu-b"):
    """화면 세션과 API 세션이 응답 모양을 맞추는 대화."""
    sc.message("@-420", "ui-forecast-3c4d", ui_server, "api-cache-1a2b", "gpu-a",
               "예보 응답에 humidity 필드가 들어가나요? 화면에 습도 칸을 둘지 정해야 해서요", kind="question")
    sc.message("@-380", "api-cache-1a2b", "gpu-a", "ui-forecast-3c4d", ui_server,
               "네, 0~100 정수로 넣었습니다. 캐시된 응답에도 같은 모양입니다", kind="answer")


def scene_overview(folder, extra=True):
    sc = Scene(folder)
    add_pair_messages(sc)
    sc.message("@-900", "api-cache-1a2b", "gpu-a", "review-api-cache-1a2c", "gpu-a",
               "캐시 만료 시간을 설정으로 뺐습니다. 다시 봐 주세요", kind="review_loop")
    sc.message("@-90", "review-api-cache-1a2c", "gpu-a", "api-cache-1a2b", "gpu-a",
               "반려: 만료된 항목을 지우지 않아 메모리가 계속 늘어남\ntests/test_cache.py::test_evict 실패", kind="review_loop")
    sc.loop("api-cache-1a2b", "gpu-a", "review-api-cache-1a2c", "gpu-a", 2)
    sc.run("api-cache-1a2b", "gpu-a", "날씨 API 응답에 캐시 붙이기", "1", "running", "@-3600",
           "만료 항목 지우는 부분 고친 뒤 test_cache 다시 돌리는 중", stage="구현", since="@-80", bounces=1,
           events=[msg("@-900", "out", "review-api-cache-1a2c", "캐시 만료 시간을 설정으로 뺐습니다. 다시 봐 주세요"),
                   msg("@-420", "in", "ui-forecast-3c4d", "예보 응답에 humidity 필드가 들어가나요?"),
                   msg("@-380", "out", "ui-forecast-3c4d", "네, 0~100 정수로 넣었습니다"),
                   msg("@-90", "in", "review-api-cache-1a2c", "반려: 만료된 항목을 지우지 않아 메모리가 계속 늘어남"),
                   ev("@-20", "tool", "Bash: uv run pytest tests/test_cache.py")])
    sc.run("review-api-cache-1a2c", "gpu-a", "api-cache 결과 검토", "1", "done", "@-1500", "판정: 반려",
           kind="review", review_of="api-cache-1a2b", ended="@-95", stage="판정", since="@-100",
           result="판정: 반려\n\ntest_evict 실패\n")
    sc.run("ui-forecast-3c4d", "gpu-b", "예보 화면을 좁은 창에 맞추기", "2", "running", "@-2400",
           "760px 화면을 찍어 습도 칸 간격 확인", stage="테스트", since="@-200",
           events=[msg("@-420", "out", "api-cache-1a2b", "예보 응답에 humidity 필드가 들어가나요?"),
                   msg("@-380", "in", "api-cache-1a2b", "네, 0~100 정수로 넣었습니다")])
    sc.run("train-small-5e6f", "gpu-b", "작은 예보 모델 다시 학습하기", "3", "running", "@-7200",
           "학습 41/100 에폭, 검증 손실 0.231", stage="구현", since="@-7000", gpu=True)
    if extra:
        sc.run("docs-deploy-7a8b", "gpu-c", "문서 사이트 빌드와 배포 준비", "4", "waiting", "@-1800",
               "빌드 끝, 올릴 주소 질문", stage="검증", since="@-700", ended="@-600", cwd=DOCS,
               needs=[{"ts": "@-600", "kind": "question", "text": "문서 사이트를 어느 주소에 올릴지 알려 주세요"}])
        sc.run("docs-search-9c0d", "gpu-c", "문서 사이트에 검색 붙이기", "5", "done", "@-5000", "완료",
               stage="검증", since="@-3100", ended="@-3000", cwd=DOCS)
        sc.run("review-docs-search-9c0e", "gpu-c", "docs-search 결과 검토", "5", "done", "@-2900", "판정: 통과",
               kind="review", review_of="docs-search-9c0d", ended="@-2400", stage="판정", since="@-2500", cwd=DOCS,
               result="판정: 통과\n\n| 기준 | 결과 |\n|---|---|\n| 검색 시험 | 통과 |\n")
        sc.run("lint-fix-2f3a", "gpu-c", "린트 경고 정리", None, "failed", "@-4000", "verify.sh 실패: 경고 3건 남음",
               stage="테스트", since="@-3700", ended="@-3500", bounces=2, cwd=DOCS)
    tasks = [
        task("1", "API 캐시", "날씨 앱", "doing", ["api-cache-1a2b", "review-api-cache-1a2c"]),
        task("2", "예보 화면", "날씨 앱", "doing", ["ui-forecast-3c4d"]),
        task("3", "예보 모델", "날씨 앱", "doing", ["train-small-5e6f"]),
    ]
    if extra:
        tasks += [task("4", "배포 준비", "문서 사이트", "doing", ["docs-deploy-7a8b"]),
                  task("5", "검색", "문서 사이트", "done", ["docs-search-9c0d", "review-docs-search-9c0e"])]
    sc.save("working", "docs-deploy 의 질문을 넘기고 api-cache 고친 결과 기다리는 중" if extra
            else "검토 왕복과 주고받기 지켜보는 중", tasks)


def scene_messages(folder):
    scene_overview(folder, extra=False)


def scene_attention(folder):
    sc = Scene(folder)
    sc.run("docs-deploy-7a8b", "gpu-c", "문서 사이트 빌드와 배포 준비", "4", "waiting", "@-1800",
           "빌드 끝, 올릴 주소 질문", stage="검증", since="@-700", ended="@-600", cwd=DOCS,
           needs=[{"ts": "@-600", "kind": "question", "text": "문서 사이트를 어느 주소에 올릴지 알려 주세요"}])
    sc.run("db-migrate-4d5e", "gpu-a", "예보 기록 표에 지역 열 더하기", "6", "waiting", "@-1300",
           "옮기기 스크립트 준비 끝, 운영 DB 접속 거부됨", stage="테스트", since="@-500", ended="@-400",
           events=[ev("@-420", "denied", "권한 거부: 운영 DB 에 접속", "운영 서버에 쓰지 않는다는 규칙에 걸렸습니다.")],
           needs=[{"ts": "@-420", "kind": "permission", "text": "운영 DB 접속이 거부됨. 시험 DB 로 할지 정해 주세요"}])
    sc.run("ui-forecast-3c4d", "gpu-b", "예보 화면을 좁은 창에 맞추기", "2", "running", "@-2400",
           "760px 화면을 찍어 습도 칸 간격 확인", stage="테스트", since="@-200")
    sc.save("waiting", "사람 확인 둘을 기다리는 중", [
        task("2", "예보 화면", "날씨 앱", "doing", ["ui-forecast-3c4d"]),
        task("6", "지역별 기록", "날씨 앱", "doing", ["db-migrate-4d5e"]),
        task("4", "배포 준비", "문서 사이트", "doing", ["docs-deploy-7a8b"]),
    ])


LIFE_STEPS = 12


def scene_life(folder, step):
    """두 세션이 생기고, 단계를 지나, 검토를 받고, 지워지는 흐름. step 0~11."""
    sc = Scene(folder)
    tasks = [task("1", "API 캐시", "날씨 앱", "doing" if step < 11 else "done", ["api-cache-1a2b", "review-api-cache-1a2c"]),
             task("2", "예보 화면", "날씨 앱", "doing" if step < 11 else "done", ["ui-forecast-3c4d"])]
    a_stage = {1: None, 2: "조사", 3: "구현", 4: "구현", 5: "테스트", 6: "검증", 7: "검증", 8: "검증", 9: "검증", 10: "검증"}
    b_stage = {2: None, 3: "조사", 4: "구현", 5: "구현", 6: "테스트", 7: "검증", 8: "검증", 9: "검증", 10: "검증"}
    a_cur = {1: "", 2: "코드와 시험 읽는 중", 3: "캐시 계층 쓰는 중", 4: "응답 모양 알려 주는 중", 5: "uv run pytest tests/test_cache.py",
             6: "완료", 7: "완료", 8: "완료", 9: "완료", 10: "완료"}
    b_cur = {2: "", 3: "화면 코드 읽는 중", 4: "습도 칸 넣는 중", 5: "습도 칸 넣는 중", 6: "760px 로 찍어 간격 확인",
             7: "verify.sh 돌리는 중", 8: "완료", 9: "완료", 10: "완료"}
    if 4 <= step:
        add_pair_messages(sc)
    if step >= 11:
        sc.archive("api-cache-1a2b", "gpu-a", "날씨 API 응답에 캐시 붙이기", "1", "@-900", "@-300")
        sc.archive("review-api-cache-1a2c", "gpu-a", "api-cache 결과 검토", "1", "@-280", "@-120",
                   result="판정: 통과\n", kind="review", review_of="api-cache-1a2b")
        sc.archive("ui-forecast-3c4d", "gpu-b", "예보 화면을 좁은 창에 맞추기", "2", "@-850", "@-150")
    else:
        if step >= 1:
            done = step >= 6
            ev_a = []
            if step >= 4:
                ev_a += [msg("@-420", "in", "ui-forecast-3c4d", "예보 응답에 humidity 필드가 들어가나요?"),
                         msg("@-380", "out", "ui-forecast-3c4d", "네, 0~100 정수로 넣었습니다")]
            sc.run("api-cache-1a2b", "gpu-a", "날씨 API 응답에 캐시 붙이기", "1",
                   "done" if done else ("starting" if step == 1 else "running"), "@-900", a_cur[step],
                   stage=a_stage[step], since="@-%d" % (60 + 10 * (10 - step)), ended="@-300" if done else None,
                   events=ev_a)
        if step >= 2:
            done = step >= 8
            ev_b = []
            if step >= 4:
                ev_b += [msg("@-420", "out", "api-cache-1a2b", "예보 응답에 humidity 필드가 들어가나요?"),
                         msg("@-380", "in", "api-cache-1a2b", "네, 0~100 정수로 넣었습니다")]
            sc.run("ui-forecast-3c4d", "gpu-b", "예보 화면을 좁은 창에 맞추기", "2",
                   "done" if done else ("starting" if step == 2 else "running"), "@-850", b_cur[step],
                   stage=b_stage[step], since="@-%d" % (50 + 10 * (10 - step)), ended="@-150" if done else None,
                   events=ev_b)
        if step >= 7:
            rdone = step >= 9
            sc.run("review-api-cache-1a2c", "gpu-a", "api-cache 결과 검토", "1",
                   "done" if rdone else ("starting" if step == 7 else "running"), "@-280",
                   "판정: 통과" if rdone else "완료 기준 직접 실행 중",
                   kind="review", review_of="api-cache-1a2b", ended="@-120" if rdone else None,
                   stage="판정" if rdone else ("조사" if step == 7 else "확인"), since="@-130",
                   result="판정: 통과\n" if rdone else "")
    orch = {0: ("working", "일을 둘로 나눠 지시서 쓰는 중"), 1: ("working", "gpu-a 에 api-cache 띄움"),
            2: ("working", "gpu-b 에 ui-forecast 띄움"), 3: ("waiting", "두 세션 지켜보는 중"),
            4: ("waiting", "두 세션 지켜보는 중"), 5: ("waiting", "두 세션 지켜보는 중"),
            6: ("working", "api-cache 끝, 검토 세션 띄우는 중"), 7: ("working", "검토 세션 띄움"),
            8: ("waiting", "검토 판정 기다리는 중"), 9: ("working", "검토 통과, 결과 모으는 중"),
            10: ("working", "결과 보관하고 세션 지우는 중"), 11: ("waiting", "보고 끝, 다음 지시 기다리는 중")}[step]
    sc.save(orch[0], orch[1], tasks)


def main(argv):
    folder, scene = argv[0], argv[1]
    if scene == "life":
        scene_life(folder, int(argv[2]))
    else:
        {"overview": scene_overview, "messages": scene_messages, "attention": scene_attention}[scene](folder)


if __name__ == "__main__":
    main(sys.argv[1:])
