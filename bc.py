import glob, json, os
import numpy as np
from common import HEADS

NAMES = ["moveX", "moveZ", "shoot", "sprawl", "snap", "fake", "throw", "single", "ankle", "post"]


def load(dirname="human"):
    files = sorted(glob.glob(os.path.join(dirname, "*.json")))
    ms = []
    for f in files:
        try: m = json.load(open(f))
        except Exception: continue
        if m.get("rows"): m["file"] = os.path.basename(f); ms.append(m)
    if not ms: return None, None, None, None, None
    names = ms[-1]["names"]
    obs, acts, mid = [], [], []
    for k, m in enumerate(ms):
        at = {n: i for i, n in enumerate(m["names"])}
        cols = [at.get(n, -1) for n in names]
        o = np.array([r["o"] for r in m["rows"]], np.float32)
        x = np.full((len(o), len(names)), np.nan, np.float32)
        for j, i in enumerate(cols):
            if i >= 0: x[:, j] = o[:, i]
        obs.append(x); acts.append(np.array([r["a"] for r in m["rows"]], np.int64)); mid.append(np.full(len(o), k))
    obs = np.concatenate(obs)
    fill = np.nan_to_num(np.nanmean(obs, 0))
    obs = np.where(np.isnan(obs), fill, obs)
    info = [{"file": m["file"], "score": m.get("score")} for m in ms]
    return names, obs, np.concatenate(acts), np.concatenate(mid), info


def train_clone(dirname="human", skip=6, epochs=80, min_rows=200, log=print):
    import torch
    names, obs, acts, mid, info = load(dirname)
    if names is None or len(obs) < 200: return None, None
    torch.manual_seed(0); rng = np.random.default_rng(0)
    mean, var = obs.mean(0), obs.var(0)
    x = np.where(var < 1e-6, 0.0, np.clip((obs - mean) / np.sqrt(var + 1e-8), -10, 10)).astype(np.float32)
    n_m = int(mid.max() + 1)
    style = np.eye(n_m, dtype=np.float32)[mid]
    blk = mid * 100000 + np.arange(len(x)) // 20
    ub = np.unique(blk); va = np.isin(blk, ub[rng.random(len(ub)) < 0.15])
    X, Y = torch.tensor(np.concatenate([x, style], 1)), torch.tensor(acts)
    D = x.shape[1]
    net = torch.nn.Sequential(torch.nn.Linear(D + n_m, 256), torch.nn.Tanh(), torch.nn.Linear(256, 256), torch.nn.Tanh(), torch.nn.Linear(256, sum(HEADS)))
    opt = torch.optim.AdamW(net.parameters(), lr=1e-3, weight_decay=1e-3)
    off = np.cumsum([0] + HEADS)
    def loss_acc(xb, yb):
        out = net(xb); l = 0; acc = []
        for h in range(len(HEADS)):
            lg = out[:, off[h]:off[h + 1]]
            l = l + torch.nn.functional.cross_entropy(lg, yb[:, h]); acc.append((lg.argmax(1) == yb[:, h]).float().mean().item())
        return l, acc
    tr_i, va_i = np.flatnonzero(~va), np.flatnonzero(va)
    best, best_state, bad = 1e9, None, 0
    for ep in range(epochs):
        net.train()
        for b in np.array_split(rng.permutation(tr_i), max(1, len(tr_i) // 512)):
            l, _ = loss_acc(X[b], Y[b]); opt.zero_grad(); l.backward(); opt.step()
        net.eval()
        with torch.no_grad(): vl, vacc = loss_acc(X[va_i], Y[va_i])
        if vl.item() < best - 1e-4: best, best_state, best_acc, bad = vl.item(), {k: v.clone() for k, v in net.state_dict().items()}, vacc, 0
        else:
            bad += 1
            if bad >= 8: break
    net.load_state_dict(best_state)
    base = [float(np.bincount(acts[va_i, h], minlength=HEADS[h]).max() / max(1, len(va_i))) for h in range(len(HEADS))]
    lin = [m for m in net if isinstance(m, torch.nn.Linear)]
    W0, b0 = lin[0].weight.detach().numpy(), lin[0].bias.detach().numpy()
    rest = [{"W": l.weight.detach().numpy().tolist(), "b": l.bias.detach().numpy().tolist()} for l in lin[1:]]
    first_W = W0[:, :D].tolist()
    styles = []
    for k in range(n_m):
        n = int((mid == k).sum())
        if n < min_rows: continue
        pol = {"heads": HEADS, "skip": skip, "obs": names, "mean": mean.tolist(), "var": var.tolist(),
               "layers": [{"W": first_W, "b": (b0 + W0[:, D + k]).tolist()}] + rest}
        styles.append({"id": info[k]["file"], "rows": n, "score": info[k]["score"], "pol": pol})
    stats = {"matches": n_m, "styles": len(styles), "rows": int(len(x)), "val_loss": best, "acc": dict(zip(NAMES, best_acc)), "base": dict(zip(NAMES, base))}
    return styles, stats


def describe(stats):
    return (f"human styles: {stats['styles']} opponents from {stats['matches']} matches, {stats['rows']} decisions | held-out accuracy (vs always-the-commonest): "
            + " ".join(f"{k} {stats['acc'][k]:.0%}({stats['base'][k]:.0%})" for k in NAMES))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="human")
    ap.add_argument("--out", default="human_styles.json")
    a = ap.parse_args()
    styles, st = train_clone(a.dir)
    if styles is None: raise SystemExit(f"not enough data in {a.dir}/ (need >= 200 decisions)")
    json.dump(styles, open(a.out, "w")); print(describe(st)); print("->", a.out)
