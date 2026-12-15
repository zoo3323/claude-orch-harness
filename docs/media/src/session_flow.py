"""영상 「질문 하나가 세션이 되어 일하고 끝나는 과정」을 만든다.

    uv run --no-project --with playwright --with pillow --with imageio-ffmpeg --with numpy \\
        python docs/media/src/session_flow.py [--chrome 경로] [--fps 15] [--frames 폴더] [--only-shots]

session_flow.html 을 헤드리스 chromium 으로 열고 window.seek(초)로 시간을 옮기며 프레임을 찍는다.
문구는 session_flow_text.json(agy neon 모델이 다듬은 것, 초안은 session_flow_draft.json)에서 읽는다.
결과: docs/media/session-flow.mp4, session-flow.gif, session-flow-poster.png
"""
import argparse
import io
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.dirname(HERE)
W, H = 1280, 720
POSTER_T = 35.2      # 세션끼리 묻고 답하는 장면
# GIF 는 프레임을 줄여 찍는다(초당 GIF_FPS 장)
GIF_FPS = 5
GIF_W = 960


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", default=os.path.expanduser("~/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome"))
    ap.add_argument("--fps", type=int, default=15)
    ap.add_argument("--shots", help="이 폴더에 장면 확인용 프레임을 쓴다(쉼표로 시각 목록: --at)")
    ap.add_argument("--at", default="")
    a = ap.parse_args()

    import imageio_ffmpeg
    import numpy as np
    from PIL import Image
    from playwright.sync_api import sync_playwright

    text = json.load(open(os.path.join(HERE, "session_flow_text.json"), encoding="utf-8"))
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=a.chrome if os.path.exists(a.chrome) else None)
        pg = b.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
        pg.add_init_script("window.TXT = %s;" % json.dumps(text, ensure_ascii=False))
        pg.goto("file://" + os.path.join(HERE, "session_flow.html"))
        pg.wait_for_selector("body[data-ready='1']")
        pg.evaluate("document.fonts.ready")
        end = pg.evaluate("window.END")

        def shot(t):
            pg.evaluate("t => window.seek(t)", t)
            return Image.open(io.BytesIO(pg.screenshot(type="png"))).convert("RGB")

        if a.shots:
            os.makedirs(a.shots, exist_ok=True)
            for t in [float(x) for x in a.at.split(",") if x]:
                shot(t).save(os.path.join(a.shots, "t%05.1f.png" % t))
            b.close()
            return

        mp4 = os.path.join(OUT, "session-flow.mp4")
        wr = imageio_ffmpeg.write_frames(mp4, (W, H), fps=a.fps, codec="libx264", pix_fmt_out="yuv420p",
                                         quality=7, macro_block_size=1, output_params=["-movflags", "+faststart", "-an"])
        wr.send(None)
        gif_frames = []
        n = int(end * a.fps)
        step = a.fps // GIF_FPS
        for i in range(n):
            im = shot(i / a.fps)
            wr.send(np.asarray(im))
            if i % step == 0:
                gif_frames.append(im.resize((GIF_W, GIF_W * H // W), Image.LANCZOS))
        wr.close()
        shot(POSTER_T).save(os.path.join(OUT, "session-flow-poster.png"), optimize=True)
        b.close()

    # 프레임마다 색을 따로 고르면 작은 배지 색(초록, 빨강)이 날아간다. 여러 장면을 이어 붙인 그림에서 한 팔레트를 고른다.
    picks = [gif_frames[min(len(gif_frames) - 1, int(t * GIF_FPS))] for t in (14, 38, 49, 53, 58, 64)]
    keys = ["#3f9a63", "#d14343", "#7c4dbf", "#2c67b3", "#2f86c0", "#c96442", "#e0a03a",
            "#fbe9e9", "#fdf3f3", "#e3f1e8", "#efe7f8", "#a32626", "#8a96a3"]   # 뜻이 있는 색은 팔레트에 꼭 넣는다
    sh = picks[0].height
    sheet = Image.new("RGB", (GIF_W, sh * (len(picks) + 2)), "white")
    for k, f in enumerate(picks):
        sheet.paste(f, (0, k * sh))
    bw = GIF_W // len(keys)
    for k, c in enumerate(keys):
        sheet.paste(Image.new("RGB", (bw, sh * 2), c), (k * bw, len(picks) * sh))
    palimg = sheet.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pal = [f.quantize(palette=palimg, dither=Image.Dither.NONE) for f in gif_frames]
    gif = os.path.join(OUT, "session-flow.gif")
    pal[0].save(gif, save_all=True, append_images=pal[1:], duration=1000 // GIF_FPS, loop=0, optimize=True)
    for f in (mp4, gif, os.path.join(OUT, "session-flow-poster.png")):
        print(f, os.path.getsize(f))


if __name__ == "__main__":
    main()
