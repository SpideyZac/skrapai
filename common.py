import re, time
from playwright.sync_api import sync_playwright

URL = "https://skrapgame.com/?simworker=0"
ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]
HEADS = [3, 3] + [2] * 8


def expose_ai(route):
    r = route.fetch()
    body = r.text()
    names = re.findall(r"([\w$]+)=class\{me;opp;cfg;plan=`approach`", body)
    if names:
        body += "\n;window.__skrapAI=[" + ",".join(names) + "];\n"
    body = re.sub(r"(?<=[\w$]=)(?=class\{deps;phase=`idle`;code=null;isHost=)", "window.__skrapRoom=", body, count=1)
    route.fulfill(response=r, body=body)


def route_index(pg):
    s = pg.context.new_cdp_session(pg)
    s.send("Network.enable"); s.send("Network.setBypassServiceWorker", {"bypass": True})
    pg.route(re.compile(r"/assets/index-[^/?]+\.js"), expose_ai)


def boot(p, headless=True, size=(480, 320), kill_raf=True):
    b = p.chromium.launch(headless=headless, args=ARGS)
    pg = b.new_page(viewport={"width": size[0], "height": size[1]})
    pg.on("pageerror", lambda e: print("PAGEERR", str(e)[:200]))
    pg.add_init_script(path="hook.js")
    route_index(pg)
    pg.goto(URL)
    pg.wait_for_function("window.skrap", timeout=60000)
    for _ in range(60):
        try:
            print("discovered:", pg.evaluate("skrap.discover()")); break
        except Exception as e:
            print("waiting for game modules...", str(e)[:100]); time.sleep(2)
    pg.wait_for_function("skrap.live", timeout=120000)
    if kill_raf:
        pg.evaluate("window.requestAnimationFrame=()=>0")
    return b, pg


def start_offline(pg):
    for t in ["SINGLE PLAYER", "Free Match", "WRESTLE"]:
        pg.locator("button,[role=button]", has_text=t).last.click(force=True); time.sleep(1.5)
