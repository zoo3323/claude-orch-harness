"""관제 화면 캡처와 움직이는 그림(웹). 가짜 자료(demo_data.py)로 web/server.py 를 띄워 찍는다.

    uv run --no-project --with playwright --with pillow --with imageio-ffmpeg \\
        python docs/media/src/capture.py [--chrome 경로] [--port 18765] [--only shots|life]

결과는 docs/media/ 에 쓴다. 서버는 임시 폴더와 임시 포트로 띄우고 끝나면 끈다.
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
OUT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import demo_data  # noqa: E402

HIDE = "#mode{display:none!important}"   # '픽스처' 표시는 그림에서 뺀다(README 에 예시 자료라고 적는다)


class Web:
    def __init__(self, folder, port):
        self.p = subprocess.Popen([sys.executable, os.path.join(REPO, "web", "server.py"), "--host", "127.0.0.1",
                                   "--port", str(port), "--fixture", folder, "--interval", "0.5"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.url = "http://127.0.0.1:%d/" % port
        for _ in range(100):
            try:
                urllib.request.urlopen(self.url + "api/state", timeout=1).read()
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("web server did not start")

    def close(self):
        self.p.terminate()
        self.p.wait(5)


def page_shot(browser, url, path, theme, width, height, full=False, click=None):
    ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=2)
    ctx.add_init_script("try{localStorage.setItem('orch-theme','%s')}catch(e){}" % theme)
    pg = ctx.new_page()
    pg.goto(url)
    pg.add_style_tag(content=HIDE)
    pg.wait_for_selector("#tree .run, #tree .srv, #tree", timeout=10000)
    pg.wait_for_timeout(1500)
    if click:
        pg.click(click)
        pg.wait_for_timeout(600)
    pg.screenshot(path=path, full_page=full)
    ctx.close()


def shots(browser, port):
    from PIL import Image
    tmp = tempfile.mkdtemp(prefix="orch-demo-")
    for scene, h in (("overview", 1500), ("messages", 900), ("attention", 900)):
        folder = os.path.join(tmp, scene)
        demo_data.main([folder, scene])
        web = Web(folder, port)
        try:
            for theme in ("light", "dark"):
                path = os.path.join(OUT, "web-%s-%s.png" % (scene, theme))
                page_shot(browser, web.url, path, theme, 760, h)
                im = Image.open(path)
                im.convert("RGB").save(path, optimize=True)
                print(path, im.size, os.path.getsize(path))
        finally:
            web.close()


def life(browser, port):
    """단계별로 자료를 바꿔 찍은 프레임을 GIF 와 mp4 로 잇는다."""
    from PIL import Image
    tmp = tempfile.mkdtemp(prefix="orch-life-")
    frames = []
    folder = os.path.join(tmp, "life")
    for step in range(demo_data.LIFE_STEPS):
        demo_data.scene_life(folder, step)
        web = Web(folder, port)
        try:
            path = os.path.join(tmp, "f%02d.png" % step)
            page_shot(browser, web.url, path, "light", 760, 820)
            frames.append(path)
        finally:
            web.close()
    imgs = [Image.open(p).convert("RGB") for p in frames]
    w0, h0 = imgs[0].size
    small = [im.resize((w0 // 2, h0 // 2), Image.LANCZOS) for im in imgs]
    durs = [1400] * len(small)
    durs[0] = 1600
    durs[-1] = 2600
    pal = [im.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for im in small]
    gif = os.path.join(OUT, "web-lifecycle.gif")
    pal[0].save(gif, save_all=True, append_images=pal[1:], duration=durs, loop=0, optimize=True)
    print(gif, os.path.getsize(gif))
    write_mp4(imgs, durs, os.path.join(OUT, "web-lifecycle.mp4"))


def write_mp4(imgs, durs_ms, path, fps=10):
    import imageio_ffmpeg
    import numpy as np
    w, h = imgs[0].size
    w -= w % 2
    h -= h % 2
    wr = imageio_ffmpeg.write_frames(path, (w, h), fps=fps, codec="libx264", pix_fmt_out="yuv420p",
                                     quality=8, macro_block_size=1)
    wr.send(None)
    for im, d in zip(imgs, durs_ms):
        a = np.asarray(im.crop((0, 0, w, h)))
        for _ in range(max(1, round(d / 1000 * fps))):
            wr.send(a)
    wr.close()
    print(path, os.path.getsize(path))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", default=os.path.expanduser("~/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome"))
    ap.add_argument("--port", type=int, default=18765)
    ap.add_argument("--only", choices=["shots", "life"])
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=a.chrome if os.path.exists(a.chrome) else None)
        if a.only in (None, "shots"):
            shots(b, a.port)
        if a.only in (None, "life"):
            life(b, a.port)
        b.close()


if __name__ == "__main__":
    main()
