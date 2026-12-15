"""대표 그림 hero-light.svg, hero-dark.svg 를 만든다: python3 docs/media/src/make_hero.py"""
import os

OUT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT = "Pretendard, 'Apple SD Gothic Neo', 'Noto Sans KR', 'Noto Sans CJK KR', 'Malgun Gothic', system-ui, sans-serif"
MONO = "ui-monospace, 'SF Mono', Menlo, Consolas, 'Noto Sans Mono CJK KR', monospace"

THEMES = {
    "light": dict(bg="#f6f8fb", card="#ffffff", line="#d5dce5", ink="#1f2a37", ink2="#566273", ink3="#7b8797",
                  run="#2f86c0", ok="#3f9f64", hot="#d14343", fail="#d08a2c", msg="#2c67b3", loop="#7c4dbf",
                  hub="#1f2a37", hubink="#ffffff", soft="#eef3f8"),
    "dark": dict(bg="#0d1117", card="#151b23", line="#2a3440", ink="#e6edf3", ink2="#a9b4c0", ink3="#7d8896",
                 run="#38bdf8", ok="#22c55e", hot="#ef4444", fail="#f59e0b", msg="#3b82f6", loop="#a855f7",
                 hub="#e6edf3", hubink="#0d1117", soft="#1b2430"),
}

STAGES = ["조사", "구현", "테스트", "검증", "검토", "수용"]


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=14, fill="#000", weight=400, anchor="start", mono=False):
    fam = MONO if mono else FONT
    return ('<text x="%s" y="%s" font-family="%s" font-size="%s" font-weight="%s" fill="%s" text-anchor="%s">%s</text>'
            % (x, y, fam.replace('"', "'"), size, weight, fill, anchor, esc(s)))


def stage_dots(t, x, y, cur, color, w=200):
    gap = w / (len(STAGES) - 1)
    out = ['<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="2"/>' % (x, y, x + w, y, t["line"])]
    out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="2.5"/>' % (x, y, x + gap * cur, y, t["ink3"]))
    for i in range(len(STAGES)):
        cx = x + gap * i
        if i < cur:
            out.append('<circle cx="%s" cy="%s" r="4" fill="%s"/>' % (cx, y, t["ink3"]))
        elif i == cur:
            out.append('<circle cx="%s" cy="%s" r="9" fill="%s" opacity="0.18"/>' % (cx, y, color))
            out.append('<circle cx="%s" cy="%s" r="6" fill="%s"/>' % (cx, y, color))
        else:
            out.append('<circle cx="%s" cy="%s" r="4" fill="%s" stroke="%s" stroke-width="1.5"/>' % (cx, y, t["card"], t["line"]))
    return "".join(out)


def session(t, x, y, rid, desc, state, cur):
    color = {"run": t["run"], "ok": t["ok"], "hot": t["hot"], "fail": t["fail"]}[state]
    label = {"run": "도는 중", "ok": "수용", "hot": "사람 확인", "fail": "실패"}[state]
    o = []
    if state == "hot":
        o.append('<rect x="%s" y="%s" width="292" height="66" rx="10" fill="%s" opacity="0.10"/>' % (x - 10, y - 18, t["hot"]))
        o.append('<rect x="%s" y="%s" width="292" height="66" rx="10" fill="none" stroke="%s" stroke-opacity="0.55"/>' % (x - 10, y - 18, t["hot"]))
    o.append('<circle cx="%s" cy="%s" r="6" fill="%s"/>' % (x + 4, y - 4, color))
    o.append(text(x + 18, y, rid, 13.5, t["ink"], 700, mono=True))
    o.append(text(x + 272, y, label, 12, color, 600, "end"))
    o.append(text(x + 18, y + 20, desc, 13, t["ink2"]))
    o.append(stage_dots(t, x + 22, y + 36, cur, color, 220))
    return "".join(o)


def hero(name, t):
    W, H = 1200, 640
    o = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img" '
         'aria-label="지휘 세션이 여러 서버에 작업 세션을 띄우고 관제 화면에서 지켜보는 구조">' % (W, H, W, H)]
    o.append('<rect width="%d" height="%d" rx="18" fill="%s"/>' % (W, H, t["bg"]))
    # 지휘 세션
    o.append('<rect x="36" y="190" width="250" height="236" rx="14" fill="%s" stroke="%s"/>' % (t["card"], t["line"]))
    o.append('<circle cx="76" cy="236" r="20" fill="%s"/>' % t["hub"])
    o.append(text(76, 242, "지휘", 12.5, t["hubink"], 700, "middle"))
    o.append(text(108, 232, "지휘 세션", 18, t["ink"], 700))
    o.append(text(108, 252, "claude + CLAUDE.md", 12.5, t["ink3"], 400, mono=True))
    cmds = [("orch spawn", "작업 세션 띄우기"), ("orch send", "일하는 중에도 지시"), ("orch review", "처음 보는 검토"),
            ("orch rm", "보관하고 지우기")]
    for i, (c, d) in enumerate(cmds):
        yy = 292 + i * 32
        o.append('<rect x="56" y="%d" width="210" height="25" rx="6" fill="%s"/>' % (yy - 17, t["soft"]))
        o.append(text(66, yy, c, 12.5, t["ink"], 600, mono=True))
        o.append(text(258, yy, d, 11.5, t["ink2"], 400, "end"))
    # 서버
    servers = [
        ("gpu-a", "로컬", [("api-cache", "날씨 API 에 캐시 붙이기", "run", 1),
                           ("review-api-cache", "api-cache 결과 검토", "ok", 5)]),
        ("gpu-b", "ssh", [("ui-forecast", "예보 화면을 좁은 창에 맞추기", "run", 2),
                         ("train-small", "작은 모델 다시 학습하기", "fail", 2)]),
        ("gpu-c", "ssh", [("docs-deploy", "문서 사이트 배포 준비", "hot", 3)]),
    ]
    sx, sw = 360, 330
    ys = [24, 222, 420]
    hs = [184, 184, 120]
    for (key, how, runs), y, h in zip(servers, ys, hs):
        o.append('<path d="M286 308 C 320 308, 320 %d, %d %d" fill="none" stroke="%s" stroke-width="2"/>'
                 % (y + 26, sx, y + 26, t["ink3"]))
        o.append('<rect x="%d" y="%d" width="%d" height="%d" rx="14" fill="%s" stroke="%s"/>' % (sx, y, sw, h, t["card"], t["line"]))
        o.append('<rect x="%d" y="%d" width="12" height="12" rx="3" fill="%s"/>' % (sx + 18, y + 18, t["ink3"]))
        o.append(text(sx + 38, y + 30, key, 17, t["ink"], 700))
        o.append(text(sx + 100, y + 30, how, 12, t["ink3"]))
        o.append(text(sx + sw - 16, y + 30, "~/.orch/bin/orch-run", 11.5, t["ink3"], 400, "end", mono=True))
        for i, (rid, desc, st, cur) in enumerate(runs):
            o.append(session(t, sx + 22, y + 66 + i * 64, rid, desc, st, cur))
    # 주고받기 선(api-cache <-> ui-forecast)
    o.append('<path d="M%d 86 C %d 86, %d 284, %d 284" fill="none" stroke="%s" stroke-width="2" stroke-dasharray="5 4"/>'
             % (sx + sw - 8, sx + sw + 26, sx + sw + 26, sx + sw - 8, t["msg"]))
    o.append(text(sx + sw + 32, 190, "orch-msg", 11.5, t["msg"], 600, mono=True))
    # 관제 화면
    bx, by = 790, 140
    o.append('<path d="M%d 360 L %d 360" stroke="%s" stroke-width="2" marker-end="url(#a)"/>' % (sx + sw + 14, bx - 6, t["ink3"]))
    o.append('<defs><marker id="a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
             '<path d="M0 0 L10 5 L0 10 z" fill="%s"/></marker></defs>' % t["ink3"])
    o.append(text((sx + sw + 14 + bx) / 2, 382, "3초마다", 11.5, t["ink3"], 400, "middle"))
    o.append(text((sx + sw + 14 + bx) / 2, 398, "수집", 11.5, t["ink3"], 400, "middle"))
    o.append('<rect x="%d" y="%d" width="370" height="350" rx="14" fill="%s" stroke="%s"/>' % (bx, by, t["card"], t["line"]))
    o.append('<rect x="%d" y="%d" width="370" height="34" rx="14" fill="%s"/>' % (bx, by, t["soft"]))
    o.append('<rect x="%d" y="%d" width="370" height="14" fill="%s"/>' % (bx, by + 20, t["soft"]))
    for i, c in enumerate(("#ed6a5e", "#f5bf4f", "#62c554")):
        o.append('<circle cx="%d" cy="%d" r="5" fill="%s"/>' % (bx + 20 + i * 16, by + 17, c))
    o.append(text(bx + 200, by + 22, "127.0.0.1:8070  관제", 12, t["ink2"], 500, "middle", mono=True))
    # 사람이 볼 차례 띠
    o.append('<rect x="%d" y="%d" width="338" height="54" rx="8" fill="%s" opacity="0.12"/>' % (bx + 16, by + 50, t["hot"]))
    o.append('<rect x="%d" y="%d" width="4" height="54" fill="%s"/>' % (bx + 16, by + 50, t["hot"]))
    o.append(text(bx + 32, by + 72, "사람이 볼 차례 1", 14, t["hot"], 700))
    o.append(text(bx + 32, by + 92, "docs-deploy: 어느 주소에 올릴지 알려 주세요", 12.5, t["ink2"]))
    # 작은 나무
    tx, ty = bx + 30, by + 140
    o.append('<circle cx="%d" cy="%d" r="9" fill="%s"/>' % (tx, ty, t["run"]))
    o.append(text(tx + 18, ty + 5, "지휘 세션 · 일하는 중", 13, t["ink"], 600))
    o.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="1.5"/>' % (tx, ty + 9, tx, ty + 180, t["line"]))
    rows = [("gpu-a", None), ("api-cache", "run"), ("gpu-b", None), ("ui-forecast", "run"), ("train-small", "fail"),
            ("gpu-c", None), ("docs-deploy", "hot")]
    y = ty + 34
    for label, st in rows:
        if st is None:
            o.append('<rect x="%d" y="%d" width="10" height="10" rx="2" fill="%s"/>' % (tx + 14, y - 9, t["ink3"]))
            o.append(text(tx + 32, y, label, 13, t["ink"], 700))
        else:
            col = {"run": t["run"], "fail": t["fail"], "hot": t["hot"]}[st]
            o.append('<circle cx="%d" cy="%d" r="5" fill="%s"/>' % (tx + 46, y - 4, col))
            o.append(text(tx + 58, y, label, 12.5, t["ink2"], 500, mono=True))
            o.append(stage_dots(t, tx + 170, y - 4, {"api-cache": 1, "ui-forecast": 2, "train-small": 2, "docs-deploy": 3}[label],
                                col, 120))
        y += 24
    o.append(text(bx + 185, by + 336, "상태는 색으로, 단계는 점으로", 12, t["ink3"], 400, "middle"))
    # 아래 범례
    lx, ly = 36, 612
    items = [("run", "도는 중"), ("ok", "끝남·수용"), ("hot", "사람 확인"), ("fail", "실패")]
    for i, (k, lab) in enumerate(items):
        o.append('<circle cx="%d" cy="%d" r="6" fill="%s"/>' % (lx + 6 + i * 118, ly - 4, t[k]))
        o.append(text(lx + 18 + i * 118, ly, lab, 13, t["ink2"]))
    o.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="2" stroke-dasharray="5 4"/>'
             % (lx + 480, ly - 4, lx + 512, ly - 4, t["msg"]))
    o.append(text(lx + 520, ly, "세션끼리 주고받기", 13, t["ink2"]))
    o.append(text(W - 36, ly, "예시 그림 · 이름은 모두 지어낸 것", 12, t["ink3"], 400, "end"))
    o.append("</svg>\n")
    with open(os.path.join(OUT, "hero-%s.svg" % name), "w", encoding="utf-8") as f:
        f.write("".join(o))


if __name__ == "__main__":
    for k, v in THEMES.items():
        hero(k, v)
    print("ok")
