



import json
from pathlib import Path

import numpy as np

from .env import VecEnv, load_entries, load_team_file


def menu_env(cfg_path: str, n: int, seed: int) -> VecEnv:

    cfg = json.loads(Path(cfg_path).read_text(encoding="utf8"))
    entries = load_entries(split=(cfg.get("teams") or ["train"])[0])
    n_live, groups, rate = len(entries), [], float(cfg.get("generated_rate") or 0.0)
    for spec in cfg.get("format_teams") or []:
        paths, share = spec.rsplit(":", 1)
        path, _, gen_path = paths.partition("+")
        group = load_team_file(path)
        idx = np.arange(len(entries), len(entries) + len(group))
        entries += group
        gen_idx = None
        if gen_path:
            gen = load_team_file(gen_path)
            gen_idx = np.arange(len(entries), len(entries) + len(gen))
            entries += gen
        groups.append((idx, float(share), gen_idx))
        print(f"menu: {len(group)} teams from {path} at {float(share):.1%}" + (f" (+{len(gen_idx)} generated)" if gen_idx is not None else ""))
    rng = np.random.default_rng(seed + 11)

    def pair_fn(k: int) -> np.ndarray:
        pairs = rng.integers(0, n_live, size=(k, 2))
        u, lo = rng.random(k), 0.0
        for idx, share, gen_idx in groups:
            hit = (u >= lo) & (u < lo + share)
            drawn = rng.choice(idx, size=(int(hit.sum()), 2))
            if gen_idx is not None:
                side_gen = rng.random(drawn.shape) < rate
                drawn[side_gen] = rng.choice(gen_idx, size=int(side_gen.sum()))
            pairs[hit] = drawn
            lo += share
        return pairs
    return VecEnv(n, [e["sets"] for e in entries], seed=seed, pair_fn=pair_fn, formats=[e.get("format") for e in entries])
