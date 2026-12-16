import argparse, difflib, hashlib, json, os, re, shutil, sys, time, urllib.request

SITE = "https://skrapgame.com/"
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game")
SKIP_FMT = ("three", "vendor", "rt", "physics")
UA = {"User-Agent": "Mozilla/5.0 (snapshot script)"}


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return r.read()


def base(name):
    return re.sub(r"-[\w]{6,10}\.js$", "", name)


def fmt(src):
    return re.sub(r"([;{}])", r"\1\n", src)


def pull():
    new = os.path.join(ROOT, "new")
    shutil.rmtree(new, ignore_errors=True); os.makedirs(os.path.join(new, "raw")); os.makedirs(os.path.join(new, "fmt"))
    html = get(SITE).decode("utf8")
    open(os.path.join(new, "index.html"), "w", encoding="utf8").write(html)
    todo = set(re.findall(r"assets/([\w.-]+\.js)", html)); seen = set(); man = {}
    while todo:
        f = todo.pop(); seen.add(f)
        try: data = get(SITE + "assets/" + f)
        except Exception as e: print("skip", f, str(e)[:80]); continue
        open(os.path.join(new, "raw", f), "wb").write(data)
        src = data.decode("utf8", "replace")
        b = base(f)
        man[f] = {"base": b, "sha256": hashlib.sha256(data).hexdigest()}
        if not b.startswith(SKIP_FMT): open(os.path.join(new, "fmt", f), "w", encoding="utf8").write(fmt(src))
        todo |= {x for x in re.findall(r"""["'`(/]\.?/?(?:assets/)?([\w.-]+-[\w]{6,10}\.js)["'`)]""", src) if x not in seen}
    json.dump(man, open(os.path.join(new, "manifest.json"), "w"), indent=1, sort_keys=True)
    cur = os.path.join(ROOT, "current")
    if os.path.exists(cur):
        old = json.load(open(os.path.join(cur, "manifest.json")))
        if sorted(v["sha256"] for v in old.values()) == sorted(v["sha256"] for v in man.values()):
            shutil.rmtree(new); print(f"no change ({len(man)} files)"); return
        shutil.rmtree(os.path.join(ROOT, "prev"), ignore_errors=True)
        os.replace(cur, os.path.join(ROOT, "prev"))
    os.replace(new, cur)
    open(os.path.join(cur, "pulled.txt"), "w").write(time.strftime("%Y-%m-%d %H:%M:%S"))
    print(f"saved {len(man)} files to game/current")
    if os.path.exists(os.path.join(ROOT, "prev")): diff()


TOKENS = {
    "strings": r"`([A-Za-z][\w ]{1,40})`",
    "props": r"\.([A-Za-z_$][\w$]{2,})\b",
    "methods": r"[{};,]([A-Za-z_$][\w$]{2,})\([\w$,=.{}\[\] ]*\)\{",
}


def tokens(src):
    return {k: set(re.findall(r, src)) for k, r in TOKENS.items()}


def diff():
    prev, cur = os.path.join(ROOT, "prev"), os.path.join(ROOT, "current")
    if not os.path.exists(prev): sys.exit("no game/prev yet: pull twice across a game update")
    mp, mc = json.load(open(os.path.join(prev, "manifest.json"))), json.load(open(os.path.join(cur, "manifest.json")))
    dd = os.path.join(ROOT, "diff"); shutil.rmtree(dd, ignore_errors=True); os.makedirs(dd)
    out = [f"# game diff: prev ({open(os.path.join(prev, 'pulled.txt')).read() if os.path.exists(os.path.join(prev, 'pulled.txt')) else '?'})"
           f" -> current ({open(os.path.join(cur, 'pulled.txt')).read()})", ""]
    rd = lambda d, f: open(os.path.join(d, "raw", f), encoding="utf8", errors="replace").read()
    pairs, add, rem = [], [], []
    for b in sorted({v["base"] for v in (*mp.values(), *mc.values())}):
        P = [f for f, v in mp.items() if v["base"] == b]; C = [f for f, v in mc.items() if v["base"] == b]
        for f in list(P):
            g = next((g for g in C if mc[g]["sha256"] == mp[f]["sha256"]), None)
            if g: P.remove(f); C.remove(g)
        if len(P) == 1 and len(C) == 1: pairs.append((b, P[0], C[0])); continue
        tp = {f: tokens(rd(prev, f))["strings"] for f in P}; tc = {g: tokens(rd(cur, g))["strings"] for g in C}
        while P and C:
            f, g = max(((f, g) for f in P for g in C), key=lambda fg: len(tp[fg[0]] & tc[fg[1]]) / (len(tp[fg[0]] | tc[fg[1]]) or 1))
            pairs.append((b, f, g)); P.remove(f); C.remove(g)
        rem += P; add += C
    if add: out.append("new files: " + ", ".join(add))
    if rem: out.append("removed files: " + ", ".join(rem))
    for b, pf, cf in pairs:
        a, c = rd(prev, pf), rd(cur, cf)
        out.append(f"\n## {b}  ({pf} -> {cf}, {len(a)} -> {len(c)} bytes)")
        if b.startswith(SKIP_FMT): out.append("library chunk, not diffed"); continue
        ta, tc = tokens(a), tokens(c)
        for k in TOKENS:
            plus, minus = sorted(tc[k] - ta[k]), sorted(ta[k] - tc[k])
            if plus: out.append(f"+ {k}: " + " ".join(plus[:150]) + (" ..." if len(plus) > 150 else ""))
            if minus: out.append(f"- {k}: " + " ".join(minus[:150]) + (" ..." if len(minus) > 150 else ""))
        ud = list(difflib.unified_diff(fmt(a).splitlines(), fmt(c).splitlines(), pf, cf, n=1, lineterm=""))
        dn = b if sum(1 for x in pairs if x[0] == b) == 1 else cf[:-3]
        open(os.path.join(dd, dn + ".diff"), "w", encoding="utf8").write("\n".join(ud))
        out.append(f"{sum(1 for l in ud if l[:1] in '+-' and l[:3] not in ('+++', '---'))} changed lines -> game/diff/{dn}.diff")
    open(os.path.join(ROOT, "diff.md"), "w", encoding="utf8").write("\n".join(out) + "\n")
    print("\n".join(out[:80]) + ("\n... (see game/diff.md)" if len(out) > 80 else ""))
    print("\nnew changelog entries:"); changelog(new=True)


def devlog(snap):
    man = json.load(open(os.path.join(ROOT, snap, "manifest.json")))
    out, order = {}, []
    for f in man:
        src = open(os.path.join(ROOT, snap, "raw", f), encoding="utf8", errors="replace").read()
        lst = re.search(r"=`((?:\d{4}-\d\d-\d\d-\w+\n)+)`", src)
        if lst: order = lst.group(1).split()
        for key, var in re.findall(r'"[./]*docs/devlog/([\w-]+)\.md":([\w$]+)', src):
            d = re.search(r"(?<![\w$])" + re.escape(var) + r"=`", src)
            if not d: continue
            i = j = d.end()
            while j < len(src) and not (src[j] == "`" and src[j - 1] != "\\"): j += 1
            out[key] = src[i:j].replace("\\`", "`")
    rank = {k: i for i, k in enumerate(order)}
    return dict(sorted(out.items(), key=lambda kv: (kv[0] == "next", rank.get(kv[0], -1), kv[0])))


def changelog(new=False, n=5):
    cur = devlog("current")
    keys = list(cur)
    if new:
        old = devlog("prev") if os.path.exists(os.path.join(ROOT, "prev")) else {}
        keys = [k for k in keys if k not in old]
    else:
        keys = keys[-n:]
    if not keys: print("(none)")
    for k in keys: print(f"--- {'next (draft of the coming update)' if k == 'next' else k}\n{cur[k].strip()}\n")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["pull", "diff", "changelog"])
    ap.add_argument("--new", action="store_true", help="changelog: only entries not in game/prev")
    ap.add_argument("--n", type=int, default=5, help="changelog: last N entries")
    x = ap.parse_args()
    if x.cmd == "pull": pull()
    elif x.cmd == "diff": diff()
    else:
        if not os.path.exists(os.path.join(ROOT, "current")): sys.exit("run: python game.py pull")
        changelog(x.new, x.n)
