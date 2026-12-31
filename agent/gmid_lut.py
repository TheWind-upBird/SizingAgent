import json
from pathlib import Path
from typing import Optional, Tuple


class GmIdLUT:
    def __init__(self):
        self.tables = json.loads(Path(__file__).with_name("gmid.json").read_text(encoding="utf-8"))

    def lookup(self, dev: str, l: float, target_gmid: float) -> Optional[dict]:

        key = f"{dev}_L{l * 1e6:.1f}"
        if key not in self.tables:
            return None

        table = self.tables[key]
        if not table:
            return None

        best = min(table, key=lambda e: abs(e["gmid"] - target_gmid))
        return best

    def size_transistor(
        self, dev: str, gm_target: float, id_budget: float, l: float = 1e-6
    ) -> Tuple[float, float, dict]:

        dev = {"pmos": "pfet", "nfet": "nmos"}.get(dev.lower(), dev.lower())
        if dev not in ("nmos", "pfet") or min(gm_target, id_budget, l) <= 0:
            raise ValueError("Invalid device or nonpositive sizing target")
        target_gmid = gm_target / id_budget
        target_gmid = max(3, min(target_gmid, 30))

        entry = self.lookup(dev, l, target_gmid)
        if entry is None or entry["id_wl"] <= 0:
            raise ValueError("No characterized lookup entry at the requested length")

        wl = id_budget / entry["id_wl"]
        w = wl * l
        w = max(0.42e-6, min(w, 100e-6))

        return w, l, entry
