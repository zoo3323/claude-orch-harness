"""경로와 서버 목록.

환경 변수로 바꿀 수 있는 것(시험용):
  ORCH_DIR         저장소 위치(기본: 이 파일의 위 폴더). ORCH_REPO 도 같은 뜻으로 받는다
  ORCH_CONFIG      서버 목록 파일(기본: <저장소>/config/servers.json)
  ORCH_STATE_DIR   지휘 서버 상태 폴더(기본: <저장소>/state)
  ORCH_ARCHIVE_DIR 보관 폴더(기본: <저장소>/archive)
  ORCH_HOME        로컬 서버의 ~/.orch 위치
  ORCH_SSH         ssh 실행 파일(기본: ssh)
  ORCH_MSG_CONFIG  세션 간 메시지 한도 파일(기본: <저장소>/config/messaging.json)
  ORCH_AGENT_CONFIG 실행기와 모델 기본값 파일(기본: <저장소>/config/agent.json)
"""
import datetime
import json
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def repo():
    return os.environ.get("ORCH_REPO") or os.environ.get("ORCH_DIR") or REPO


def config_path():
    return os.environ.get("ORCH_CONFIG") or os.path.join(repo(), "config", "servers.json")


def state_dir():
    d = os.environ.get("ORCH_STATE_DIR") or os.path.join(repo(), "state")
    os.makedirs(d, exist_ok=True)
    return d


def archive_dir():
    d = os.environ.get("ORCH_ARCHIVE_DIR") or os.path.join(repo(), "archive")
    os.makedirs(d, exist_ok=True)
    return d


def local_home():
    return os.path.abspath(os.path.expanduser(os.environ.get("ORCH_HOME") or "~/.orch"))


class ConfigMissing(Exception):
    pass


def load_servers():
    path = config_path()
    if not os.path.exists(path):
        raise ConfigMissing("서버 목록 %s 이 없습니다. config/servers.example.json 을 복사해 자기 서버로 고치세요: "
                            "cp config/servers.example.json config/servers.json" % path)
    with open(path, encoding="utf-8") as f:
        return json.load(f)["servers"]


def server_keys():
    return [s["key"] for s in load_servers()]


def get_server(key):
    for s in load_servers():
        if s["key"] == key:
            return s
    raise KeyError(key)


MSG_DEFAULTS = {"pair_max_rounds": 6, "wake_max": 10, "review_rounds": 3, "relay_interval": 3}
AGENT_DEFAULTS = {
    "agent": "agy",
    "agy_model": "gemini-4-carbon-medium",
    "claude_model": "opus",
    "claude_effort": "medium",
}


def agent_defaults():
    """기본 실행기(agy|claude)와 기본 모델. 파일에 없거나 잘못된 값은 기본값."""
    path = os.environ.get("ORCH_AGENT_CONFIG") or os.path.join(repo(), "config", "agent.json")
    d = dict(AGENT_DEFAULTS)
    got = read_json(path, {}) or {}
    if isinstance(got, dict):
        if got.get("agent") in ("agy", "claude"):
            d["agent"] = got["agent"]
        for k in ("agy_model", "claude_model", "claude_effort"):
            v = got.get(k)
            if isinstance(v, str) and v.strip():
                d[k] = v.strip()
    return d


def messaging():
    """세션 간 메시지 한도. 파일에 없는 값은 기본값."""
    path = os.environ.get("ORCH_MSG_CONFIG") or os.path.join(repo(), "config", "messaging.json")
    d = dict(MSG_DEFAULTS)
    got = read_json(path, {}) or {}
    for k in MSG_DEFAULTS:
        v = got.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            d[k] = v
    return d


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def parse_ts(s):
    try:
        return datetime.datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    tmp = "%s.tmp.%d" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
