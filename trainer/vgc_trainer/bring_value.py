














from __future__ import annotations

import numpy as np
import torch
import torch.nn as nn
import vgc_engine as ve

from .preview import _OUTCOME_IDS, _SEQS, N_OUTCOMES


MY_LEAD, MY_BACK, MY_OUT, THEIR_UNKNOWN, THEIR_LEAD, THEIR_BACK, THEIR_OUT = 1, 2, 3, 4, 5, 6, 7
N_ROLES = 8


OUTCOME_SEQ = np.zeros((N_OUTCOMES, 4), np.int64)
for _seq, _o in zip(_SEQS.numpy(), _OUTCOME_IDS.numpy()):
    OUTCOME_SEQ[_o] = _seq


def roles_of(mine: torch.Tensor, theirs: torch.Tensor | None) -> torch.Tensor:


    b, dev = mine.shape[0], mine.device
    roles = torch.empty(b, 12, dtype=torch.long, device=dev)
    roles[:, :6] = MY_OUT
    roles[:, 6:] = THEIR_UNKNOWN if theirs is None else THEIR_OUT
    rows = torch.arange(b, device=dev).unsqueeze(1)
    roles[rows, mine[:, :2].long()] = MY_LEAD
    roles[rows, mine[:, 2:].long()] = MY_BACK
    if theirs is not None:
        roles[rows, 6 + theirs[:, :2].long()] = THEIR_LEAD
        roles[rows, 6 + theirs[:, 2:].long()] = THEIR_BACK
    return roles


class BringValueNet(nn.Module):
    def __init__(self, d: int = 128, layers: int = 2, heads: int = 4):
        super().__init__()
        self.species = nn.Embedding(ve.SPECIES_VOCAB, d)
        self.item = nn.Embedding(ve.ITEM_VOCAB, d)
        self.ability = nn.Embedding(ve.ABILITY_VOCAB, d)
        self.move = nn.Embedding(ve.MOVE_VOCAB, d)
        self.type_emb = nn.Embedding(ve.TYPE_VOCAB, d)
        self.role = nn.Embedding(N_ROLES, d)
        layer = nn.TransformerEncoderLayer(d, heads, 4 * d, dropout=0.0, batch_first=True, norm_first=True)
        self.encoder = nn.TransformerEncoder(layer, layers, enable_nested_tensor=False)
        self.norm = nn.LayerNorm(d)
        self.head = nn.Sequential(nn.Linear(d, d), nn.GELU(), nn.Linear(d, 1))
        nn.init.zeros_(self.head[2].weight)
        nn.init.zeros_(self.head[2].bias)






        self.corr = nn.Sequential(nn.Linear(d, d), nn.GELU(), nn.Linear(d, 1))
        nn.init.zeros_(self.corr[2].weight)
        nn.init.zeros_(self.corr[2].bias)
        self.teacher = False

    def forward(self, sheet_ids, roles, both: bool = False):


        ids = sheet_ids.long()
        x = (
            self.species(ids[..., 0])
            + self.item(ids[..., 1])
            + self.ability(ids[..., 2])
            + self.move(ids[..., 3:7]).sum(-2)
            + self.type_emb(ids[..., 7:9]).sum(-2)
            + self.role(roles)
        )
        x = self.norm(self.encoder(x)).mean(1)
        first = self.head(x).squeeze(-1).float()
        result = (first.detach() if self.teacher else first) + self.corr(x).squeeze(-1).float()
        return (result, first) if both else result

    def init_from_preview(self, state: dict) -> list[str]:


        own = self.state_dict()
        took = [k for k, v in state.items() if k in own and own[k].shape == v.shape
                and k.split(".")[0] in ("species", "item", "ability", "move", "type_emb", "encoder", "norm")]
        self.load_state_dict({**own, **{k: state[k] for k in took}})
        return took

    @torch.inference_mode()
    def all_options(self, sheet_ids, theirs=None, chunk: int = 256) -> torch.Tensor:

        b, dev = sheet_ids.shape[0], sheet_ids.device
        seqs = torch.from_numpy(OUTCOME_SEQ).to(dev)
        out = []
        for s in range(0, b, chunk):
            x = sheet_ids[s : s + chunk]
            k = x.shape[0]
            mine = seqs.repeat(k, 1)
            their = None if theirs is None else theirs[s : s + chunk].repeat_interleave(N_OUTCOMES, 0)
            out.append(self(x.repeat_interleave(N_OUTCOMES, 0), roles_of(mine, their)).view(k, N_OUTCOMES))
        return torch.cat(out)


def outcome_mask(n_mine: int = 6, force_lead=None, avoid_leads=None) -> np.ndarray:


    ok = (OUTCOME_SEQ < n_mine).all(1)
    leads = [frozenset(s[:2].tolist()) for s in OUTCOME_SEQ]
    if force_lead is not None:
        f = frozenset(int(v) for v in force_lead)
        ok &= np.array([l == f for l in leads])
    if avoid_leads:
        out = {frozenset(int(u) for u in v) for v in avoid_leads}
        ok &= np.array([l not in out for l in leads])
    return ok


def load_bring_value(ck: dict, dev: torch.device) -> BringValueNet | None:


    from .model import load_weights

    state = ck.get("bring_value")
    if not state:
        return None
    d = state["role.weight"].shape[1]
    layers = len({k.split(".")[2] for k in state if k.startswith("encoder.layers.")})


    heads = int((ck.get("meta") or {}).get("bv_heads") or d // 32)
    net = BringValueNet(d, layers, heads).to(dev).eval()
    load_weights(net, state)
    return net


def value_probs(logits: torch.Tensor, temp: float) -> torch.Tensor:


    if temp <= 0:
        return nn.functional.one_hot(logits.argmax(1), logits.shape[1]).float()
    z = (logits - logits.mean(1, keepdim=True)) / logits.std(1, keepdim=True).clamp_min(1e-6)
    return torch.softmax(z / temp, -1)


@torch.inference_mode()
def value_draw(net: BringValueNet, sheet_ids: torch.Tensor, temp: float, generator: torch.Generator | None = None,
               theirs: torch.Tensor | None = None, allowed: torch.Tensor | None = None) -> tuple[np.ndarray, torch.Tensor]:




    if theirs is None and sheet_ids.shape[0] > 1:

        uniq, inv = torch.unique(sheet_ids, dim=0, return_inverse=True)
        logits = net.all_options(uniq)[inv]
    else:
        logits = net.all_options(sheet_ids, theirs)
    scored = logits
    if allowed is not None:
        ok = allowed | ~allowed.any(1, keepdim=True)
        scored = logits.masked_fill(~ok, float("-inf"))
    if temp <= 0:
        o = scored.argmax(1)
    else:
        fin = torch.isfinite(scored)
        n = fin.sum(1, keepdim=True).clamp_min(1)
        mean = torch.where(fin, scored, torch.zeros_like(scored)).sum(1, keepdim=True) / n
        sd = (torch.where(fin, (scored - mean) ** 2, torch.zeros_like(scored)).sum(1, keepdim=True) / (n - 1).clamp_min(1)).sqrt()
        o = torch.multinomial(torch.softmax((scored - mean) / sd.clamp_min(1e-6) / temp, -1), 1, generator=generator).squeeze(1)
    seq = OUTCOME_SEQ[o.cpu().numpy()].copy()
    flip = torch.rand(len(seq), generator=generator, device=logits.device).cpu().numpy() < 0.5
    seq[flip, 0], seq[flip, 1] = seq[flip, 1].copy(), seq[flip, 0].copy()
    return seq, logits


def mon_effects(values: np.ndarray) -> np.ndarray:


    has = np.zeros((N_OUTCOMES, 6), bool)
    has[np.arange(N_OUTCOMES)[:, None], OUTCOME_SEQ] = True
    return np.array([values[has[:, m]].mean() - values[~has[:, m]].mean() for m in range(6)])


def outcome_of(bring: np.ndarray) -> np.ndarray:

    key = {(frozenset(s[:2].tolist()), frozenset(s[2:].tolist())): o for o, s in enumerate(OUTCOME_SEQ)}
    return np.array([key[(frozenset(r[:2].tolist()), frozenset(r[2:].tolist()))] for r in np.asarray(bring)])
