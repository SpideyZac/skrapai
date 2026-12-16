import argparse, glob, json, multiprocessing as mp, os, random, time
from worker import run


def split(total, parts):
    q, r = divmod(total, parts)
    return [q + (i < r) for i in range(parts)]


def main():
    import numpy as np, torch, gymnasium as gym
    from stable_baselines3 import PPO
    from stable_baselines3.common.vec_env import VecEnv, VecNormalize
    from common import HEADS
    from bc import train_clone, describe

    cpus = os.cpu_count() or 4
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=min(8, max(1, cpus // 2)), help="browser processes (8-10 measured best; each also spawns GPU/browser helper processes, so keep well under core count)")
    ap.add_argument("--boot-batch", type=int, default=3, help="workers to boot at a time (lower if you hit boot timeouts)")
    ap.add_argument("--envs", type=int, default=0, help="total matches in parallel (0 = 4 per worker)")
    ap.add_argument("--league", type=int, default=-1, help="how many of --envs play vs a league opponent instead of self-play (-1 = 1/2)")
    ap.add_argument("--cpu-share", type=float, default=0.5, help="chance a worker's league opponent is the game's own CPU (levels 1-12) rather than a frozen snapshot")
    ap.add_argument("--torch-threads", type=int, default=min(8, cpus), help="threads for the PPO update")
    ap.add_argument("--device", default="cpu", help="cpu or cuda for the PPO net (sim always runs on CPU)")
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--seconds", type=int, default=0, help="0 = random 30/60/120/180 s matches")
    ap.add_argument("--skip", type=int, default=6, help="sim substeps (120Hz) per decision")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--human-share", type=float, default=0.2, help="chance a worker's league opponent is a human style (bc.py: one opponent per match in human/*.json that play.py live uploads), once they exist")
    a = ap.parse_args()
    torch.set_num_threads(a.torch_threads)
    W = a.workers
    n_envs = a.envs or W * 4
    W = min(W, n_envs)
    n_league = n_envs // 2 if a.league < 0 else min(a.league, n_envs)
    ns, ls = split(n_envs, W), split(n_league, W)
    ls = [min(l, n) for l, n in zip(ls, ns)]
    print(f"workers={W} envs={n_envs} league={sum(ls)} torch_threads={a.torch_threads}", flush=True)

    class SkrapVec(VecEnv):
        def __init__(self):
            ctx = mp.get_context("spawn")
            self.conns, self.procs = [], []
            o = []; self.names = None
            for i, (n, l) in enumerate(zip(ns, ls)):
                pc, cc = ctx.Pipe()
                pr = ctx.Process(target=run, args=(cc, n, l, a.seconds), daemon=True)
                pr.start(); self.conns.append(pc); self.procs.append(pr)
                if (i + 1) % a.boot_batch == 0 or i == len(ns) - 1:
                    for r in self._recv_all(self.conns[len(o):]):
                        o.append(r["obs"]); self.names = self.names or r["names"]
                    print(f"booted {len(o)}/{len(ns)} workers", flush=True)
            self.idx = [(w, k, s) for w in range(W) for k in range(ns[w]) for s in ((0,) if k >= ns[w] - ls[w] else (0, 1))]
            D = len(o[0][0][0])
            assert D == len(self.names), f"hook.js obs ({D}) and skrap.obsNames() ({len(self.names)}) disagree"
            super().__init__(len(self.idx), gym.spaces.Box(-50, 50, (D,), np.float32), gym.spaces.MultiDiscrete(HEADS))
            self.obs = self._pick(o)
            self.ret = np.zeros(self.num_envs); self.len = np.zeros(self.num_envs); self.pts = []
            self.lres = [[] for _ in range(W)]
        def _recv_all(self, conns=None):
            out = []
            for c in (self.conns if conns is None else conns):
                tag, v = c.recv()
                if tag == "err": raise RuntimeError("worker failed:\n" + v)
                out.append(v)
            return out
        def broadcast(self, cmd, arg):
            for c in self.conns: c.send((cmd, arg))
            return self._recv_all()
        def scatter(self, cmd, args):
            for c, x in zip(self.conns, args): c.send((cmd, x))
            return self._recv_all()
        def _pick(self, o): return np.array([o[w][k][s] for w, k, s in self.idx], np.float32)
        def reset(self): return self.obs
        def step_async(self, actions):
            act = [[[[1, 1] + [0] * (len(HEADS) - 2)] * 2 for _ in range(n)] for n in ns]
            for (w, k, s), x in zip(self.idx, np.asarray(actions).tolist()): act[w][k][s] = x
            for c, x in zip(self.conns, act): c.send(("step", [x, a.skip, a.seconds]))
        def step_wait(self):
            rs = self._recv_all()
            self.obs = self._pick([r["obs"] for r in rs])
            rew = np.array([rs[w]["rew"][k][s] for w, k, s in self.idx], np.float32)
            done = np.array([rs[w]["done"][k] for w, k, s in self.idx])
            self.ret += rew; self.len += 1
            infos = [{} for _ in self.idx]
            for i in np.flatnonzero(done):
                w, k, s = self.idx[i]
                infos[i]["episode"] = {"r": float(self.ret[i]), "l": int(self.len[i])}
                inf = rs[w]["info"][k]
                if inf.get("trunc"):
                    infos[i]["TimeLimit.truncated"] = True
                    infos[i]["terminal_observation"] = np.array(inf["term"][s], np.float32)
                self.ret[i] = 0; self.len[i] = 0
            for w, r in enumerate(rs):
                for k, d in enumerate(r["done"]):
                    if not d: continue
                    sc = r["info"][k]["score"]; self.pts.append(sc)
                    if k >= ns[w] - ls[w] and not r["info"][k].get("trunc"): self.lres[w].append(1.0 if sc[0] > sc[1] else 0.5 if sc[0] == sc[1] else 0.0)
            return self.obs, rew, done, infos
        def close(self):
            for c in self.conns:
                try: c.send(("close", None))
                except Exception: pass
            for p in self.procs: p.join(timeout=10)
        def get_attr(self, n, i=None): return [None] * self.num_envs
        def set_attr(self, *a, **k): pass
        def env_method(self, *a, **k): return [None] * self.num_envs
        def env_is_wrapped(self, *a, **k): return [False] * self.num_envs
        def seed(self, s=None): return [None] * self.num_envs

    def export(model, norm, path="policy.json"):
        pi = model.policy.mlp_extractor.policy_net
        layers = [m for m in pi if isinstance(m, torch.nn.Linear)] + [model.policy.action_net]
        out = {"heads": HEADS, "skip": a.skip, "obs": raw.names, "mean": norm.obs_rms.mean.tolist(), "var": norm.obs_rms.var.tolist(),
               "layers": [{"W": l.weight.detach().cpu().numpy().tolist(), "b": l.bias.detach().cpu().numpy().tolist()} for l in layers]}
        json.dump(out, open(path, "w"))
        return out

    def saved_names():
        if os.path.exists("obs_names.json"): return json.load(open("obs_names.json"))
        if os.path.exists("policy.json"):
            n = json.load(open("policy.json")).get("obs")
            if n: return n
        sp = PPO.load("policy.zip", device="cpu").observation_space.shape[0]
        if sp != len(raw.names): raise SystemExit(f"policy.zip has {sp} obs and no saved names; hook.js makes {len(raw.names)}: retrain without --resume")
        return raw.names

    def obs_change(old, new):
        add = [n for n in new if n not in old]; rem = [n for n in old if n not in new]
        return f"obs layout changed ({len(old)} -> {len(new)}): migrating policy.zip + vecnorm.pkl. added {add or '-'} removed {rem or '-'}"

    def remap(old, new):
        at = {n: i for i, n in enumerate(old)}
        return [at.get(n, -1) for n in new]

    def migrate_norm(old, new):
        import pickle
        with open("vecnorm.pkl", "rb") as f: o = pickle.load(f)
        env = VecNormalize(raw, norm_obs=True, norm_reward=True, clip_obs=o.clip_obs, gamma=o.gamma)
        m = remap(old, new)
        for j, i in enumerate(m):
            if i >= 0: env.obs_rms.mean[j] = o.obs_rms.mean[i]; env.obs_rms.var[j] = o.obs_rms.var[i]
        env.obs_rms.count = min(o.obs_rms.count, 1e5)
        env.ret_rms = o.ret_rms
        return env

    def migrate_model(old, new, env, kw):
        src = PPO.load("policy.zip", device=a.device)
        model = PPO("MlpPolicy", env, **kw)
        sd, so = model.policy.state_dict(), src.policy.state_dict()
        m = remap(old, new)
        for k, t in sd.items():
            if k not in so: continue
            u = so[k]
            if u.shape == t.shape: sd[k] = u.clone()
            elif u.dim() == 2 and u.shape[0] == t.shape[0] and u.shape[1] == len(old) and t.shape[1] == len(new):
                w = torch.zeros_like(t)
                for j, i in enumerate(m):
                    if i >= 0: w[:, j] = u[:, i]
                sd[k] = w
            else: raise SystemExit(f"can't migrate {k}: {tuple(u.shape)} -> {tuple(t.shape)} (network shape changed; retrain without --resume)")
        model.policy.load_state_dict(sd)
        model.num_timesteps = src.num_timesteps
        return model

    raw = SkrapVec()
    try:
        old_names = saved_names() if a.resume else None
        grow = a.resume and old_names != raw.names
        if grow: print(obs_change(old_names, raw.names), flush=True)
        if not a.resume: env = VecNormalize(raw, norm_obs=True, norm_reward=True, clip_obs=10.0, gamma=0.995)
        elif grow: env = migrate_norm(old_names, raw.names)
        else: env = VecNormalize.load("vecnorm.pkl", raw)
        total = 256 * raw.num_envs
        bs = max(d for d in range(1, 4097) if total % d == 0)
        print(f"rollout={total} batch_size={bs}", flush=True)
        kw = dict(policy_kwargs=dict(net_arch=dict(pi=[256, 256], vf=[256, 256]), activation_fn=torch.nn.Tanh),
                  n_steps=256, batch_size=bs, n_epochs=5, gamma=0.995, gae_lambda=0.95, learning_rate=3e-4, ent_coef=0.005, verbose=1, device=a.device)
        if grow: model = migrate_model(old_names, raw.names, env, kw)
        else: model = PPO.load("policy.zip", env=env, device=a.device) if a.resume else PPO("MlpPolicy", env, **kw)
        pool = []; it = 0; t0 = time.time()
        snap_win = {}
        n_eval = 2 * max(1, -(-24 // W))
        def mean_ev(evs):
            m = {k: float(np.mean([e[k] for e in evs])) for k in ("win", "loss", "diff")}
            ws = [e["win"] for e in evs]
            m["winSecs"] = float(np.average([e.get("winSecs", 0) for e in evs], weights=ws)) if sum(ws) else 0.0
            return m
        LEVELS = range(1, 13)
        cpu_win = {lv: 0.0 for lv in LEVELS}
        human = {"sig": None, "styles": []}
        human_win = {}
        def refresh_human():
            fs = sorted(glob.glob(os.path.join("human", "*.json")))
            sig = [(f, os.path.getsize(f)) for f in fs]
            if not fs or sig == human["sig"]: return
            human["sig"] = sig
            try:
                styles, st = train_clone("human", skip=a.skip, log=lambda *x: None)
                if styles: human["styles"] = styles; print(describe(st), flush=True)
            except Exception as e: print("human styles failed:", str(e)[:200], flush=True)
        def pick_opp():
            hs = human["styles"]
            if hs and random.random() < a.human_share:
                x = random.choices(hs, weights=[(1 - human_win.get(h["id"], 0.5)) ** 2 + 0.05 for h in hs])[0]
                return ("human", x["id"]), x["pol"]
            share = a.cpu_share * (0.25 + 0.75 * (1 - float(np.mean(list(cpu_win.values())))))
            if random.random() < share or not pool:
                lv = random.choices(list(LEVELS), weights=[0.15 + 1 - cpu_win[lv] for lv in LEVELS])[0]
                return ("cpu", lv), {"cpu": lv}
            cand = pool[-5:] if random.random() < 0.5 else pool
            x = random.choices(cand, weights=[(1 - snap_win.get(p["id"], 0.5)) ** 2 + 0.05 for p in cand])[0]
            return ("snap", x["id"]), x["pol"]
        def league_results():
            for w, key in enumerate(cur):
                r = raw.lres[w]; raw.lres[w] = []
                if not r: continue
                m, n = float(np.mean(r)), len(r)
                if key[0] == "human": human_win[key[1]] = m if key[1] not in human_win else 0.6 * human_win[key[1]] + 0.4 * m
                elif key[0] == "cpu": cpu_win[key[1]] = 0.7 * cpu_win[key[1]] + 0.3 * m if n >= 2 else cpu_win[key[1]]
                else: snap_win[key[1]] = m if key[1] not in snap_win else 0.6 * snap_win[key[1]] + 0.4 * m
        cur = [("cpu", random.choice(LEVELS)) for _ in range(W)]
        raw.scatter("opp", [{"cpu": k[1]} for k in cur])
        while time.time() - t0 < a.minutes * 60:
            model.learn(60_000, reset_num_timesteps=False)
            pol = export(model, env); model.save("policy.zip"); env.save("vecnorm.pkl"); json.dump(raw.names, open("obs_names.json", "w"))
            it += 1
            raw.broadcast("policy", pol)
            lv = (it - 1) % 12 + 1
            ev = mean_ev(raw.broadcast("eval", (n_eval, a.skip, {"cpu": lv})))
            cpu_win[lv] = ev["win"]
            old = pool[max(0, len(pool) - 5)]["pol"] if pool else None
            eo = mean_ev(raw.broadcast("eval", (n_eval, a.skip, old))) if old else None
            league_results()
            pool.append({"id": it, "pol": pol})
            if len(pool) > 40: snap_win.pop(pool.pop(random.randrange(1, len(pool) - 8))["id"], None)
            refresh_human()
            picks = [pick_opp() for _ in range(W)]
            cur = [k for k, _ in picks]; raw.scatter("opp", [o for _, o in picks])
            pts = raw.pts[-200:]
            vs_old = f" | VS 5 ITERS AGO: win {eo['win']:.0%} loss {eo['loss']:.0%} pt-diff {eo['diff']:+.1f}" if eo else ""
            print(f"[{(time.time()-t0)/60:.1f} min] it {it} saved policy.json | episodes={len(raw.pts)} mean pts/ep={np.mean([x[0]+x[1] for x in pts]) if pts else 0:.1f} | VS CPU {lv} (60s): win {ev['win']:.0%} loss {ev['loss']:.0%} pt-diff {ev['diff']:+.1f} wins took {ev['winSecs']:.0f}s{vs_old}", flush=True)
            if lv == 12:
                print("CPU win rates: " + " ".join(f"{k}:{v:.0%}" for k, v in cpu_win.items()), flush=True)
                hard = sorted(snap_win.items(), key=lambda kv: kv[1])[:5]
                if human_win:
                    hw = sorted(human_win.items(), key=lambda kv: kv[1])
                    print(f"vs human styles (league games): mean win {np.mean([v for _, v in hw]):.0%} over {len(hw)} | hardest: "
                          + " ".join(f"{k.split('.')[0]}:{v:.0%}" for k, v in hw[:5]), flush=True)
                if hard: print("hardest snapshots (it: win rate): " + " ".join(f"{k}:{v:.0%}" for k, v in hard), flush=True)
    finally:
        raw.close()


if __name__ == "__main__":
    main()
