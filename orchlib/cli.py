"""orch 명령. docs/DESIGN.md, docs/CONTRACT.md 10절.

모든 명령은 --json 을 받는다. 실패는 0 이 아닌 종료 코드로 끝난다.
"""
import argparse
import io
import json
import os
import re
import secrets
import shutil
import sys
import tarfile
import threading
import time
import uuid

from . import config, messages, store
from .transport import RemoteError, server, servers

STATE_KO = {"starting": "시작 중", "running": "실행 중", "waiting": "사람 확인 대기",
            "done": "완료", "failed": "실패", "stopped": "멈춤"}
END_STATES = ("waiting", "done", "failed", "stopped")
LIVE_STATES = ("starting", "running")
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

FALLBACK_RULES = """\
너는 오케스트레이터가 띄운 작업 세션이다. 사람은 이 대화를 보고 있지 않다.
- 결과 보고서를 환경 변수 ORCH_RUN_DIR 폴더의 result.md 에 쓴다. 실제로 실행한 명령과 그 출력(잘라서), 확인하지 못한 것을 넣는다. 안 된 것은 안 됐다고 적는다.
- 지시서의 완료 기준을 지킨다. 맡은 범위 밖의 파일은 고치지 않는다.
- 사람에게 묻지 말고, 막히면 막힌 이유를 result.md 에 적고 끝낸다.
- 비밀값을 읽거나 출력하지 않는다. 한국어로 쓴다.
"""


class Fail(Exception):
    def __init__(self, msg, code=1):
        super().__init__(msg)
        self.msg = msg
        self.code = code


# ---------------------------------------------------------------- 출력 도구

def emit(args, data, text):
    if args.json:
        sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    elif text is not None:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")


def width(s):
    w = 0
    for ch in str(s):
        w += 2 if ord(ch) >= 0x1100 and (0x1100 <= ord(ch) <= 0x115F or 0x2E80 <= ord(ch) <= 0xA4CF
                                          or 0xAC00 <= ord(ch) <= 0xD7A3 or 0xF900 <= ord(ch) <= 0xFAFF
                                          or 0xFF00 <= ord(ch) <= 0xFF60) else 1
    return w


def table(headers, rows):
    cols = [headers] + [[str(c) for c in r] for r in rows]
    ws = [max(width(r[i]) for r in cols) for i in range(len(headers))]
    lines = []
    for r in cols:
        lines.append("  ".join(c + " " * (ws[i] - width(c)) for i, c in enumerate(r)).rstrip())
    return "\n".join(lines)


def elapsed_s(st, now=None):
    """세션이 실제로 돈 초. 끝난 세션은 끝까지, 도는 세션은 지금까지.

    이어 받아 다시 돈 세션은 앞 실행들이 돈 시간(active_s)에 이번 실행(run_started_at 부터)을 더한다.
    쉬던 시간(끝난 뒤 깨워지기 전)은 넣지 않는다. 예전 실행기가 쓴 status(run_started_at 없음)는
    started_at 부터 센다. 모르면 None."""
    st = st or {}
    a = config.parse_ts(st.get("run_started_at")) or config.parse_ts(st.get("started_at"))
    if not a:
        return None
    now = now or config.parse_ts(config.now())
    b = None if st.get("state") in LIVE_STATES else config.parse_ts(st.get("ended_at"))
    try:
        base = int(st.get("active_s") or 0)
    except (TypeError, ValueError):
        base = 0
    return base + max(0, int(((b or now) - a).total_seconds()))


def elapsed(st):
    s = elapsed_s(st)
    if s is None:
        return "-"
    if s < 60:
        return "%d초" % s
    if s < 3600:
        return "%d분" % (s // 60)
    return "%d시간 %d분" % (s // 3600, (s % 3600) // 60)


def ko(state):
    return STATE_KO.get(state, state or "-")


# ---------------------------------------------------------------- 세션 찾기

def snapshot_all(keys=None):
    """서버별 snapshot 을 동시에 받는다. {key: snapshot 또는 {"error": ...}}"""
    res = {}
    targets = [s for s in servers() if keys is None or s.key in keys]

    def one(s):
        try:
            res[s.key] = s.tool_json("orch-agent", ["snapshot"], timeout=30)
        except RemoteError as e:
            res[s.key] = {"error": e.msg}

    ths = [threading.Thread(target=one, args=(s,)) for s in targets]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    return res


def locate(ref):
    """'서버:id' 또는 id 로 (Server, run_id) 를 찾는다."""
    if ":" in ref:
        k, rid = ref.split(":", 1)
        return server(k), rid
    ent = store.index_get(ref)
    if ent and ent.get("server") and not ent.get("archived_at"):
        return server(ent["server"]), ref
    snaps = snapshot_all()
    for k, snap in snaps.items():
        for r in snap.get("runs") or []:
            if (r.get("meta") or {}).get("id") == ref:
                store.index_put(ref, server=k)
                return server(k), ref
    if ent and ent.get("archived_at"):
        raise Fail("%s 는 이미 지워 보관함(archive/%s)" % (ref, ref), 2)
    raise Fail("세션을 찾지 못함: %s" % ref, 2)


def run_status(srv, rid):
    return srv.tool_json("orch-run", ["status", rid])


# ---------------------------------------------------------------- deploy

def build_deploy_tar(key):
    src = os.path.join(config.repo(), "remote")
    buf = io.BytesIO()
    count = 0
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name in sorted(os.listdir(src)):
            p = os.path.join(src, name)
            if name.startswith(".") or name == "__pycache__":
                continue
            if os.path.isfile(p):
                tf.add(p, arcname="bin/" + name)
                count += 1
            elif os.path.isdir(p):
                for root, dirs, files in os.walk(p):
                    dirs[:] = [d for d in dirs if d != "__pycache__"]
                    for f in sorted(files):
                        if f.endswith(".pyc"):
                            continue
                        fp = os.path.join(root, f)
                        tf.add(fp, arcname=os.path.relpath(fp, src))
                        count += 1
        data = json.dumps({"key": key, "deployed_at": config.now()}).encode()
        ti = tarfile.TarInfo("server.json")
        ti.size = len(data)
        ti.mtime = int(time.time())
        ti.mode = 0o644
        tf.addfile(ti, io.BytesIO(data))
        for d in ("runs", "cache"):
            ti = tarfile.TarInfo(d)
            ti.type = tarfile.DIRTYPE
            ti.mode = 0o755
            ti.mtime = int(time.time())
            tf.addfile(ti)
    return buf.getvalue(), count


def cmd_deploy(args):
    keys = args.servers or config.server_keys()
    out, bad = [], 0
    for k in keys:
        try:
            srv = server(k)
            data, n = build_deploy_tar(k)
            srv.put_tree(data)
            ver = srv.tool_json("orch-agent", ["version"])
            out.append({"server": k, "ok": True, "files": n, "agent_version": ver})
        except RemoteError as e:
            bad += 1
            out.append({"server": k, "ok": False, "error": e.msg})
    emit(args, out, "\n".join(
        "%s: 배포 완료(파일 %d개, orch-agent %s)" % (o["server"], o["files"], o["agent_version"]) if o["ok"]
        else "%s: 배포 실패: %s" % (o["server"], o["error"]) for o in out))
    return 1 if bad else 0


# ---------------------------------------------------------------- spawn

def load_template(name):
    p = os.path.join(config.repo(), "templates", name)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return f.read()
    return None


def make_settings(sandbox):
    text = None if sandbox else load_template("worker-settings.nosandbox.json")
    if text is None:
        text = load_template("worker-settings.json")
    if text is None:
        settings = {}
    else:
        try:
            settings = json.loads(text)
        except ValueError as e:
            raise Fail("templates/worker-settings.json 을 읽지 못함: %s" % e)
    if not sandbox:
        sb = settings.get("sandbox")
        settings["sandbox"] = dict(sb if isinstance(sb, dict) else {}, enabled=False)
    return settings


def choose_sandbox(srv, gpu=False, force_on=False, force_off=False):
    """실제로 쓸 샌드박스 값. --no-sandbox 나 --gpu 면 끔, --sandbox 면 켬, 아니면 서버 설정."""
    if force_on and gpu:
        raise Fail("--gpu 세션은 샌드박스 없이 띄운다(샌드박스 안에서 GPU 장치가 안 보임). --sandbox 를 빼라", 2)
    if force_off or gpu:
        return False
    if force_on:
        return True
    return srv.sandbox


AGY_EFFORT_SUFFIX_RE = re.compile(r"-(low|medium|high|xhigh)$")


def resolve_agent_model(agent=None, model=None, effort=None):
    """--agent, --model, --effort 와 config/agent.json 으로 실제 쓸 (agent, model, effort) 를 정한다.

    agy 는 모델 ID 자체에 수준(-low/-medium/-high/-xhigh)이 들어 있으므로 실행기에 --effort 를 넘기지 않고
    meta.effort 는 None 으로 둔다. --model 없이 --effort 만 주면 기본 agy 모델의 끝 수준만 바꿔 고른다.
    """
    defs = config.agent_defaults()
    ag = agent or defs["agent"]
    if ag not in ("agy", "claude"):
        raise Fail("모르는 실행기(--agent): %r" % ag, 2)
    if ag == "agy":
        if model:
            m = model
        else:
            base = defs["agy_model"]
            if effort and AGY_EFFORT_SUFFIX_RE.search(base):
                m = AGY_EFFORT_SUFFIX_RE.sub("-" + effort, base)
            else:
                m = base
        return "agy", m, None
    return "claude", (model or defs["claude_model"]), (effort or defs["claude_effort"])


def spawn_run(srv, name, brief_text, task=None, cwd=None, gpu=False, verify_text=None,
              model="opus", effort="medium", sandbox=False, kind="work", review_of=None, desc=None,
              agent="claude"):
    if not NAME_RE.match(name or "") or len(name) > 40:
        raise Fail("이름은 영문 소문자, 숫자, 하이픈만(40자 이내): %r" % name, 2)
    if not brief_text.strip():
        raise Fail("지시서가 비었음", 2)
    rid = "%s-%s" % (name, secrets.token_hex(2))
    desc = " ".join((desc or "").split()) or store.desc_from_brief(brief_text)
    meta = {"id": rid, "server": srv.key, "name": name, "task": task, "kind": kind, "desc": desc,
            "agent": agent, "model": model, "effort": effort, "gpu": bool(gpu), "cwd": cwd or "~",
            "session_id": str(uuid.uuid4()) if agent == "claude" else None, "sandbox": bool(sandbox),
            "review_of": review_of, "created_at": config.now()}
    files = {
        "brief.md": brief_text,
        "meta.json": json.dumps(meta, ensure_ascii=False, indent=1),
        "settings.json": json.dumps(make_settings(sandbox), ensure_ascii=False, indent=1),
        "rules.md": load_template("worker-rules.md") or FALLBACK_RULES,
    }
    if verify_text is not None:
        files["verify.sh"] = verify_text
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for fn, text in files.items():
            data = text.encode("utf-8")
            ti = tarfile.TarInfo(fn)
            ti.size = len(data)
            ti.mtime = int(time.time())
            ti.mode = 0o755 if fn.endswith(".sh") else 0o644
            tf.addfile(ti, io.BytesIO(data))
    code, out, err = srv.tool("orch-run", ["spawn", rid], data=buf.getvalue(), check=False)
    if code != 0:
        msg = err.strip().splitlines()[-1] if err.strip() else "종료 코드 %d" % code
        raise Fail("%s: 띄우지 못함: %s" % (srv.key, msg.replace("orch-run: ", "")), code if code else 1)
    store.index_put(rid, server=srv.key, created_at=meta["created_at"], kind=kind)
    if task:
        store.task_link_run(task, rid)
    return rid, meta


def read_file_arg(path):
    if path == "-":
        return sys.stdin.read()
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        raise Fail("파일을 읽지 못함: %s" % e, 2)


def cmd_spawn(args):
    srv = server(args.server)
    brief = read_file_arg(args.brief)
    verify = read_file_arg(args.verify) if args.verify else None
    sandbox = choose_sandbox(srv, args.gpu, args.sandbox, args.no_sandbox)
    agent, model, effort = resolve_agent_model(args.agent, args.model, args.effort)
    rid, meta = spawn_run(srv, args.name, brief, task=args.task, cwd=args.cwd, gpu=args.gpu,
                          verify_text=verify, model=model, effort=effort,
                          sandbox=sandbox, desc=args.desc, agent=agent)
    emit(args, {"id": rid, "server": srv.key, "meta": meta}, rid)
    return 0


# ---------------------------------------------------------------- ls, show

def model_label(m):
    ag = (m or {}).get("agent") or "claude"
    gpu = " gpu" if (m or {}).get("gpu") else ""
    if ag == "agy":
        return "agy/%s%s" % ((m or {}).get("model") or "-", gpu)
    return "%s/%s%s" % ((m or {}).get("model"), (m or {}).get("effort"), gpu)


def cmd_ls(args):
    keys = [args.server] if args.server else None
    snaps = snapshot_all(keys)
    rows, data, errs = [], [], []
    for k in (keys or config.server_keys()):
        snap = snaps.get(k) or {}
        if "error" in snap:
            errs.append("%s: 닿지 않음(%s)" % (k, snap["error"]))
            data.append({"server": k, "reachable": False, "error": snap["error"], "runs": []})
            continue
        runs = []
        for r in snap.get("runs") or []:
            m, st = r.get("meta") or {}, r.get("status") or {}
            store.human_sync(k, m.get("id"), st)
            runs.append({"id": m.get("id"), "server": k, "name": m.get("name"), "task": m.get("task"),
                         "desc": m.get("desc") or "", "kind": m.get("kind"),
                         "agent": m.get("agent") or "claude", "model": m.get("model"), "gpu": m.get("gpu"),
                         "state": st.get("state"), "started_at": st.get("started_at"),
                         "ended_at": st.get("ended_at"), "run_started_at": st.get("run_started_at"),
                         "elapsed_s": elapsed_s(st), "current": st.get("current"),
                         "turns": st.get("turns"), "cost_usd": st.get("cost_usd"),
                         "needs_human": store.human_pending(st)})
            rows.append([k, m.get("id"), m.get("task") or "-", m.get("kind") or "-",
                         model_label(m),
                         ko(st.get("state")), elapsed(st), (st.get("current") or "")[:40]])
        data.append({"server": k, "reachable": True, "runs": runs})
    archived = []
    if args.all:
        for rid in store.archived_ids():
            m = config.read_json(os.path.join(store.archive_path(rid), "meta.json"), {}) or {}
            st = config.read_json(os.path.join(store.archive_path(rid), "status.json"), {}) or {}
            archived.append({"id": rid, "server": m.get("server"), "name": m.get("name"), "task": m.get("task"),
                             "desc": m.get("desc") or "", "agent": m.get("agent") or "claude",
                             "model": m.get("model"),
                             "kind": m.get("kind"), "state": st.get("state"), "ended_at": st.get("ended_at"),
                             "archived_at": m.get("archived_at")})
    text = table(["서버", "세션", "과제", "종류", "모델", "상태", "경과", "지금"], rows) if rows else "도는 세션 없음"
    if errs:
        text += "\n" + "\n".join(errs)
    if archived:
        text += "\n\n보관된 세션\n" + table(["세션", "서버", "과제", "상태", "끝난 시각"],
                                       [[a["id"], a["server"], a["task"] or "-", ko(a["state"]), a["ended_at"] or "-"]
                                        for a in archived])
    emit(args, {"servers": data, "archived": archived}, text)
    return 0


def head(text, n):
    lines = (text or "").splitlines()
    return "\n".join(lines[:n]) + ("\n... (%d줄 더)" % (len(lines) - n) if len(lines) > n else "")


def show_text(d, srv_key, n_events=15):
    m, st = d.get("meta") or {}, d.get("status") or {}
    ag = m.get("agent") or "claude"
    if ag == "agy":
        model_row = "agy / %s%s" % (m.get("model") or "-", " / gpu" if m.get("gpu") else "")
    else:
        model_row = "%s / %s%s" % (m.get("model"), m.get("effort"), " / gpu" if m.get("gpu") else "")
    turns_cost = "%s턴" % st.get("turns") if st.get("cost_usd") is None else "%s턴, %s 달러" % (st.get("turns"), st.get("cost_usd"))
    rows = [["서버", srv_key], ["설명", m.get("desc") or store.desc_from_brief(d.get("brief")) or "-"], ["상태", "%s (%s)" % (ko(st.get("state")), st.get("state"))],
            ["지금", st.get("current") or "-"], ["과제", m.get("task") or "-"],
            ["종류", (m.get("kind") or "-") + (" (대상 %s)" % m.get("review_of") if m.get("review_of") else "")],
            ["모델", model_row],
            ["작업 폴더", m.get("cwd")], ["시작", st.get("started_at") or "-"]]
    if st.get("run_started_at") and st.get("run_started_at") != st.get("started_at"):
        rows.append(["이번 실행 시작", st.get("run_started_at")])
    rows += [["끝", st.get("ended_at") or "-"], ["경과(돈 시간)", elapsed(st)],
            ["턴, 비용", turns_cost],
            ["종료 코드", st.get("exit_code")], ["보고서", "있음" if st.get("result_present") else "없음"],
            ["검증", (st.get("verify") or {}).get("state")]]
    out = ["세션 %s" % m.get("id"), table(["항목", "값"], rows)]
    nh = store.human_pending(st)
    if nh:
        out.append("\n사람 확인 필요")
        out += ["  %s [%s] %s" % (h.get("ts"), h.get("kind"), h.get("text")) for h in nh]
    ev = (d.get("events") or [])[-n_events:]
    if ev:
        out.append("\n최근 활동")
        out += ["  %s %-11s %s" % ((e.get("ts") or "")[11:19], e.get("kind"), e.get("summary")) for e in ev]
    if d.get("result"):
        out.append("\n결과 보고서 앞부분")
        out.append(head(d["result"], 30))
    return "\n".join(out)


def archived_detail(rid):
    p = store.archive_path(rid)
    if not os.path.exists(os.path.join(p, "meta.json")):
        return None

    def rd(n):
        try:
            with open(os.path.join(p, n), encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return None
    events = []
    for line in (rd("events.jsonl") or "").splitlines()[-300:]:
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return {"meta": config.read_json(os.path.join(p, "meta.json"), {}),
            "status": config.read_json(os.path.join(p, "status.json"), {}),
            "brief": rd("brief.md"), "result": rd("result.md"), "events": events}


def cmd_show(args):
    try:
        srv, rid = locate(args.id)
    except Fail:
        d = archived_detail(args.id.split(":")[-1])
        if d is None:
            raise
        emit(args, dict(d, archived=True), "(보관본)\n" + show_text(d, (d["meta"] or {}).get("server"), args.events))
        return 0
    d = srv.tool_json("orch-agent", ["run", rid])
    store.human_sync(srv.key, rid, d.get("status"))
    emit(args, d, show_text(d, srv.key, args.events))
    return 0


# ---------------------------------------------------------------- wait

WAIT_SETTLE_POLLS = 2   # 모두 끝난 것이 이만큼 잇달아 보여야 돌아온다


def wait_busy(targets, view, loops, relay_alive):
    """아직 끝나지 않은 대상 {run_id: 까닭}. view 는 relay.collect() 의 결과.

    끝남은 완료, 실패, 사람 확인 대기, 멈춤. 중계가 늘 돌고 있으면(relay_alive) 그 세션에게 갈 메시지가
    outbox 에 남아 있거나 그 세션이 든 검토 왕복이 열려 있어도 아직 끝나지 않은 것으로 본다(곧 깨워지므로)."""
    busy = {}
    incoming = set()
    if relay_alive:
        for v in view.values():
            for item in v.get("pending") or []:
                incoming.add(str((item.get("msg") or {}).get("to") or ""))
    for srv, rid in targets:
        v = view.get(srv.key) or {}
        if not v.get("ok"):
            busy[rid] = "서버에 닿지 않음"
            continue
        info = (v.get("runs") or {}).get(rid)
        if info is None:
            continue  # 지워졌다(보관). 더 기다릴 것이 없다
        if info.get("state") not in END_STATES:
            busy[rid] = ko(info.get("state"))
        elif rid in incoming:
            busy[rid] = "전할 메시지가 남음"
        elif relay_alive and any(isinstance(lp, dict) and lp.get("state") == "open" and rid in (k, lp.get("writer"))
                                 for k, lp in loops.items()):
            busy[rid] = "검토 왕복 진행 중"
    return busy


def cmd_wait(args):
    """모두 끝나거나(완료, 실패, 사람 확인 대기, 멈춤) 시간 한도가 될 때까지 아무것도 찍지 않고, 마지막에 한 번 표를 낸다.

    예전에는 한 번 끝 상태로 본 세션을 다시 보지 않아서, 그 세션이 메시지나 검토 왕복으로 다시 깨워져도
    나머지가 끝나면 돌아왔다. 지금은 매번 모두를 다시 보고, 모두 끝난 것이 WAIT_SETTLE_POLLS 번 잇달아
    보일 때만 돌아온다(깨우는 사이의 짧은 틈과 중계가 아직 전하지 않은 메시지 때문에 일찍 돌아오지 않게)."""
    from . import relay

    targets, seen = [], set()
    for ref in args.ids:
        srv, rid = locate(ref)
        if rid not in seen:
            seen.add(rid)
            targets.append((srv, rid))
    interval = float(os.environ.get("ORCH_WAIT_INTERVAL", "3"))
    beat_max = max(10.0, 3 * float(config.messaging()["relay_interval"]))
    deadline = time.time() + args.timeout if args.timeout and args.timeout > 0 else None
    streak, busy = 0, {}
    target_keys = {srv.key for srv, _ in targets}
    while True:
        # 중계가 돌 때만 다른 서버의 outbox(대상에게 갈 메시지)가 뜻이 있다. 아니면 대상 서버만 본다.
        age = relay.beat_age()
        alive = age is not None and age < beat_max
        view = relay.collect(None if alive else target_keys)
        busy = wait_busy(targets, view, messages.loops_load(), alive)
        streak = 0 if busy else streak + 1
        if streak >= WAIT_SETTLE_POLLS:
            break
        if deadline and time.time() >= deadline:
            break
        time.sleep(interval if not deadline else max(0.0, min(interval, deadline - time.time())))
    out, rows, notes = [], [], []
    for srv, rid in targets:
        try:
            d = srv.tool_json("orch-agent", ["run", rid])
        except RemoteError as e:
            d = {"status": {}, "error": e.msg}
        st = d.get("status") or {}
        if st:
            store.human_sync(srv.key, rid, st)
        timed_out = rid in busy
        state = "timeout" if timed_out else (st.get("state") or "gone")
        out.append({"id": rid, "server": srv.key, "state": state, "live_state": st.get("state"),
                    "busy": busy.get(rid), "status": st, "result_head": head(d.get("result") or "", 40)})
        shown = ko(st.get("state")) if st else ("닿지 않음" if d.get("error") else "지워짐")
        if timed_out:
            shown = "시간 안에 끝나지 않음(%s)" % busy[rid]
        rows.append([rid, srv.key, shown, elapsed(st) if st else "-", one_line(st.get("current"), 50)])
        for h in store.human_pending(st):
            notes.append("%s 사람 확인 필요 [%s] %s" % (rid, h.get("kind"), h.get("text")))
    text = table(["세션", "서버", "상태", "경과", "지금"], rows)
    if notes:
        text += "\n\n" + "\n".join(notes)
    for o in out:
        if o["state"] != "timeout" and o["status"]:
            text += "\n\n--- %s 결과 보고서 앞부분\n%s" % (o["id"], o["result_head"] or "(결과 보고서 없음)")
    emit(args, out, text)
    states = [o["state"] for o in out]
    if "timeout" in states:
        return 3
    return 0 if all(s == "done" for s in states) else 1


def one_line(text, n):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


# ---------------------------------------------------------------- send, stop, rm

def send_how(res):
    """orch send 출력 문구. 실행기가 표준 입력을 열어 둔 claude 면 그 턴 안에 들어간다."""
    if res.get("midturn"):
        return "일하는 중이라 턴 도중 전달함(다음 도구 호출 사이에 들어감)"
    if res.get("queued"):
        return "일하는 중, 지금 턴이 끝난 뒤 이어짐(턴 끝 대기, agy 또는 옛 실행기)"
    return "쉬고 있어 이어서 시작함"


def cmd_send(args):
    srv, rid = locate(args.id)
    text = read_file_arg(args.file) if args.file else " ".join(args.text or [])
    if not text.strip():
        raise Fail("보낼 내용이 없음", 2)
    payload = {"from": messages.ORCH, "text": text, "body": text}
    res = srv.tool_json("orch-run", ["deliver", rid], data=json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    messages.append({"id": "orch/%s/%s" % (rid, res.get("inbox")), "from": messages.ORCH, "from_server": None,
                     "to": rid, "to_server": srv.key, "kind": "orchestrator", "text": text,
                     "state": "delivered", "woke": bool(res.get("woke")), "queued": bool(res.get("queued")),
                     "midturn": bool(res.get("midturn")), "detail": ""})
    store.human_resolve(srv.key, rid)
    emit(args, res, "%s: %s(%s)" % (rid, send_how(res), res.get("inbox")))
    return 0


def cmd_ack(args):
    """사람 확인(needs_human)을 손으로 비운다. 기본은 권한 거부만, --all 이면 질문과 막힘까지."""
    srv, rid = locate(args.id)
    res = srv.tool_json("orch-run", ["ack", rid], data=json.dumps({"all": bool(args.all)}).encode("utf-8"))
    if not res.get("left"):
        store.human_resolve(srv.key, rid)
    emit(args, res, "%s: 사람 확인 %d개 비움, %d개 남음(%s)" % (
        rid, res.get("cleared") or 0, res.get("left") or 0, ko(res.get("state"))))
    return 0


def cmd_stop(args):
    srv, rid = locate(args.id)
    res = srv.tool_json("orch-run", ["stop", rid], timeout=60)
    emit(args, res, "%s: %s" % (rid, ko(res.get("state"))))
    return 0 if res.get("state") == "stopped" else 1


def archive_run(srv, rid):
    _, data, _ = srv.tool("orch-run", ["pack", rid], timeout=120)
    dest = store.archive_path(rid)
    tmp = dest + ".partial"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
        for m in tf.getmembers():
            if m.name.startswith("/") or ".." in m.name.split("/"):
                raise Fail("보관본에 잘못된 경로: %s" % m.name)
        tf.extractall(tmp)
    mp = os.path.join(tmp, "meta.json")
    meta = config.read_json(mp, {}) or {}
    meta["archived_at"] = config.now()
    config.write_json(mp, meta)
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.rename(tmp, dest)
    return dest


def cmd_rm(args):
    srv, rid = locate(args.id)
    st = run_status(srv, rid)
    if st.get("state") in LIVE_STATES:
        raise Fail("%s 는 %s 이라 지우지 않음. 먼저 orch stop" % (rid, ko(st.get("state"))), 5)
    store.human_sync(srv.key, rid, st)
    dest = archive_run(srv, rid)
    srv.tool_json("orch-run", ["rm", rid])
    store.index_put(rid, server=srv.key, archived_at=config.now())
    emit(args, {"id": rid, "server": srv.key, "archive": dest}, "%s: 보관 후 지움(%s)" % (rid, dest))
    return 0


# ---------------------------------------------------------------- review

REVIEW_KEYS = ("RUN_ID", "CWD", "BRIEF", "RESULT", "DIFF")
REVIEW_FALLBACK = """\
# 검토 지시서: {{RUN_ID}}

너는 처음 보는 검토자다. 작업 세션 {{RUN_ID}} 이 지시서의 완료 기준을 지켰는지 직접 실행해서 확인한다.
작업 폴더는 {{CWD}}. 파일은 고치지 않는다. ORCH_RUN_DIR 의 result.md 첫 줄에 `판정: 통과` 또는 `판정: 반려`.

## 원래 지시서

{{BRIEF}}

## 작업 세션의 결과 보고서

{{RESULT}}

## 바뀐 내용

{{DIFF}}
"""


def fill_review(template, values):
    """{{RUN_ID}} 같은 자리표시를 한 번에 바꾼다. 채운 값 안의 자리표시는 다시 바꾸지 않는다."""
    template = re.sub(r"<!--.*?-->\n*", "", template, flags=re.S)
    return re.sub(r"\{\{(%s)\}\}" % "|".join(REVIEW_KEYS), lambda m: values.get(m.group(1), ""), template)


def cmd_review(args):
    srv, rid = locate(args.id)
    d = srv.tool_json("orch-agent", ["run", rid])
    m = d.get("meta") or {}
    diff = srv.tool_json("orch-run", ["diff", rid], timeout=60)
    target = server(args.server) if args.server else srv
    kind = "git diff" if diff.get("kind") == "git" else "결과 보고서가 말한 파일 목록"
    brief = fill_review(load_template("review-brief.md") or REVIEW_FALLBACK, {
        "RUN_ID": rid,
        "CWD": m.get("cwd") or "~",
        "BRIEF": (d.get("brief") or "(없음)").rstrip(),
        "RESULT": (d.get("result") or "(결과 보고서 없음)").rstrip(),
        "DIFF": "(%s, 서버 %s)\n\n```\n%s\n```" % (kind, srv.key, (diff.get("text") or "").rstrip()),
    })
    rounds = None
    if args.loop:
        rounds = int(args.rounds or config.messaging()["review_rounds"])
        if rounds < 1:
            raise Fail("--rounds 는 1 이상", 2)
        brief = brief.rstrip() + "\n\n" + LOOP_NOTE.replace("{{ROUNDS}}", str(rounds)).replace("{{RUN_ID}}", rid)
    elif args.rounds:
        raise Fail("--rounds 는 --loop 와 같이 쓴다", 2)
    name = args.name or ("review-" + (m.get("name") or "x"))[:40].rstrip("-")
    sandbox = choose_sandbox(target, False, args.sandbox, args.no_sandbox)
    agent, model, effort = resolve_agent_model(args.agent, args.model, args.effort)
    new_id, meta = spawn_run(target, name, brief, task=m.get("task"), cwd=m.get("cwd") if target.key == srv.key else None,
                             model=model, effort=effort, sandbox=sandbox,
                             kind="review", review_of=rid,
                             desc="%s 결과 검토" % (m.get("name") or rid), agent=agent)
    if rounds:
        lp = messages.loop_new(rid, srv.key, new_id, target.key, rounds)
        messages.loops_update(lambda data: data.__setitem__(new_id, lp))
    emit(args, {"id": new_id, "server": target.key, "review_of": rid, "meta": meta, "loop_rounds": rounds}, new_id)
    return 0


LOOP_NOTE = """\
## 왕복 검토

이 검토는 작성 세션 {{RUN_ID}} 과 왕복한다(최대 {{ROUNDS}}번). 반려하면 네 보고서가 반려 근거로 작성 세션에게 자동으로 가고, 작성 세션이 고치면 그 보고서와 바뀐 내용이 이 세션에게 이어서 온다. 그때마다 앞의 판정을 믿지 말고 완료 기준을 다시 직접 실행해서 `$ORCH_RUN_DIR/result.md` 를 새로 쓴다(맨 위 판정 줄). 반려 근거는 작성 세션이 읽고 고칠 수 있게 무엇이 왜 틀렸는지 구체적으로 쓴다. 작성 세션에게 따로 물을 것이 있으면 `~/.orch/bin/orch-msg {{RUN_ID}} "..."` 를 쓴다.
"""


# ---------------------------------------------------------------- msgs, relay

STATE_MSG_KO = {"delivered": "전달", "rejected": "못 전함", "blocked": "한도로 멈춤"}
KIND_MSG_KO = {"msg": "메시지", "question": "질문", "answer": "답", "note": "알림", "notice": "하네스 알림",
               "review_loop": "검토 왕복", "orchestrator": "오케스트레이터"}


def cmd_msgs(args):
    rows = messages.load()
    if args.id:
        rows = messages.involving(rows, args.id)
    rows = rows[-args.n:] if args.n else rows
    loops = messages.loops_load()
    if args.id:
        loops = {k: v for k, v in loops.items() if args.id in (k, v.get("writer"))}
    if args.json:
        emit(args, {"messages": rows, "loops": loops}, None)
        return 0
    out = []
    if rows:
        tab = [[(r.get("ts") or "")[5:19].replace("T", " "), r.get("from") or "-", r.get("to") or "-",
                KIND_MSG_KO.get(r.get("kind"), r.get("kind") or "-"),
                STATE_MSG_KO.get(r.get("state"), r.get("state") or "-") + (" 깨움" if r.get("woke") else "")
                + (" 턴 도중" if r.get("midturn") else " 줄 세움" if r.get("queued") else "") + (" (%s)" % r["detail"] if r.get("detail") and r.get("state") != "delivered" else ""),
                messages.first_line(r.get("text"), 60)] for r in rows]
        out.append(table(["시각", "보낸 쪽", "받는 쪽", "종류", "상태", "첫 줄"], tab))
        if args.full:
            for r in rows:
                out.append("\n--- %s %s -> %s\n%s" % (r.get("ts"), r.get("from"), r.get("to"), r.get("text") or ""))
    else:
        out.append("메시지 없음")
    if loops:
        out.append("\n검토 왕복")
        out.append(table(["검토 세션", "작성 세션", "왕복", "상태", "단계", "메모"],
                         [[k, v.get("writer"), "%s/%s" % (v.get("round"), v.get("max_rounds")),
                           {"open": "진행 중", "passed": "통과", "stopped": "멈춤"}.get(v.get("state"), v.get("state")),
                           {"reviewing": "검토 중", "fixing": "고치는 중"}.get(v.get("phase"), v.get("phase")) if v.get("state") == "open" else "-",
                           v.get("note") or ""] for k, v in loops.items()]))
    emit(args, None, "\n".join(out))
    return 0


def cmd_relay(args):
    from . import relay

    def log(m):
        sys.stderr.write("relay: %s\n" % m)

    if args.once:
        res = relay.relay_once(log)
        if res is None:
            emit(args, {"skipped": True}, "다른 중계가 돌고 있어 건너뜀")
            return 0
        emit(args, res, "\n".join(res["handled"]) or "처리할 것 없음")
        return 0
    interval = float(args.interval or config.messaging()["relay_interval"])
    while True:
        try:
            res = relay.relay_once(log)
            for line in (res or {}).get("handled") or []:
                log(line)
        except Exception as e:  # 루프가 죽지 않게
            log("오류: %s" % e)
        relay.beat()
        time.sleep(interval)


# ---------------------------------------------------------------- task

def cmd_task(args):
    act = args.action
    if act == "ls":
        data = store.tasks_load()
        rows = [[t.get("id"), t.get("project") or "-", t.get("state"), t.get("title"), ", ".join(t.get("runs") or []), t.get("note") or ""]
                for t in data["tasks"]]
        emit(args, data, table(["번호", "묶음", "상태", "과제", "세션", "메모"], rows) if rows else "과제 없음")
        return 0
    if act == "add":
        if not args.id or not args.title:
            raise Fail("사용법: orch task add <번호> <제목> [--project 묶음] [--state todo] [--note ...]", 2)

        def fn(data):
            if store.task_find(data, args.id):
                raise Fail("이미 있는 과제: %s" % args.id, 2)
            t = {"id": str(args.id), "title": " ".join(args.title), "project": (args.project or "").strip(),
                 "state": args.state or "todo", "note": args.note or "", "runs": []}
            data["tasks"].append(t)
            return t
        t = store.tasks_update(fn)
        emit(args, t, "과제 %s 추가" % t["id"])
        return 0
    if act in ("set", "rm"):
        if not args.id:
            raise Fail("과제 번호가 필요함", 2)

        def fn(data):
            t = store.task_find(data, args.id)
            if t is None:
                raise Fail("없는 과제: %s" % args.id, 2)
            if act == "rm":
                data["tasks"].remove(t)
                return t
            if args.title:
                t["title"] = " ".join(args.title)
            if args.state:
                t["state"] = args.state
            if args.note is not None:
                t["note"] = args.note
            if args.project is not None:
                t["project"] = args.project.strip()
            if args.run:
                t.setdefault("runs", [])
                if args.run not in t["runs"]:
                    t["runs"].append(args.run)
            return t
        t = store.tasks_update(fn)
        emit(args, t, "과제 %s %s" % (t["id"], "지움" if act == "rm" else "고침"))
        return 0
    raise Fail("모르는 task 명령: %s" % act, 2)


# ---------------------------------------------------------------- doctor

def cmd_doctor(args):
    out = []

    def one(s):
        r = {"server": s.key, "ssh": s.ssh or "(로컬)"}
        try:
            r.update(s.tool_json("orch-agent", ["doctor"], timeout=60))
            r["reachable"] = True
        except RemoteError as e:
            code, o, err = (None, b"", "")
            try:
                code, o, err = s.shell("echo ok", timeout=10)
            except RemoteError as e2:
                err = e2.msg
            r["reachable"] = code == 0
            r["error"] = e.msg if code == 0 else (err.strip() or e.msg)
        out.append(r)

    ths = [threading.Thread(target=one, args=(s,)) for s in servers()]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    order = config.server_keys()
    out.sort(key=lambda r: order.index(r["server"]))
    rows = []
    bad = 0
    for r in out:
        if not r.get("reachable"):
            bad += 1
            rows.append([r["server"], "안 됨", "-", "-", "-", "-", "-", "-", "-", "-", r.get("error", "")[:50]])
            continue
        if "error" in r:
            bad += 1
            rows.append([r["server"], "됨", "-", "-", "-", "-", "-", "-", "-", "배포 안 됨", r["error"][:50]])
            continue
        login = r.get("login") or {}
        agy_login = r.get("agy_login") or {}
        agy_found = bool(r.get("agy_path") or r.get("agy_version"))
        dep = r.get("deployed") or {}
        ok_login = login.get("logged_in")
        ok_agy = agy_login.get("logged_in")
        if ok_login is False or (agy_found and ok_agy is False) or (not ok_login and not ok_agy) or not all(dep.values()):
            bad += 1
        rows.append([r["server"], "됨", r.get("claude_version") or "없음",
                     {True: "됨(%s)" % login.get("method"), False: "안 됨"}.get(ok_login, "모름"),
                     r.get("agy_version") or ("있음" if agy_found else "없음"),
                     "-" if not agy_found else {True: "됨", False: "안 됨"}.get(ok_agy, "모름"),
                     r.get("python"), "%s / %s GB" % (r.get("disk_free_gb"), r.get("disk_total_gb")),
                     r.get("gpu") or "없음",
                     "됨" if all(dep.values()) else "빠짐: " + ",".join(k for k, v in dep.items() if not v),
                     "세션 %s개" % r.get("runs")])
    emit(args, out, table(["서버", "접속", "claude", "로그인", "agy", "agy 로그인", "파이썬", "디스크 여유/전체", "GPU", "배포", "비고"], rows))
    return 1 if bad else 0


# ---------------------------------------------------------------- 진입

def build_parser():
    p = argparse.ArgumentParser(prog="orch", description="작업 세션 하네스 명령줄 도구")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("deploy", help="remote/ 를 각 서버 ~/.orch/ 에 복사")
    s.add_argument("servers", nargs="*")

    s = sub.add_parser("spawn", help="작업 세션 만들기")
    s.add_argument("server")
    s.add_argument("name")
    s.add_argument("--brief", required=True, help="지시서 파일(- 면 표준 입력)")
    s.add_argument("--task")
    s.add_argument("--cwd")
    s.add_argument("--gpu", action="store_true")
    s.add_argument("--verify", help="검증 스크립트 파일(verify.sh 로 들어감)")
    s.add_argument("--agent", choices=["claude", "agy"], default=None,
                   help="실행기(claude|agy, 기본 config/agent.json)")
    s.add_argument("--model", default=None,
                   help="모델(기본: agy 는 gemini-4-carbon-medium, claude 는 opus)")
    s.add_argument("--effort", default=None,
                   help="수준(claude 기본 medium. agy 는 --model 없을 때만 기본 모델 끝 수준을 바꿈)")
    s.add_argument("--desc", help="세션 설명 한 줄(없으면 지시서 첫 제목)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--no-sandbox", action="store_true", help="샌드박스 끔")
    g.add_argument("--sandbox", action="store_true", help="서버 설정과 상관없이 샌드박스 켬(--gpu 와 같이 못 씀)")

    s = sub.add_parser("ls", help="세션 목록")
    s.add_argument("server", nargs="?")
    s.add_argument("--all", "-a", action="store_true", help="보관된 세션도")

    s = sub.add_parser("show", help="세션 하나 자세히")
    s.add_argument("id")
    s.add_argument("--events", type=int, default=15)

    s = sub.add_parser("wait", help="모두 끝날 때까지(완료, 실패, 사람 확인 대기, 멈춤) 조용히 기다렸다가 표 한 번")
    s.add_argument("ids", nargs="+")
    s.add_argument("--timeout", type=float, default=3000, help="초(기본 3000). 0 이면 한도 없음")

    s = sub.add_parser("send", help="같은 세션에 이어서 지시")
    s.add_argument("id")
    s.add_argument("text", nargs="*")
    s.add_argument("--file")

    s = sub.add_parser("review", help="처음 보는 검토 세션 띄우기")
    s.add_argument("id")
    s.add_argument("--server")
    s.add_argument("--name")
    s.add_argument("--agent", choices=["claude", "agy"], default=None,
                   help="실행기(claude|agy, 기본 config/agent.json)")
    s.add_argument("--model", default=None,
                   help="모델(기본: agy 는 gemini-4-carbon-medium, claude 는 opus)")
    s.add_argument("--effort", default=None,
                   help="수준(claude 기본 medium. agy 는 --model 없을 때만 기본 모델 끝 수준을 바꿈)")
    s.add_argument("--loop", action="store_true", help="반려되면 작성 세션에게 근거를 보내 고치게 하고 다시 검토(왕복)")
    s.add_argument("--rounds", type=int, help="왕복 한도(기본 config/messaging.json 의 review_rounds)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--no-sandbox", action="store_true", help="샌드박스 끔")
    g.add_argument("--sandbox", action="store_true", help="서버 설정과 상관없이 샌드박스 켬(--gpu 와 같이 못 씀)")

    s = sub.add_parser("msgs", help="세션 간 메시지 기록(state/messages.jsonl)과 검토 왕복")
    s.add_argument("id", nargs="?")
    s.add_argument("-n", type=int, default=0, help="마지막 n개만")
    s.add_argument("--full", action="store_true", help="본문 전체")

    s = sub.add_parser("relay", help="세션 간 메시지 중계(웹 서버가 늘 돌린다. 손으로 한 번: --once)")
    s.add_argument("--once", action="store_true")
    s.add_argument("--interval", type=float)

    s = sub.add_parser("ack", help="사람 확인을 손으로 비움(기본은 권한 거부만, --all 이면 전부)")
    s.add_argument("id")
    s.add_argument("--all", action="store_true", help="질문, 막힘까지 전부")

    s = sub.add_parser("stop", help="멈추기")
    s.add_argument("id")

    s = sub.add_parser("rm", help="보관 후 지우기")
    s.add_argument("id")

    s = sub.add_parser("task", help="과제 목록(ls, add, set, rm)")
    s.add_argument("action", choices=["ls", "add", "set", "rm"])
    s.add_argument("id", nargs="?")
    s.add_argument("title", nargs="*")
    s.add_argument("--state", choices=["todo", "doing", "done", "hold"])
    s.add_argument("--note")
    s.add_argument("--project", help="일 묶음 이름(예: 하네스)")
    s.add_argument("--run", help="과제에 세션 id 잇기(set)")

    sub.add_parser("doctor", help="서버별 접속, 로그인, 버전, 디스크 점검")
    return p


HANDLERS = {"deploy": cmd_deploy, "spawn": cmd_spawn, "ls": cmd_ls, "show": cmd_show, "wait": cmd_wait,
            "send": cmd_send, "review": cmd_review, "stop": cmd_stop, "rm": cmd_rm, "task": cmd_task,
            "doctor": cmd_doctor, "msgs": cmd_msgs, "relay": cmd_relay, "ack": cmd_ack}


def main(argv):
    want_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    args = build_parser().parse_args(argv)
    args.json = want_json
    try:
        return HANDLERS[args.cmd](args)
    except Fail as e:
        err = e
    except RemoteError as e:
        err = Fail(str(e), e.code or 1)
    except config.ConfigMissing as e:
        err = Fail(str(e), 2)
    if want_json:
        sys.stdout.write(json.dumps({"ok": False, "error": err.msg}, ensure_ascii=False) + "\n")
    sys.stderr.write("orch: %s\n" % err.msg)
    return err.code or 1
