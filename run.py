import argparse
import json
import random
import shutil
from pathlib import Path

import numpy as np

from agent import SimulationBudgetReached, SizingReasoningAgent
from benchmark import NAMES
from benchmark.sim_wrapper import NGSPICE
from utils.client import DEFAULT_MODELS, ModelClient, ModelError


def run(client, circuit, seed, budget, sv, trace=False):
    random.seed(seed)
    np.random.seed(seed)
    start = client.calls
    agent = SizingReasoningAgent(client, verbose=False)
    try:
        agent.size(circuit, max_sims=budget, verification_mode=sv)
    except SimulationBudgetReached:
        pass
    rows = agent.simulations
    if not rows or all("error" in r["results"] for r in rows):
        raise RuntimeError(
            f"No usable simulation for {circuit}. Check ngspice with python -m benchmark --check."
        )
    first = next((r for r in rows if r["met"]), None)
    best = first or max(rows, key=lambda r: r["score"])
    result = dict(
        circuit=circuit,
        seed=seed,
        provider=client.provider,
        model=client.model,
        sv=sv,
        budget=budget,
        simulations=len(rows),
        api_calls=client.calls - start,
        met=bool(first),
        first_met=first["index"] if first else None,
        params=best["params"],
        measurements={k: v for k, v in best["results"].items() if k != "_raw"},
    )
    if trace:
        result.update(
            initializations=agent.initializations,
            measurements_by_step=rows,
            chains=[chain.to_dict() for chain in agent.trace.chains],
            decisions=agent.proposal_verifier.decisions if agent.proposal_verifier else [],
        )
    return result


def as_json(value):
    if isinstance(value, (np.ndarray, np.generic)):
        return value.tolist()
    raise TypeError(type(value).__name__)


def main():
    parser = argparse.ArgumentParser(description="Size one circuit or run the full suite.")
    parser.add_argument("circuit", metavar="CIRCUIT", choices=[*NAMES, "all"])
    parser.add_argument("--provider", choices=DEFAULT_MODELS, default="openrouter")
    parser.add_argument("--model")
    parser.add_argument(
        "--sv", choices=["resolution_confidence", "legacy", "none"], default="resolution_confidence"
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--budget", type=int, default=50)
    parser.add_argument("--out", type=Path, default=Path("results"))
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if (
        not 1 <= args.budget <= 50
        or args.runs < 1
        or args.seed < 0
        or args.seed + args.runs > 2**32
    ):
        parser.error("Use a budget of 1 to 50, positive runs and unsigned 32-bit seeds.")
    if not shutil.which(NGSPICE):
        parser.error("Set NGSPICE to the console executable.")
    client = ModelClient(args.provider, args.model)
    args.out.mkdir(parents=True, exist_ok=True)
    for circuit in NAMES if args.circuit == "all" else [args.circuit]:
        for seed in range(args.seed, args.seed + args.runs):
            output = args.out / f"{circuit}_{args.sv}_{seed}.json"
            if output.exists():
                raise SystemExit(f"{output} already exists. Choose another --out directory.")
            result = run(client, circuit, seed, args.budget, args.sv, args.trace)
            encoded = json.dumps(result, indent=2, default=as_json, allow_nan=False)
            with output.open("x", encoding="utf-8") as f:
                f.write(encoded + "\n")
            print(
                f"{output}  met={result['met']}  SPICE={result['simulations']}  calls={result['api_calls']}",
                flush=True,
            )


if __name__ == "__main__":
    try:
        main()
    except ModelError as exc:
        raise SystemExit(str(exc)) from None
