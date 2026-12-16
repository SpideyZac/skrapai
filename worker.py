import traceback
from playwright.sync_api import sync_playwright
from common import boot


def run(conn, n, n_league, seconds):
    try:
        with sync_playwright() as p:
            b, pg = boot(p)
            conn.send(("ok", {"obs": pg.evaluate(f"skrap.make({n},{seconds},{n_league})"), "names": pg.evaluate("skrap.obsNames()")}))
            while True:
                cmd, arg = conn.recv()
                if cmd == "step":
                    conn.send(("ok", pg.evaluate("([a,s,sec])=>skrap.step(a,s,sec)", arg)))
                elif cmd == "policy":
                    pg.evaluate("p=>skrap.loadPolicy(p)", arg); conn.send(("ok", None))
                elif cmd == "opp":
                    pg.evaluate("p=>skrap.loadOpp(p)", arg); conn.send(("ok", None))
                elif cmd == "eval":
                    n_eval, skip, opp = arg
                    conn.send(("ok", pg.evaluate("([o,n,k])=>skrap.evalVs(o,n,60,k)", [opp, n_eval, skip])))
                elif cmd == "close":
                    break
            b.close()
    except (EOFError, KeyboardInterrupt):
        pass
    except Exception:
        try: conn.send(("err", traceback.format_exc()))
        except Exception: pass
