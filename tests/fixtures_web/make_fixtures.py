"""화면 시험용 가짜 자료를 다시 만든다: python3 tests/fixtures_web/make_fixtures.py"""
import json, os, shutil, sys, zlib
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))

def w(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if isinstance(obj, str):
            f.write(obj)
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.write("\n")

def res(cpu, load, cores, mu, mt, df, dt, gpu):
    return {"cpu_pct": cpu, "load1": load, "cores": cores, "mem_used_gb": mu, "mem_total_gb": mt,
            "disk_free_gb": df, "disk_total_gb": dt, "gpu": gpu}

def gpu(name, util, used, total, temp, procs=()):
    return {"name": name, "util_pct": util, "mem_used_mb": used, "mem_total_mb": total, "temp_c": temp,
            "procs": list(procs)}

R_C = res(18.2, 1.4, 16, 9.3, 15.5, 154.0, 915.0, gpu("NVIDIA GeForce RTX 3060", 3, 412, 12288, 44))
R_B = res(41.0, 6.2, 16, 14.8, 31.0, 97.0, 457.0,
            gpu("NVIDIA GeForce RTX 5080", 87, 11820, 16303, 71, [{"pid": 22811, "mem_mb": 11300, "ours": True}]))
R_A = res(4.0, 0.3, 24, 6.1, 62.0, 777.0, 1832.0, gpu("NVIDIA GeForce RTX 4090", 0, 18, 24564, 38))

def meta(id, server, name, task, model="opus", effort="medium", kind="work", gpu=False, cwd="/srv/orch", created="@-3600", review_of=None, desc=None):
    extra = {"desc": desc} if desc is not None else {}
    return {**extra, "id": id, "server": server, "name": name, "task": task, "kind": kind, "model": model,
            "effort": effort, "gpu": gpu, "cwd": cwd, "session_id": "00000000-0000-4000-8000-%012d" % zlib.crc32(id.encode()),
            "sandbox": True, "review_of": review_of, "created_at": created}

def status(id, state, started, current, turns, cost, last=None, ended=None, exit=None, result=False,
           verify="none", needs=()):
    return {"id": id, "state": state, "pid": None if ended else 40000 + len(id),
            "started_at": started, "updated_at": last or started, "ended_at": ended,
            "last_activity_at": last or started, "current": current, "turns": turns, "cost_usd": cost,
            "exit_code": exit, "result_present": result,
            "verify": {"state": verify, "at": ended if verify != "none" else None,
                       "detail": "" if verify != "fail" else "FAILED (failures=2)"},
            "needs_human": list(needs)}

def ev(ts, kind, summary, detail=None):
    e = {"ts": ts, "kind": kind, "summary": summary}
    if detail:
        e["detail"] = detail
    return e

def run_entry(m, s, events):
    return {"meta": m, "status": s, "recent_events": events[-5:]}

def run_detail(m, s, brief, result, events):
    return {"meta": m, "status": s, "brief": brief, "result": result, "events": events}

def snap(server, resources, runs, claude="2.1.340", ts="@0"):
    return {"server": server, "host": server, "ts": ts, "agent_version": 1, "claude_version": claude,
            "resources": resources, "runs": runs}

SERVERS = [{"key": "gpu-c", "label": "gpu-c", "host": None},
           {"key": "gpu-b", "label": "gpu-b", "host": "user@192.0.2.12"},
           {"key": "gpu-a", "label": "gpu-a", "host": "user@192.0.2.11"}]

def base(folder):
    if os.path.exists(folder):
        shutil.rmtree(folder)
    w(os.path.join(folder, "servers.json"), {"servers": SERVERS})

# ------------------------------------------------------------ empty
F = os.path.join(ROOT, "empty"); base(F)
w(f"{F}/snapshots/gpu-c.json", snap("gpu-c", R_C, []))
w(f"{F}/snapshots/gpu-b.json", snap("gpu-b", res(2.0, 0.1, 16, 3.2, 31.0, 97.0, 457.0, gpu("NVIDIA GeForce RTX 5080", 0, 10, 16303, 36)), [], "2.1.332"))
w(f"{F}/snapshots/gpu-a.json", snap("gpu-a", R_A, [], "2.1.339"))
w(f"{F}/state-files/orchestrator.json", {"state": "waiting", "current": "사용자 지시 대기", "last_activity_at": "@-1260", "session_id": "x"})
w(f"{F}/state-files/tasks.json", {"tasks": []})
os.makedirs(f"{F}/archive-runs", exist_ok=True)
w(f"{F}/archive-runs/.keep", "")

# ------------------------------------------------------------ busy
F = os.path.join(ROOT, "busy"); base(F)

# gpu-c: 실행 중 하나, 시작 중 하나
ev_web = [
    ev("@-1500", "start", "세션 시작: opus, effort medium"),
    ev("@-1490", "text", "약속 문서를 먼저 읽겠습니다."),
    ev("@-1480", "tool", "Read: docs/CONTRACT.md"),
    ev("@-1200", "tool", "Write: web/server.py"),
    ev("@-640", "tool", "Bash: python3 -m unittest discover -s tests -p 'test_web_*.py'"),
    ev("@-600", "tool_result", "Ran 9 tests in 4.1s, OK", "........\n----------------------------------------------------------------------\nRan 9 tests in 4.102s\n\nOK"),
    ev("@-300", "hook", "post_edit_check: web/server.py 문법 확인 통과"),
    ev("@-95", "tool", "Edit: web/static/app.css"),
    ev("@-40", "tool", "Bash: chrome --headless --screenshot --window-size=800,1400"),
]
m1 = meta("web-ui-7c1e", "gpu-c", "web-ui", "harness-0", created="@-1510")
s1 = status("web-ui-7c1e", "running", "@-1500", "화면 너비 800px 로 찍어서 간격 확인", 34, 1.82, last="@-40")
m2 = meta("hooks-0b42", "gpu-c", "hooks", "harness-0", created="@-12")
s2 = status("hooks-0b42", "starting", "@-8", "", 0, 0.0, last="@-8")
ev_hooks = [ev("@-8", "start", "세션 시작: opus, effort medium")]
w(f"{F}/snapshots/gpu-c.json", snap("gpu-c", R_C, [run_entry(m1, s1, ev_web), run_entry(m2, s2, ev_hooks)]))
BRIEF_WEB = "# 과제 B: 수집기, 웹 서버, 관제 화면\n\n`web/server.py` 를 약속대로 만든다.\n\n## 완료 기준\n- 시험 통과\n- 화면을 그려서 확인\n"
w(f"{F}/runs/gpu-c/web-ui-7c1e.json", run_detail(m1, s1, BRIEF_WEB, "", ev_web))
w(f"{F}/runs/gpu-c/hooks-0b42.json", run_detail(m2, s2, "# 과제 C: 훅과 양식\n\n훅 두 개를 만든다.\n", "", ev_hooks))

# gpu-b: GPU 학습 실행 중, 사람 확인 대기, 실패
ev_train = [
    ev("@-7300", "start", "세션 시작: opus, effort medium"),
    ev("@-7200", "tool", "Bash: uv run python train.py --config configs/model_v3.yaml"),
    ev("@-3600", "text", "에폭 40 까지 손실이 고르게 줄고 있습니다."),
    ev("@-180", "tool", "Bash: tail -n 20 logs/train.log"),
    ev("@-170", "tool_result", "epoch 61/120 loss 0.183 val_map 0.612"),
]
m3 = meta("bench-train-a19f", "gpu-b", "bench-train", "research-1", gpu=True, cwd="/srv/work/research", created="@-7310")
s3 = status("bench-train-a19f", "running", "@-7300", "학습 61/120 에폭, val mAP 0.612", 22, 3.40, last="@-170")
ev_eval = [
    ev("@-2400", "start", "세션 시작: opus, effort medium"),
    ev("@-2300", "tool", "Bash: uv run python eval.py --split test"),
    ev("@-2100", "tool_result", "mAP 0.588, recall 0.71"),
    ev("@-1900", "denied", "권한 거부: scp 결과를 192.0.2.20 로 복사", "배포 서버에는 쓰지 않는다는 규칙에 걸렸습니다."),
    ev("@-1880", "text", "배포 서버로 복사해도 되는지 확인이 필요합니다."),
    ev("@-1870", "result", "턴 끝: 사람 확인 필요"),
]
m4 = meta("bench-eval-3d07", "gpu-b", "bench-eval", "research-1", cwd="/srv/work/research", created="@-2410")
s4 = status("bench-eval-3d07", "waiting", "@-2400", "평가 끝, 결과 복사 허락 대기", 15, 0.92, last="@-1870", ended="@-1870", exit=0, result=True,
            needs=[{"ts": "@-1900", "kind": "permission", "text": "배포 서버(192.0.2.20)로 평가 결과 복사가 거부됨"},
                   {"ts": "@-1880", "kind": "question", "text": "평가 결과를 배포 서버의 어느 폴더에 둘지 알려 주세요"}])
ev_fail = [
    ev("@-5400", "start", "세션 시작: opus, effort medium"),
    ev("@-5300", "tool", "Bash: uv run pytest tests/test_dataset.py"),
    ev("@-5200", "tool_result", "2 failed, 14 passed"),
    ev("@-5000", "hook", "stop_gate: verify.sh 실패, 다시 돌려보냄", "FAILED tests/test_dataset.py::test_split_ratio\nFAILED tests/test_dataset.py::test_no_leak"),
    ev("@-4100", "error", "세션 비정상 종료(종료 코드 1)"),
]
m5 = meta("data-split-55aa", "gpu-b", "data-split", "research-1", cwd="/srv/work/research", created="@-5410")
s5 = status("data-split-55aa", "failed", "@-5400", "검증 실패: test_dataset 2건", 41, 2.15, last="@-4100", ended="@-4100", exit=1, verify="fail")
w(f"{F}/snapshots/gpu-b.json", snap("gpu-b", R_B, [run_entry(m3, s3, ev_train), run_entry(m4, s4, ev_eval), run_entry(m5, s5, ev_fail)], "2.1.332"))
w(f"{F}/runs/gpu-b/bench-train-a19f.json", run_detail(m3, s3, "# 분류 모델 v3 학습\n\n`configs/model_v3.yaml` 로 120 에폭 학습한다.\n", "", ev_train))
RESULT_EVAL = "# 결과\n\n| 분할 | mAP | 재현율 |\n|---|---|---|\n| test | 0.588 | 0.71 |\n\n배포 서버로 복사는 거부되어 하지 못함.\n"
w(f"{F}/runs/gpu-b/bench-eval-3d07.json", run_detail(m4, s4, "# 분류 모델 평가\n\ntest 분할로 평가하고 결과를 정리한다.\n", RESULT_EVAL, ev_eval))
w(f"{F}/runs/gpu-b/data-split-55aa.json", run_detail(m5, s5, "# 자료 나누기\n\n학습, 검증, 시험을 8:1:1 로 나눈다.\n", "", ev_fail))

# gpu-a: 닿지 않음(마지막 값 유지)
ev_rev = [ev("@-900", "start", "세션 시작: opus, effort medium"), ev("@-700", "tool", "Read: bootstrap/A/result.md"), ev("@-650", "tool", "Bash: git diff --stat")]
m6 = meta("review-a-91c3", "gpu-a", "review-a", "harness-0", kind="review", review_of="runner-3fa2", created="@-910")
s6 = status("review-a-91c3", "running", "@-900", "git diff 읽는 중", 6, 0.31, last="@-650")
d = snap("gpu-a", R_A, [run_entry(m6, s6, ev_rev)], "2.1.339", ts="@-620")
d["_fixture"] = "unreachable"
d["_error"] = "ssh: connect to host 192.0.2.11 port 22: Connection timed out"
w(f"{F}/snapshots/gpu-a.json", d)
w(f"{F}/runs/gpu-a/review-a-91c3.json", run_detail(m6, s6, "# 검토: 과제 A\n\n처음 보는 눈으로 확인한다.\n", "", ev_rev))

w(f"{F}/state-files/orchestrator.json", {"state": "working", "current": "과제 A 결과 검토 세션 띄우는 중", "last_activity_at": "@-25", "session_id": "x"})
w(f"{F}/state-files/tasks.json", {"tasks": [
    {"id": "0", "title": "하네스 구축", "state": "doing", "note": "A, B, C 동시 진행", "runs": ["web-ui-7c1e", "hooks-0b42", "review-a-91c3"]},
    {"id": "1", "title": "분류 모델 v3 학습과 평가", "state": "doing", "note": "", "runs": ["bench-train-a19f", "bench-eval-3d07", "data-split-55aa"]},
    {"id": "2", "title": "자료 라벨 정리", "state": "hold", "note": "자료가 오기 전까지 보류", "runs": []},
    {"id": "3", "title": "문헌 정리", "state": "done", "note": "", "runs": ["lit-survey-1a2b"]},
    {"id": "4", "title": "자원 측정 벤치", "state": "todo", "note": "", "runs": []},
]})

def archive(folder, m, s, brief, result, events, archived_at):
    d = f"{folder}/archive-runs/{m['id']}"
    m = dict(m, archived_at=archived_at)
    w(f"{d}/meta.json", m); w(f"{d}/status.json", s); w(f"{d}/brief.md", brief)
    if result: w(f"{d}/result.md", result)
    w(f"{d}/events.jsonl", "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))

ma = meta("lit-survey-1a2b", "gpu-a", "lit-survey", "3", created="@-90000")
sa = status("lit-survey-1a2b", "done", "@-90000", "보고서 작성 끝", 28, 1.10, last="@-82000", ended="@-82000", exit=0, result=True, verify="pass")
archive(F, ma, sa, "# 문헌 정리\n\n관련 논문 10편을 정리한다.\n", "# 결과\n\n10편 정리, `docs/literature.md` 에 둠.\n",
        [ev("@-90000", "start", "세션 시작"), ev("@-82000", "result", "턴 끝")], "@-80000")
mb = meta("probe-gpu-b-77de", "gpu-b", "probe", "0", model="haiku", effort="low", created="@-30000")
sb = status("probe-gpu-b-77de", "stopped", "@-30000", "orch stop 으로 멈춤", 3, 0.02, last="@-29500", ended="@-29500", exit=-15)
archive(F, mb, sb, "# 접속 확인\n", "", [ev("@-30000", "start", "세션 시작"), ev("@-29500", "note", "orch stop 으로 멈춤")], "@-29000")
mc = meta("runner-3fa2", "gpu-c", "runner", "0", created="@-20000")
sc = status("runner-3fa2", "done", "@-20000", "끝", 57, 4.80, last="@-11000", ended="@-11000", exit=0, result=True, verify="pass")
archive(F, mc, sc, "# 과제 A: 실행기와 명령줄 도구\n", "# 결과\n\n시험 24건 통과.\n",
        [ev("@-20000", "start", "세션 시작"), ev("@-11000", "result", "턴 끝")], "@-10000")
md = meta("bench-old-0001", "gpu-c", "bench-old", "4", created="@-200000")
sd = status("bench-old-0001", "failed", "@-200000", "", 9, 0.40, last="@-199000", ended="@-199000", exit=1)
archive(F, md, sd, "# 벤치 시험\n", "", [ev("@-200000", "start", "세션 시작"), ev("@-199000", "error", "종료 코드 1")], "@-198000")

# ------------------------------------------------------------ nodeploy: 도구 미배포와 응답 오류
F = os.path.join(ROOT, "nodeploy"); base(F)
# gpu-c 은 snapshot 파일이 없음 -> 도구 미배포
w(f"{F}/snapshots/gpu-b.json", {"_fixture": "error", "_error": "orch-agent 종료 코드 1: Traceback (most recent call last): ... KeyError: 'gpu'"})
w(f"{F}/snapshots/gpu-a.json", snap("gpu-a", R_A, [], "2.1.339"))
w(f"{F}/state-files/orchestrator.json", {"state": "working", "current": "orch deploy 준비 중", "last_activity_at": "@-5", "session_id": "x"})
w(f"{F}/state-files/tasks.json", {"tasks": [{"id": "0", "title": "하네스 구축", "state": "doing", "note": "", "runs": []}]})
os.makedirs(f"{F}/archive-runs", exist_ok=True)
w(f"{F}/archive-runs/.keep", "")
# ------------------------------------------------------------ crowded: 한 서버에 세션 6개, 다른 서버 검토
F = os.path.join(ROOT, "crowded"); base(F)
def live(id, server, name, state, started, current, gpu=False, kind="work", review_of=None, ended=None, needs=()):
    m = meta(id, server, name, "research-1", gpu=gpu, kind=kind, review_of=review_of, created=started)
    s = status(id, state, started, current, 5, 0.5, last=ended or "@-30", ended=ended,
               exit=(0 if ended else None), needs=needs)
    e = [ev(started, "start", "세션 시작: opus, effort medium"), ev("@-30", "tool", "Bash: ls")]
    w(f"{F}/runs/{server}/{id}.json", run_detail(m, s, "# " + name + "\n", "", e))
    return run_entry(m, s, e)
w(f"{F}/snapshots/gpu-b.json", snap("gpu-b", R_B, [
    live("seg-train-0001", "gpu-b", "seg-train-long-name-v3", "running", "@-9000", "학습 88/200 에폭, val mIoU 0.704, 다음 검증까지 약 12분 남음", gpu=True),
    live("seg-eval-0002", "gpu-b", "seg-eval", "waiting", "@-1800", "평가 끝, 결과 위치 질문", ended="@-600",
         needs=[{"ts": "@-600", "kind": "question", "text": "평가 결과 표를 보고서의 어느 절에 넣을지 알려 주세요"}]),
    live("seg-review-0003", "gpu-b", "seg-review", "running", "@-400", "학습 설정 파일 읽는 중", kind="review", review_of="seg-train-0001"),
    live("seg-aug-0004", "gpu-b", "seg-aug", "done", "@-7000", "증강 자료 1.2만 장 만들기 끝", ended="@-5000"),
    live("seg-split-0005", "gpu-b", "seg-split", "stopped", "@-6000", "orch stop 으로 멈춤", ended="@-5800"),
    live("seg-infer-0006", "gpu-b", "seg-infer", "starting", "@-5", ""),
], "2.1.332"))
w(f"{F}/snapshots/gpu-c.json", snap("gpu-c", R_C, [
    live("doc-write-0007", "gpu-c", "doc-write", "running", "@-1200", "보고서 3절 쓰는 중"),
]))
w(f"{F}/snapshots/gpu-a.json", snap("gpu-a", R_A, [
    live("doc-review-0008", "gpu-a", "doc-review", "running", "@-300", "보고서 초안 대조 중", kind="review", review_of="doc-write-0007"),
], "2.1.339"))
w(f"{F}/state-files/orchestrator.json", {"state": "working", "current": "seg-eval 의 질문을 사용자에게 넘기고 seg-infer 를 띄우는 중, 다음은 검토 결과 모으기", "last_activity_at": "@-10", "session_id": "x"})
w(f"{F}/state-files/tasks.json", {"tasks": [
    {"id": "0", "title": "하네스 구축", "state": "done", "note": "", "runs": []},
    {"id": "1", "title": "분할 모델 v3 학습과 평가", "state": "doing", "note": "", "runs": ["seg-train-0001"]},
    {"id": "2", "title": "자료 라벨 정리", "state": "hold", "note": "보류", "runs": []},
    {"id": "3", "title": "보고서", "state": "todo", "note": "", "runs": []},
]})
os.makedirs(f"{F}/archive-runs", exist_ok=True)
w(f"{F}/archive-runs/.keep", "")

# ------------------------------------------------------------ multi: 일 묶음 셋, 과제 없는 세션, desc 없는 예전 세션
F = os.path.join(ROOT, "multi"); base(F)
def mrun(id, server, name, task, state, started, current, brief, desc=None, gpu=False, kind="work",
         review_of=None, ended=None, needs=(), cwd="/srv/orch", stage=None, since=None,
         bounces=0, guessed=False, result_text="", links=None, msgs=()):
    m = meta(id, server, name, task, gpu=gpu, kind=kind, review_of=review_of, created=started, desc=desc, cwd=cwd)
    s = status(id, state, started, current, 7, 0.6, last=ended or "@-20", ended=ended,
               exit=(0 if ended else None), result=bool(ended), needs=needs)
    if stage:
        s.update(stage=stage, stage_since=since or started, bounces=bounces)
        if guessed:
            s["stage_guessed"] = True
    e = [ev(started, "start", "세션 시작: opus, effort medium")] + list(msgs) + [ev("@-20", "tool", "Bash: " + (current or "ls"))]
    e.sort(key=lambda x: int(x["ts"][1:]))
    w(f"{F}/runs/{server}/{id}.json", run_detail(m, s, brief, result_text, e))
    r = run_entry(m, s, e)
    if links is not None:
        r["links"] = links   # 진짜 자료에서는 수집기가 state/messages.jsonl 로 채운다(CONTRACT 9절)
    return r

def msg(ts, dir, peer, text):
    """활동 기록의 msg 한 줄(CONTRACT 6절)."""
    first = text.splitlines()[0]
    return {"ts": ts, "kind": "msg", "dir": dir, "peer": peer,
            "summary": "%s %s: %s" % ("보냄" if dir == "out" else "받음", peer, first),
            "detail": text if len(text) > len(first) else None}

def link(peer, peer_name, peer_server, kind, rounds, last_dir, last_ts, last_text, max_rounds=None, state="open"):
    return {"peer": peer, "peer_name": peer_name, "peer_server": peer_server, "kind": kind, "rounds": rounds,
            "max_rounds": max_rounds, "state": state, "last_dir": last_dir, "last_ts": last_ts, "last_text": last_text}
OCC = "/srv/work/research"
w(f"{F}/snapshots/gpu-c.json", snap("gpu-c", R_C, [
    mrun("general-ui-0293", "gpu-c", "general-ui", "5", "running", "@-2400", "headless 크롬으로 760px 화면 찍어 간격 확인",
         "# 과제: 관제 화면과 하네스를 범용으로\n", desc="관제 화면을 여러 일에 쓰게 범용으로 바꾸기",
         stage="테스트", since="@-90"),
    # desc 없는 예전 세션: 화면은 지시서 첫 제목을 쓴다
    mrun("scorer-8f0b", "gpu-c", "scorer", "1", "running", "@-5200", "tests/test_score.py 돌려 채점 결과 대조",
         "# 과제 1a: 연구 폴더 뼈대와 채점기\n\n본문\n", cwd=OCC, stage="구현", since="@-700", guessed=True),
    mrun("cases-6e33", "gpu-c", "cases", "1", "running", "@-5100", "v2 오류 사례 41건 중 23건 분류",
         "# 과제 1b: v1·v2 오류 사례 묶음\n", cwd=OCC),
    # 작성과 검토가 왕복 중인 쌍(검토가 반려, 작성이 고치는 중)
    mrun("loader-fix-7a10", "gpu-c", "loader-fix", "1", "running", "@-3000", "빈 줄 처리 분기 고친 뒤 test_empty 다시 돌리는 중",
         "# 과제 1d: 라벨 불러오기\n", desc="라벨 불러오기에서 빈 줄을 건너뛰는 문제 고치기", cwd=OCC,
         stage="구현", since="@-60", bounces=0,
         msgs=[msg("@-900", "out", "review-loader-fix-7a11", "고쳤습니다. 빈 줄 분기를 load_rows 로 옮김"),
               msg("@-70", "in", "review-loader-fix-7a11", "반려: tests/test_loader.py::test_empty 가 아직 실패함\n기대 312줄, 실제 309줄")]),
    mrun("review-loader-fix-7a11", "gpu-c", "review-loader-fix", "1", "done", "@-1500", "판정: 반려", "# 검토\n",
         desc="loader-fix 결과 검토", kind="review", review_of="loader-fix-7a10", ended="@-75", cwd=OCC,
         stage="판정", since="@-80", result_text="판정: 반려\n\ntest_empty 실패\n",
         msgs=[msg("@-900", "in", "loader-fix-7a10", "고쳤습니다. 빈 줄 분기를 load_rows 로 옮김"),
               msg("@-70", "out", "loader-fix-7a10", "반려: tests/test_loader.py::test_empty 가 아직 실패함")]),
    mrun("review-scorer-1c4d", "gpu-c", "review-scorer", "1", "starting", "@-6", "", "# 검토\n",
         desc="scorer 결과 검토", kind="review", review_of="scorer-8f0b", cwd=OCC, stage="조사"),
]))
w(f"{F}/snapshots/gpu-b.json", snap("gpu-b", R_B, [
    mrun("head-upper-a2f1", "gpu-b", "head-upper", "2", "running", "@-8800", "큰 모델로 표본 312개 중 140개 채점, 표본당 4.1초",
         "# 과제 2: 상한 실험\n", desc="큰 모델로 성능 상한 재기", gpu=True, cwd=OCC, stage="구현", since="@-400", bounces=2,
         msgs=[msg("@-190", "out", "cuda-probe-77e2", "gpu-a 의 torch 가 몇 판인지, cu128 빌드인지 알려 줄 수 있나요?"),
               msg("@-170", "in", "cuda-probe-77e2", "확인 중. nvcc 12.8, torch 는 지금 보는 중"),
               msg("@-150", "out", "cuda-probe-77e2", "고마워요. 2.9 가 아니면 알려 주세요"),
               msg("@-140", "in", "cuda-probe-77e2", "torch 2.9 와 cu128 로 맞춰 두었음, 그대로 써도 됨")]),
    mrun("slides-9e0a", "gpu-b", "slides", "6", "waiting", "@-3000", "발표 자료 초안 12장 끝, 그림 출처 질문", "# 발표\n",
         desc="12월 발표 자료 초안 만들기", ended="@-900", stage="검증", since="@-950",
         needs=[{"ts": "@-900", "kind": "question", "text": "3장 그림을 외부 자료에서 가져와도 되는지 알려 주세요"}]),
    mrun("disk-check-41b0", "gpu-b", "disk-check", None, "done", "@-1500", "지울 수 있는 캐시 38GB 목록 작성", "# 디스크\n",
         desc="gpu-b 디스크에서 지워도 되는 캐시 찾기", ended="@-1200", stage="검증", since="@-1250"),
], "2.1.332"))
w(f"{F}/snapshots/gpu-a.json", snap("gpu-a", R_A, [
    mrun("cuda-probe-77e2", "gpu-a", "cuda-probe", None, "running", "@-200", "nvcc 버전과 uv 환경의 torch 빌드 비교", "# gpu-a CUDA 확인\n",
         desc="gpu-a CUDA 와 torch 판이 맞는지 확인", stage="조사",
         msgs=[msg("@-190", "in", "head-upper-a2f1", "gpu-a 의 torch 가 몇 판인지, cu128 빌드인지 알려 줄 수 있나요?"),
               msg("@-140", "out", "head-upper-a2f1", "torch 2.9 와 cu128 로 맞춰 두었음, 그대로 써도 됨")]),
    mrun("figures-3b5c", "gpu-a", "figures", "6", "failed", "@-4000", "그림 생성 스크립트 오류로 멈춤", "# 그림\n",
         desc="발표용 그래프 다시 그리기", ended="@-3500", stage="테스트", since="@-3600", bounces=1),
    # 반려된 세션과 그 검토(검토는 보관됨)
    mrun("parser-fix-5d21", "gpu-a", "parser-fix", "1", "done", "@-6000", "완료", "# 과제 1c: 라벨 파서 고치기\n",
         desc="라벨 파서가 빈 줄을 건너뛰는 문제 고치기", ended="@-4200", cwd=OCC, stage="검증", since="@-4300", bounces=1),
    # 통과된 세션과 그 검토(검토도 아직 살아 있음)
    mrun("score-table-88c0", "gpu-a", "score-table", "1", "done", "@-5000", "완료", "# 표\n",
         desc="v1·v2 점수 표를 보고서 양식으로 정리", ended="@-3000", cwd=OCC, stage="검증", since="@-3100"),
    mrun("review-score-table-91aa", "gpu-a", "review-score-table", "1", "done", "@-2900", "완료", "# 검토\n",
         desc="score-table 결과 검토", kind="review", review_of="score-table-88c0", ended="@-2400", cwd=OCC,
         stage="판정", since="@-2500", result_text="판정: 통과\n\n| 기준 | 결과 |\n"),
], "2.1.339"))
# 세션 간 메시지는 진짜와 같이 state/messages.jsonl 과 state/loops.json 으로 둔다. 수집기가 이것으로 links 를 만든다(CONTRACT 8, 9절)
def mrow(ts, frm, fs, to, ts_, kind, text):
    return {"ts": ts, "id": "%s/%s" % (frm, ts), "from": frm, "from_server": fs, "to": to, "to_server": ts_,
            "kind": kind, "text": text, "state": "delivered", "woke": False, "queued": True, "detail": ""}
w(f"{F}/state-files/messages.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in [
    mrow("@-900", "loader-fix-7a10", "gpu-c", "review-loader-fix-7a11", "gpu-c", "review_loop", "고쳤습니다. 빈 줄 분기를 load_rows 로 옮김"),
    mrow("@-190", "head-upper-a2f1", "gpu-b", "cuda-probe-77e2", "gpu-a", "question", "gpu-a 의 torch 가 몇 판인지, cu128 빌드인지 알려 줄 수 있나요?"),
    mrow("@-170", "cuda-probe-77e2", "gpu-a", "head-upper-a2f1", "gpu-b", "msg", "확인 중. nvcc 12.8, torch 는 지금 보는 중"),
    mrow("@-150", "head-upper-a2f1", "gpu-b", "cuda-probe-77e2", "gpu-a", "msg", "고마워요. 2.9 가 아니면 알려 주세요"),
    mrow("@-140", "cuda-probe-77e2", "gpu-a", "head-upper-a2f1", "gpu-b", "answer", "torch 2.9 와 cu128 로 맞춰 두었음, 그대로 써도 됨"),
    mrow("@-70", "review-loader-fix-7a11", "gpu-c", "loader-fix-7a10", "gpu-c", "review_loop", "반려: tests/test_loader.py::test_empty 가 아직 실패함\n기대 312줄, 실제 309줄"),
]))
w(f"{F}/state-files/loops.json", {"review-loader-fix-7a11": {
    "writer": "loader-fix-7a10", "writer_server": "gpu-c", "reviewer": "review-loader-fix-7a11", "reviewer_server": "gpu-c",
    "max_rounds": 3, "round": 2, "state": "open", "phase": "fixing", "created_at": "@-1500", "updated_at": "@-70",
    "await_review": None, "await_writer": "001.md", "note": ""}})
w(f"{F}/state-files/orchestrator.json", {"state": "working", "current": "slides 의 질문을 사용자에게 넘기고 scorer 검토 세션 띄우는 중", "last_activity_at": "@-8", "session_id": "x"})
w(f"{F}/state-files/tasks.json", {"tasks": [
    {"id": "0", "title": "하네스 구축", "project": "하네스", "state": "done", "note": "", "runs": ["runner-3fa2"]},
    {"id": "5", "title": "관제 화면 범용화", "project": "하네스", "state": "doing", "note": "", "runs": ["general-ui-0293"]},
    {"id": "1", "title": "연구 폴더, 채점기, v1·v2 오류 사례 묶음", "project": "모델 연구", "state": "doing", "note": "", "runs": ["scorer-8f0b", "cases-6e33", "review-scorer-1c4d", "parser-fix-5d21", "score-table-88c0", "review-score-table-91aa", "review-parser-fix-0b3e", "loader-fix-7a10", "review-loader-fix-7a11"]},
    {"id": "2", "title": "상한 실험과 비교 대상", "project": "모델 연구", "state": "doing", "note": "", "runs": ["head-upper-a2f1"]},
    {"id": "3", "title": "다음 단계 설계", "project": "모델 연구", "state": "hold", "note": "2 통과 뒤", "runs": []},
    {"id": "6", "title": "12월 발표", "project": "발표 준비", "state": "doing", "note": "", "runs": ["slides-9e0a", "figures-3b5c"]},
    {"id": "7", "title": "발표 목차 합의", "project": "발표 준비", "state": "done", "note": "", "runs": []},
]})
mz = meta("runner-3fa2", "gpu-c", "runner", "0", created="@-20000")
sz = status("runner-3fa2", "done", "@-20000", "끝", 57, 4.80, last="@-11000", ended="@-11000", exit=0, result=True, verify="pass")
archive(F, mz, sz, "# 과제 A: 실행기와 명령줄 도구\n", "# 결과\n\n시험 24건 통과.\n",
        [ev("@-20000", "start", "세션 시작"), ev("@-11000", "result", "턴 끝")], "@-10000")
my = meta("outline-0c1d", "gpu-c", "outline", "7", created="@-40000", desc="발표 목차 세 가지 안 만들기")
sy = status("outline-0c1d", "done", "@-40000", "끝", 9, 0.40, last="@-38000", ended="@-38000", exit=0, result=True)
archive(F, my, sy, "# 목차\n", "# 결과\n\n세 가지 안.\n", [ev("@-40000", "start", "세션 시작")], "@-37000")
mx = meta("review-parser-fix-0b3e", "gpu-a", "review-parser-fix", "1", kind="review", review_of="parser-fix-5d21",
          created="@-4100", desc="parser-fix 결과 검토", cwd=OCC)
sx = status("review-parser-fix-0b3e", "done", "@-4100", "끝", 11, 0.5, last="@-3700", ended="@-3700", exit=0, result=True)
sx.update(stage="판정", stage_since="@-3800", bounces=0)
archive(F, mx, sx, "# 검토\n", "판정: 반려\n\n빈 줄 두 개가 여전히 건너뛰어짐. tests/test_parser.py::test_empty 실패.\n",
        [ev("@-4100", "start", "세션 시작")], "@-3600")
# ------------------------------------------------------------ msgs: 세션 간 통신만(왕복 중인 쌍, 다른 서버끼리 주고받는 쌍). 760x1200 한 화면용
MF = os.path.join(ROOT, "multi")
F = os.path.join(ROOT, "msgs"); base(F)
w(f"{F}/snapshots/gpu-c.json", snap("gpu-c", R_C, [
    mrun("loader-fix-7a10", "gpu-c", "loader-fix", "1", "running", "@-3000", "빈 줄 처리 분기 고친 뒤 test_empty 다시 돌리는 중",
         "# 과제 1d: 라벨 불러오기\n", desc="라벨 불러오기에서 빈 줄을 건너뛰는 문제 고치기", cwd=OCC,
         stage="구현", since="@-60",
         msgs=[msg("@-900", "out", "review-loader-fix-7a11", "고쳤습니다. 빈 줄 분기를 load_rows 로 옮김"),
               msg("@-70", "in", "review-loader-fix-7a11", "반려: tests/test_loader.py::test_empty 가 아직 실패함\n기대 312줄, 실제 309줄")]),
    mrun("review-loader-fix-7a11", "gpu-c", "review-loader-fix", "1", "done", "@-1500", "판정: 반려", "# 검토\n",
         desc="loader-fix 결과 검토", kind="review", review_of="loader-fix-7a10", ended="@-75", cwd=OCC,
         stage="판정", since="@-80", result_text="판정: 반려\n\ntest_empty 실패\n",
         msgs=[msg("@-900", "in", "loader-fix-7a10", "고쳤습니다. 빈 줄 분기를 load_rows 로 옮김"),
               msg("@-70", "out", "loader-fix-7a10", "반려: tests/test_loader.py::test_empty 가 아직 실패함")]),
]))
w(f"{F}/snapshots/gpu-b.json", snap("gpu-b", R_B, [
    mrun("head-upper-a2f1", "gpu-b", "head-upper", "2", "running", "@-8800", "큰 모델로 표본 312개 중 140개 채점, 표본당 4.1초",
         "# 과제 2: 상한 실험\n", desc="큰 모델로 성능 상한 재기", gpu=True, cwd=OCC, stage="구현", since="@-400",
         msgs=[msg("@-190", "out", "cuda-probe-77e2", "gpu-a 의 torch 가 몇 판인지, cu128 빌드인지 알려 줄 수 있나요?"),
               msg("@-170", "in", "cuda-probe-77e2", "확인 중. nvcc 12.8, torch 는 지금 보는 중"),
               msg("@-150", "out", "cuda-probe-77e2", "고마워요. 2.9 가 아니면 알려 주세요"),
               msg("@-140", "in", "cuda-probe-77e2", "torch 2.9 와 cu128 로 맞춰 두었음, 그대로 써도 됨")]),
], "2.1.332"))
w(f"{F}/snapshots/gpu-a.json", snap("gpu-a", R_A, [
    mrun("cuda-probe-77e2", "gpu-a", "cuda-probe", None, "running", "@-200", "nvcc 버전과 uv 환경의 torch 빌드 비교", "# gpu-a CUDA 확인\n",
         desc="gpu-a CUDA 와 torch 판이 맞는지 확인", stage="조사",
         msgs=[msg("@-190", "in", "head-upper-a2f1", "gpu-a 의 torch 가 몇 판인지, cu128 빌드인지 알려 줄 수 있나요?"),
               msg("@-170", "out", "head-upper-a2f1", "확인 중. nvcc 12.8, torch 는 지금 보는 중"),
               msg("@-150", "in", "head-upper-a2f1", "고마워요. 2.9 가 아니면 알려 주세요"),
               msg("@-140", "out", "head-upper-a2f1", "torch 2.9 와 cu128 로 맞춰 두었음, 그대로 써도 됨")]),
], "2.1.339"))
w(f"{F}/state-files/orchestrator.json", {"state": "waiting", "current": "세션 간 메시지 지켜보는 중", "last_activity_at": "@-30", "session_id": "x"})
w(f"{F}/state-files/tasks.json", {"tasks": [
    {"id": "1", "title": "라벨 불러오기", "project": "모델 연구", "state": "doing", "note": "", "runs": ["loader-fix-7a10", "review-loader-fix-7a11"]},
    {"id": "2", "title": "상한 실험", "project": "모델 연구", "state": "doing", "note": "", "runs": ["head-upper-a2f1"]},
]})
for n in ("messages.jsonl", "loops.json"):
    shutil.copy(os.path.join(MF, "state-files", n), os.path.join(F, "state-files", n))
os.makedirs(f"{F}/archive-runs", exist_ok=True)
w(f"{F}/archive-runs/.keep", "")
print("ok")
