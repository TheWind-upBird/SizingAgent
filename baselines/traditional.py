import math
import random
import warnings

import numpy as np
from scipy.stats import norm
from sklearn.exceptions import ConvergenceWarning
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import Matern

from benchmark.sim_wrapper import check_specs, clamp_params, get_circuit_info, simulate
from utils.design_objective import feasibility_merit


def genetic_search(bounds, budget, seed, evaluate):
    rng = random.Random(seed)
    population = [[rng.uniform(lo, hi) for lo, hi in bounds] for _ in range(10)]
    fitness = [evaluate(x) for x in population[:budget]]
    remaining = budget - len(fitness)

    def select():
        i, j = rng.sample(range(len(population)), 2)
        return population[i if fitness[i] > fitness[j] else j]

    while remaining > 0:
        children = []
        for _ in range(min(remaining, 10)):
            a, b = select(), select()
            child = []
            for x, y, (lo, hi) in zip(a, b, bounds):
                alpha = rng.random()
                child.append(max(lo, min(hi, alpha * x + (1 - alpha) * y)))
            for i, (lo, hi) in enumerate(bounds):
                if rng.random() < 0.3:
                    if lo > 0:
                        sigma = 0.1 * (math.log10(hi) - math.log10(lo))
                        value = 10 ** (math.log10(child[i]) + rng.gauss(0, sigma))
                        child[i] = max(lo, min(hi, value))
                    else:
                        child[i] = rng.uniform(lo, hi)
            children.append(child)
        population = children
        fitness = [evaluate(x) for x in population]
        remaining -= len(population)


def bayesian_search(bounds, budget, seed, evaluate):
    rng = random.Random(seed)
    log_bounds = [(math.log10(max(lo, 1e-15)), math.log10(max(hi, 1e-14))) for lo, hi in bounds]
    gp = GaussianProcessRegressor(
        kernel=Matern(nu=2.5),
        alpha=1e-6,
        n_restarts_optimizer=2,
        random_state=np.random.RandomState(seed),
    )
    points, values = [], []

    def sample():
        return [rng.uniform(lo, hi) for lo, hi in log_bounds]

    def propose():
        if len(points) < 10:
            return sample()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", ConvergenceWarning)
                gp.fit(points, values)
        except (ValueError, np.linalg.LinAlgError):
            return sample()
        candidates = [sample() for _ in range(200)]
        mu, sigma = gp.predict(candidates, return_std=True)
        valid = sigma >= 1e-10
        if not np.any(valid):
            return sample()
        z = (mu[valid] - max(values)) / sigma[valid]
        improvement = np.full(len(candidates), -np.inf)
        improvement[valid] = sigma[valid] * (z * norm.cdf(z) + norm.pdf(z))
        return candidates[int(np.argmax(improvement))]

    for _ in range(budget):
        x = propose()
        values.append(evaluate([10**v for v in x]))
        points.append(x)


class Feasible(Exception):
    pass


def run_baseline(method, circuit, seed, budget=50):
    if not 1 <= budget <= 50:
        raise ValueError("Use a budget of 1 to 50 simulations")
    config = get_circuit_info(circuit)
    names = [p["name"] for p in config["parameters"]]
    bounds = [(p["min"], p["max"]) for p in config["parameters"]]
    cache = {}
    rows = []

    def evaluate(values):
        params = clamp_params(dict(zip(names, values)), config)
        key = tuple(f"{params[name]:.6e}" for name in names)
        if key in cache:
            return cache[key]
        results = simulate(circuit, params)
        merit = feasibility_merit(config, results)
        met = check_specs(circuit, results)["met"]
        rows.append({"params": params, "results": results, "merit": merit, "met": met})
        cache[key] = merit
        if met:
            raise Feasible
        return merit

    search = {"ga": genetic_search, "bo": bayesian_search}[method]
    try:
        search(bounds, budget, seed, evaluate)
    except Feasible:
        pass
    if all("error" in r["results"] for r in rows):
        raise RuntimeError(f"No usable simulation for {circuit} with {method}")
    best = max(rows, key=lambda r: (r["met"], r["merit"]))
    return {
        "circuit": circuit,
        "seed": seed,
        "budget": budget,
        "simulations": len(rows),
        "api_calls": 0,
        "met": best["met"],
        "first_met": len(rows) if best["met"] else None,
        "params": best["params"],
        "measurements": {k: v for k, v in best["results"].items() if k != "_raw"},
    }
