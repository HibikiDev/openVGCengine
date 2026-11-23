









from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np
import torch

from vgc_trainer.showdown.requests import PASS_ACTION

from .labels import describe



_FAINTED, _HP = 4, 5
_MOVE = 1


def _line(sheet: list[dict], bring: list[int], foe_sheet: list[dict], foe_bring: list[int], joint: np.ndarray) -> str:

    names = [sheet[i].get("species") for i in bring]
    foe = [foe_sheet[i].get("species") for i in foe_bring[:2]]
    parts = []
    for slot in (0, 1):
        a, mega = int(joint[slot, 0]), bool(joint[slot, 1])
        if a == PASS_ACTION:
            continue
        mon = sheet[bring[slot]]
        moves = [m if isinstance(m, str) else m.get("name", "") for m in (mon.get("moves") or [])]
        parts.append(f"{names[slot]}: {describe(a, moves, foe, names[1 - slot], names, mega)}")
    return " · ".join(parts)


@torch.inference_mode()
def turn1_engine(agent, mine: list[dict], theirs: list[dict], my_bring: list[int], their_bring: list[int], games: int = 16,
                 seed: int = 0, fmt: str | None = None, arm: dict | None = None) -> dict:



    from vgc_trainer.env import VecEnv
    from vgc_trainer.batch import Batch, side_actions

    from .h2h import make_searcher
    dev = agent.dev
    n = games
    bring = np.tile(np.array([[list(my_bring), list(their_bring)]], np.int64), (n, 1, 1))
    env = VecEnv(n, [mine, theirs], seed=seed, bring_fn=lambda idx, pairs: bring[idx],
                 pair_fn=lambda k: np.tile(np.array([0, 1]), (k, 1)), formats=[fmt] * 2 if fmt else None)
    env.reset_battles(np.arange(n))
    env.refresh()
    searcher = make_searcher(agent, env, dev, seed, arm=arm, tool="turn1")
    gen = torch.Generator(device=dev)
    gen.manual_seed(seed)
    b = Batch(env, dev)
    with torch.autocast(dev.type, dtype=torch.float16, enabled=dev.type == "cuda"):
        s = agent.policy.act(b.inputs(), b.bits, b.mega, b.min_switches, gen, 1.0)
    acts = side_actions(s["actions"].cpu().numpy(), n)
    sheets, brings = (mine, theirs), (list(my_bring), list(their_bring))
    lines: dict[int, dict[str, list[float]]] = {0: defaultdict(list), 1: defaultdict(list)}
    for side in (0, 1):
        live = env.masks.to_move[:, side] & (env.status == -1) & (env.masks.min_switches[:, side] == 0)
        idx = np.flatnonzero(live)
        if not len(idx):
            continue
        cand, q, _ = searcher.evaluate(side, idx)
        best = q.argmax(-1)
        acts[idx, side] = cand[np.arange(len(idx)), best]
        for r in range(len(idx)):
            text = _line(sheets[side], brings[side], sheets[1 - side], brings[1 - side], cand[r, best[r]])
            lines[side][text].append(float(q[r, best[r]]))
    env.step(acts)
    env.refresh()
    o = env.obs[0]
    first = []
    kos = {0: Counter(), 1: Counter()}
    hp = {0: defaultdict(list), 1: defaultdict(list)}
    for g in range(n):
        ev = np.asarray(o.history[g]).reshape(-1, 5)
        mv = [e for e in ev if int(e[0]) == _MOVE and int(e[4]) == 1]
        if mv:
            first.append(int(mv[0][1]) < 6)
        feats = np.asarray(o.mon_features[g])
        for tok in range(12):
            side, k = (0, tok) if tok < 6 else (1, tok - 6)
            if k not in brings[side][:2] and feats[tok, _HP] >= 0.999:
                continue
            sp = sheets[side][k].get("species")
            if feats[tok, _FAINTED] > 0.5:
                kos[side][sp] += 1
            hp[side][sp].append(float(feats[tok, _HP]))

    def table(side: int) -> list[dict]:
        rows = [{"line": k, "chosen": len(v), "q": round(sum(v) / len(v), 3)} for k, v in lines[side].items()]
        return sorted(rows, key=lambda r: (-r["chosen"], -r["q"]))

    return {"n": n, "a": table(0), "b": table(1), "a_first": (sum(first) / len(first)) if first else None,
            "a_kos": kos[1].most_common(), "b_kos": kos[0].most_common(),
            "a_hp": {k: round(sum(v) / len(v), 2) for k, v in hp[0].items()}, "b_hp": {k: round(sum(v) / len(v), 2) for k, v in hp[1].items()}}
