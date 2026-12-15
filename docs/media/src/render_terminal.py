"""terminal_demo.py 의 기록을 터미널 모양 GIF 와 mp4 로 그린다.

    uv run --no-project --with pillow --with imageio-ffmpeg --with numpy \\
        python docs/media/src/render_terminal.py <기록 json> [글꼴 경로]
"""
import json
import os
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

W, H = 980, 600
PAD, TOP = 22, 46
SIZE = 15
LH = 22
BG = (22, 26, 33)
BAR = (35, 40, 49)
FG = (214, 221, 230)
DIM = (128, 139, 153)
PROMPT = (86, 182, 194)
CMD = (240, 244, 248)
HOT = (240, 180, 90)
OK = (120, 200, 140)
FONTS = ["/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
         "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf"]


def load_font(path=None):
    for p in ([path] if path else []) + FONTS:
        if p and os.path.exists(p):
            # NotoSansCJK.ttc 안의 Mono KR 은 index 를 찾아 고른다
            for i in range(12):
                try:
                    f = ImageFont.truetype(p, SIZE, index=i)
                except OSError:
                    break
                if "Mono" in " ".join(f.getname()) and "KR" in " ".join(f.getname()):
                    return f
            return ImageFont.truetype(p, SIZE)
    return ImageFont.load_default()


def trim(cmd, out):
    """orch show 는 최근 활동만 보여 준다(나머지는 … 로 줄임)."""
    if cmd.startswith("orch show"):
        lines = out.splitlines()
        try:
            a = lines.index("최근 활동")
        except ValueError:
            return out
        b = next((i for i in range(a, len(lines)) if lines[i].startswith("결과 보고서")), len(lines))
        return "\n".join(["…"] + lines[a:b]).rstrip()
    if cmd.startswith("orch wait"):
        return out.split("\n\n---")[0]
    return out


def color_of(line):
    if "턴 도중" in line:
        return HOT
    if "완료" in line or "보관 후 지움" in line:
        return OK
    if line.startswith(("서버 ", "세션 ", "…", "최근 활동")):
        return DIM
    return FG


def draw(lines, font, cursor=False):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, 34), fill=BAR)
    for i, c in enumerate(((237, 106, 94), (245, 191, 79), (98, 197, 84))):
        d.ellipse((16 + i * 20, 11, 28 + i * 20, 23), fill=c)
    d.text((W // 2, 17), "지휘 세션의 터미널 (가짜 실행기로 돌린 실제 orch 출력)", font=font, fill=DIM, anchor="mm")
    rows = (H - TOP - 12) // LH
    view = lines[-rows:]
    y = TOP
    for kind, text in view:
        if kind == "cmd":
            d.text((PAD, y), "$", font=font, fill=PROMPT)
            d.text((PAD + 18, y), text, font=font, fill=CMD)
        else:
            d.text((PAD, y), text, font=font, fill=color_of(text))
        y += LH
    if cursor:
        k, t = view[-1] if view else ("cmd", "")
        x = PAD + 18 + int(d.textlength(t, font=font)) + 2 if k == "cmd" else PAD
        d.rectangle((x, y - LH + 4, x + 8, y - 4), fill=CMD)
    return im


def build(log, font):
    frames = []   # (image, ms)
    lines = []
    for step in log:
        cmd = step["cmd"]
        lines.append(("cmd", ""))
        n = len(cmd)
        chunk = max(1, n // 14)
        for i in range(0, n + 1, chunk):
            lines[-1] = ("cmd", cmd[:i])
            frames.append((draw(lines, font, cursor=True), 45))
        lines[-1] = ("cmd", cmd)
        frames.append((draw(lines, font, cursor=True), 350))
        out = trim(cmd, step["out"])
        for l in out.splitlines():
            lines.append(("out", l))
        lines.append(("out", ""))
        frames.append((draw(lines, font), int(step.get("pause", 1.2) * 1000)))
    frames[-1] = (frames[-1][0], 3500)
    return frames


def main(path, font_path=None):
    font = load_font(font_path)
    with open(path, encoding="utf-8") as f:
        log = json.load(f)
    frames = build(log, font)
    # GIF: 반 크기 아님(글자가 작아짐). 색 수를 줄여 크기를 맞춘다
    pal = [im.quantize(colors=32, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for im, _ in frames]
    gif = os.path.join(OUT, "terminal-demo.gif")
    pal[0].save(gif, save_all=True, append_images=pal[1:], duration=[ms for _, ms in frames], loop=0, optimize=True)
    print(gif, os.path.getsize(gif), len(frames), "frames")
    from capture import write_mp4
    write_mp4([im for im, _ in frames], [ms for _, ms in frames], os.path.join(OUT, "terminal-demo.mp4"), fps=20)
    draw_last = frames[-1][0]
    draw_last.save(os.path.join(OUT, "terminal-demo-last.png"))


if __name__ == "__main__":
    main(*sys.argv[1:])
