import argparse, getpass, hashlib, json, os, re, socket, time
from playwright.sync_api import sync_playwright
from common import route_index

ap = argparse.ArgumentParser()
ap.add_argument("mode", choices=["watch", "live"])
ap.add_argument("--side", default="1", help="watch only: 0|1|both")
ap.add_argument("--policy", default="policy.json")
ap.add_argument("--remote", help="scp source of the training PC's policy.json, user@host:path, e.g. user@host:path/to/policy.json (asks for the SSH password once)")
ap.add_argument("--poll", type=float, default=30, help="seconds between --remote fetches")
ap.add_argument("--greedy", action="store_true", help="always pick the most likely action (default: sample, as in training)")
ap.add_argument("--host", action="store_true", help="live only: auto-host YOUR custom room (create it yourself first): auto ready, auto rematch, TOP & BOTTOM forced off, kicks per the options below")
ap.add_argument("--max-minutes", type=float, default=15, help="--host: kick a player after this long in the room (checked between matches only; 0 = never)")
ap.add_argument("--ban-minutes", type=float, default=30, help="--host: a player kicked for time can't rejoin for this long")
ap.add_argument("--idle", type=float, default=60, help="--host: kick a player who doesn't ready up / accept the rematch within this many seconds (0 = never)")
ap.add_argument("--attach", action="store_true", help="attach to your own Chrome started with --remote-debugging-port=9222 (see README) instead of launching one")
a = ap.parse_args()
if a.host and a.mode != "live": ap.error("--host needs live mode")
seen = [0.0]
sftp, rpass = [None], [None]
if a.remote:
    ruser, _, _rest = a.remote.partition("@"); rhost, _, rpath = _rest.partition(":")
    rpass[0] = getpass.getpass(f"SSH password for {ruser}@{rhost}: ")
fetched = [0.0, None]
HUMAN = "human"
sent, sent_at = set(), [0.0]
pressed = set()


def connect():
    if sftp[0] is None:
        import paramiko
        c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        c.connect(socket.getaddrinfo(rhost, 22, socket.AF_INET)[0][4][0], username=ruser, password=rpass[0], timeout=10)
        sftp[0] = c.open_sftp()
    return sftp[0]


def save_human(pg, force=False):
    for m in pg.evaluate("f=>skrap.takeHuman(f)", force):
        if m.get("dropped"):
            continue
        if m.get("bot"):
            print(f"skipped bot (CPU warm-up) match: {m['n']} decisions, score CPU {m['score'][0]} - AI {m['score'][1]}"); continue
        os.makedirs(HUMAN, exist_ok=True)
        f = os.path.join(HUMAN, time.strftime("%Y%m%d-%H%M%S") + f"-{len(m['rows'])}.json")
        json.dump(m, open(f, "w"))
        print(f"recorded human opponent: {len(m['rows'])} decisions, score human {m['score'][0]} - AI {m['score'][1]} -> {f}")
    upload_human()


def upload_human():
    if not a.remote or not os.path.isdir(HUMAN) or time.time() - sent_at[0] < 10: return
    todo = [f for f in os.listdir(HUMAN) if f.endswith(".json") and f not in sent]
    if not todo: return
    sent_at[0] = time.time()
    rdir = rpath.rsplit("/", 1)[0] + "/" + HUMAN
    try:
        s = connect()
        try: s.mkdir(rdir)
        except IOError: pass
        have = set(s.listdir(rdir))
        for f in todo:
            if f not in have:
                s.put(os.path.join(HUMAN, f), f"{rdir}/{f}.part"); s.rename(f"{rdir}/{f}.part", f"{rdir}/{f}")
                print("uploaded", f)
            sent.add(f)
    except Exception as e:
        sftp[0] = None; print("upload skipped:", str(e)[:100])


def fetch_remote():
    if not a.remote or time.time() - fetched[0] < a.poll: return
    fetched[0] = time.time()
    tmp = a.policy + ".part"
    try:
        connect().get(rpath, tmp)
        raw = open(tmp, "rb").read(); json.loads(raw)
    except Exception as e:
        sftp[0] = None; print("fetch skipped:", str(e)[:100]); return
    h = hashlib.sha256(raw).hexdigest()
    if h != fetched[1]: os.replace(tmp, a.policy); fetched[1] = h


def reload_policy(pg, first=False):
    fetch_remote()
    if not os.path.exists(a.policy): return
    m = os.path.getmtime(a.policy)
    if m == seen[0]: return
    try: pol = json.load(open(a.policy))
    except Exception: return
    seen[0] = m
    pg.evaluate("p=>skrap.loadPolicy(p)", pol)
    if not first: print(time.strftime("%H:%M:%S"), "policy reloaded")


def setup(pg):
    pressed.clear()
    pg.wait_for_function("window.skrap", timeout=60000)
    try: pg.wait_for_function("window.__skrapAI" + (" && window.__skrapRoom" if a.host else ""), polling=250, timeout=60000)
    except Exception: print("index-*.js not intercepted in 60 s: no game CPU detection" + (", --host does nothing" if a.host else ""))
    while True:
        try: print("discovered:", pg.evaluate("skrap.discover()")); break
        except Exception as e: print("waiting for game modules...", str(e)[:80]); time.sleep(2)
    seen[0] = 0.0
    pg.evaluate("g=>{skrap.greedy=g}", a.greedy)
    if a.mode == "live": pg.evaluate("skrap.recordHuman = true")
    if a.host:
        if not pg.evaluate("!!window.__skrapRoom"): print("WARNING: room class not found in index-*.js (game rebuilt?): --host does nothing")
        pg.evaluate("c=>{skrap.hostCfg=c}", {"maxMin": a.max_minutes, "banMin": a.ban_minutes, "idleSec": a.idle})
    reload_policy(pg, first=True)


def release_all(pg):
    for k in list(pressed):
        try: pg.keyboard.up(k)
        except Exception: pass
        pressed.discard(k)


def drive(pg):
    want = set(pg.evaluate("skrap.decide()"))
    for k in pressed - want: pg.keyboard.up(k); pressed.discard(k)
    for k in want - pressed: pg.keyboard.down(k); pressed.add(k)


def tick(pg):
    if not pg.evaluate("!!(window.skrap && skrap.ready)"): setup(pg)
    reload_policy(pg)
    if a.mode == "live":
        if a.host:
            for m in pg.evaluate("skrap.hostTick()"): print(time.strftime("%H:%M:%S"), m)
        drive(pg); save_human(pg); return
    if pg.evaluate("!!skrap.armed") or not pg.evaluate("!!(skrap.liveMatch && performance.now()-skrap.lastStep<500)"): return
    sides = [0, 1] if a.side == "both" else [int(a.side)]
    pg.evaluate("s=>skrap.watch(s)", sides)
    pg.evaluate("skrap.armed = true")
    print(f"AI controls side(s) {sides}. Ctrl+C to quit.")


with sync_playwright() as p:
    if a.attach:
        ctx = p.chromium.connect_over_cdp("http://localhost:9222").contexts[0]
    else:
        ctx = p.chromium.launch_persistent_context("profile", headless=False, no_viewport=True)
    pg = ctx.pages[0] if ctx.pages else ctx.new_page()
    pg.on("pageerror", lambda e: print("PAGEERR", str(e)[:200]))
    if a.mode == "live": (ctx if a.attach else pg).add_init_script(script="window.__skrapNoAim = true")
    (ctx if a.attach else pg).add_init_script(path="hook.js")
    route_index(pg)
    pg.goto("https://skrapgame.com/?simworker=0", wait_until="commit", timeout=120000)
    print("Log in, then start " + ("SINGLE PLAYER > FREE MATCH > WRESTLE (TOP & BOTTOM off)." if a.mode == "watch" else "your custom match. Keep this window focused and visible."))
    try:
        while True:
            try: tick(pg)
            except KeyboardInterrupt: raise
            except Exception as e:
                release_all(pg); print("page changed, re-attaching:", str(e).splitlines()[0][:90]); time.sleep(1.5)
            time.sleep(0.03 if a.mode == "live" else 0.5)
    except KeyboardInterrupt:
        pass
    release_all(pg)
    if a.mode == "live":
        try: save_human(pg, force=True)
        except Exception: pass
        sent_at[0] = 0; upload_human()
    if not a.attach: ctx.close()
