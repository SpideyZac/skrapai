import argparse, json
import numpy as np

BUTTONS = ["shoot", "sprawl", "snap", "fake", "throw", "single", "ankle", "post"]
HEAD_NAMES = ["moveX", "moveZ"] + BUTTONS
MOVES = ["-1", "0", "+1"]

ap = argparse.ArgumentParser()
ap.add_argument("mode", choices=["record", "report"])
ap.add_argument("--policy", default="policy.json")
ap.add_argument("--trace", default="trace.json")
ap.add_argument("--cpu", type=int, default=6, help="record: opponent = the game's CPU at this Free Match level (1-12); 0 = the policy itself, -1 = random")
ap.add_argument("--n", type=int, default=8, help="record: matches")
ap.add_argument("--seconds", type=int, default=60, help="record: match length")
ap.add_argument("--match", type=int, help="report: print a timeline of this recorded match")
ap.add_argument("--minp", type=float, default=0.8, help="report --match: only presses it was at least this sure of (it mashes buttons at ~50%%: those presses mean little)")
ap.add_argument("--top", type=int, default=6, help="report: reasons per button")
a = ap.parse_args()
P = json.load(open(a.policy))


def record():
    from playwright.sync_api import sync_playwright
    from common import boot
    with sync_playwright() as p:
        b, pg = boot(p)
        pg.evaluate("p=>skrap.loadPolicy(p)", P)
        opp = {"cpu": a.cpu} if a.cpu > 0 else (P if a.cpu == 0 else None)
        r = pg.evaluate("([o,n,s])=>skrap.record(o,n,s)", [opp, a.n, a.seconds])
        b.close()
    r["opp"] = f"CPU {a.cpu}" if a.cpu > 0 else ("itself" if a.cpu == 0 else "random")
    json.dump(r, open(a.trace, "w"))
    res = r["result"]
    print(f"{len(r['rows'])} decisions from {a.n} matches vs {r['opp']}: win {res['win']:.0%} loss {res['loss']:.0%} diff {res['diff']:+.2f} -> {a.trace}")


class Net:
    def __init__(self, P, names):
        at = {n: i for i, n in enumerate(names)}
        self.names = P.get("obs") or names
        self.idx = np.array([at.get(n, -1) for n in self.names])
        self.mean, self.var = np.array(P["mean"]), np.array(P["var"])
        self.W = [np.array(L["W"]) for L in P["layers"]]; self.b = [np.array(L["b"]) for L in P["layers"]]
        self.off = np.cumsum([0] + P["heads"])

    def norm(self, raw):
        o = np.where(self.idx >= 0, raw[:, np.maximum(self.idx, 0)], self.mean)
        live = self.var >= 1e-6
        x = np.clip((o - self.mean) / np.sqrt(self.var + 1e-8), -10, 10)
        return np.where(live, x, 0.0), o, live & (np.abs(x) < 10)

    def forward(self, x):
        hs = [x]
        for i, (W, b) in enumerate(zip(self.W, self.b)):
            z = hs[-1] @ W.T + b
            hs.append(np.tanh(z) if i < len(self.W) - 1 else z)
        return hs

    def probs(self, logits):
        out = []
        for h in range(len(self.off) - 1):
            l = logits[:, self.off[h]:self.off[h + 1]]
            e = np.exp(l - l.max(1, keepdims=True)); out.append(e / e.sum(1, keepdims=True))
        return out

    def press_grad(self, hs, head, open_):
        o = self.off[head]
        g = np.broadcast_to(self.W[-1][o + 1] - self.W[-1][o], (len(hs[0]), self.W[-1].shape[1]))
        for i in range(len(self.W) - 2, -1, -1):
            g = g * (1 - hs[i + 1] ** 2)
            g = g @ self.W[i]
        return g * open_


def opp_action(names, raw):
    cols = [i for i, n in enumerate(names) if n.startswith("opp.act.")]
    return np.array([names[c][8:] for c in cols])[raw[:, cols].argmax(1)]


def report():
    T = json.load(open(a.trace))
    names, rows = T["names"], T["rows"]
    raw = np.array([r["o"] for r in rows], dtype=float)
    acts = np.array([r["a"] for r in rows])
    net = Net(P, names)
    x, _, open_ = net.norm(raw)
    hs = net.forward(x)
    pr = net.probs(hs[-1])
    col = {n: i for i, n in enumerate(names)}
    gap = raw[:, col["gap"]] if "gap" in col else np.zeros(len(raw))
    oact = opp_action(names, raw)
    res = T["result"]
    print(f"trace: {len(rows)} live decisions (20/s) vs {T.get('opp', '?')}; policy won {res['win']:.0%} lost {res['loss']:.0%} diff {res['diff']:+.2f}\n")

    print("== how often it presses (mean chance per decision / share of decisions it actually pressed) ==")
    for h, b in enumerate(BUTTONS):
        print(f"  {b:7s} {pr[h + 2][:, 1].mean():6.1%}  {acts[:, h + 2].mean():6.1%}")
    for h in (0, 1):
        print(f"  {HEAD_NAMES[h]:7s} " + "  ".join(f"{m}:{p:.0%}" for m, p in zip(MOVES, pr[h].mean(0))))

    attrs = {}
    print(f"\n== why it presses: top inputs at its most likely press moments (top 10%; + pushes toward pressing) ==")
    for h, b in enumerate(BUTTONS):
        p = pr[h + 2][:, 1]
        attr = net.press_grad(hs, h + 2, open_) * x
        attrs[b] = attr
        hot = p >= np.quantile(p, 0.9)
        m = attr[hot].mean(0)
        order = np.argsort(-m)[:a.top]
        why = ", ".join(f"{net.names[i]} {m[i]:+.2f}" for i in order if m[i] > 0)
        against = np.argsort(m)[:3]
        print(f"  {b:7s} (p>={np.quantile(p, 0.9):.0%}): {why or '-'}")
        print(f"  {'':7s}   held back by: " + ", ".join(f"{net.names[i]} {m[i]:+.2f}" for i in against if m[i] < 0))

    print("\n== press chance by what the opponent is doing (opp.act.*, as the policy saw it; n = decisions) ==")
    kinds = [k for k, c in zip(*np.unique(oact, return_counts=True)) if c >= 20]
    print("  " + f"{'opp':12s}{'n':>6s}" + "".join(f"{b:>8s}" for b in BUTTONS))
    for k in sorted(kinds, key=lambda k: -(oact == k).sum()):
        s = oact == k
        print("  " + f"{k:12s}{s.sum():6d}" + "".join(f"{pr[h + 2][s, 1].mean():8.0%}" for h in range(len(BUTTONS))))

    print("\n== press chance by distance (gap between centres of mass, m) ==")
    edges = [0, 0.6, 0.9, 1.2, 1.6, 2.2, 99]
    print("  " + f"{'gap':12s}{'n':>6s}" + "".join(f"{b:>8s}" for b in BUTTONS) + "   fwd(+x)")
    for lo, hi in zip(edges, edges[1:]):
        s = (gap >= lo) & (gap < hi)
        if s.sum() < 20: continue
        lab = f"{lo}-{hi}" if hi < 99 else f">{lo}"
        print("  " + f"{lab:12s}{s.sum():6d}" + "".join(f"{pr[h + 2][s, 1].mean():8.0%}" for h in range(len(BUTTONS))) + f"{pr[0][s, 2].mean():9.0%}")

    if a.match is not None:
        sel = [i for i, r in enumerate(rows) if r["m"] == a.match]
        print(f"\n== match {a.match}: every press it was >= {a.minp:.0%} sure of (t = seconds since the match started; score after the decision) ==")
        last = None
        for i in sel:
            r = rows[i]
            if r["s"] != last and last is not None: print(f"  ---- score {r['s'][0]}-{r['s'][1]}")
            last = r["s"]
            for h, b in enumerate(BUTTONS):
                if acts[i, h + 2] and pr[h + 2][i, 1] >= a.minp and not (i > 0 and rows[i - 1]["m"] == r["m"] and acts[i - 1, h + 2]):
                    top = np.argsort(-attrs[b][i])[:3]
                    print(f"  t={r['t'] * 0.05:6.1f}s {b:7s} p={pr[h + 2][i, 1]:4.0%} gap={gap[i]:.2f} opp={oact[i]:10s} because "
                          + ", ".join(f"{net.names[j]}={raw[i, net.idx[j]] if net.idx[j] >= 0 else float('nan'):.2f} ({attrs[b][i, j]:+.2f})" for j in top))


record() if a.mode == "record" else report()
