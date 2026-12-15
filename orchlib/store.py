"""지휘 서버 쪽 상태 파일: 과제 목록, 사람 대기 기록, 세션 위치 색인, 보관본."""
import fcntl
import json
import os
import re

from . import config

DESC_PREFIX_RE = re.compile(r"^\s*(?:과제|지시서)(?:\s*[0-9A-Za-z][0-9A-Za-z.\-]*)?\s*[:：]\s*")
DESC_HEAD_RE = re.compile(r"^#\s+(.+?)\s*#*\s*$")


def desc_from_brief(text, limit=60):
    """지시서의 첫 제목 줄(# 뒤)에서 '과제:', '과제 1a:', '지시서:' 같은 머리말을 뗀 한 줄. 없으면 빈 문자열."""
    for line in (text or "").splitlines():
        m = DESC_HEAD_RE.match(line)
        if m:
            return DESC_PREFIX_RE.sub("", m.group(1)).strip()[:limit]
    return ""


class _Locked:
    def __init__(self, name, state_dir=None):
        self.path = os.path.join(state_dir or config.state_dir(), name + ".lock")

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(self.fd, fcntl.LOCK_EX)

    def __exit__(self, *a):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)


# ---------------------------------------------------------------- 세션 위치 색인

def _index_path():
    return os.path.join(config.state_dir(), "runs_index.json")


def index_all():
    return config.read_json(_index_path(), {}) or {}


def index_put(run_id, **fields):
    with _Locked("runs_index"):
        idx = index_all()
        idx.setdefault(run_id, {}).update(fields)
        config.write_json(_index_path(), idx)


def index_get(run_id):
    return index_all().get(run_id)


# ---------------------------------------------------------------- 과제

def _tasks_path():
    return os.path.join(config.state_dir(), "tasks.json")


def tasks_load():
    return config.read_json(_tasks_path(), {"tasks": []}) or {"tasks": []}


def tasks_update(fn):
    with _Locked("tasks"):
        data = tasks_load()
        res = fn(data)
        config.write_json(_tasks_path(), data)
        return res


def task_find(data, tid):
    for t in data["tasks"]:
        if str(t.get("id")) == str(tid):
            return t
    return None


def task_link_run(tid, run_id):
    def fn(data):
        t = task_find(data, tid)
        if t is None:
            t = {"id": str(tid), "title": str(tid), "state": "doing", "note": "", "runs": []}
            data["tasks"].append(t)
        if run_id not in t.setdefault("runs", []):
            t["runs"].append(run_id)
        if t.get("state") == "todo":
            t["state"] = "doing"
    tasks_update(fn)


# ---------------------------------------------------------------- 사람 대기 기록

def _human_path(state_dir=None):
    return os.path.join(state_dir or config.state_dir(), "human.jsonl")


def human_key(server, run_id, item):
    """human.jsonl 겹침 기준. orch 와 웹 수집기가 같이 쓴다."""
    return (server, run_id, item.get("ts"), item.get("text"))


PERMISSION_SETTLE_S = 5  # 거부를 적은 쓰기와 같은 순간의 갱신은 '이어 감'으로 치지 않는다


def _ts(v):
    import datetime
    try:
        t = datetime.datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.astimezone()


def permission_moved_on(status, item):
    """세션이 running 이고 이 권한 거부보다 뒤에 일을 계속한 흔적(updated_at 이나 last_activity_at)이 있으면 참.

    이미 도는 옛 실행기는 거부 기록을 스스로 빼지 않으므로 보는 쪽(웹, orch ls/show/wait)에서 거른다."""
    if (status or {}).get("state") != "running" or (item or {}).get("kind") != "permission":
        return False
    t = _ts(item.get("ts"))
    if t is None:
        return False
    later = [x for x in (_ts(status.get("updated_at")), _ts(status.get("last_activity_at"))) if x is not None]
    return any((x - t).total_seconds() > PERMISSION_SETTLE_S for x in later)


def human_pending(status):
    """사람이 볼 차례에 올릴 needs_human 항목(풀린 것과 거부 뒤 이어 간 것을 뺌)."""
    status = status or {}
    return [it for it in status.get("needs_human") or []
            if isinstance(it, dict) and not it.get("resolved_at") and not permission_moved_on(status, it)]


def human_load(state_dir=None):
    out = []
    try:
        with open(_human_path(state_dir), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def human_sync(server, run_id, status, state_dir=None):
    """status.needs_human 가운데 아직 적지 않은 것을 human.jsonl 에 덧붙인다. 덧붙인 수를 돌려준다.

    state_dir 를 주면 그 폴더의 human.jsonl 을 쓴다(웹 수집기용)."""
    items = [it for it in ((status or {}).get("needs_human") or []) if isinstance(it, dict)]
    if not items:
        return 0
    os.makedirs(state_dir or config.state_dir(), exist_ok=True)
    with _Locked("human", state_dir):
        have = {human_key(h.get("server"), h.get("run_id"), h) for h in human_load(state_dir)}
        new = []
        for it in items:
            key = human_key(server, run_id, it)
            if key not in have:
                have.add(key)
                new.append({"ts": it.get("ts"), "server": server, "run_id": run_id,
                            "kind": it.get("kind"), "text": it.get("text"), "resolved_at": None})
        if new:
            with open(_human_path(state_dir), "a", encoding="utf-8") as f:
                for n in new:
                    f.write(json.dumps(n, ensure_ascii=False) + "\n")
        return len(new)


def human_resolve(server, run_id):
    with _Locked("human"):
        rows = human_load()
        changed = False
        for r in rows:
            if r.get("server") == server and r.get("run_id") == run_id and not r.get("resolved_at"):
                r["resolved_at"] = config.now()
                changed = True
        if changed:
            tmp = _human_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            os.replace(tmp, _human_path())


# ---------------------------------------------------------------- 보관본

def archive_path(run_id):
    return os.path.join(config.archive_dir(), run_id)


def archived_ids():
    try:
        return sorted(n for n in os.listdir(config.archive_dir())
                      if os.path.exists(os.path.join(config.archive_dir(), n, "meta.json")))
    except OSError:
        return []
