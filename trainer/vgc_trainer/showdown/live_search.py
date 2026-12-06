








from __future__ import annotations

import copy
import json
import random
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch
import vgc_engine as ve

from ..canonical import bare
from ..env import Masks, Observation, load_teams, read_masks
from ..formats import REGULATIONS, newest_first
from ..model import load_weights
from ..preview import N_OUTCOMES, outcome_probs
from ..search import OneStepSearch, guessed_spreads
from .agent import CLOSER_MIN_TURN, sheet_tokens
from .requests import PASS_ACTION, SWITCH_BASE, TARGET_ALLY, RequestMasks
from .snapshot import Unsupported, party_order, snapshot
from .tracker import Tracker

_CORPUS: list[list[dict]] | None = None
STANDINGS = Path(__file__).resolve().parents[3] / "tools/corpus/out/standings-sets-v2.json"

SV_TEAMS = {f: Path(__file__).resolve().parents[3] / f"tools/corpus/out/teams-sv-{r}.json"
            for f, r in (("gen9vgc2023regc", "regc"), ("gen9vgc2023regd", "regd"), ("gen9vgc2024regg", "regg"), ("gen9vgc2025regi", "regi"))}
_SV_CORPUS: dict[str, list[list[dict]]] = {}


USAGE = Path(__file__).resolve().parents[3] / "data/smogon-usage"


def _which_mon(want: str, ids: list[set[str]]) -> int | None:



    if not want:
        return None
    exact = [i for i, ns in enumerate(ids) if want in ns]
    if exact:
        return exact[0]
    forme = [i for i, ns in enumerate(ids) if any(n.startswith(want) or want.startswith(n) for n in ns if n)]
    return forme[0] if len(forme) == 1 else None


def _corpus_for(fmt: str | None) -> list[list[dict]]:


    if fmt in SV_TEAMS:
        if fmt not in _SV_CORPUS:
            f = SV_TEAMS[fmt]
            _SV_CORPUS[fmt] = ([e["sets"] for e in json.loads(f.read_text(encoding="utf8"))["teams"]] if f.exists()
                               else usage_corpus(fmt))
        return _SV_CORPUS[fmt]
    return _corpus()


def _corpus() -> list[list[dict]]:



    global _CORPUS
    if _CORPUS is None:
        from ..env import DEFAULT_TEAMS
        _CORPUS = (load_teams() + load_teams(STANDINGS) if DEFAULT_TEAMS.exists() and STANDINGS.exists()
                   else next((c for c in map(usage_corpus, newest_first()) if c and c[0]), []))
    return _CORPUS


def _usage_data(fmt: str, cutoff: int) -> dict | None:

    import gzip
    try:
        files = json.loads((USAGE / "manifest.json").read_text(encoding="utf8"))["files"]
        entry = next(e for e in files if e["format"] == fmt and e.get("cutoff", 1630) == cutoff)
        return json.loads(gzip.decompress((USAGE / entry["file"]).read_bytes()))["data"]
    except (OSError, ValueError, StopIteration, KeyError):
        return None


SPREAD_CUTOFFS = (1760, 1630)
SPREAD_MIN_WEIGHT = 300.0
_PRIOR: dict[str, list[list[dict]]] = {}


def usage_prior(fmt: str | None) -> list[list[dict]]:













    from ..formats import CURRENT, base_id
    fmt = base_id(fmt or CURRENT)
    if fmt in _PRIOR:
        return _PRIOR[fmt]
    sets = _ladder_sets(fmt)
    if not sets and fmt in REGULATIONS:
        for prev in newest_first(REGULATIONS[:REGULATIONS.index(fmt)]):
            sets = _ladder_sets(prev)
            if sets:
                sets = sets + _gen9_points({_toid(st["species"]) for st in sets})
                break
    _PRIOR[fmt] = [sets] if sets else []
    return _PRIOR[fmt]


def _toid(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isascii() and ch.isalnum())


def evs_to_points(evs: list[int]) -> list[int]:



    pts = [min(32, (e + 4) // 8) for e in evs]
    left = 66 - sum(pts)
    order = sorted((i for i in range(6) if evs[i] > 0), key=lambda i: (-evs[i], i))
    if 0 not in order:
        order.append(0)
    while left > 0:
        i = next((k for k in order if pts[k] < 32), None)
        if i is None:
            break
        pts[i] += 1
        left -= 1
    return pts


GEN9_USAGE = ("gen9vgc2025regi", "gen9vgc2024regg", "gen9vgc2023regd", "gen9vgc2023regc")


def _gen9_points(skip: set[str]) -> list[dict]:


    acc: dict[str, dict[tuple[str, tuple[int, ...]], float]] = {}
    for f in GEN9_USAGE:
        for species, v in (_usage_data(f, 1630) or {}).items():
            if _toid(species) in skip:
                continue
            sp = {k: w for k, w in (v.get("Spreads") or {}).items() if isinstance(w, (int, float)) and w > 0}
            tot = sum(sp.values())
            raw = v.get("Raw count") or 0
            if not tot or not raw:
                continue
            a = acc.setdefault(species, {})
            for key, w in sp.items():
                nature, _, stats = key.partition(":")
                try:
                    vals = [int(x) for x in stats.split("/")]
                except ValueError:
                    continue
                if len(vals) == 6:
                    k = (nature, tuple(evs_to_points(vals)))
                    a[k] = a.get(k, 0.0) + raw * w / tot
    sets = []
    for species, a in acc.items():
        tot = sum(a.values())
        for (nature, vals), w in sorted(a.items(), key=lambda kv: (-kv[1], kv[0])):
            sets.append({"species": species, "nature": nature, "evs": dict(zip(("hp", "atk", "def", "spa", "spd", "spe"), vals)), "_w": w / tot})
    return sets


def _ladder_sets(fmt: str) -> list[dict]:

    sets: list[dict] = []
    chosen: dict[str, int] = {}
    for cutoff in SPREAD_CUTOFFS:
        queues = [d for d in [_usage_data(fmt + "bo3", cutoff) or _usage_data(fmt, cutoff)] if d]
        if not queues:
            continue
        shares: dict[str, dict[str, float]] = {}
        weight: dict[str, float] = defaultdict(float)
        for d in queues:
            for species, v in d.items():
                sp = {k: w for k, w in (v.get("Spreads") or {}).items() if isinstance(w, (int, float)) and w > 0}
                tot = sum(sp.values())
                if not tot:
                    continue
                weight[species] += tot / 6 / len(queues)
                acc = shares.setdefault(species, {})
                for k, w in sp.items():
                    acc[k] = acc.get(k, 0.0) + w / tot / len(queues)
        for species, acc in shares.items():
            if species in chosen or (weight[species] < SPREAD_MIN_WEIGHT and cutoff != SPREAD_CUTOFFS[-1]):
                continue
            chosen[species] = cutoff
            for key, w in sorted(acc.items(), key=lambda kv: -kv[1]):
                nature, _, stats = key.partition(":")
                try:
                    vals = [int(x) for x in stats.split("/")]
                except ValueError:
                    continue
                if len(vals) == 6:
                    sets.append({"species": species, "nature": nature, "evs": dict(zip(("hp", "atk", "def", "spa", "spd", "spe"), vals)),
                                 "_w": w})
    return sets


def spread_source(fmt: str | None) -> list[list[dict]]:




    if fmt not in _SOURCE:
        _SOURCE[fmt] = usage_prior(fmt)
    return _SOURCE[fmt]


_SOURCE: dict[str | None, list[list[dict]]] = {}


def usage_corpus(fmt: str, top: int = 20, scale: int = 20) -> list[list[dict]]:




    data = _usage_data(fmt, 1630)
    if data is None:
        return []
    sets = []
    for species, v in data.items():
        spreads = sorted((v.get("Spreads") or {}).items(), key=lambda kv: -kv[1])[:top]
        if not spreads:
            continue
        best = spreads[0][1] or 1.0
        for key, w in spreads:
            nature, _, stats = key.partition(":")
            try:
                vals = [int(x) for x in stats.split("/")]
            except ValueError:
                continue
            if len(vals) != 6:
                continue
            s = {"species": species, "nature": nature, "evs": dict(zip(("hp", "atk", "def", "spa", "spd", "spe"), vals))}
            sets += [s] * max(1, round(scale * w / best))
    return [sets]


class RootEnv:



    def __init__(self, sheets: list[list[dict]], fmt: str | None = None):
        self.n = 1
        self.pool = ve.BattlePool(1)

        self.teams = [(s * 6)[:6] for s in sheets]
        self.team_ids = [self.pool.register_team(t) if fmt is None else self.pool.register_team(t, fmt) for t in self.teams]
        self.pairs = np.array([[0, 1]], np.int64)
        self.bring = np.zeros((1, 2, ve.BROUGHT_SIZE), np.int64)
        self.obs = [Observation.empty(1), Observation.empty(1)]
        self.masks = Masks.empty(1)
        self.status = np.full(1, -1, np.int8)

    def load(self, snap: dict, seed: int) -> None:
        self.pool.load_state(0, snap, seed)
        self.bring[0] = np.array(snap["bring"])
        for side in (0, 1):
            o = self.obs[side]
            self.pool.observe(side, o.field, o.mon_ids, o.mon_features, o.history)
        m = self.masks
        read_masks(self.pool, m)
        self.pool.status(self.status)


class LiveSearch:









    def __init__(self, agent, k: int = 8, m: int = 8, seed: int = 0, score: str = "value", greedy_column: bool = True,
                 margin: float = 0.1, soft_temp: float = 0.05, cand_temp: float = 2.0,
                 protect_variants: bool = False):
        self.agent, self.k, self.m, self.cand_temp, self.protect_variants = agent, k, m, cand_temp, protect_variants
        self.score, self.greedy_column, self.margin, self.soft_temp = score, greedy_column, margin, soft_temp
        self.rng = random.Random(seed)
        self.np_rng = np.random.default_rng(seed)
        self.last: dict | None = None
        self._guesses: dict[str, list] = {}
        self.opp_head: torch.nn.Module | None = None
        self.opp_head_ckpt: str | None = None
        self.foe_preview: torch.nn.Module | None = None
        self.reply_policy: torch.nn.Module | None = None

    def load_reply_policy(self, path: str) -> None:



        from ..model import load_policy

        self.reply_policy = load_policy(torch.load(path, map_location=self.agent.dev, weights_only=True), self.agent.dev).eval()

    def load_foe_preview(self, path: str) -> None:


        sd = torch.load(path, map_location=self.agent.dev, weights_only=True)
        net = copy.deepcopy(self.agent.preview).float()
        load_weights(net, sd["preview"])
        self.foe_preview = net.eval()

    def load_opp_head(self, path: str) -> None:


        sd = torch.load(path, map_location=self.agent.dev, weights_only=True)
        head = copy.deepcopy(bare(self.agent.policy).aux).float()
        head.load_state_dict(sd["aux"])
        self.opp_head, self.opp_head_ckpt = head.eval(), sd["meta"]["ckpt"]

    def _reply_adjust(self, t: Tracker, memory: dict | None):

        counts = _choice_counts(t, memory)
        slots, seen = [], 0
        for slot in (0, 1):
            i = t.shown[t.foe][slot]
            if i is None or t.mons[t.foe][i].fainted:
                slots.append(None)
                continue
            moves = list(t.mons[t.foe][i].moves)
            slots.append((moves, counts[i]))
            seen += sum(k for mid, k in counts[i].items() if mid in moves)
        return (_reply_adjust_fn(slots, self.agent.dev) if seen else None), seen

    @torch.inference_mode()
    def foe_bring(self, t: Tracker, my_sheet: list[dict], foe_sheet: list[dict], memory: dict | None = None,
                  fmt: str | None = None, also: list[int] | None = None) -> list[int]:






        foe = t.foe
        seen = [i for i, m in enumerate(t.mons[foe]) if m.revealed]
        seen += [i for i in (also or []) if i not in seen and i < len(foe_sheet)]
        if len(seen) >= 4 or self.agent.preview is None:
            rest = [i for i in range(len(foe_sheet)) if i not in seen]
            return (seen + self.rng.sample(rest, 4 - len(seen)))[:4] if len(seen) < 4 else seen[:4]

        x = np.concatenate([sheet_tokens((foe_sheet * 6)[:6], fmt), sheet_tokens((my_sheet * 6)[:6], fmt, as_opponent=not t.open_sheets, closed=not t.open_sheets)])[None]
        net = self.foe_preview if self.foe_preview is not None and fmt is None else self.agent.preview
        with torch.no_grad():
            lead, back, _ = net(torch.from_numpy(x).to(self.agent.dev))
        n = len(foe_sheet)
        if n < 6:
            lead[:, n:] = float("-inf")
            back[:, n:] = float("-inf")
        p = outcome_probs(lead.float(), back.float())[0].cpu().numpy()
        seq = _outcome_seq()
        leads = set(getattr(t, "leads", {}).get(foe, []))
        ok = np.array([set(seen) <= set(seq[o]) and max(seq[o]) < n and (len(leads) < 2 or set(int(x) for x in seq[o][:2]) == leads)
                       for o in range(N_OUTCOMES)])
        p = np.where(ok, p, 0.0)
        before = set((memory or {}).get("brought", ()))
        if before:
            p = p * np.array([BROUGHT_WEIGHT ** len(before & set(int(x) for x in seq[o])) for o in range(N_OUTCOMES)])
        p = p / p.sum() if p.sum() > 0 else ok / ok.sum()
        o = int(np.argmax(p)) if self.foe_preview is not None else int(self.np_rng.choice(N_OUTCOMES, p=p))
        return seen + [int(s) for s in seq[o] if int(s) not in seen]

    def choose(self, t: Tracker, req: dict, my_sheet: list[dict], foe_sheet: list[dict], bring: list[int],
               masks: RequestMasks, ctx: dict | None = None, value: float | None = None,
               memory: dict | None = None, reply_temp: float = 1.0, arm: dict | None = None,
               explain: dict | None = None, foe_world: list[dict] | None = None,
               fmt: str | None = None, score_also: list[tuple[int, bool]] | None = None) -> list[tuple[int, bool]]:



















        arm = arm or {}
        closed = not t.open_sheets
        if closed:
            if not foe_world:
                raise ValueError("closed sheets: no world for the opponent's sets")
            if getattr(t, "sheets_declined", False) and not hasattr(ve.BattlePool, "set_closed_sheets"):

                raise Unsupported("an open-sheet format played closed needs the engine's closed_sheets (11-26)")



            arm = {k: v for k, v in arm.items() if k != "opp_head"}
            if any((s_.get("ability") or "") == "Illusion" for s_ in foe_world):

                raise Unsupported("Illusion possible in the opponent's world")
            foe_sheet = foe_world
        reply_temp = arm.get("reply_temp", reply_temp)
        opp_head = None
        if arm.get("opp_head"):
            playing = Path(getattr(self.agent, "checkpoint", "") or "").name
            if self.opp_head is None or self.opp_head_ckpt != playing:

                raise ValueError(f"human head fitted on {self.opp_head_ckpt}, playing {playing or '?'}")
            if bare(self.agent.policy) is not self.agent.policy and self.agent.policy.on:

                raise ValueError("human head (arm H) is fitted on a raw-frame trunk - not usable with a canonical-slots checkpoint")
            opp_head = self.opp_head
        reply_policy = None
        if arm.get("reply_policy"):
            if self.reply_policy is None:
                raise ValueError("arm wants the human-imitation reply policy, none loaded (--reply-policy)")
            reply_policy = self.reply_policy
        """The searched joint action for a `Turn` request, legal under `masks`; raises (`snapshot.Unsupported` or anything else)
        when the position can't be searched."""
        if req.get("forceSwitch") or not req.get("active") or masks.min_switches:
            raise ValueError("not a Turn request")
        me, foe = t.me, t.foe
        side = 0 if me == "p1" else 1
        sheets = {me: my_sheet, foe: foe_sheet}

        bfmt = fmt if closed else t.fmt
        env = RootEnv([sheets["p1"], sheets["p2"]], bfmt)
        brings = {me: list(bring), foe: self.foe_bring(t, my_sheet, foe_sheet, memory, bfmt)}
        foe_sets = ([{"moves": ([ve.lookup("move", mv) for mv in s_["moves"]] + [0] * 4)[:4], "ability": ve.lookup("ability", s_["ability"]),
                      "item": ve.lookup("item", s_["item"]) if s_.get("item") else 0} for s_ in foe_world] if closed else None)
        snap = snapshot(t, {"p1": env.team_ids[0], "p2": env.team_ids[1]}, brings, party_order(t, req, bring), None, self.rng,
                        foe_sets=foe_sets)
        env.load(snap, self.rng.getrandbits(62))
        if not env.masks.to_move[0, side]:
            raise ValueError("the rebuilt battle has no decision for me")



        tier = None
        if arm.get("deepen"):
            mf = env.obs[side].mon_features[0]
            seen, hp = mf[:, 1] > 0.5, mf[:, 5]
            mine = int((seen[:6] & (hp[:6] > 0)).sum())
            foe_left = int((seen[6:] & (hp[6:] > 0)).sum()) + max(0, 4 - int(seen[6:].sum()))
            for max_mons, over in arm["deepen"]:
                if mine <= max_mons and foe_left <= max_mons:
                    arm, tier = {**arm, **over}, max_mons
                    break
        pol = self.agent.policy
        search = OneStepSearch(pol, env, self.agent.dev, k=arm.get("k", self.k), m=self.m, samples=arm.get("samples", 32),
                               seed=self.rng.getrandbits(62),
                               replies=arm.get("replies") or ("policy" if reply_policy is not None else "self" if closed else "aux"),
                               reply_policy=reply_policy,
                               score=arm.get("score", self.score), finish_switch=False, greedy_column=self.greedy_column,
                               cand_temp=self.cand_temp, protect_variants=self.protect_variants,
                               inject_protect=arm.get("inject_protect", False), seeds=arm.get("seeds", 1),
                               reply_mode=arm.get("reply_mode", "sample"), robust=arm.get("robust", 0.0), opp_head=opp_head,
                               depth2=arm.get("rollouts", 0), depth2_mix=arm.get("rollout_mix", 0.0),
                               rollout_fix=bool(arm.get("rollouts")), rollout_len=arm.get("rollout_len", 1),
                               rollout_dedupe=arm.get("rollout_dedupe", "off") if arm.get("rollouts") else "off",
                               rollout_trigger=arm.get("rollout_trigger") if arm.get("rollouts") else None,
                               slot_variants=arm.get("slot_variants", 0))


        key = json.dumps(env.teams, sort_keys=True)
        if closed:
            self._guesses[key] = None
        if key not in self._guesses:
            if len(self._guesses) > 64:
                self._guesses.clear()
            self._guesses[key] = guessed_spreads(env.teams, spread_source(t.fmt))


            for k, team in enumerate(env.teams):
                for r, st in enumerate(team):
                    if st.get("known_spread"):
                        self._guesses[key][k][r] = (st["known_spread"][0], tuple(int(x) for x in st["known_spread"][1]))
        search.guesses = self._guesses[key]
        adjust, seen = self._reply_adjust(t, memory)
        if reply_temp != 1.0:
            memory_adjust = adjust
            adjust = lambda logits, idx: (logits / reply_temp if memory_adjust is None
                                          else memory_adjust(logits / reply_temp, idx))
        search.reply_adjust = adjust
        played_index = replaced = None
        if score_also is not None:

            c0, p0 = search._candidates(side, np.array([0]))
            played = np.array([[a, int(mg)] for a, mg in score_also], np.int32)
            played_index = next((i for i in range(c0.shape[1]) if np.array_equal(c0[0, i], played)), None)
            if played_index is None:
                dup = next((i for i in range(1, c0.shape[1]) if any(np.array_equal(c0[0, i], c0[0, j]) for j in range(i))), None)
                played_index = dup if dup is not None else c0.shape[1] - 1
                replaced = "padding" if dup is not None else "candidate"
                c0[0, played_index], p0[0, played_index] = played, p0[0].min()
            search.forced = (c0, p0)
        cand, q, _ = search.evaluate(side, np.array([0]))
        search.forced = None
        q = q[0]
        acts = [[(int(cand[0, i, s, 0]), bool(cand[0, i, s, 1])) for s in (0, 1)] for i in range(len(q))]
        ok = np.array([_legal(a, masks) for a in acts])
        if not ok.any():
            raise ValueError("no searched candidate is legal under the request")
        held = 0
        if arm.get("min_margin"):


            conf = {slot: e["top"][0][0] for slot, e in enumerate((explain or {}).get("slots") or [])
                    if e and e.get("top") and e["top"][0][1] >= CONFIDENT_P}
            keeps = ok & np.array([all(a[slot][0] == act for slot, act in conf.items()) for a in acts])
            if conf and keeps.any():
                best_keep = float(np.max(np.where(keeps, q, -np.inf)))
                allowed = ok & (keeps | (q >= best_keep + arm["min_margin"]))
                held = int(ok.sum() - allowed.sum())
                ok = allowed
        closer = (self.agent.closer is not None and value is not None and value > self.agent.closer
                  and (ctx or {}).get("turn", CLOSER_MIN_TURN) >= CLOSER_MIN_TURN)
        mode = "soft"
        if closer:
            damaging = (ctx or {}).get("damaging", [[True] * 4, [True] * 4])
            safe = ok & np.array([not _risky(a, damaging) for a in acts])
            pool = safe if safe.any() else ok
            i = int(np.argmax(np.where(pool, q, -np.inf)))
            mode = "closer"
        else:
            w = soft_pick(q, ok, acts, arm.get("margin", self.margin), arm.get("soft_temp", self.soft_temp), arm.get("distinct", False))
            i = int(self.np_rng.choice(len(q), p=w))
        self.last = {"q": [round(float(v), 3) for v in q], "chosen": i, "mode": mode, "foe_bring": brings[foe], "foe_seen": seen,
                     "reply_temp": reply_temp, "arm": arm.get("name"), "held": held, "deepen": tier}
        if score_also is not None:
            self.last["played_index"], self.last["played_replaced"] = played_index, replaced
        if getattr(search, "_last_trigger", None) is not None:
            self.last["rolled_out"] = bool(search._last_trigger[0])
        q1 = getattr(search, "_last_q1", None)
        if q1 is not None and self.last.get("rolled_out", True):


            self.last["q1"] = [round(float(v), 3) for v in q1[0]]


        self.last["cands"] = [[[a, int(m)] for a, m in c] for c in acts]
        reps: dict = {}
        for r, w in zip(search.last_replies[0].tolist(), search.last_weights[0].tolist()):
            key = json.dumps(r)
            reps[key] = reps.get(key, 0.0) + float(w)
        self.last["replies"] = [[json.loads(k), round(w, 3)] for k, w in sorted(reps.items(), key=lambda kv: -kv[1])]
        cover = getattr(search, "last_cover", None)
        if cover is not None and len(cover):
            self.last["cover"] = round(float(cover[0]), 3)
        return acts[i]

    def _review_root(self, t: Tracker, req: dict, my_sheet: list[dict], foe_sheet: list[dict], bring: list[int],
                     masks: RequestMasks, foe_also: list[int] | None = None) -> tuple[RootEnv, int]:


        if not t.open_sheets:
            raise Unsupported("closed sheets")
        if req.get("forceSwitch") or not req.get("active") or masks.min_switches:
            raise ValueError("not a Turn request")
        me, foe = t.me, t.foe
        side = 0 if me == "p1" else 1
        sheets = {me: my_sheet, foe: foe_sheet}
        env = RootEnv([sheets["p1"], sheets["p2"]], t.fmt)
        brings = {me: list(bring), foe: self.foe_bring(t, my_sheet, foe_sheet, None, t.fmt, also=foe_also)}
        snap = snapshot(t, {"p1": env.team_ids[0], "p2": env.team_ids[1]}, brings, party_order(t, req, bring), None, self.rng)
        env.load(snap, self.rng.getrandbits(62))
        if not env.masks.to_move[0, side]:
            raise ValueError("the rebuilt battle has no decision for me")
        key = json.dumps(env.teams, sort_keys=True)
        if key not in self._guesses:
            if len(self._guesses) > 64:
                self._guesses.clear()
            self._guesses[key] = guessed_spreads(env.teams, spread_source(t.fmt))
        return env, side

    @staticmethod
    def remap_foe_actions(env, foe: int, theirs: list[tuple[int, bool]], foe_names: list[str] | None,
                          foe_moves: list[list[str]] | None = None) -> list[tuple[int, bool]]:







        if foe_names is None and foe_moves is None:
            return theirs
        from .tracker import to_id
        team = env.teams[int(env.pairs[0, foe])]
        names = [{to_id(team[r].get("name") or ""), to_id(team[r].get("species") or "")} - {""} for r in env.bring[0, foe]]
        side = env.pool.inspect(0)["sides"][foe] if foe_moves is not None else None
        out = []
        for slot, (a, m) in enumerate(theirs):
            if a >= SWITCH_BASE and a != PASS_ACTION and foe_names is not None:
                k = a - SWITCH_BASE
                want = to_id(foe_names[k]) if k < len(foe_names) else ""
                k2 = _which_mon(want, names)
                if k2 is None:
                    raise ValueError(f"the opponent switched to {want or '?'}, not among the rebuilt battle's four")
                a = SWITCH_BASE + k2
            elif a < SWITCH_BASE and side is not None and slot < len(foe_moves) and a // 4 < len(foe_moves[slot]):
                want = to_id(foe_moves[slot][a // 4])
                k = side["active"][slot]
                have = [to_id(x) for x in side["mons"][k]["moves"]] if k < len(side["mons"]) else []
                if want not in have:
                    raise ValueError(f"the opponent used {want}, not among its moves in the rebuilt battle")
                a = have.index(want) * 4 + a % 4
            out.append((a, m))
        return out

    def turn_rolls(self, t: Tracker, req: dict, my_sheet: list[dict], foe_sheet: list[dict], bring: list[int],
                   masks: RequestMasks, mine: list[tuple[int, bool]], theirs: list[tuple[int, bool]] | None,
                   seeds: int = 64, force: list[tuple] | None = None, foe_names: list[str] | None = None,
                   foe_moves: list[list[str]] | None = None) -> dict:






        from .tracker import to_id
        sheet_ids = [{to_id(s_.get("name") or ""), to_id(s_.get("species") or "")} for s_ in foe_sheet]
        foe_also = [i for i in (_which_mon(to_id(foe_names[a - SWITCH_BASE]), sheet_ids) for a, _ in (theirs or [])
                                if a >= SWITCH_BASE and a != PASS_ACTION and foe_names and a - SWITCH_BASE < len(foe_names))
                    if i is not None]
        env, side = self._review_root(t, req, my_sheet, foe_sheet, bring, masks, foe_also=foe_also)
        foe = 1 - side
        work = ve.BattlePool(seeds)
        work.copy_from(env.pool, [0] * seeds, list(range(seeds)), [int(self.rng.getrandbits(62)) for _ in range(seeds)])
        guesses = self._guesses[json.dumps(env.teams, sort_keys=True)]
        per_root = [guesses[env.pairs[0, foe]][r] for r in env.bring[0, foe]]
        work.set_spreads(list(range(seeds)), foe, [per_root] * seeds)
        acts = [[[int(ve.PASS_ACTION), 0], [int(ve.PASS_ACTION), 0]] for _ in (0, 1)]
        acts[side] = [[int(a), int(mg)] for a, mg in mine]
        if env.masks.to_move[0, foe]:
            if theirs is None:
                raise ValueError("the opponent's choice isn't known")
            acts[foe] = [[int(a), int(mg)] for a, mg in self.remap_foe_actions(env, foe, theirs, foe_names, foe_moves)]
        draws: dict = {}
        for i in range(seeds):
            res = work.step_scripted(i, acts, [tuple(int(x) for x in o) for o in (force or [])])
            for d in res["draws"]:
                site, actor, move_id, move, target, k, bound, num, rolled, result, forced = d
                if num is None or not (0 < num < bound) or site in (3, 9):
                    continue
                key = (site, actor, move_id, target, k)
                e = draws.setdefault(key, [site, actor, move_id, move, target, k, bound, num, 0, 0])
                e[8] += int(result < num)
                e[9] += 1
        o = Observation.empty(seeds)
        work.observe(side, o.field, o.mon_ids, o.mon_features, o.history)
        status = np.full(seeds, -1, np.int8)
        work.status(status)
        bring_t = np.repeat(env.bring[0:1, side], seeds, axis=0)
        x = [torch.from_numpy(a).to(self.agent.dev) for a in (o.field, o.mon_ids, o.mon_features, o.history, bring_t)]
        with torch.inference_mode():
            v = self.agent.policy.values(*x).float().cpu().numpy()
        v = np.where(status == side, 1.0, np.where(status == foe, -1.0, np.where(status == 2, 0.0, v)))
        st = env.pool.inspect(0)
        names = {2 * s + j: st["sides"][s]["mons"][st["sides"][s]["active"][j]]["species"]
                 for s in (0, 1) for j in (0, 1) if j < len(st["sides"][s]["active"]) and st["sides"][s]["active"][j] is not None}
        return {"value": float(v.mean()), "draws": draws, "names": names, "side": side}

    def turn_expectation(self, t: Tracker, req: dict, my_sheet: list[dict], foe_sheet: list[dict], bring: list[int],
                         masks: RequestMasks, mine: list[tuple[int, bool]], theirs: list[tuple[int, bool]] | None,
                         seeds: int = 64) -> float:




        env, side = self._review_root(t, req, my_sheet, foe_sheet, bring, masks)
        search = OneStepSearch(self.agent.policy, env, self.agent.dev, k=1, m=1, samples=1, seed=self.rng.getrandbits(62),
                               replies="self", score="value", finish_switch=False, greedy_column=False, seeds=seeds)
        search.guesses = self._guesses[json.dumps(env.teams, sort_keys=True)]
        search.forced = (np.array([[[[a, int(mg)] for a, mg in mine]]], np.int32), np.zeros((1, 1), np.float32))
        if env.masks.to_move[0, 1 - side]:
            if theirs is None:
                raise ValueError("the opponent's choice isn't known")
            search.forced_replies = np.array([[[[a, int(mg)] for a, mg in theirs]]], np.int32)
        _, q, _ = search.evaluate(side, np.array([0]))
        return float(q[0, 0])


def soft_pick(q: np.ndarray, ok: np.ndarray, acts: list, margin: float, temp: float, distinct: bool = False) -> np.ndarray:



    if distinct:
        first = np.zeros(len(acts), bool)
        seen: set = set()
        for n, a in enumerate(acts):
            key = tuple(map(tuple, a))
            if key not in seen:
                seen.add(key)
                first[n] = True
        ok = ok & first
    best = float(np.max(np.where(ok, q, -np.inf)))
    near = ok & (q >= best - margin)
    w = np.where(near, np.exp((q - best) / temp), 0.0)
    return w / w.sum()


CONFIDENT_P = 0.8


SEARCH_ARMS = {
    "A": {"name": "A"},
    "B": {"name": "B", "score": "both", "inject_protect": True, "min_margin": 0.05},
    "C": {"name": "C", "min_margin": 0.05},


    "E": {"name": "E", "min_margin": 0.05, "seeds": 4, "reply_mode": "top"},
    "F": {"name": "F", "min_margin": 0.05, "seeds": 4, "reply_mode": "top", "robust": 0.25},


    "G": {"name": "G", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 8.0},
    "H": {"name": "H", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "opp_head": True},


    "J": {"name": "J", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True},


    "K": {"name": "K", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
          "distinct": True, "margin": 0.05, "soft_temp": 0.02},



    "L": {"name": "L", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
          "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 8, "rollout_len": 2, "rollout_mix": 0.5},



    "T15": {"name": "T15", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
            "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 8, "rollout_len": 2, "rollout_mix": 0.5,
            "rollout_dedupe": "save", "rollout_trigger": 0.15},


    "D3": {"name": "D3", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
           "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 8, "rollout_len": 3, "rollout_mix": 0.5,
           "rollout_dedupe": "save", "rollout_trigger": 0.15},




    "S256": {"name": "S256", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
             "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 8, "rollout_len": 2, "rollout_mix": 0.5,
             "rollout_dedupe": "save", "rollout_trigger": 0.15, "samples": 256},



    "S256r2": {"name": "S256r2", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
               "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 2, "rollout_len": 2, "rollout_mix": 0.5,
               "rollout_dedupe": "save", "rollout_trigger": 0.15, "samples": 256},


    "GOLD": {"name": "GOLD", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
             "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 8, "rollout_len": 2, "rollout_mix": 0.5,
             "rollout_dedupe": "save", "rollout_trigger": 0.15, "samples": 256, "k": 16, "m": 16, "seeds": 4},


    "S256n": {"name": "S256n", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
              "distinct": True, "margin": 0.05, "soft_temp": 0.02, "samples": 256},




    "S256D": {"name": "S256D", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
              "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 8, "rollout_len": 2, "rollout_mix": 0.5,
              "rollout_dedupe": "save", "rollout_trigger": 0.15, "samples": 256,


              "deepen": [[2, {"k": 16, "rollouts": 8, "rollout_len": 8, "rollout_mix": 0.0, "rollout_trigger": None,
                              "rollout_dedupe": "equal"}],
                         [3, {"rollouts": 8, "rollout_len": 3, "rollout_trigger": None}]]},



    "S256S": {"name": "S256S", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "replies": "self",
              "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 8, "rollout_len": 2, "rollout_mix": 0.5,
              "rollout_dedupe": "save", "rollout_trigger": 0.15, "samples": 256},



    "SV": {"name": "SV", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
           "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 8, "rollout_len": 2, "rollout_mix": 0.5,
           "rollout_dedupe": "save", "rollout_trigger": 0.15, "slot_variants": 12},
    "S256SV": {"name": "S256SV", "min_margin": 0.05, "reply_mode": "top", "robust": 0.25, "reply_temp": 1.0, "reply_policy": True,
               "distinct": True, "margin": 0.05, "soft_temp": 0.02, "rollouts": 8, "rollout_len": 2, "rollout_mix": 0.5,
               "rollout_dedupe": "save", "rollout_trigger": 0.15, "samples": 256, "slot_variants": 12},
}
BROUGHT_WEIGHT = 3.0
PRIOR_CHOICES = 4.0

FIRST_TURN_MOVES = {ve.lookup("move", n) for n in ("Fake Out", "First Impression", "Mat Block")}


def _choice_counts(t: Tracker, memory: dict | None) -> dict[int, dict[int, int]]:

    out: dict[int, dict[int, int]] = {}
    earlier = (memory or {}).get("used", {})
    for i, m in enumerate(t.mons[t.foe]):
        c = dict(earlier.get(i, {}))
        for mid, k in m.used.items():
            c[mid] = c.get(mid, 0) + k
        out[i] = c
    return out


def _reply_adjust_fn(slots: list[tuple[list[int], dict[int, int]] | None], dev):




    def adjust(logits: torch.Tensor, idx) -> torch.Tensor:
        logits = logits.clone()
        for s, slot in enumerate(slots):
            if slot is None:
                continue
            moves, counts = slot
            c = np.array([0.0 if mid in FIRST_TURN_MOVES or mid == 0 else float(counts.get(mid, 0)) for mid in moves[:4]])
            n = c.sum()
            if n == 0:
                continue
            probs = torch.softmax(logits[:, s].float(), -1).cpu().numpy()
            q = probs[:, :SWITCH_BASE].reshape(len(probs), 4, 4).sum(-1)
            usable = np.array([mid != 0 and mid not in FIRST_TURN_MOVES for mid in moves[:4]])
            q_all = (q * usable).sum(-1, keepdims=True)
            post = (PRIOR_CHOICES * q + q_all * c) / (PRIOR_CHOICES + n)
            bias = np.where(usable, np.clip(np.log(np.maximum(post, 1e-6) / np.maximum(q, 1e-6)), -4.0, 4.0), 0.0)
            logits[:, s, :SWITCH_BASE] += torch.from_numpy(np.repeat(bias, 4, axis=-1)).to(logits.device, logits.dtype)
        return logits
    return adjust


def _risky(actions: list[tuple[int, bool]], damaging: list[list[bool]]) -> bool:

    for s, (a, _) in enumerate(actions):
        if SWITCH_BASE <= a < PASS_ACTION or (a < SWITCH_BASE and a % 4 == TARGET_ALLY and damaging[s][a // 4]):
            return True
    return False


def _legal(actions: list[tuple[int, bool]], masks: RequestMasks) -> bool:


    for s, (a, mega) in enumerate(actions):
        forced = (masks.forced[s] >> a) & 1
        if not ((masks.actions[s] >> a) & 1 or forced):
            return False
        if mega and not (masks.gimmick[s] >> a) & 1:
            return False
        if forced and not mega:
            return False
    if actions[0][1] and actions[1][1] and masks.kind[0] == masks.kind[1]:
        return False
    return True


_SEQ: np.ndarray | None = None


def _outcome_seq() -> np.ndarray:

    global _SEQ
    if _SEQ is None:
        from ..preview import _OUTCOME_IDS, _SEQS
        _SEQ = np.zeros((N_OUTCOMES, 4), np.int64)
        for s, o in zip(_SEQS.numpy(), _OUTCOME_IDS.numpy()):
            _SEQ[o] = s
    return _SEQ
