(() => {
  const S = (window.skrap = { ready: false, log: [] });
  const SIM_SIG = ['resetNeutral', 'bothStanding', 'checkHealth'];
  const MATCH_SIG = ['faultReset', 'announce', 'restart'];
  if (window.__skrapNoAim)
    for (const t of ['mousemove', 'mousedown', 'pointermove'])
      window.addEventListener(t, (ev) => { if (ev.target instanceof HTMLCanvasElement) ev.stopImmediatePropagation(); }, true);
  const has = (p, names) => p && names.every((n) => Object.getOwnPropertyNames(p).includes(n));

  const AI_SIG = ['setScoreDiff', 'setStallRisk', 'setShotClock', 'decide', 'update', 'reset'];
  const CPU_FN = {
    apply: /Object\.assign\(e\.ai,/,
    base: /\.fakeBite\)\*\*\w\*\*\.7/,
    hard: /shotRead:\w+\.shotRead\[\w\]/,
    finish: /e\.ai\.goBehindDelay=/,
    cpuOverride: /^function \w+\(e,t\)\{let n=\w+\[e\];return n\?\{\.\.\.t,\.\.\.n\}:t\}$/,
    endless: /preferredDistance`\?Math\.max\(\.8/,
    boss: /shotDiscipline:0,scrambleOut:0/,
    pickPersona: /^function \w+\(e=Math\.random\)\{return (\w+)\[Math\.min\(\1\.length-1,Math\.floor\(e\(\)\*\1\.length\)\)\]\}$/,
    personaLive: /Object\.assign\(e,t\.tactics,t\.live\)/,
    cap12: /if\(e===12\)for\(let\[e,n\]of Object\.entries\(/,
  };

  S.cpu = {};
  S.discover = async () => {
    const urls = new Set([
      ...performance.getEntriesByType('resource').map((r) => r.name),
      ...[...document.querySelectorAll('link[rel=modulepreload],script[type=module]')].map((l) => l.href || l.src),
    ]);
    for (const u of urls) {
      if (!/\/assets\/[^?]+\.js/.test(u)) continue;
      let m; try { m = await import(u); } catch { continue; }
      for (const [k, v] of Object.entries(m)) {
        if (Array.isArray(v) && v[0]?.id === 'allrounder') S.cpu.styles = v;
        if (v && typeof v === 'object' && Object.isFrozen(v) && 'sprawlTiming' in v && Object.values(v).every((x) => x === 0)) S.cpu.zero = v;
        if (typeof v !== 'function') continue;
        if (has(v.prototype, SIM_SIG)) { S.Sim = v; S.simFile = u + ' export ' + k; }
        if (has(v.prototype, MATCH_SIG)) { S.Match = v; S.matchFile = u + ' export ' + k; }
        const src = Function.prototype.toString.call(v);
        for (const [name, re] of Object.entries(CPU_FN)) if (re.test(src)) S.cpu[name] = v;
      }
    }
    if (!S.Sim || !S.Match) throw new Error('discovery failed: Sim=' + !!S.Sim + ' Match=' + !!S.Match);
    S.AI = (window.__skrapAI || []).find((C) => has(C?.prototype, AI_SIG));
    const missing = [...Object.keys(CPU_FN), 'styles', 'zero'].filter((n) => !S.cpu[n]);
    S.cpuOk = !!S.AI && !missing.length;
    if (!S.cpuOk) S.log.push('game CPU unavailable: AI class ' + (S.AI ? 'found' : 'missing') + ', missing builders: ' + missing.join(','));
    const ostep = S.Sim.prototype.step;
    S.Sim.prototype.step = function (inp) {
      if (!this.__mine) {
        S.live = this; S.lastStep = performance.now(); S.liveSteps = (S.liveSteps || 0) + 1; S.cfg ||= this.cfg;
        if (S.recordHuman) humanTick(this, inp);
        if (S.override) inp = S.override(this, inp) || inp;
      }
      return ostep.call(this, inp);
    };
    if (S.AI) {
      const oai = S.AI.prototype.update;
      S.AI.prototype.update = function (...x) { if (this.__side === undefined) { S.botAt = performance.now(); S.botMe = this.me; } return oai.apply(this, x); };
    }
    const oupd = S.Match.prototype.update;
    S.Match.prototype.update = function (dt) { if (!this.__mine) S.liveMatch = this; return oupd.call(this, dt); };
    S.ready = true;
    return { sim: S.simFile, match: S.matchFile, cpu: S.cpuOk };
  };

  const ACTIONS = ['none', 'drive', 'shot', 'shotRecovery', 'miss', 'stuffed', 'sprawl', 'cover', 'snap', 'snapped', 'windup', 'fake', 'rising',
    'single', 'singled', 'finish', 'throw', 'thrown', 'crotch', 'lock', 'slide', 'slideby'];
  const POSTURES = ['standing', 'fallen', 'recovering'];
  const PHASES = ['countdown', 'active', 'scored', 'resume', 'roundBreak', 'over'];
  const SHOTS = new Set(['windup', 'shot', 'drive', 'single', 'finish', 'lock', 'crotch', 'slide', 'slideby']);
  const NOOP = [1, 1, 0, 0, 0, 0, 0, 0, 0, 0];
  S.NOOP = NOOP;
  const onehot = (list, v) => { const o = new Array(list.length + 1).fill(0); const i = list.indexOf(v); o[i < 0 ? list.length : i] = 1; return o; };
  const blank = () => ({ moveX: 0, moveZ: 0, aimX: 0, aimZ: 0, grip: false, low: false, drive: false, brace: false, headUp: false, post: false, throw: false, single: false, ankle: false, skip: false });
  S.blank = blank;
  S.toIntent = (a, sgn) => {
    const i = blank(); let mx = a[0] - 1, mz = a[1] - 1; const n = Math.hypot(mx, mz);
    if (n > 0) { mx /= n; mz /= n; }
    i.moveX = mx * sgn; i.moveZ = mz * sgn; i.drive = !!a[2]; i.brace = !!a[3]; i.grip = !!a[4]; i.low = !!a[5]; i.throw = !!a[6]; i.single = !!a[7]; i.ankle = !!a[8]; i.post = !!a[9];
    return i;
  };
  const stallLevel = (match, s) => {
    const st = match.cfg?.rules?.stalling, n = (match.stallCalls || []).some((c) => c.who === s) && st?.repeatAfter > 0 ? st.repeatAfter : st?.callAfter || 4;
    return Math.min(1, (match.stallT?.[s] || 0) / n);
  };

  S.winV = (match, me) => {
    if (match.phase === 'over' && match.result) return match.result.winner === me ? 1 : -1;
    const lead = match.score[me] - match.score[1 - me], T = match.suddenVictory ? 0 : Math.max(0, match.timeLeft ?? 0);
    return Math.tanh(0.8 * lead / Math.sqrt(0.5 * T + 0.25));
  };
  S.obs = (sim, match, me, prev = NOOP, rtt = 0) => [...S.state(sim, match, me), ...prevFeat(prev), rtt / 200];
  const prevFeat = (prev) => [prev[0] - 1, prev[1] - 1, ...prev.slice(2)];
  const WRESTLER = [
    ['x', 'z', 'y', 'vx', 'vz', 'vy', 'pelvisY', 'torsoDX', 'torsoDY', 'torsoDZ', 'yawSin', 'yawCos', 'balance', 'holdingLeg', 'hold', 'low', 'actionT', 'cooldown',
      ...POSTURES.map((p) => 'posture.' + p), 'posture.?', ...ACTIONS.map((p) => 'act.' + p), 'act.?'],
    (c, sgn) => {
      const w = c.w, m = c.motor, com = w.com(), v = w.comVel(), pel = w.pos(w.seg('pelvis')), tor = w.pos(w.seg('torso'));
      return [com.x * sgn, com.z * sgn, com.y, v.x * sgn, v.z * sgn, v.y, pel.y, (tor.x - pel.x) * sgn, tor.y - pel.y, (tor.z - pel.z) * sgn,
        Math.sin(m.yaw) * sgn, Math.cos(m.yaw) * sgn, m.balance ?? m.stability ?? 1, m.holdingLeg ? 1 : 0, m.hold ? 1 : 0, m.lowAmount || 0,
        Math.min(1, (m.actionT || 0) / 2), Math.min(1, m.cooldown || 0), ...onehot(POSTURES, m.posture), ...onehot(ACTIONS, m.action)];
    }];
  const WRESTLER2 = [
    ['postUp', 'sliding', 'scramble', 'peekFake', 'postedShot'],
    (c) => { const m = c.motor; return [m.postUp ? 1 : 0, (m.slideT ?? -1) >= 0 ? 1 : 0, (m.scrambleT ?? -1) >= 0 ? 1 : 0, (m.peekFakeT ?? -1) >= 0 ? 1 : 0, m.postedShot ? 1 : 0]; }];
  const per = (who, [names, fn]) => [names.map((n) => who + '.' + n), (x) => fn(who === 'me' ? x.A : x.B, x.sgn)];
  const hand = (x, c, side, ref) => { const h = c.w.handPoint(side), p = ref.w.pos(ref.w.seg('pelvis')); return [(h.x - p.x) * x.sgn, h.y - p.y, (h.z - p.z) * x.sgn]; };
  const xyz = (p) => [p + '.x', p + '.y', p + '.z'];
  const FEATS = [
    per('me', WRESTLER), per('opp', WRESTLER),
    [['gap.x', 'gap.z', 'gap'], (x) => [x.b[0] - x.a[0], x.b[1] - x.a[1], Math.hypot(x.b[0] - x.a[0], x.b[1] - x.a[1])]],
    [[...xyz('handL.me'), ...xyz('handR.me'), ...xyz('handL.opp'), ...xyz('handR.opp'), ...xyz('oppHandL.me'), ...xyz('oppHandR.me')],
      (x) => [...hand(x, x.A, 0, x.A), ...hand(x, x.A, 1, x.A), ...hand(x, x.A, 0, x.B), ...hand(x, x.A, 1, x.B), ...hand(x, x.B, 0, x.A), ...hand(x, x.B, 1, x.A)]],
    [['me.edge', 'opp.edge'], (x) => { const R = S.cfg.mat.radius; return [(R - Math.hypot(x.a[0], x.a[1])) / R, (R - Math.hypot(x.b[0], x.b[1])) / R]; }],
    [['lead', 'leadTech', 'timeFrac', 'time', 'secs', 'techMargin', 'suddenVictory'],
      (x) => [x.lead / 5, x.lead / x.tm, x.tl / x.secs, x.tl / 180, x.secs / 180, x.tm / 15, x.match.suddenVictory ? 1 : 0]],
    [[...PHASES.map((p) => 'phase.' + p), 'phase.?'], (x) => onehot(PHASES, x.match.phase)],
    [['quiet', 'clock.me', 'clock.opp', 'clockLeft', 'clockLeft5', 'clock.leading', 'stall.me', 'stall.opp'], (x) => {
      const m = x.match, cc = m.clockCalls || [], leading = m.clockWho >= 0 && cc.length && cc[cc.length - 1].reason === 'leading' ? 1 : 0;
      return [Math.min(1, (m.quietT || 0) / 30), m.clockWho === x.me ? 1 : 0, m.clockWho === 1 - x.me ? 1 : 0, (m.clockLeft || 0) / 20,
        Math.min(1, (m.clockLeft || 0) / 5), leading, stallLevel(m, x.me), stallLevel(m, 1 - x.me)];
    }],
    [['winV', 'time15', 'time5'], (x) => [S.winV(x.match, x.me), Math.min(1, x.tl / 15), Math.min(1, x.tl / 5)]],
    per('me', WRESTLER2), per('opp', WRESTLER2),
  ];
  S.state = (sim, match, me) => {
    const sgn = me === 0 ? 1 : -1, A = sim.c[me], B = sim.c[1 - me], F = match.format || {};
    const x = { sim, match, me, sgn, A, B, a: WRESTLER[1](A, sgn), b: WRESTLER[1](B, sgn), tl: match.timeLeft ?? 0, secs: F.seconds || 180,
      tm: F.techMargin || 10, lead: match.score[me] - match.score[1 - me] };
    const o = [];
    for (const [names, fn] of FEATS) {
      const v = names[0] === 'me.x' ? x.a : names[0] === 'opp.x' ? x.b : fn(x);
      if (v.length !== names.length) throw new Error(`obs feature ${names[0]}: ${v.length} values for ${names.length} names`);
      for (const y of v) o.push(y);
    }
    return o;
  };
  S.obsNames = () => [...FEATS.flatMap(([n]) => n), 'prev.mx', 'prev.mz', 'prev.shoot', 'prev.sprawl', 'prev.snap', 'prev.fake', 'prev.throw',
    'prev.single', 'prev.ankle', 'prev.post', 'ping'];

  S.envs = [];
  S.make = (n, seconds = 0, nLeague = 0) => {
    S.envs.forEach((e) => { try { e.sim.dispose(); } catch {} });
    S.envs = [];
    for (let i = 0; i < n; i++) S.envs.push(Object.assign(S.newEnv(seconds, true), { league: i >= n - nLeague }));
    return S.observe();
  };
  S.LAG = true;
  const lagProfile = () => {
    if (!S.LAG) return { rtt: 0, act: [0, 0], obs: [0, 0] };
    const rtt = Math.random() * 200, owl = rtt / 2 / (1000 / 120);
    const side = () => Math.max(0, Math.round((Math.max(0, owl - 3) + Math.random() * 3) / 6));
    return { rtt, act: [3 + Math.floor(Math.random() * 7), 3 + Math.floor(Math.random() * 7)], obs: [side(), side()] };
  };
  S.SITU = 0.3;
  const situate = (match, tm) => {
    const secs = match.format.seconds, lead = [1, 1, 2, 3, 3, 3, 4, 6][Math.floor(Math.random() * 8)];
    if (lead >= tm) return;
    const base = Math.random() < 0.5 ? 0 : 3 * Math.floor(Math.random() * 3), who = Math.random() < 0.5 ? 0 : 1;
    match.score[who] = base + lead; match.score[1 - who] = base;
    match.timeLeft = Math.min(secs, 4 + Math.random() * 36);
  };
  S.newEnv = (seconds, situational = false) => {
    const sim = new S.Sim(S.cfg, 'arcade'); sim.__mine = true;
    const match = new S.Match(S.cfg, sim);
    let secs = seconds, r = Math.random();
    if (!secs) secs = r < 0.35 ? 30 : r < 0.65 ? 60 : r < 0.85 ? 120 : 180;
    const tm = Math.random() < 0.5 ? 10 : 15;
    if (S.Match.fullFormat) { match.format = S.Match.fullFormat(S.cfg, { seconds: secs, periods: 1, techMargin: tm }); match.timeLeft = secs; }
    match.matOn = false;
    match.stallingOn = true;
    if (situational && Math.random() < S.SITU) situate(match, tm);
    const e = { sim, match, steps: 0, max: (secs + 45) * 120, prev: [NOOP, NOOP], lag: lagProfile(), q: [[], []], cur: [blank(), blank()] };
    e.hist = [[S.state(sim, match, 0)], [S.state(sim, match, 1)]];
    e.v = S.winV(match, 0);
    return e;
  };
  S.seen = (e, s) => { const h = e.hist[s]; return [...h[Math.max(0, h.length - 1 - e.lag.obs[s])], ...prevFeat(e.prev[s]), e.lag.rtt / 200]; };
  S.observe = () => S.envs.map((e) => [S.seen(e, 0), S.seen(e, 1)]);
  S.advance = (e, acts, skip) => {
    const live = e.match.phase === 'active';
    if (!live) acts = [NOOP, NOOP];
    for (let s = 0; s < 2; s++) e.q[s].push({ t: e.steps + e.lag.act[s], i: S.toIntent(acts[s], s === 0 ? 1 : -1) });
    e.prev = acts;
    const out = runSubsteps(e, skip);
    for (let s = 0; s < 2; s++) { const h = e.hist[s]; h.push(S.state(e.sim, e.match, s)); if (h.length > 3) h.shift(); }
    return out;
  };
  const down = (c) => (c.motor.posture === 'standing' ? 0 : 1);
  S.loadOpp = (p) => { S.opp = p; S.oppPolicy = p && !p.cpu ? p : null; };

  const CPU_ENDLESS = { 10: 20, 11: 25, 12: 50 };
  S.cpuCfg = (c) => {
    if (!S.cpuOk) throw new Error('game CPU unavailable: ' + S.log.join('; '));
    const G = S.cpu, cfg = structuredClone(S.cfg);
    let ai, persona = null;
    if (c <= 9) {
      const L = Math.round(1 + (Math.min(9, Math.max(1, c)) - 1) * 9 / 8);
      ai = c >= 5 ? { ...G.zero, ...G.hard(L) } : { ...G.base(L), ...G.zero };
    } else {
      if (c >= 12) persona = G.pickPersona();
      ai = G.cpuOverride(c, persona ? G.boss(persona) : G.endless(CPU_ENDLESS[c] || 50, G.styles[0]));
    }
    G.apply(cfg, ai); G.finish(cfg);
    if (persona) { G.personaLive(cfg.ai, persona); G.cap12(c, cfg.ai); }
    return cfg;
  };
  S.newAI = (sim, side, c) => {
    const ai = new S.AI(sim.c[side], sim.c[1 - side], S.cpuCfg(c), (Math.random() * 1e9) | 0);
    ai.setStats?.(null);
    return Object.assign(ai, { __side: side, __live: false });
  };
  const aiIntent = (ai, sim, match) => {
    if (match.phase !== 'active') { ai.__live = false; return blank(); }
    if (!ai.__live) { ai.reset(); ai.__live = true; }
    const s = ai.__side;
    ai.setScoreDiff(match.score[s] - match.score[1 - s]);
    ai.setStallRisk(match.stallRisk(s)); ai.setShotClock(match.shotClockLeft(s));
    return { ...ai.update(sim.time, sim.dt) };
  };
  const RW = (S.RW = { pts: 0.05, win: 4, fast: 0.5, down: 0.002, edge: 0.01, out: 0.2, close: 0.05, stall: 0.01, quiet: 0.005, whiff: 0.05 });

  const runSubsteps = (e, skip) => {
    const out = [false, false];
    for (let j = 0; j < skip; j++) {
      for (let s = 0; s < 2; s++) while (e.q[s].length && e.q[s][0].t <= e.steps) e.cur[s] = e.q[s].shift().i;
      const i = e.match.phase === 'active' ? [e.cur[0], e.cur[1]] : [blank(), blank()];
      if (e.ai) i[e.ai.__side] = aiIntent(e.ai, e.sim, e.match);
      e.sim.step(i); e.match.update(e.sim.dt); e.steps++;
      const so = e.match.stepoutT; if (so) { if (so[0] > 0) out[0] = true; if (so[1] > 0) out[1] = true; }
      if (e.sim.checkHealth()) e.match.faultReset();
      if (e.match.phase === 'over') break;
    }
    return out;
  };

  S.step = (actions, skip = 6, seconds = 0) => {
    const rew = [], done = [], info = [];
    S.envs.forEach((e, k) => {
      let a1 = actions[k][1];
      if (e.league && e.oppFor !== S.opp) { e.oppFor = S.opp; e.ai = S.opp?.cpu ? S.newAI(e.sim, 1, S.opp.cpu) : null; }
      if (e.league) a1 = S.oppPolicy ? S.actP(S.oppPolicy, S.seen(e, 1)) : NOOP;
      const acts = [actions[k][0], a1];
      const live0 = e.match.phase === 'active';
      const whiff = [0, 1].map((s) => (live0 && acts[s][3] && !e.prev[s][3] && !SHOTS.has(e.sim.c[1 - s].motor.action) ? 1 : 0));
      const s0 = [e.match.score[0], e.match.score[1]];
      const out = S.advance(e, acts, skip);
      const d = [down(e.sim.c[0]), down(e.sim.c[1])];
      const live = e.match.phase === 'active';
      const com = [e.sim.c[0].w.com(), e.sim.c[1].w.com()], R = S.cfg.mat.radius;
      const dist = Math.hypot(com[0].x - com[1].x, com[0].z - com[1].z);
      const edge = com.map((c) => Math.max(0, Math.min(1, (Math.hypot(c.x, c.z) - (R - 1.0)) / 1.0)));
      const shape = [-RW.whiff * whiff[0], -RW.whiff * whiff[1]];
      if (live) {
        const close = !d[0] && !d[1] && dist > 1.2 && e.prevDist != null ? RW.close * Math.max(-0.05, Math.min(0.05, e.prevDist - dist)) : 0;
        const quiet = RW.quiet * Math.min(1, (e.match.quietT || 0) / 10);
        for (let s = 0; s < 2; s++)
          shape[s] += RW.down * (d[1 - s] - d[s]) + RW.edge * (edge[1 - s] - edge[s]) + RW.out * (out[1 - s] - out[s]) + close
            - quiet - (e.match.stallingOn ? RW.stall * stallLevel(e.match, s) : 0);
      }
      e.prevDist = dist;
      const ds = [e.match.score[0] - s0[0], e.match.score[1] - s0[1]];
      const over = e.match.phase === 'over', trunc = !over && e.steps > e.max;
      const v = S.winV(e.match, 0), dv = v - e.v; e.v = v;
      const win = over ? Math.sign(e.match.score[0] - e.match.score[1]) : 0;
      const fast = win ? win * RW.fast * Math.max(0, Math.min(1, (e.match.timeLeft ?? 0) / e.match.format.seconds)) : 0;
      const r = [RW.pts * (ds[0] - ds[1]) + RW.win * dv + fast + shape[0], RW.pts * (ds[1] - ds[0]) - RW.win * dv - fast + shape[1]];
      rew.push(r); done.push(over || trunc);
      const inf = { score: [...e.match.score], win, secs: e.match.format.seconds };
      if (trunc) { inf.trunc = true; inf.term = [S.seen(e, 0), S.seen(e, 1)]; }
      info.push(inf);
      if (over || trunc) { try { e.sim.dispose(); } catch {} S.envs[k] = Object.assign(S.newEnv(seconds, true), { league: e.league }); }
    });
    return { obs: S.observe(), rew, done, info };
  };

  S.evalVs = (opp, n = 8, seconds = 60, skip = 6, rec = null) => {
    const envs = Array.from({ length: n }, () => S.newEnv(seconds)); let w = 0, l = 0, diff = 0, fin = 0, wt = 0;
    if (opp?.cpu) envs.forEach((e, k) => { e.ai = S.newAI(e.sim, 1 - (k % 2), opp.cpu); });
    const rnd = () => [Math.floor(Math.random() * 3), Math.floor(Math.random() * 3), ...Array.from({ length: 8 }, () => (Math.random() < 0.1 ? 1 : 0))];
    for (let t = 0; t < 400 * 120 / skip && fin < n; t++) envs.forEach((e, k) => {
      if (e.done) return; const me = k % 2, act = [null, null];
      act[me] = S.act(S.seen(e, me));
      act[1 - me] = opp?.cpu ? NOOP : opp ? S.actP(opp, S.seen(e, 1 - me)) : rnd();
      const o = rec && e.match.phase === 'active' ? S.seen(e, me) : null;
      S.advance(e, act, skip);
      if (o) rec.push({ m: k, t, o, a: act[me], s: [e.match.score[me], e.match.score[1 - me]] });
      if (e.match.phase === 'over' || e.steps > e.max) { e.done = true; fin++; const d = e.match.score[me] - e.match.score[1 - me]; diff += d; if (d > 0) { w++; wt += e.match.format.seconds - Math.max(0, e.match.timeLeft ?? 0); } else if (d < 0) l++; }
    });
    envs.forEach((e) => { try { e.sim.dispose(); } catch {} });
    return { win: w / n, loss: l / n, diff: diff / n, winSecs: w ? wt / w : 0 };
  };
  S.evalRandom = (n = 8, seconds = 60, skip = 6) => S.evalVs(null, n, seconds, skip);
  S.record = (opp, n = 8, seconds = 60) => { const rec = []; const r = S.evalVs(opp, n, seconds, S.policy?.skip || 6, rec); return { result: r, names: S.obsNames(), rows: rec }; };

  S.greedy = false;
  S.loadPolicy = (p) => { S.policy = p; };
  S.act = (o) => S.actP(S.policy, o, S.greedy);
  S.logits = (P, o) => {
    if (P.obs) {
      if (!P.__map) { const names = S.obsNames(), at = new Map(names.map((n, i) => [n, i])); P.__map = P.obs.map((n) => at.get(n) ?? -1); P.__same = P.obs.join() === names.join(); }
      if (!P.__same) o = P.__map.map((i, j) => (i < 0 ? P.mean[j] : o[i]));
    }
    if (P.mean) {
      if (P.mean.length !== o.length) throw new Error(`policy.json expects ${P.mean.length} obs, hook.js makes ${o.length}: retrain (obs layout changed, policy has no obs names)`);
      o = o.map((v, i) => (P.var[i] < 1e-6 ? 0 : Math.max(-10, Math.min(10, (v - P.mean[i]) / Math.sqrt(P.var[i] + 1e-8)))));
    }
    let x = o;
    P.layers.forEach((L, i) => {
      x = L.W.map((row, r) => row.reduce((s, w, c) => s + w * x[c], L.b[r]));
      if (i < P.layers.length - 1) x = x.map(Math.tanh);
    });
    return x;
  };
  S.actP = (P, o, greedy = false) => {
    const x = S.logits(P, o), a = []; let off = 0;
    for (const n of P.heads) {
      let best = 0;
      for (let i = 1; i < n; i++) if (x[off + i] > x[off + best]) best = i;
      if (!greedy) {
        const p = []; let z = 0;
        for (let i = 0; i < n; i++) { p.push(Math.exp(x[off + i] - x[off + best])); z += p[i]; }
        let u = Math.random() * z; best = n - 1;
        for (let i = 0; i < n; i++) { u -= p[i]; if (u <= 0) { best = i; break; } }
      }
      a.push(best); off += n;
    }
    return a;
  };

  S.watch = (sides, skip = S.policy?.skip || 6) => {
    let n = 0, acts = {};
    S.override = (sim, inp) => {
      if (sim !== S.live || !S.liveMatch || !S.policy || S.liveMatch.phase !== 'active') { acts = {}; n = 0; return; }
      if (n++ % skip === 0) for (const s of sides) acts[s] = S.act(S.obs(sim, S.liveMatch, s, acts[s] || S.NOOP));
      const out = [inp[0], inp[1]];
      for (const s of sides) out[s] = S.toIntent(acts[s], s === 0 ? 1 : -1);
      return out;
    };
  };
  S.unwatch = () => { S.override = null; };

  S.mySide = () => {
    const has = (c) => {
      const el = document.querySelector(`.side.${c}`);
      return !!el?.classList.contains('you');
    };
    return has('blue') ? 0 : has('red') ? 1 : null;
  };
  const FOCUSABLE = 'button, a[href], input, select, textarea, [tabindex]';
  S.gameHasKeys = () => {
    if (document.visibilityState !== 'visible' || !document.hasFocus()) return false;
    for (const s of document.querySelectorAll('.screen.show')) if (s.getClientRects().length && s.querySelector(FOCUSABLE)) return false;
    for (const id of ['result', 'leave']) { const e = document.getElementById(id); if (e && e.style.display === 'flex') return false; }
    const el = document.activeElement;
    return !(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement || el?.isContentEditable);
  };
  S.livePing = () => {
    const m = /PING\s+(\d+)\s*ms/i.exec(document.getElementById('net')?.textContent || '');
    if (m) S.lastPing = +m[1];
    return Math.min(200, S.lastPing || 0);
  };
  S.decide = () => {
    const side = S.mySide();
    if (!S.gameHasKeys()) { S.livePrev = null; return []; }

    const m = S.liveMatch;
    if (side !== null && m?.replayHeld && !(m.replayVotes & (1 << side))) { S.livePrev = null; return (S.skipTap = !S.skipTap) ? ['KeyQ'] : []; }
    if (side === null || !S.live || !S.liveMatch || !S.policy || performance.now() - (S.lastStep || 0) > 500 || S.liveMatch.phase !== 'active') { S.livePrev = null; return []; }
    const skip = S.policy.skip || 6, t = S.live.time, due = skip * S.live.dt - 1e-6;
    if (!S.livePrev || t - S.liveDecidedT >= due || t < S.liveDecidedT - 1) {
      S.livePrev = S.act(S.obs(S.live, S.liveMatch, side, S.livePrev || S.NOOP, S.livePing())); S.liveDecidedT = t;
    }
    const a = S.livePrev, k = [];
    if (a[0] === 2) k.push('KeyD'); if (a[0] === 0) k.push('KeyA'); if (a[1] === 2) k.push('KeyS'); if (a[1] === 0) k.push('KeyW');
    const btn = ['Space', 'ShiftLeft', 'KeyE', 'KeyQ', 'KeyR', 'KeyC', 'KeyX', 'KeyF'];
    for (let i = 0; i < btn.length; i++) if (a[2 + i]) k.push(btn[i]);
    return k;
  };

  S.recordHuman = false; S.humanDone = []; S.hr = null;
  S.vsBot = () => !!S.live && performance.now() - (S.botAt || -1e9) < 1000 && S.live.c?.some((c) => c === S.botMe);
  S.online = () => { const n = document.getElementById('net'); return !!n && n.style.display !== 'none'; };
  const fromIntent = (i, sgn) => {
    const d = (v) => (v > 0.3 ? 2 : v < -0.3 ? 0 : 1);
    return [d(i.moveX * sgn), d(i.moveZ * sgn), +!!i.drive, +!!i.brace, +!!i.grip, +!!i.low, +!!i.throw, +!!i.single, +!!i.ankle, +!!i.post];
  };
  const endHuman = () => {
    const h = S.hr; S.hr = null;
    if (!h) return;
    if (h.rows.size < 100 || h.opp === null) {
      S.humanDone.push({ dropped: h.opp === null ? 'side never known (mySide null / match never active)' : 'too short', n: h.rows.size, phase: h.match.phase });
      return;
    }
    if (h.online < h.rows.size / 2) h.bot = true;
    if (h.bot) { S.humanDone.push({ bot: true, n: h.rows.size, score: [h.match.score[h.opp], h.match.score[1 - h.opp]] }); return; }
    const ticks = [...h.rows.keys()].sort((a, b) => a - b), m = h.match;
    S.humanDone.push({ v: 1, at: Date.now(), names: S.obsNames(), skip: h.skip, score: [m.score[h.opp], m.score[1 - h.opp]],
      rows: ticks.map((t) => ({ t, ...h.rows.get(t) })) });
  };
  const humanTick = (sim, inp) => {
    const m = S.liveMatch;
    if (!m) return;
    if (m !== S.hr?.match) { endHuman(); S.hr = { match: m, rows: new Map(), opp: null, skip: S.policy?.skip || 6, online: 0, bot: false }; }
    if (m.phase !== 'active' || !inp?.[0] || !inp?.[1]) return;
    if (S.vsBot()) S.hr.bot = true;
    const h = S.hr, tick = Math.round(sim.time / sim.dt);
    if (tick % h.skip) return;
    if (h.opp === null) { const me = S.mySide(); if (me === null) return; h.opp = 1 - me; }
    const o = h.opp, prev = h.rows.get(tick - h.skip)?.a || NOOP;
    if (!h.rows.has(tick) && S.online()) h.online++;
    h.rows.set(tick, { o: S.obs(sim, m, o, prev, S.livePing()), a: fromIntent(inp[o], o === 0 ? 1 : -1) });
  };
  S.takeHuman = (force = false) => {
    if (S.hr && (force || S.hr.match.phase === 'over' || performance.now() - (S.lastStep || 0) > 5000)) endHuman();
    const d = S.humanDone; S.humanDone = []; return d;
  };

  S.hostCfg = null; S.room = null; S.banned = new Map(); S.hostLog = []; S.hostWait = null;
  const who = (p) => p?.userId || 'name:' + (p?.name || '?');
  const patchRoom = () => {
    const R = window.__skrapRoom;
    if (!R) return false;
    if (R.prototype.__skrap) return true;
    R.prototype.__skrap = true;
    const orm = R.prototype.onRoomMessage;
    R.prototype.onRoomMessage = function (e) {
      S.room = this;
      if (e?.t === 'hello' && this.isHost && S.hostCfg && (S.banned.get(who(e.player)) || 0) > Date.now()) {
        this.room?.send({ t: 'full', to: e.from }).catch(() => {});
        return;
      }
      return orm.call(this, e);
    };
    for (const m of ['wireRoom', 'sendMe']) { const o = R.prototype[m]; R.prototype[m] = function (...a) { S.room = this; return o.apply(this, a); }; }
    return true;
  };
  const kick = (r, why, banMin) => {
    const p = r.peer;
    if (banMin > 0) S.banned.set(who(p), Date.now() + banMin * 60e3);
    r.room?.send({ t: 'full', to: p.id }).catch(() => {});
    r.peerGone(`${p.name} ${why}.`, 'skrap_kick');
    S.hostLog.push(`kicked ${p.name}: ${why}` + (banMin > 0 ? ` (blocked ${banMin} min)` : ''));
  };
  S.hostTick = () => {
    const c = S.hostCfg, r = S.room;
    if (!c || !patchRoom() || !r?.isHost) return S.hostLog.splice(0);
    const now = r.now(), p = r.peer, over = document.getElementById('result')?.style.display === 'flex';
    if (r.mat && r.phase !== 'match' && r.phase !== 'starting') r.setMat(false);
    if (!p) { S.hostWait = null; return S.hostLog.splice(0); }

    const between = r.phase === 'room' || (r.rematchMine && !over);
    if (between && c.maxMin > 0 && now - r.seatedAt >= c.maxMin * 60e3) { kick(r, `hit the ${c.maxMin} min limit`, c.banMin); return S.hostLog.splice(0); }
    const wait = r.phase === 'room' && r.connected && !p.ready ? 'ready' + r.matchNo : r.rematchMine && !r.rematchPeer && !over ? 'rematch' + r.matchNo : null;
    if (wait !== S.hostWait?.k) S.hostWait = wait && { k: wait, t: now };
    else if (wait && c.idleSec > 0 && now - S.hostWait.t >= c.idleSec * 1e3) { kick(r, `did not ${wait.startsWith('ready') ? 'ready up' : 'accept the rematch'} in ${c.idleSec}s`, 0); return S.hostLog.splice(0); }
    if (r.phase === 'room' && r.connected && !r.me?.ready) r.setReady(true);
    if (over && !r.rematchMine && now - (S.hostClickAt || 0) > 2000) {
      const b = document.querySelector('#rb button.primary:not([disabled])');
      if (b) { S.hostClickAt = now; b.click(); }
    }
    return S.hostLog.splice(0);
  };
})();
