"""세션 간 메시지 중계와 작성·검토 왕복(지휘 서버에서 돈다).

한 번 돌 때(relay_once):
  1. 서버마다 `orch-agent outbox` 로 세션 상태와 아직 가져가지 않은 outbox 메시지를 받는다.
  2. outbox 메시지를 받는 세션의 서버에 `orch-run deliver` 로 넣는다. 받는 세션이 없거나 보관됐거나
     멈췄으면 보낸 세션에게 알림을 넣는다. 한 쌍 한도와 깨우기 한도를 넘으면 전달하지 않고
     두 세션에 needs_human(blocked)을 남긴다. 처리한 outbox 파일에는 `orch-run outbox-ack` 로 relay 를 적는다.
  3. 열린 왕복(state/loops.json)을 한 걸음씩 민다.
모든 메시지는 state/messages.jsonl 에 한 줄씩 남는다.

두 번 전달하지 않기: 모든 전달에 메시지 id 를 붙이고 원격 `orch-run deliver` 는 이미 넣은 id 면 다시 넣지
않는다(dup). 그래서 전달 뒤 기록 전에 중계가 죽거나, 원격에는 넣었는데 ssh 가 끊겨 오류로 보여도 다음
회차에 같은 id 로 다시 부르면 그대로 이어진다. 보낸 쪽 msg 줄(`msg-event`)도 같은 id 면 다시 쓰지 않는다.
왕복이 한 걸음 나아갔는지는 시각이 아니라 "전달한 inbox 파일을 그 세션의 실행기가 처리했고(runner.json 의
inbox_done) 지금 쉬고 있는가"로 본다(같은 초에 두 턴이 끝나도 구별된다). 웹 수집기(web/server.py)가 몇 초마다 부르고,
`orch relay` 로 손으로도 부를 수 있다. 같은 때 둘이 돌지 않게 state/relay.lock 을 잡는다.
"""
import fcntl
import json
import os
import threading

from . import config, messages as M, store
from .transport import RemoteError, server, servers

END_STATES = ("waiting", "done", "failed", "stopped")


class _TryLock:
    def __init__(self):
        self.path = os.path.join(config.state_dir(), "relay.lock")
        self.fd = None

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self.fd)
            self.fd = None
        return self.fd is not None

    def __exit__(self, *a):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)


def collect(keys=None):
    """{서버 키: {"ok": bool, "runs": {...}, "pending": [...], "error": ...}}. keys 를 주면 그 서버만."""
    res = {}

    def one(s):
        try:
            d = s.tool_json("orch-agent", ["outbox"], timeout=20)
            res[s.key] = {"ok": True, "runs": d.get("runs") or {}, "pending": d.get("pending") or []}
        except RemoteError as e:
            res[s.key] = {"ok": False, "runs": {}, "pending": [], "error": e.msg}

    ths = [threading.Thread(target=one, args=(s,)) for s in servers() if keys is None or s.key in keys]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    return res


class Relay:
    def __init__(self, view, log=None):
        self.view = view
        self.log = log or (lambda m: None)
        self.where = {}
        self.runs = {}
        for k, v in view.items():
            for rid, info in (v.get("runs") or {}).items():
                self.where[rid] = k
                self.runs[rid] = info
        self.limits = config.messaging()
        self.rows = M.load()
        self.done = []   # 이번에 처리한 것 요약

    # --- 도구 --------------------------------------------------------
    def record(self, **entry):
        """messages.jsonl 에 한 줄. 같은 id 가 이미 있으면 다시 쓰지 않는다."""
        if entry.get("id") and any(r.get("id") == entry["id"] for r in self.rows):
            return None
        e = M.append(entry)
        self.rows.append(e)
        return e

    def deliver(self, to, sender, sender_server, kind, text, body, allow_wake=True, msg_id=None):
        srv = server(self.where[to])
        payload = {"from": sender, "from_server": sender_server, "kind": kind, "text": text,
                   "body": body, "allow_wake": allow_wake, "msg_id": msg_id}
        return srv.tool_json("orch-run", ["deliver", to], data=json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def msg_event(self, rid, direction, peer, text, msg_id=None):
        if rid not in self.where:
            return
        try:
            server(self.where[rid]).tool_json("orch-run", ["msg-event", rid], data=json.dumps(
                {"dir": direction, "peer": peer, "text": text, "msg_id": msg_id}, ensure_ascii=False).encode("utf-8"))
        except RemoteError as e:
            self.log("msg-event %s 실패: %s" % (rid, e))

    def human(self, rid, text):
        key = self.where.get(rid)
        if not key:
            return
        try:
            server(key).tool_json("orch-run", ["human", rid], data=json.dumps(
                {"kind": "blocked", "text": text}, ensure_ascii=False).encode("utf-8"))
        except RemoteError as e:
            self.log("human %s 실패: %s" % (rid, e))

    def ack(self, key, rid, fname, state, detail=""):
        try:
            server(key).tool_json("orch-run", ["outbox-ack", rid, fname], data=json.dumps(
                {"at": config.now(), "state": state, "detail": detail}, ensure_ascii=False).encode("utf-8"))
        except RemoteError as e:
            self.log("outbox-ack %s/%s 실패: %s" % (rid, fname, e))

    def archived(self, rid):
        ent = store.index_get(rid) or {}
        return bool(ent.get("archived_at")) or rid in store.archived_ids()

    # --- outbox -----------------------------------------------------
    def notify_sender(self, sender, text, about):
        """보낸 세션에게 하네스 알림을 넣는다(전달 못 함 등). about 은 원래 메시지 id. 같은 알림은 한 번만.
        넣었으면 기록할 줄(dict)을, 못 넣었으면 None 을 돌려준다(기록은 부른 쪽이 원래 메시지 뒤에 한다)."""
        nid = "notice/" + about
        if sender not in self.where or any(r.get("id") == nid for r in self.rows):
            return None
        allow = M.wake_count(self.rows, sender) < self.limits["wake_max"]
        try:
            res = self.deliver(sender, M.ORCH, None, "notice", text, M.notice_header() + text, allow_wake=allow,
                               msg_id=nid)
        except RemoteError as e:
            self.log("알림 %s 실패: %s" % (sender, e))
            return None
        return dict(id=nid, **{"from": M.ORCH}, from_server=None, to=sender,
                    to_server=self.where.get(sender), kind="notice", text=text,
                    state="delivered" if res.get("ok") else "blocked", woke=bool(res.get("woke")),
                    queued=bool(res.get("queued")), midturn=bool(res.get("midturn")), detail="" if res.get("ok") else res.get("reason", ""))

    def block(self, sender, to, why, human_text):
        self.human(sender, human_text)
        self.human(to, human_text)
        return "blocked", why

    def handle_outbox(self, key, item):
        rid, fname, msg = item.get("run_id"), item.get("file"), item.get("msg") or {}
        mid = "%s/%s" % (rid, fname[:-5])
        to = str(msg.get("to") or "")
        text = str(msg.get("text") or "")
        old = [r for r in self.rows if r.get("id") == mid]
        if old:  # 지난번에 처리하고 표시만 못 한 것
            if old[-1].get("state") == "rejected":
                n = self.notify_sender(rid, self.reject_text(to, fname, old[-1].get("detail"), text), mid)
                if n:
                    self.record(**n)
            self.ack(key, rid, fname, old[-1].get("state") or "delivered", "이미 처리됨")
            return
        kind = msg.get("kind") if msg.get("kind") in M.PEER_KINDS else "msg"
        entry = {"id": mid, "ts": msg.get("ts") or config.now(), "from": rid, "from_server": key,
                 "to": to, "to_server": self.where.get(to), "kind": kind, "text": text,
                 "woke": False, "queued": False, "midturn": False, "detail": ""}
        state, detail = None, ""
        if to not in self.where:
            ent = store.index_get(to) or {}
            if self.archived(to):
                state, detail = "rejected", "보관된 세션"
            elif ent.get("server") and not (self.view.get(ent["server"]) or {}).get("ok"):
                self.log("%s: 받는 세션의 서버 %s 에 닿지 않아 다음에 다시" % (mid, ent["server"]))
                return
            else:
                state, detail = "rejected", "없는 세션"
        if state is None:
            pair_max = int(self.limits["pair_max_rounds"])
            if M.pair_count(self.rows, rid, to) >= 2 * pair_max:
                state, detail = self.block(rid, to, "한 쌍 한도", "%s 와 %s 사이 메시지가 한도(왕복 %d번)를 넘어 전달을 멈춤" % (
                    rid, to, pair_max))
        if state is None:
            allow = M.wake_count(self.rows, to) < self.limits["wake_max"]
            try:
                res = self.deliver(to, rid, key, kind, text, M.peer_header(rid, key, kind) + text, allow_wake=allow,
                                   msg_id=mid)
            except RemoteError as e:
                if e.code == 2:
                    state, detail = "rejected", "없는 세션"
                else:
                    self.log("%s: 전달 실패, 다음에 다시: %s" % (mid, e))
                    return
            else:
                if res.get("ok"):
                    state = "delivered"
                    entry.update(woke=bool(res.get("woke")), queued=bool(res.get("queued")), midturn=bool(res.get("midturn")))
                elif res.get("reason") == "wake_limit":
                    state, detail = self.block(rid, to, "깨우기 한도", "%s 가 깨워진 횟수가 한도(%d번)에 닿아 %s 의 메시지를 전달하지 않음" % (
                        to, self.limits["wake_max"], rid))
                elif res.get("reason") == "stopped":
                    state, detail = "rejected", "멈춘 세션"
                else:
                    state, detail = "rejected", res.get("reason") or "알 수 없음"
        entry.update(state=state, detail=detail)
        notice = None
        if state == "rejected":  # 알림을 먼저 넣는다(둘 다 같은 id 로 다시 해도 한 번만 들어간다)
            notice = self.notify_sender(rid, self.reject_text(to, fname, detail, text), mid)
        self.record(**entry)
        if notice:
            self.record(**notice)
        self.ack(key, rid, fname, state, detail)
        self.done.append("%s -> %s: %s%s" % (rid, to, state, " (%s)" % detail if detail else ""))

    @staticmethod
    def reject_text(to, fname, detail, text):
        return "%s 에게 보낸 메시지(outbox/%s)를 전달하지 못함: %s. 첫 줄: %s" % (
            to, fname, detail, M.first_line(text, 120))

    # --- 왕복 ---------------------------------------------------------
    def detail(self, rid):
        return server(self.where[rid]).tool_json("orch-agent", ["run", rid], timeout=30)

    def stop_loop(self, lp, why):
        text = "검토 왕복 %d번에도 통과하지 못함(작성 %s, 검토 %s)" % (lp["round"], lp["writer"], lp["reviewer"]) \
            if why == "rounds" else why
        lp.update(state="stopped", note=text)
        self.human(lp["writer"], text)
        self.human(lp["reviewer"], text)
        self.done.append("왕복 %s: 멈춤(%s)" % (lp["reviewer"], text))

    @staticmethod
    def turn_done(info, await_inbox):
        """그 세션이 쉬고 있고, await_inbox(전달한 inbox 파일)가 있으면 실행기가 그것을 처리한 뒤인지."""
        if info.get("alive") or info.get("state") not in END_STATES:
            return False
        return await_inbox is None or await_inbox in (info.get("inbox_done") or [])

    def loop_deliver(self, lp, to, sender, text, body, msg_id, what):
        """왕복 자동 전달. (전달한 inbox 이름 또는 None). 실패해 왕복을 멈췄으면 False."""
        allow = M.wake_count(self.rows, to) < self.limits["wake_max"]
        try:
            res = self.deliver(to, sender, self.where[sender], "review_loop", text, body, allow_wake=allow,
                               msg_id=msg_id)
        except RemoteError as e:
            self.log("왕복 %s: %s 전달 실패, 다음에 다시: %s" % (lp["reviewer"], what, e))
            return None
        if not res.get("ok"):
            why = {"wake_limit": "깨우기 한도(%d번)에 닿음" % self.limits["wake_max"],
                   "stopped": "멈춘 세션"}.get(res.get("reason"), res.get("reason"))
            self.stop_loop(lp, "%s 에 %s 을 전달하지 못해 왕복을 멈춤(%s)" % (to, what, why))
            return False
        self.msg_event(sender, "out", to, text, msg_id=msg_id)
        self.record(id=msg_id, **{"from": sender}, from_server=self.where[sender], to=to,
                    to_server=self.where[to], kind="review_loop", text=text, state="delivered",
                    woke=bool(res.get("woke")), queued=bool(res.get("queued")), midturn=bool(res.get("midturn")), detail=what)
        return res.get("inbox")

    def step_loop(self, lp):
        w, rv = lp["writer"], lp["reviewer"]
        if w not in self.where or rv not in self.where:
            gone = [x for x in (w, rv) if x not in self.where and self.archived(x)]
            if gone:
                lp.update(state="stopped", note="%s 가 보관되어 왕복을 멈춤" % ", ".join(gone))
            return
        wi, ri = self.runs[w], self.runs[rv]
        if lp["phase"] == "reviewing":
            if not self.turn_done(ri, lp.get("await_review")):
                return
            result = self.detail(rv).get("result") or ""
            v = M.verdict_of(result)
            if v == "통과":
                lp.update(state="passed", note="왕복 %d번째에 통과" % lp["round"])
                self.done.append("왕복 %s: 통과(%d번째)" % (rv, lp["round"]))
                return
            if v != "반려":
                self.stop_loop(lp, "검토 세션 %s 이 판정(통과/반려)을 내지 않아 왕복을 멈춤" % rv)
                return
            if lp["round"] >= lp["max_rounds"]:
                self.stop_loop(lp, "rounds")
                return
            text = result if len(result) <= 20000 else result[:20000] + "\n...(자름)"
            body = M.loop_header_to_writer(rv, lp["round"], lp["max_rounds"]) + text
            got = self.loop_deliver(lp, w, rv, text, body, "loop/%s/%d/r" % (rv, lp["round"]), "반려 근거")
            if not got:
                return
            lp.update(phase="fixing", await_writer=got)
            self.done.append("왕복 %s: 반려 근거를 %s 에게(%d번째)" % (rv, w, lp["round"]))
            return
        if lp["phase"] == "fixing":
            if not self.turn_done(wi, lp.get("await_writer")):
                return
            d = self.detail(w)
            try:
                diff = server(self.where[w]).tool_json("orch-run", ["diff", w], timeout=60)
            except RemoteError:
                diff = {}
            result = (d.get("result") or "(결과 보고서 없음)").rstrip()
            dtext = (diff.get("text") or "").rstrip()
            if len(dtext) > 30000:
                dtext = dtext[:30000] + "\n...(자름)"
            text = "작성 세션이 고쳤다고 답함(상태 %s).\n\n## 작성 세션의 결과 보고서\n\n%s\n\n## 바뀐 내용\n\n```\n%s\n```\n" % (
                wi.get("state"), result[:20000], dtext)
            nxt = lp["round"] + 1
            body = M.loop_header_to_reviewer(w, nxt, lp["max_rounds"]) + text
            got = self.loop_deliver(lp, rv, w, text, body, "loop/%s/%d/w" % (rv, lp["round"]), "고친 답")
            if not got:
                return
            lp.update(phase="reviewing", round=nxt, await_review=got)
            self.done.append("왕복 %s: 고친 답을 검토에게(%d번째)" % (rv, nxt))

    def run_loops(self):
        loops = M.loops_load()
        open_ids = [k for k, v in loops.items() if isinstance(v, dict) and v.get("state") == "open"]
        for rv in open_ids:
            def fn(data, rv=rv):
                lp = data.get(rv)
                if not lp or lp.get("state") != "open":
                    return
                try:
                    self.step_loop(lp)
                except RemoteError as e:
                    self.log("왕복 %s: %s" % (rv, e))
                lp["updated_at"] = config.now()
            M.loops_update(fn)


def beat_path():
    return os.path.join(config.state_dir(), "relay_beat.json")


def beat():
    """늘 도는 중계(웹 서버, `orch relay`)가 한 바퀴마다 남기는 표시. `orch wait` 가 중계가 살아 있는지 본다.
    손으로 한 번 부르는 `orch relay --once` 는 남기지 않는다."""
    try:
        config.write_json(beat_path(), {"at": config.now(), "pid": os.getpid()})
    except OSError:
        pass


def beat_age():
    """마지막 표시가 몇 초 전인지. 없으면 None."""
    d = config.read_json(beat_path(), {}) or {}
    t = config.parse_ts(d.get("at"))
    if not t:
        return None
    return (config.parse_ts(config.now()) - t).total_seconds()


def relay_once(log=None):
    """한 번 돈다. 다른 중계가 돌고 있으면 아무것도 하지 않고 None."""
    with _TryLock() as got:
        if not got:
            return None
        view = collect()
        r = Relay(view, log)
        pending = []
        for key, v in view.items():
            for item in v.get("pending") or []:
                pending.append((str((item.get("msg") or {}).get("ts") or ""), key, item))
        pending.sort(key=lambda x: x[0])
        for _, key, item in pending:
            try:
                r.handle_outbox(key, item)
            except RemoteError as e:
                r.log("outbox %s: %s" % (item.get("run_id"), e))
        r.run_loops()
        return {"handled": r.done, "servers": {k: v.get("ok") for k, v in view.items()}}
