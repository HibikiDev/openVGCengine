






from __future__ import annotations

import html
import json

EMBED = "https://play.pokemonshowdown.com/js/replay-embed.js"
PICTURES = "https://play.pokemonshowdown.com/fx/"
CSP = "sandbox allow-scripts allow-modals"
DROPPED = ("|c|", "|c:|", "|pm|", "|request|", "|raw|", "|html|", "|uhtml|", "|uhtmlchange|", "|j|", "|l|", "|J|", "|L|", "|n|", "|N|",
           "|inactive|", "|inactiveoff|")


def lines_for(lines: list[str], names: dict[str, str] | None = None) -> list[str]:

    out = [ln for ln in lines if ln.startswith("|") and not ln.startswith(DROPPED)]
    for old, new in (names or {}).items():
        out = [ln.replace(old, new.replace("|", "/")) for ln in out]
    return out


def page(lines: list[str], bottom: str, offline: str) -> str:

    log = "\n".join(lines).replace("</", "<\\/")
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><base href="{PICTURES}"><title>openVGCengine</title></head><body>
<script type="text/plain" class="battle-log-data">
{log}
</script>
<p id="offline" hidden style="font: 16px sans-serif; padding: 20px">{html.escape(offline)}</p>
<script src="{EMBED}" onerror="document.getElementById('offline').hidden = false"></script>
<script>
addEventListener("load", () => {{
  if (!window.Replays || !Replays.battle) return;
  if ({json.dumps(bottom)} === "p2") Replays.battle.setViewpoint("p2");
}});
</script></body></html>
"""
