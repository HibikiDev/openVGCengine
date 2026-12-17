












from __future__ import annotations

import numpy as np
import torch

from . import bundle

PICKERS = ("value", "head")


FAMILIES = ("matrix", "practice", "sim")


def setting(family: str = "sim") -> dict:



    if family not in FAMILIES:
        raise ValueError(f"unknown bring family {family!r} (bring.FAMILIES)")
    s = bundle._pins().get("bring") or {}
    picker = (s.get("tools") or {}).get(family, "head")
    if picker not in PICKERS:
        raise ValueError(f"suite/pins.json bring.tools.{family} {picker!r}: one of {PICKERS}")
    return {"picker": picker, "temp": float(s.get("temp", 0.25))}


MATRIX_OPTIONS = ("value", "screen")


def matrix_options() -> str:



    v = (bundle._pins().get("bring") or {}).get("matrix_options", "screen")
    if v not in MATRIX_OPTIONS:
        raise ValueError(f"suite/pins.json bring.matrix_options {v!r}: one of {MATRIX_OPTIONS}")
    return v


def apply(agent, picker: str | None = None, temp: float | None = None, family: str = "sim"):


    s = setting(family)
    picker, temp = picker or s["picker"], s["temp"] if temp is None else temp
    agent.value_bring = (agent.bring_value, float(temp)) if picker == "value" and getattr(agent, "bring_value", None) is not None else None
    return agent


def pilot_agent(ckpt, dev, picker: str | None = None, temp: float | None = None):

    from vgc_trainer.pilot import Agent
    return apply(Agent(str(ckpt), dev), picker, temp)


def picker_of(agent) -> str:


    if getattr(agent, "value_bring", None) is not None:
        return "value"
    return "head" if getattr(agent, "preview", None) is not None else "random"


@torch.inference_mode()
def draw(agent, x: torch.Tensor, gen: torch.Generator, head_temp: float = 1.0):



    from vgc_trainer.bring_value import value_draw
    from vgc_trainer.preview import sample_bring
    lead = back = bring = None
    if agent.preview is not None:
        lead, back, _ = agent.preview(x)
        lead, back = lead.float() / head_temp, back.float() / head_temp
    if agent.value_bring is not None:
        bring = value_draw(agent.value_bring[0], x, agent.value_bring[1], gen)[0]
    elif lead is not None:
        bring = sample_bring(lead, back, gen)[0].cpu().numpy().astype(np.int64)
    return bring, lead, back


def probs_fn(agent):


    if getattr(agent, "value_bring", None) is None:
        return None
    from vgc_trainer.bring_value import value_probs
    net, temp = agent.value_bring

    def probs(x):
        uniq, inv = torch.unique(x, dim=0, return_inverse=True)
        return value_probs(net.all_options(uniq, chunk=64), temp)[inv]

    return probs


@torch.inference_mode()
def series_pick(agent, x_row: torch.Tensor, kw: dict, gen: torch.Generator) -> list[int] | None:




    from vgc_trainer.bring_value import outcome_mask, value_draw
    if agent.value_bring is None or not ("force_lead" in kw or "avoid_leads" in kw):
        return None
    mask = outcome_mask(force_lead=kw.get("force_lead"), avoid_leads=kw.get("avoid_leads"))
    if not mask.any():
        return None
    four = value_draw(agent.value_bring[0], x_row[None], agent.value_bring[1], gen,
                      allowed=torch.from_numpy(mask)[None].to(x_row.device))[0][0]
    if "force_lead" in kw:
        f = [int(v) for v in kw["force_lead"]]
        return [f[0], f[1], int(four[2]), int(four[3])]
    return [int(v) for v in four]
