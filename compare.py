import argparse
import csv
import json
import math
import shutil
from pathlib import Path

from baselines import run_baseline
from benchmark import NAMES
from benchmark.sim_wrapper import NGSPICE, compute_score, get_circuit_info
from run import as_json, run
from utils.client import ModelClient, ModelError
from utils.design_objective import feasibility_merit

METHODS = ("sizingagent", "ga", "bo")


def load_seeds():
    path = Path(__file__).parent / "benchmark" / "seeds.csv"
    with path.open(encoding="utf-8", newline="") as f:
        return {r["circuit"]: [int(r[f"run{i}"]) for i in range(15)] for r in csv.DictReader(f)}


def summarize(rows):
    n = len(rows)
    c = sum(row["met"] for row in rows)
    metrics = {
        "successes": c,
        "runs": n,
        "pass@1": c / n,
        "mean_simulations": sum(row["simulations"] for row in rows) / n,
        "mean_score": sum(row["score"] for row in rows) / n,
    }
    if n >= 5:
        metrics["pass@5"] = 1 - math.comb(n - c, 5) / math.comb(n, 5)
    return metrics


def main():
    parser = argparse.ArgumentParser(
        description="Compare sizing methods on shared circuits and seeds."
    )
    parser.add_argument("circuit", metavar="CIRCUIT", choices=[*NAMES, "all"])
    parser.add_argument("--methods", nargs="+", choices=METHODS, default=METHODS)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--budget", type=int, default=50)
    parser.add_argument("--out", type=Path, default=Path("results/comparison"))
    args = parser.parse_args()
    if not 1 <= args.runs <= 15 or not 1 <= args.budget <= 50:
        parser.error("Choose 1 to 15 runs and 1 to 50 simulations per run.")
    if not shutil.which(NGSPICE):
        parser.error("Set NGSPICE to the console executable.")
    seeds = load_seeds()
    client = ModelClient("openrouter") if "sizingagent" in args.methods else None
    for circuit in NAMES if args.circuit == "all" else [args.circuit]:
        config = get_circuit_info(circuit)
        for method in dict.fromkeys(args.methods):
            folder = args.out / f"budget_{args.budget}" / circuit / method
            folder.mkdir(parents=True, exist_ok=True)
            rows = []
            for i, seed in enumerate(seeds[circuit][: args.runs]):
                path = folder / f"run{i}.json"
                if path.exists():
                    row = json.loads(path.read_text(encoding="utf-8"))
                    if (row["seed"], row["circuit"], row["method"], row["budget"]) != (
                        seed,
                        circuit,
                        method,
                        args.budget,
                    ):
                        raise SystemExit(
                            f"Incompatible record at {path}. Use another --out directory."
                        )
                else:
                    if method == "sizingagent":
                        row = run(client, circuit, seed, args.budget, "resolution_confidence")
                    else:
                        row = run_baseline(method, circuit, seed, args.budget)
                    row.update(
                        method=method,
                        score=compute_score(circuit, row["measurements"]),
                        merit=feasibility_merit(config, row["measurements"]),
                    )
                    temp = path.with_suffix(".tmp")
                    temp.write_text(
                        json.dumps(row, indent=2, default=as_json, allow_nan=False) + "\n",
                        encoding="utf-8",
                    )
                    temp.replace(path)
                rows.append(row)
            print(json.dumps({"circuit": circuit, "method": method, **summarize(rows)}), flush=True)


if __name__ == "__main__":
    try:
        main()
    except ModelError as exc:
        raise SystemExit(str(exc)) from None
