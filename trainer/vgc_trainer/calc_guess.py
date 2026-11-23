














from __future__ import annotations

from collections import Counter, defaultdict

from .formats import is_champions
from .search import FALLBACK_SPREAD, _spread


def NATURE_SHOWN(fmt: str | None) -> bool:

    return is_champions(fmt)


def _most_common_but(c: Counter, own) -> tuple | None:
    c = c.copy()
    c[own] -= 1
    c = +c
    return c.most_common(1)[0][0] if c else None


def guess_tables(teams: list[list[dict]], formats: list[str | None]) -> list[list[tuple[str, tuple[int, ...], str]]]:

    by_format: dict[str | None, list[int]] = defaultdict(list)
    for i, f in enumerate(formats):
        by_format[f].append(i)
    out: list[list[tuple[str, tuple[int, ...], str]]] = [[] for _ in teams]
    for fmt, idx in by_format.items():
        shown = NATURE_SHOWN(fmt)
        group = [teams[i] for i in idx]
        spreads: dict[str, Counter] = defaultdict(Counter)
        points_by_nature: dict[tuple[str, str], Counter] = defaultdict(Counter)
        points_any: dict[str, Counter] = defaultdict(Counter)
        abilities: dict[str, Counter] = defaultdict(Counter)
        for t in group:
            for st in t:
                sp = _spread(st)
                spreads[st["species"]][sp] += 1
                points_by_nature[st["species"], sp[0]][sp[1]] += 1
                points_any[st["species"]][sp[1]] += 1
                if st.get("ability"):
                    abilities[st["species"]][st["ability"]] += 1
        for i, t in zip(idx, group):
            row = []
            for k in range(6):
                nature, points, ability = FALLBACK_SPREAD[0], FALLBACK_SPREAD[1], ""
                if k < len(t):
                    own = _spread(t[k])
                    if shown:
                        nature = own[0]
                        points = (_most_common_but(points_by_nature[t[k]["species"], own[0]], own[1])
                                  or _most_common_but(points_any[t[k]["species"]], own[1]) or FALLBACK_SPREAD[1])
                    else:
                        nature, points = _most_common_but(spreads[t[k]["species"]], own) or FALLBACK_SPREAD
                    c = abilities[t[k]["species"]].copy()
                    if t[k].get("ability"):
                        c[t[k]["ability"]] -= 1
                    c = +c
                    ability = c.most_common(1)[0][0] if c else ""
                row.append((nature, tuple(int(x) for x in points), ability))
            out[i] = row
    return out
