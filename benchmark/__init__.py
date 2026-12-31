import json
from pathlib import Path

CIRCUITS = json.loads(Path(__file__).with_name("circuits.json").read_text(encoding="utf-8"))
NAMES = [c["name"] for c in CIRCUITS]
