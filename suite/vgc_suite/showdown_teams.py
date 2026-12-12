


















from __future__ import annotations

import json
import os
import time
from pathlib import Path

FILE = Path.home() / ".openvgcengine" / "showdown_teams.txt"
EVERY = 3.0


_STATE = ("(function(){try{if(!window.Storage||!Storage.whenTeamsLoaded||!Storage.whenTeamsLoaded.isLoaded||!Storage.teams)return -1;"
          "return window.__ovgcTeams?1:0;}catch(e){return -1;}})()")

_SEED = ("(function(saved){try{window.__ovgcTeams=true;if(!Storage.teams.length&&saved){Storage.loadPackedTeams(saved);"
         "Storage.saveTeams();try{if(window.app&&app.rooms&&app.rooms.teambuilder)app.rooms.teambuilder.update();}catch(e){}}"
         "return Storage.teams.length;}catch(e){return -1;}})(%s)")
_PULL = "(function(){try{return window.__ovgcTeams?Storage.packAllTeams(Storage.teams):null;}catch(e){return null;}})()"


def read(path: Path = FILE) -> str:
    try:
        return path.read_text(encoding="utf8")
    except OSError:
        return ""


def write(packed: str, path: Path = FILE) -> None:

    path.parent.mkdir(parents=True, exist_ok=True)
    old = read(path)
    if old.strip():
        path.with_suffix(".bak").write_text(old, encoding="utf8")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(packed, encoding="utf8")
    os.replace(tmp, path)


def step(evaluate, state: dict, path: Path = FILE) -> None:


    s = evaluate(_STATE)
    if s == 0:
        n = evaluate(_SEED % json.dumps(read(path)))
        if isinstance(n, (int, float)) and n > 0:
            state["had"] = True
        return
    if s != 1:
        return
    packed = evaluate(_PULL)
    if not isinstance(packed, str):
        return
    if packed.strip():
        state["had"] = True
    elif not state.get("had"):
        return
    if packed != read(path):
        write(packed, path)


def mirror(window, is_open, path: Path = FILE, every: float = EVERY) -> None:

    state: dict = {}
    while is_open():
        try:
            step(window.evaluate_js, state, path)
        except Exception as e:
            if not is_open():
                return
            print(f"showdown teams: {type(e).__name__}: {e}", flush=True)
        time.sleep(every)
