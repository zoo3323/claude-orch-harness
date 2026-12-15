#!/usr/bin/env python3
"""오케스트레이터 관제 화면의 수집기와 웹 서버.

docs/CONTRACT.md 8절, 9절을 따른다. 파이썬 표준 라이브러리만 쓴다(3.10).

    python3 web/server.py [--host 127.0.0.1] [--port 8070] [--fixture 폴더]

환경 변수
    ORCH_WEB_HOST, ORCH_WEB_PORT   듣는 주소와 포트
    ORCH_WEB_FIXTURE               주면 ssh 대신 그 폴더의 JSON 을 읽는다
    ORCH_WEB_INTERVAL              수집 간격(초, 기본 3)
    ORCH_ROOT                      저장소 위치(기본: 이 파일의 윗 폴더)
    ORCH_WEB_AGENT                 orch-agent 경로(기본 ~/.orch/bin/orch-agent)
    ORCH_WEB_SSH                   ssh 실행 파일(기본 ssh, 시험용)
    ORCH_WEB_SSH_DIR               ssh 제어 소켓 폴더(기본 <저장소>/state/ssh)
    ORCH_WEB_RELAY                 0 이면 세션 간 메시지 중계(orchlib/relay.py)를 돌리지 않는다.
                                   중계는 진짜 모드에서만 돈다(--no-relay 로도 끔)
"""

import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(HERE, "static")
DEFAULT_ROOT = os.path.dirname(HERE)

# human.jsonl 덧붙이기는 orch 와 같은 코드를 쓴다(orchlib/store.py).
if DEFAULT_ROOT not in sys.path:
    sys.path.insert(0, DEFAULT_ROOT)
from orchlib import store as orch_store  # noqa: E402
from orchlib import messages as orch_msgs  # noqa: E402
DEFAULT_AGENT = "~/.orch/bin/orch-agent"

# config/servers.json 이 없으면 이 컴퓨터 한 대만 보여 준다.
DEFAULT_SERVERS = [
    {"key": "local", "label": "local", "host": None},
]

RUN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
SERVER_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
LOCAL_HOSTS = {None, "", "local", "localhost", "127.0.0.1"}
MISSING_MARK = "ORCH_AGENT_MISSING"
EVENTS_LIMIT = 300
ARCHIVE_LIMIT = 300

# 수집 결과의 종류. 화면 문구는 화면 쪽에서 정한다.
AGENT_OK = "ok"            # 정상
AGENT_MISSING = "missing"  # 서버에는 닿지만 orch-agent 가 없음(도구 미배포)
AGENT_ERROR = "error"      # orch-agent 가 실패했거나 출력이 JSON 이 아님
UNREACHABLE = "unreachable"


def now_iso(t=None):
    if t is None:
        t = time.time()
    return dt.datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def log(msg):
    sys.stderr.write("[orch-web] %s\n" % msg)
    sys.stderr.flush()


def tail_text(s, n=300):
    s = (s or "").strip()
    return s[-n:]


# ---------------------------------------------------------------- 서버 목록

def load_servers(path):
    """config/servers.json 을 읽는다. 없거나 모양이 다르면 기본값을 쓴다.

    받아들이는 모양: [{...}], {"servers": [{...}]}, {"gpu-b": {...}}.
    각 항목에서 key(또는 name), label, ssh/host/address, user, local, agent 를 본다.
    """
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return copy.deepcopy(DEFAULT_SERVERS)
    items = data
    if isinstance(data, dict):
        if isinstance(data.get("servers"), (list, dict)):
            items = data["servers"]
        if isinstance(items, dict):
            items = [dict(v, key=k) if isinstance(v, dict) else {"key": k, "host": v}
                     for k, v in items.items()]
    if not isinstance(items, list):
        return copy.deepcopy(DEFAULT_SERVERS)
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        key = str(it.get("key") or it.get("name") or "").strip()
        if not key or not SERVER_KEY_RE.match(key):
            continue
        host = it.get("ssh") or it.get("host") or it.get("address")
        if it.get("local") is True:
            host = None
        if host in LOCAL_HOSTS:
            host = None
        if host and "@" not in host and it.get("user"):
            host = "%s@%s" % (it["user"], host)
        srv = {"key": key, "label": str(it.get("label") or key), "host": host}
        if it.get("agent"):
            srv["agent"] = str(it["agent"])
        out.append(srv)
    return out or copy.deepcopy(DEFAULT_SERVERS)


# ---------------------------------------------------------------- 자료 출처

class Source:
    """실제 서버에서 orch-agent 를 부르는 출처."""

    fixture = False

    def __init__(self, root, servers, agent=None, ssh_bin=None, ssh_dir=None,
                 timeout=10.0, connect_timeout=4):
        self.root = root
        self.servers = servers
        self.agent = agent or os.environ.get("ORCH_WEB_AGENT") or DEFAULT_AGENT
        self.ssh_bin = ssh_bin or os.environ.get("ORCH_WEB_SSH") or "ssh"
        self.ssh_dir = ssh_dir or os.environ.get("ORCH_WEB_SSH_DIR") or os.path.join(root, "state", "ssh")
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self._master_lock = {s["key"]: threading.Lock() for s in servers}

    # 파일 읽기(보관본, 상태 파일). 픽스처 출처는 시각 변환을 더한다.
    def load_json(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def read_text(self, path):
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()

    def state_dir(self):
        return os.path.join(self.root, "state")

    def archive_dir(self):
        return os.path.join(self.root, "archive")

    # --- ssh
    def _agent_for(self, srv):
        return srv.get("agent") or self.agent

    def _sock(self, srv):
        return os.path.join(self.ssh_dir, "%s.sock" % srv["key"])

    def _ssh_base(self, srv):
        return [self.ssh_bin,
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=%d" % self.connect_timeout,
                "-o", "ServerAliveInterval=10",
                "-o", "ServerAliveCountMax=2",
                "-o", "ControlPath=%s" % self._sock(srv)]

    def _ensure_master(self, srv):
        """제어 연결이 없으면 하나 띄운다. 실패해도 그냥 직접 접속으로 간다."""
        sock = self._sock(srv)
        if os.path.exists(sock):
            return
        with self._master_lock[srv["key"]]:
            if os.path.exists(sock):
                return
            try:
                os.makedirs(self.ssh_dir, mode=0o700, exist_ok=True)
            except OSError:
                return
            cmd = self._ssh_base(srv) + ["-o", "ControlMaster=yes", "-o", "ControlPersist=300",
                                         "-N", "-f", srv["host"]]
            try:
                # 출력은 버린다. 파이프로 받으면 떨어져 나간 제어 프로세스가 붙잡아 멈춘다.
                subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=self.connect_timeout + 4)
            except (OSError, subprocess.SubprocessError):
                pass

    def close_masters(self):
        for srv in self.servers:
            if srv.get("host") and os.path.exists(self._sock(srv)):
                try:
                    subprocess.run(self._ssh_base(srv) + ["-O", "exit", srv["host"]],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    pass

    def _remote_script(self, srv, args):
        agent = self._agent_for(srv)
        if agent.startswith("~/"):
            agent_expr = '"$HOME/%s"' % agent[2:].replace('"', "")
        else:
            agent_expr = shlex.quote(agent)
        return ('a=%s; if [ ! -x "$a" ]; then echo %s >&2; exit 3; fi; exec "$a" %s'
                % (agent_expr, MISSING_MARK, " ".join(shlex.quote(x) for x in args)))

    def call_agent(self, srv, args, timeout=None):
        """orch-agent 를 부른다. (종류, 자료, 오류 문구) 를 돌려준다."""
        timeout = timeout or self.timeout
        if srv.get("host"):
            self._ensure_master(srv)
            cmd = self._ssh_base(srv) + ["-o", "ControlMaster=no", srv["host"],
                                         self._remote_script(srv, args)]
        else:
            path = os.path.expanduser(self._agent_for(srv))
            if not os.path.isfile(path):
                return AGENT_MISSING, None, "orch-agent 없음: %s" % path
            if not os.access(path, os.X_OK):
                return AGENT_MISSING, None, "orch-agent 실행 권한 없음: %s" % path
            cmd = [path] + list(args)
        try:
            p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=timeout)
        except subprocess.TimeoutExpired:
            if srv.get("host"):
                return UNREACHABLE, None, "응답 시간 초과(%d초)" % timeout
            return AGENT_ERROR, None, "orch-agent 시간 초과(%d초)" % timeout
        except OSError as e:
            if srv.get("host"):
                return UNREACHABLE, None, "ssh 실행 실패: %s" % e
            return AGENT_ERROR, None, "orch-agent 실행 실패: %s" % e
        err = p.stderr.decode("utf-8", "replace")
        if srv.get("host"):
            if "Control socket connect" in err or "mux_client" in err:
                # 남은 소켓이 죽었다. 지우고 다음 번에 다시 띄운다.
                try:
                    os.unlink(self._sock(srv))
                except OSError:
                    pass
            if p.returncode == 255:
                return UNREACHABLE, None, tail_text(err) or "ssh 접속 실패"
            if p.returncode == 3 and MISSING_MARK in err:
                return AGENT_MISSING, None, "orch-agent 미배포"
        if p.returncode != 0:
            return AGENT_ERROR, None, "orch-agent 종료 코드 %d: %s" % (p.returncode, tail_text(err))
        try:
            data = json.loads(p.stdout.decode("utf-8", "replace"))
        except ValueError:
            return AGENT_ERROR, None, "orch-agent 출력이 JSON 이 아님"
        if not isinstance(data, dict):
            return AGENT_ERROR, None, "orch-agent 출력 형식이 다름"
        return AGENT_OK, data, ""

    def snapshot(self, srv):
        return self.call_agent(srv, ["snapshot"])

    def run_detail(self, srv, run_id):
        return self.call_agent(srv, ["run", run_id], timeout=max(self.timeout, 15))


_REL_RE = re.compile(r"^@([+-]?\d+)$")


class FixtureSource(Source):
    """ORCH_WEB_FIXTURE 폴더에서 읽는 출처(화면 개발과 시험용).

    폴더 모양
        servers.json                     서버 목록(선택)
        snapshots/<키>.json              orch-agent snapshot 출력.
            {"_fixture": "unreachable"}  닿지 않음(나머지 내용은 마지막 값으로 쓴다)
            {"_fixture": "error", "_error": "..."}  orch-agent 실패
            파일이 없으면 도구 미배포
        runs/<키>/<run_id>.json          orch-agent run 출력
        state-files/orchestrator.json, state-files/tasks.json
        archive-runs/<run_id>/...        보관본
    (state/, archive/ 는 .gitignore 에 걸려서 이름을 달리 둔다.)
    문자열 값 "@-300" 은 서버를 띄운 시각에서 300초 전의 시각으로 바꾼다.
    """

    fixture = True

    def __init__(self, folder, servers, base_time=None):
        super().__init__(folder, servers)
        self.folder = folder
        self.base = base_time if base_time is not None else time.time()

    def _resolve(self, v):
        if isinstance(v, str):
            m = _REL_RE.match(v)
            if m:
                return now_iso(self.base + int(m.group(1)))
            return v
        if isinstance(v, list):
            return [self._resolve(x) for x in v]
        if isinstance(v, dict):
            return {k: self._resolve(x) for k, x in v.items()}
        return v

    def load_json(self, path):
        return self._resolve(super().load_json(path))

    def state_dir(self):
        return os.path.join(self.folder, "state-files")

    def archive_dir(self):
        return os.path.join(self.folder, "archive-runs")

    def close_masters(self):
        pass

    def snapshot(self, srv):
        path = os.path.join(self.folder, "snapshots", "%s.json" % srv["key"])
        if not os.path.exists(path):
            return AGENT_MISSING, None, "orch-agent 미배포"
        try:
            data = self.load_json(path)
        except (OSError, ValueError) as e:
            return AGENT_ERROR, None, "픽스처 읽기 실패: %s" % e
        mark = data.pop("_fixture", None) if isinstance(data, dict) else None
        if mark == "unreachable":
            return UNREACHABLE, data, data.pop("_error", "ssh 접속 실패")
        if mark == "error":
            return AGENT_ERROR, None, data.get("_error", "orch-agent 실패")
        return AGENT_OK, data, ""

    def run_detail(self, srv, run_id):
        path = os.path.join(self.folder, "runs", srv["key"], "%s.json" % run_id)
        if not os.path.exists(path):
            return AGENT_ERROR, None, "없는 세션"
        try:
            return AGENT_OK, self.load_json(path), ""
        except (OSError, ValueError) as e:
            return AGENT_ERROR, None, str(e)


# ---------------------------------------------------------------- 보관본

def _parse_events(source, text, limit=EVENTS_LIMIT):
    out = []
    lines = text.splitlines()[-limit:]
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
            if source.fixture:
                ev = source._resolve(ev)
        except ValueError:
            continue
        if isinstance(ev, dict):
            out.append(ev)
    return out


def _read_opt_json(source, path):
    try:
        v = source.load_json(path)
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_opt_text(source, path):
    try:
        return source.read_text(path)
    except OSError:
        return ""


VERDICT_RE = re.compile(r"판정\s*[:：]\s*[*`_]*\s*(통과|반려)")


def verdict_of(text):
    """검토 보고서 앞부분(빈 줄 빼고 10줄)에서 '판정: 통과' 또는 '판정: 반려'를 찾는다."""
    lines = [l for l in (text or "").splitlines() if l.strip()][:10]
    for l in lines:
        m = VERDICT_RE.search(l)
        if m:
            return m.group(1)
    return ""


def list_archived(source, limit=ARCHIVE_LIMIT):
    base = source.archive_dir()
    try:
        names = os.listdir(base)
    except OSError:
        return []
    out = []
    for name in names:
        d = os.path.join(base, name)
        if not os.path.isdir(d):
            continue
        meta = _read_opt_json(source, os.path.join(d, "meta.json"))
        status = _read_opt_json(source, os.path.join(d, "status.json"))
        desc = meta.get("desc") or orch_store.desc_from_brief(
            _read_opt_text(source, os.path.join(d, "brief.md")))
        out.append({
            "id": meta.get("id") or name,
            "server": meta.get("server"),
            "name": meta.get("name") or name,
            "desc": desc,
            "task": meta.get("task"),
            "review_of": meta.get("review_of"),
            "kind": meta.get("kind"),
            "agent": meta.get("agent") or "claude",
            "model": meta.get("model"),
            "effort": meta.get("effort"),
            "state": status.get("state"),
            "stage": status.get("stage"),
            "stage_since": status.get("stage_since"),
            "bounces": status.get("bounces") or 0,
            "verdict": verdict_of(_read_opt_text(source, os.path.join(d, "result.md")))
            if meta.get("kind") == "review" else "",
            "started_at": status.get("started_at") or meta.get("created_at"),
            "ended_at": status.get("ended_at") or meta.get("archived_at"),
            "archived_at": meta.get("archived_at"),
        })
    out.sort(key=lambda r: r.get("ended_at") or r.get("archived_at") or "", reverse=True)
    return out[:limit]


def read_archived_run(source, run_id):
    d = os.path.join(source.archive_dir(), run_id)
    if not os.path.isdir(d):
        return None
    return {
        "meta": _read_opt_json(source, os.path.join(d, "meta.json")),
        "status": _read_opt_json(source, os.path.join(d, "status.json")),
        "brief": _read_opt_text(source, os.path.join(d, "brief.md")),
        "result": _read_opt_text(source, os.path.join(d, "result.md")),
        "events": _parse_events(source, _read_opt_text(source, os.path.join(d, "events.jsonl"))),
        "archived": True,
    }


# ---------------------------------------------------------------- 상태 모음

VOLATILE_SERVER_KEYS = ("last_seen",)
LIVE_STATES = ("starting", "running")


WORK_STAGES = ["조사", "구현", "테스트", "검증", "검토", "수용"]
REVIEW_STAGES = ["조사", "확인", "판정"]


def annotate_stages(servers, archived, verdict_cache=None):
    """세션마다 stage, stage_since, bounces, stages, verdict 를 채운다(CONTRACT 5절, 9절).

    조사부터 검증까지는 실행기가 status.json 에 적은 값을 쓴다. 검토와 수용은 세션 밖의 사실이라
    여기서 정한다. 끝난(done) 작업 세션은 그것을 대상으로 한 검토 세션 가운데 통과가 하나라도 있으면
    수용, 가장 늦게 시작한 검토가 반려면 검토 단계에 verdict "반려", 그 밖에는 검토 단계다.
    보관된 작업 세션은 반려가 아니면 수용이다. 검토 세션은 판정이 나오면 판정 단계다."""
    verdict_cache = verdict_cache or {}
    rows = []   # (보관 여부, 서버, dict 를 고칠 대상, meta, status)
    for srv in servers:
        for run in srv.get("runs") or []:
            rows.append((False, srv.get("key"), run, run.get("meta") or {}, run.get("status") or {}))
    for a in archived:
        rows.append((True, a.get("server"), a, {"id": a.get("id"), "kind": a.get("kind"),
                                                 "review_of": a.get("review_of")}, a))
    reviews = {}
    for arch, key, tgt, meta, status in rows:
        if meta.get("kind") != "review":
            continue
        rid = meta.get("id") or status.get("id")
        v = tgt.get("verdict") if arch else (verdict_cache.get((key, rid)) or (None, ""))[1]
        tgt["verdict"] = v or ""
        if meta.get("review_of"):
            reviews.setdefault(meta["review_of"], []).append({
                "id": rid, "verdict": v or "", "state": status.get("state"),
                "started_at": status.get("started_at") or "", "ended_at": status.get("ended_at") or ""})
    for arch, key, tgt, meta, status in rows:
        rid = meta.get("id") or status.get("id")
        review = meta.get("kind") == "review"
        tgt["stages"] = REVIEW_STAGES if review else WORK_STAGES
        stage = status.get("stage") or None
        since = status.get("stage_since")
        if review:
            if tgt.get("verdict"):
                stage, since = "판정", since if stage == "판정" else (status.get("ended_at") or since)
        else:
            tgt.setdefault("verdict", "")
            mine = sorted(reviews.get(rid, []), key=lambda r: r["started_at"])
            tgt["reviews"] = [r["id"] for r in mine]
            if status.get("state") == "done":
                passed = [r for r in mine if r["verdict"] == "통과"]
                if passed:
                    stage, since, tgt["verdict"] = "수용", passed[-1]["ended_at"] or since, "통과"
                elif mine and mine[-1]["verdict"] == "반려":
                    stage, since, tgt["verdict"] = "검토", mine[-1]["ended_at"] or since, "반려"
                elif arch:
                    stage, since = "수용", status.get("archived_at") or status.get("ended_at")
                else:
                    stage, since = "검토", (mine[-1]["started_at"] if mine else status.get("ended_at")) or since
        if stage not in tgt["stages"]:
            stage = None
        tgt["stage"] = stage
        tgt["stage_since"] = since if stage else None
        tgt["bounces"] = int(status.get("bounces") or 0)
        tgt["stage_guessed"] = bool(status.get("stage_guessed"))


def annotate_projects(tasks, servers, archived, desc_cache=None):
    """세션마다 desc, task_title, project 를 채우고 일 묶음 요약을 돌려준다.

    세션은 meta.task(없으면 과제의 runs 목록)로 과제를 찾고, 과제의 project 로 묶음에 속한다.
    과제가 없거나 과제에 project 가 없으면 project 는 빈 문자열이다."""
    by_id = {}
    by_run = {}
    order = []
    for t in tasks:
        if not isinstance(t, dict):
            continue
        by_id[str(t.get("id"))] = t
        for rid in t.get("runs") or []:
            by_run.setdefault(rid, t)
        p = (t.get("project") or "").strip()
        if p and p not in order:
            order.append(p)

    def task_of(rid, task_id):
        t = by_id.get(str(task_id)) if task_id not in (None, "") else None
        return t or by_run.get(rid)

    stats = {p: {"name": p, "tasks": 0, "todo": 0, "doing": 0, "done": 0, "hold": 0,
                 "live": 0, "waiting": 0, "runs": 0} for p in order}
    for t in by_id.values():
        p = (t.get("project") or "").strip()
        if p:
            stats[p]["tasks"] += 1
            st = t.get("state") or "todo"
            if st in stats[p]:
                stats[p][st] += 1
    for srv in servers:
        for run in srv.get("runs") or []:
            meta = run.get("meta") or {}
            status = run.get("status") or {}
            rid = meta.get("id") or status.get("id")
            t = task_of(rid, meta.get("task"))
            run["desc"] = meta.get("desc") or (desc_cache or {}).get((srv.get("key"), rid)) or ""
            run["task_title"] = (t or {}).get("title") or ""
            run["project"] = ((t or {}).get("project") or "").strip()
            p = stats.get(run["project"])
            if p:
                p["runs"] += 1
                if status.get("state") in LIVE_STATES:
                    p["live"] += 1
                if status.get("state") == "waiting" or orch_store.human_pending(status):
                    p["waiting"] += 1
    for a in archived:
        t = task_of(a.get("id"), a.get("task"))
        a["task_title"] = (t or {}).get("title") or ""
        a["project"] = ((t or {}).get("project") or "").strip()
    return [stats[p] for p in order]


def annotate_links(source, servers, archived, cache):
    """세션마다 links 를 채운다(CONTRACT 9절). state/messages.jsonl 과 state/loops.json 에서 만든다.

    기록에 그 세션이 없으면 자료에 이미 있는 links 를 그대로 둔다(픽스처)."""
    sd = source.state_dir()
    mp = os.path.join(sd, "messages.jsonl")
    lpth = os.path.join(sd, "loops.json")
    sig = []
    for path in (mp, lpth):
        try:
            st = os.stat(path)
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append(None)
    if cache.get("sig") != sig:
        rows = orch_msgs.load(sd) if sig[0] else []
        if source.fixture:
            rows = source._resolve(rows)
        loops = _read_opt_json(source, lpth) if sig[1] else {}
        cache.update(sig=sig, rows=rows, loops=loops)
    rows, loops = cache.get("rows") or [], cache.get("loops") or {}
    if not rows and not loops:
        return
    where = {}
    for srv in servers:
        for run in srv.get("runs") or []:
            rid = (run.get("meta") or {}).get("id") or (run.get("status") or {}).get("id")
            if rid:
                where[rid] = srv.get("key")
    for a in archived:
        if a.get("id") and a.get("server"):
            where.setdefault(a["id"], a["server"])
    try:
        pair_max = orch_msgs.config.messaging()["pair_max_rounds"] if not source.fixture else None
    except Exception:
        pair_max = None
    links = orch_msgs.build_links(rows, loops, where, pair_max)
    for srv in servers:
        for run in srv.get("runs") or []:
            rid = (run.get("meta") or {}).get("id") or (run.get("status") or {}).get("id")
            if rid in links:
                run["links"] = links[rid]
    for a in archived:
        if a.get("id") in links:
            a["links"] = links[a["id"]]


def fingerprint(state):
    """화면에 보낼지 정하는 지문. 시계만 바뀐 경우는 같은 것으로 본다."""
    s = dict(state)
    s.pop("ts", None)
    s["servers"] = [{k: v for k, v in srv.items() if k not in VOLATILE_SERVER_KEYS}
                    for srv in state.get("servers", [])]
    raw = json.dumps(s, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


class Hub:
    def __init__(self, source, servers, interval=3.0):
        self.source = source
        self.servers = servers
        self.interval = interval
        self.cond = threading.Condition()
        self._assemble_lock = threading.Lock()   # assemble 의 만들기와 저장을 한 덩어리로(assemble 참고)
        self.version = 0
        self.state = None
        self.state_json = b"{}"
        self._fp = None
        self.stopping = threading.Event()
        self.entries = {}
        for s in servers:
            self.entries[s["key"]] = {
                "key": s["key"], "label": s["label"], "local": not s.get("host"),
                "reachable": False, "agent": "unknown", "error": "",
                "last_seen": None, "claude_version": None, "agent_version": None,
                "resources": {}, "runs": [],
            }
        self._threads = []
        self._human_seen = set()   # 이미 human.jsonl 에 있는 것으로 확인한 겹침 기준
        self._desc = {}            # (서버, run_id) -> 지시서 첫 제목(meta.desc 가 없는 예전 세션용)
        self._verdict = {}         # (서버, run_id) -> (ended_at, "통과"|"반려"|"") 끝난 검토 세션의 판정
        self._links = {}           # messages.jsonl, loops.json 읽은 것(바뀔 때만 다시 읽음)
        self.relay = False         # 세션 간 메시지 중계를 돌릴지(make_server 가 정함)
        self.assemble()

    # --- 수집
    def poll_server(self, srv):
        try:
            kind, data, err = self.source.snapshot(srv)
        except Exception as e:  # 수집기가 죽지 않게
            kind, data, err = AGENT_ERROR, None, "수집 오류: %s" % e
        with self.cond:
            e = self.entries[srv["key"]]
            if kind == AGENT_OK:
                e.update(reachable=True, agent=AGENT_OK, error="",
                         last_seen=data.get("ts") or now_iso(),
                         claude_version=data.get("claude_version"),
                         agent_version=data.get("agent_version"),
                         resources=data.get("resources") or {},
                         runs=data.get("runs") or [])
                runs = data.get("runs") or []
            elif kind == UNREACHABLE:
                # 마지막 값은 그대로 둔다.
                e.update(reachable=False, error=err)
                if data:  # 픽스처가 마지막 값을 준 경우
                    e.update(last_seen=data.get("ts") or e["last_seen"],
                             claude_version=data.get("claude_version") or e["claude_version"],
                             resources=data.get("resources") or e["resources"],
                             runs=data.get("runs") or e["runs"])
            else:
                # 서버에는 닿았다. 도구가 없거나 실패했다.
                e.update(reachable=True, agent=kind, error=err,
                         last_seen=now_iso() if not self.source.fixture else e["last_seen"])
                if kind == AGENT_MISSING:
                    e.update(resources={}, runs=[])
        if kind == AGENT_OK:
            self.record_human(srv["key"], runs)
            self.fill_desc(srv, runs)
            self.fill_verdict(srv, runs)

    def fill_verdict(self, srv, runs):
        """끝난 검토 세션의 보고서 첫 줄에서 판정을 읽어 둔다(끝난 시각이 바뀔 때만 다시 읽음)."""
        for run in runs or []:
            meta = run.get("meta") or {}
            status = run.get("status") or {}
            rid = meta.get("id")
            if not rid or meta.get("kind") != "review" or status.get("state") in LIVE_STATES:
                continue
            if not status.get("result_present"):
                continue
            key = (srv["key"], rid)
            ended = status.get("ended_at") or ""
            if key in self._verdict and self._verdict[key][0] == ended:
                continue
            try:
                kind, data, _ = self.source.run_detail(srv, rid)
            except Exception:  # 수집기가 죽지 않게
                kind, data = AGENT_ERROR, None
            if kind != AGENT_OK:
                continue
            with self.cond:
                self._verdict[key] = (ended, verdict_of((data or {}).get("result") or ""))

    def fill_desc(self, srv, runs):
        """meta.desc 가 없는 세션은 지시서 첫 제목을 한 번만 받아 기억해 둔다."""
        for run in runs or []:
            meta = run.get("meta") or {}
            rid = meta.get("id")
            if not rid or meta.get("desc") or (srv["key"], rid) in self._desc:
                continue
            try:
                kind, data, _ = self.source.run_detail(srv, rid)
            except Exception:  # 수집기가 죽지 않게
                kind, data = AGENT_ERROR, None
            brief = (data or {}).get("brief") if kind == AGENT_OK else ""
            with self.cond:
                self._desc[(srv["key"], rid)] = orch_store.desc_from_brief(brief or "")

    def record_human(self, key, runs):
        """살아 있는 세션의 needs_human 을 state/human.jsonl 에 덧붙인다(orch 와 같은 겹침 기준).

        픽스처 모드에서는 쓰지 않는다. 한 번 확인한 항목은 기억해 두어 파일을 다시 읽지 않는다."""
        if self.source.fixture:
            return 0
        added = 0
        for run in runs or []:
            meta = run.get("meta") or {}
            status = run.get("status") or {}
            rid = meta.get("id") or status.get("id")
            items = [it for it in status.get("needs_human") or [] if isinstance(it, dict)]
            fresh = [it for it in items if orch_store.human_key(key, rid, it) not in self._human_seen]
            if not rid or not fresh:
                continue
            try:
                added += orch_store.human_sync(key, rid, {"needs_human": fresh},
                                               state_dir=self.source.state_dir())
            except Exception as e:  # 수집기가 죽지 않게
                log("human.jsonl 에 쓰지 못함: %s" % e)
                continue
            for it in fresh:
                self._human_seen.add(orch_store.human_key(key, rid, it))
        return added

    def _server_loop(self, srv):
        while not self.stopping.is_set():
            t0 = time.time()
            self.poll_server(srv)
            self.assemble()
            wait = self.interval - (time.time() - t0)
            self.stopping.wait(max(wait, 0.05))

    def _assemble_loop(self):
        # 서버가 모두 멈춰 있어도 상태 파일 변화는 보이게
        while not self.stopping.wait(self.interval):
            self.assemble()

    def start(self):
        for s in self.servers:
            t = threading.Thread(target=self._server_loop, args=(s,), daemon=True,
                                 name="poll-%s" % s["key"])
            t.start()
            self._threads.append(t)
        t = threading.Thread(target=self._assemble_loop, daemon=True, name="assemble")
        t.start()
        self._threads.append(t)
        if self.relay and not self.source.fixture:
            t = threading.Thread(target=self._relay_loop, daemon=True, name="relay")
            t.start()
            self._threads.append(t)

    def _relay_loop(self):
        """세션 간 메시지 중계(orchlib/relay.py). outbox 를 가져가 받는 세션에 넣고 검토 왕복을 민다."""
        from orchlib import relay as orch_relay
        while not self.stopping.is_set():
            t0 = time.time()
            try:
                res = orch_relay.relay_once(log)
                for line in (res or {}).get("handled") or []:
                    log("중계: " + line)
            except Exception as e:  # 수집기가 죽지 않게
                log("중계 오류: %s" % e)
            orch_relay.beat()  # orch wait 가 중계가 도는지 본다
            self.stopping.wait(max(self.interval - (time.time() - t0), 0.5))

    def stop(self):
        self.stopping.set()
        with self.cond:
            self.cond.notify_all()
        self.source.close_masters()

    # --- 모으기
    def _read_state_file(self, name):
        return _read_opt_json(self.source, os.path.join(self.source.state_dir(), name))

    def build(self):
        orch = self._read_state_file("orchestrator.json")
        tasks = self._read_state_file("tasks.json").get("tasks") or []
        with self.cond:
            servers = [copy.deepcopy(self.entries[s["key"]]) for s in self.servers]
        needs = []
        for srv in servers:
            for run in srv.get("runs") or []:
                meta = run.get("meta") or {}
                status = run.get("status") or {}
                pending = orch_store.human_pending(status)
                if status.get("needs_human") and len(pending) != len(status["needs_human"]):
                    # 화면 스크립트도 세션별 needs_human 을 읽으므로 걸러 낸 목록으로 바꿔 둔다(복사본)
                    status["needs_human"] = pending
                for item in pending:
                    needs.append({
                        "server": srv["key"],
                        "run_id": meta.get("id") or status.get("id"),
                        "name": meta.get("name"),
                        "state": status.get("state"),
                        "ts": item.get("ts"),
                        "kind": item.get("kind"),
                        "text": item.get("text"),
                    })
        needs.sort(key=lambda x: x.get("ts") or "")
        tasks = tasks if isinstance(tasks, list) else []
        archived = list_archived(self.source)
        projects = annotate_projects(tasks, servers, archived, self._desc)
        annotate_stages(servers, archived, self._verdict)
        try:
            annotate_links(self.source, servers, archived, self._links)
        except Exception as e:  # 화면이 죽지 않게
            log("links 를 만들지 못함: %s" % e)
        return {
            "ts": now_iso(),
            "orchestrator": {
                "state": orch.get("state"),
                "current": orch.get("current"),
                "last_activity_at": orch.get("last_activity_at"),
            },
            "needs_human": needs,
            "tasks": tasks,
            "projects": projects,
            "servers": servers,
            "archived": archived,
            "mode": "fixture" if self.source.fixture else "live",
            "interval": self.interval,
        }

    def assemble(self):
        # 서버별 수집 스레드, 모으기 스레드, 부른 쪽이 동시에 부른다. build 는 entries 를 복사한 뒤 파일을 읽느라
        # 시간이 걸리므로, 잠그지 않으면 먼저 시작한(오래된) build 가 나중에 저장되어 새 값을 덮을 수 있다
        # (부하가 걸리면 방금 수집한 서버가 다시 unknown 으로 보였다). 만들기와 저장을 한 잠금 안에서 한다.
        with self._assemble_lock:
            self._assemble_locked()

    def _assemble_locked(self):
        state = self.build()
        fp = fingerprint(state)
        body = json.dumps(state, ensure_ascii=False).encode("utf-8")
        with self.cond:
            self.state = state
            self.state_json = body
            if fp != self._fp:
                self._fp = fp
                self.version += 1
                self.cond.notify_all()

    def snapshot_json(self):
        with self.cond:
            return self.version, self.state_json

    def find_server(self, key):
        for s in self.servers:
            if s["key"] == key:
                return s
        return None

    def run_known(self, key, run_id):
        with self.cond:
            e = self.entries.get(key) or {}
            for run in e.get("runs") or []:
                meta = run.get("meta") or {}
                if (meta.get("id") or (run.get("status") or {}).get("id")) == run_id:
                    return True
        return False

    def run_detail(self, key, run_id):
        """(HTTP 코드, 자료) 를 돌려준다. 거부 뒤 이어 간 권한 항목은 목록과 같게 뺀다."""
        code, data = self._run_detail(key, run_id)
        st = (data or {}).get("status") if isinstance(data, dict) else None
        if isinstance(st, dict) and st.get("needs_human"):
            st["needs_human"] = orch_store.human_pending(st)
        return code, data

    def _run_detail(self, key, run_id):
        srv = self.find_server(key)
        if srv is None:
            return 404, {"error": "모르는 서버: %s" % key}
        if self.run_known(key, run_id):
            kind, data, err = self.source.run_detail(srv, run_id)
            if kind == AGENT_OK:
                return 200, data
            arch = read_archived_run(self.source, run_id)
            if arch is not None:
                return 200, arch
            return 502, {"error": err or "세션 정보를 받지 못함"}
        arch = read_archived_run(self.source, run_id)
        if arch is not None:
            return 200, arch
        kind, data, err = self.source.run_detail(srv, run_id)
        if kind == AGENT_OK:
            return 200, data
        return 404, {"error": "없는 세션: %s" % run_id}


# ---------------------------------------------------------------- HTTP

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".woff2": "font/woff2",
}
CACHEABLE = {".woff2": "public, max-age=604800"}   # 글꼴은 바뀔 일이 드물어 일주일 캐시


class Handler(BaseHTTPRequestHandler):
    server_version = "orch-web/1"
    protocol_version = "HTTP/1.1"
    hub = None            # make_server 가 채운다
    keepalive = 15.0

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        try:
            if path == "/" or path == "/index.html":
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path in ("/v2", "/v2/", "/v2/index.html"):
                return self._redirect("/")  # 시안 주소를 열어 둔 사람을 새 기본 화면으로 보낸다
            if path == "/api/state":
                _, body = self.hub.snapshot_json()
                return self._send(200, body)
            if path == "/api/stream":
                return self._stream()
            if path == "/api/run":
                return self._run(parse_qs(url.query))
            if path == "/healthz":
                return self._send(200, b"ok\n", "text/plain; charset=utf-8")
            return self._json(404, {"error": "없는 경로"})
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _static(self, name):
        if not re.match(r"^(fonts/)?[A-Za-z0-9_-][A-Za-z0-9_.-]*$", name):
            return self._json(404, {"error": "없는 파일"})
        full = os.path.join(STATIC_DIR, name)
        if not os.path.isfile(full):
            return self._json(404, {"error": "없는 파일"})
        with open(full, "rb") as f:
            body = f.read()
        ext = os.path.splitext(name)[1]
        self._send(200, body, CONTENT_TYPES.get(ext, "application/octet-stream"),
                   CACHEABLE.get(ext, "no-store"))

    def _run(self, q):
        key = (q.get("server") or [""])[0]
        run_id = (q.get("id") or [""])[0]
        if not SERVER_KEY_RE.match(key) or not RUN_ID_RE.match(run_id):
            return self._json(400, {"error": "server 와 id 가 필요함"})
        code, data = self.hub.run_detail(key, run_id)
        self._json(code, data)

    def _stream(self):
        hub = self.hub
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        last = -1
        last_write = time.time()
        self.wfile.write(b"retry: 3000\n\n")
        self.wfile.flush()
        while not hub.stopping.is_set():
            with hub.cond:
                if hub.version == last:
                    remain = self.keepalive - (time.time() - last_write)
                    if remain > 0:
                        hub.cond.wait(timeout=min(remain, 1.0))
                version, body = hub.version, hub.state_json
            if hub.stopping.is_set():
                break
            if version != last:
                self.wfile.write(b"event: state\ndata: " + body + b"\n\n")
                self.wfile.flush()
                last = version
                last_write = time.time()
            elif time.time() - last_write >= self.keepalive:
                self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
                last_write = time.time()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(host="127.0.0.1", port=8070, fixture=None, interval=3.0, root=None,
                config=None, keepalive=15.0, source=None, start=True, relay=False):
    root = root or os.environ.get("ORCH_ROOT") or DEFAULT_ROOT
    if fixture:
        cfg = os.path.join(fixture, "servers.json")
        servers = load_servers(cfg if os.path.exists(cfg) else (config or os.path.join(root, "config", "servers.json")))
        src = source or FixtureSource(fixture, servers)
    else:
        servers = load_servers(config or os.path.join(root, "config", "servers.json"))
        src = source or Source(root, servers)
    hub = Hub(src, servers, interval=interval)
    hub.relay = bool(relay) and not fixture
    handler = type("BoundHandler", (Handler,), {"hub": hub, "keepalive": keepalive})
    httpd = Server((host, port), handler)
    httpd.hub = hub
    if start:
        hub.start()
    return httpd, hub


def main(argv=None):
    ap = argparse.ArgumentParser(description="오케스트레이터 관제 화면")
    ap.add_argument("--host", default=os.environ.get("ORCH_WEB_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("ORCH_WEB_PORT", "8070")))
    ap.add_argument("--fixture", default=os.environ.get("ORCH_WEB_FIXTURE") or None)
    ap.add_argument("--interval", type=float, default=float(os.environ.get("ORCH_WEB_INTERVAL", "3")))
    ap.add_argument("--root", default=None)
    ap.add_argument("--config", default=None)
    ap.add_argument("--no-relay", action="store_true", help="세션 간 메시지 중계를 돌리지 않음")
    a = ap.parse_args(argv)
    fixture = os.path.abspath(a.fixture) if a.fixture else None
    relay = not a.no_relay and os.environ.get("ORCH_WEB_RELAY", "1") != "0"
    httpd, hub = make_server(a.host, a.port, fixture=fixture, interval=a.interval,
                             root=a.root, config=a.config, relay=relay)
    log("http://%s:%d %s" % (a.host, a.port, "(픽스처: %s)" % fixture if fixture else ""))

    def _term(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _term)
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        hub.stop()
        httpd.server_close()


if __name__ == "__main__":
    main()
