import argparse
import json
from pathlib import Path

from . import CIRCUITS, NAMES
from .sim_wrapper import check_specs, get_circuit_info, simulate


def main():
    parser = argparse.ArgumentParser(description="Evaluate a circuit with ngspice.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true")
    group.add_argument("--check", action="store_true")
    group.add_argument("circuit", nargs="?", choices=NAMES)
    parser.add_argument("--params", type=Path)
    args = parser.parse_args()
    if args.params and not args.circuit:
        parser.error("--params requires a circuit name")
    if args.list:
        for c in CIRCUITS:
            print(f"{c['level']:6} {c['name']:32} {c['parameters']:2}  {', '.join(c['specs'])}")
        return
    params = json.loads(args.params.read_text(encoding="utf-8")) if args.params else {}
    if args.circuit:
        allowed = {p["name"] for p in get_circuit_info(args.circuit)["parameters"]}
        if not isinstance(params, dict) or set(params) - allowed:
            parser.error("Use a JSON object with parameter names from the circuit configuration.")
    failed = 0
    for name in NAMES if args.check else [args.circuit]:
        results = simulate(name, params)
        results.pop("_raw", None)
        assessment = check_specs(name, results)
        missing = [
            s["name"] for s in get_circuit_info(name)["specs"] if results.get(s["name"]) is None
        ]
        if args.check:
            status = results.get("error") or ("missing " + ", ".join(missing) if missing else "ok")
            print(f"{name:34} {status}", flush=True)
        else:
            print(json.dumps({"measurements": results, **assessment}, indent=2))
        failed += bool(missing or "error" in results)
    if failed:
        raise SystemExit(f"{failed} incomplete simulations")


if __name__ == "__main__":
    main()
