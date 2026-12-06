

















from __future__ import annotations

import math

import numpy as np

from .tournament import MatchResult, Tournament

PRIOR = 2.0
SIM = 20000
ROUND_NAMES = {2: "Final", 4: "Semifinals", 8: "Top 8", 16: "Top 16", 32: "Top 32", 64: "Top 64"}


def round_label(n: int) -> str:
    return ROUND_NAMES.get(n, f"Top {n}")


def draw(n: int, rng: np.random.Generator, fixed: bool = False) -> list[int | None]:


    seeds = list(range(n)) if fixed else [int(x) for x in rng.permutation(n)]
    size = 1 << max(1, math.ceil(math.log2(n)))
    return [seeds[s - 1] if s <= n else None for s in Tournament.bracket_order(size)]


def run_events(n: int, events: int, play_round, seed: int = 0, fixed: bool = False, progress=None, keep: int = 8) -> dict:



    rng = np.random.default_rng(seed)
    slots = [draw(n, rng, fixed) for _ in range(events)]
    size = len(slots[0])
    rounds_total = int(math.log2(size))
    reach = np.zeros((n, rounds_total + 1), np.int64)
    met = np.zeros((n, n), np.int64)
    won = np.zeros((n, n), np.int64)
    games_won = np.zeros((n, n), np.int64)
    first_opp = np.full((events, n), -2, np.int64)
    byes = np.zeros(n, np.int64)
    brackets: list[list[dict]] = [[] for _ in range(min(keep, events))]
    notes = 0
    for t in range(n):
        reach[t, 0] = events
    r = 0
    while len(slots[0]) > 1:
        width = len(slots[0])
        label = round_label(width)
        matches, where = [], []
        for e in range(events):
            for j in range(0, width, 2):
                a, b = slots[e][j], slots[e][j + 1]
                if a is not None and b is not None:
                    matches.append((a, b))
                    where.append((e, j))
        if progress is not None:
            progress(label, r + 1, rounds_total)
        results: list[MatchResult] = play_round(matches, label) if matches else []
        res = dict(zip(where, results))
        nxt: list[list[int | None]] = []
        for e in range(events):
            row, out = [], []
            for j in range(0, width, 2):
                a, b = slots[e][j], slots[e][j + 1]
                if a is None or b is None:
                    w = a if b is None else b
                    out.append(w)
                    if w is not None:
                        if r == 0:
                            first_opp[e, w] = -1
                            byes[w] += 1
                        reach[w, r + 1] += 1
                        row.append({"a": w, "b": None})
                    continue
                m = res[(e, j)]
                w, l_ = (a, b) if m.winner == 0 else (b, a)
                met[a, b] += 1
                met[b, a] += 1
                won[w, l_] += 1
                ga = sum(1 for g in m.games if g == 0)
                games_won[a, b] += ga
                games_won[b, a] += len(m.games) - ga
                notes += bool(m.note)
                for t, o in ((a, b), (b, a)):
                    if first_opp[e, t] == -2:
                        first_opp[e, t] = o
                reach[w, r + 1] += 1
                out.append(w)
                row.append({"a": a, "b": b, "winner": w, "games": [a if g == 0 else b for g in m.games], "note": m.note})
            if e < len(brackets):
                brackets[e].append({"label": label, "matches": row})
            nxt.append(out)
        slots = nxt
        r += 1
    champions = [int(s[0]) for s in slots]
    return {"n": n, "events": events, "size": size, "rounds": rounds_total, "reach": reach, "met": met, "won": won,
            "games_won": games_won, "first_opp": first_opp, "byes": byes, "champions": champions, "brackets": brackets,
            "fixed": fixed, "notes": notes}


def pair_probs(met: np.ndarray, won: np.ndarray) -> np.ndarray:

    p = (won + PRIOR / 2) / (met + PRIOR)
    np.fill_diagonal(p, 0.5)
    return p


def bracket_free(p: np.ndarray, seed: int = 0, sims: int = SIM) -> dict:


    n = len(p)
    rng = np.random.default_rng(seed)
    size = 1 << max(1, math.ceil(math.log2(n)))
    order = np.array(Tournament.bracket_order(size)) - 1
    titles = np.zeros(n, np.int64)
    finals = np.zeros(n, np.int64)
    by_first = np.zeros((n, n + 1), np.int64)
    by_first_w = np.zeros((n, n + 1), np.int64)
    perms = np.argsort(rng.random((sims, n)), axis=1)
    for s in range(sims):
        seeds = perms[s]
        cur = [int(seeds[k]) if k < n else -1 for k in order]
        first = True
        firsts = {}
        while len(cur) > 1:
            nxt = []
            for j in range(0, len(cur), 2):
                a, b = cur[j], cur[j + 1]
                if a < 0 or b < 0:
                    w = a if b < 0 else b
                    if first and w >= 0:
                        firsts[w] = n
                else:
                    if first:
                        firsts[a], firsts[b] = b, a
                    w = a if rng.random() < p[a, b] else b
                nxt.append(w)
            if len(nxt) == 2:
                for t in nxt:
                    if t >= 0:
                        finals[t] += 1
            cur, first = nxt, False
        champ = cur[0]
        titles[champ] += 1
        for t, o in firsts.items():
            by_first[t, o] += 1
        by_first_w[champ, firsts[champ]] += 1
    return {"title": titles / sims, "final": finals / sims, "by_first_n": by_first, "by_first_w": by_first_w}


def report(raw: dict, labels: list[str], seed: int = 0) -> dict:

    n, E, R = raw["n"], raw["events"], raw["rounds"]
    reach, met, won = raw["reach"], raw["met"], raw["won"]
    p = pair_probs(met, won)
    free = bracket_free(p, seed)
    champs = np.bincount(np.array(raw["champions"]), minlength=n)
    teams = []
    for t in range(n):
        series = int(met[t].sum())
        wins = int(won[t].sum())


        cells = [(o, free["by_first_w"][t, o] / free["by_first_n"][t, o]) for o in range(n)
                 if free["by_first_n"][t, o] >= 200]
        best = max(cells, key=lambda c: c[1]) if cells else None
        worst = min(cells, key=lambda c: c[1]) if cells else None
        name = lambda o: None if o is None else ("bye" if o[0] == n else labels[o[0]])
        teams.append({
            "team": t, "label": labels[t], "titles": int(champs[t]), "title_rate": round(champs[t] / E, 4),
            "finals": int(reach[t, R - 1]) if R >= 1 else E, "semis": int(reach[t, R - 2]) if R >= 2 else None,
            "series_won": wins, "series": series, "series_rate": round(wins / series, 4) if series else None,
            "games_won": int(raw["games_won"][t].sum()), "games_lost": int(raw["games_won"][:, t].sum()),
            "byes": int(raw["byes"][t]),
            "free_title": round(float(free["title"][t]), 4), "free_final": round(float(free["final"][t]), 4),

            "field_rate": round(float((p[t].sum() - 0.5) / (n - 1)), 4),
            "best_first": {"vs": name(best), "title": round(float(best[1]), 4)} if best else None,
            "worst_first": {"vs": name(worst), "title": round(float(worst[1]), 4)} if worst else None,
        })
    order = sorted(range(n), key=lambda t: (-teams[t]["free_title"], -teams[t]["titles"], t))
    pairs = [[{"met": int(met[a, b]), "won": int(won[a, b]), "p": round(float(p[a, b]), 3)} if a != b else None for b in order] for a in order]


    spread = [(t["best_first"]["title"] - t["worst_first"]["title"], t["free_title"]) for t in teams if t["best_first"] and t["worst_first"]]
    wsum = sum(w for _, w in spread)
    brackets = [[{"label": rd["label"], "matches": [dict(m, a_label=labels[m["a"]], b_label=None if m["b"] is None else labels[m["b"]],
                                                         winner_label=labels[m["winner"]] if m.get("winner") is not None else None)
                                                    for m in rd["matches"]]} for rd in ev] for ev in raw["brackets"]]
    return {"teams": [teams[t] for t in order], "order": order, "labels": [labels[t] for t in order], "pairs": pairs,
            "events": E, "n": n, "size": raw["size"], "rounds": R, "fixed": raw["fixed"], "series": int(met.sum() // 2),
            "draw_spread": round(sum(d * w for d, w in spread) / wsum, 4) if wsum else None,
            "champions": [labels[c] for c in raw["champions"][:64]], "brackets": brackets, "replayed": int(raw["notes"]),
            "prior": PRIOR, "sims": SIM}
