import math
from typing import Dict, List, Optional, Tuple

import numpy as np

from benchmark.sim_wrapper import simulate


def compute_sensitivity(
    circuit_name: str,
    params: Dict[str, float],
    delta: float = 0.2,
    timeout: int = 30,
    base_results: dict = None,
    method: str = "forward",
    simulator=None,
) -> Dict[str, Dict[str, float]]:

    run_sim = simulator or simulate

    if base_results is None:
        base_results = run_sim(circuit_name, params, timeout=timeout)
    if base_results is None:
        return {}

    spec_names = [k for k in base_results if k != "_raw" and base_results[k] is not None]

    sensitivity = {}

    for param_name, param_value in params.items():
        if param_value <= 0:
            continue

        sensitivity[param_name] = {}

        params_high = dict(params)
        params_high[param_name] = param_value * (1 + delta)
        results_high = run_sim(circuit_name, params_high, timeout=timeout)

        if method == "central":
            params_low = dict(params)
            params_low[param_name] = param_value * (1 - delta)
            results_low = run_sim(circuit_name, params_low, timeout=timeout)
        else:
            results_low = None

        for spec in spec_names:
            base_val = base_results.get(spec)
            high_val = results_high.get(spec) if results_high else None

            if base_val is None or high_val is None:
                sensitivity[param_name][spec] = 0.0
                continue

            if abs(base_val) < 1e-12:
                sensitivity[param_name][spec] = 0.0
                continue

            if method == "central" and results_low is not None:
                low_val = results_low.get(spec)
                if low_val is not None:
                    sens = (high_val - low_val) / (2 * delta) / abs(base_val)
                else:
                    sens = (high_val - base_val) / delta / abs(base_val)
            else:
                sens = (high_val - base_val) / delta / abs(base_val)

            sensitivity[param_name][spec] = round(sens, 4)

    return sensitivity


def sensitivity_to_causality(
    sensitivity: Dict[str, Dict[str, float]],
    threshold: float = 0.05,
) -> Dict[Tuple[str, str], int]:

    causality = {}
    for param, specs in sensitivity.items():
        base_param = param.rstrip("0123456789")
        for spec, value in specs.items():
            key = (spec, base_param)
            if abs(value) < threshold:
                causality[key] = 0
            elif value > 0:
                causality[key] = +1
            else:
                causality[key] = -1

            causality[(spec, param)] = causality[key]
    return causality


def compute_action_factor(
    sensitivity: Dict[str, Dict[str, float]],
    param: str,
    spec: str,
    gap_fraction: float,
    max_factor: float = 3.0,
    min_factor: float = 1.05,
) -> float:

    sens = sensitivity.get(param, {}).get(spec, 0)

    if abs(sens) < 0.01:
        return 1.2

    raw_factor = 1.0 + abs(gap_fraction) / abs(sens)

    factor = max(min_factor, min(raw_factor, max_factor))

    return round(factor, 3)


def joint_sensitivity_update(
    sensitivity: Dict[str, Dict[str, float]],
    params: Dict[str, float],
    param_ranges: Dict[str, Tuple[float, float]],
    specs: List[dict],
    current_results: dict,
    max_log_step: float = 0.7,
) -> Optional[Dict[str, float]]:

    param_names = list(params.keys())
    spec_names = []
    target_gap = []

    for s in specs:
        name = s["name"]
        actual = current_results.get(name)
        target = s.get("target")
        if actual is None or target is None or abs(target) < 1e-12:
            continue
        if s["direction"] == "maximize":
            if actual >= target:
                continue
            frac = (target - actual) / abs(actual) if abs(actual) > 1e-12 else 1.0
        else:
            if actual <= target:
                continue
            frac = (target - actual) / abs(actual) if abs(actual) > 1e-12 else -1.0
        spec_names.append(name)
        target_gap.append(frac)

    if not spec_names or not param_names:
        return None

    A = np.zeros((len(spec_names), len(param_names)))
    any_signal = False
    for j, pname in enumerate(param_names):
        row = sensitivity.get(pname, {})
        for i, sname in enumerate(spec_names):
            v = row.get(sname, 0.0)
            A[i, j] = v
            if abs(v) >= 0.02:
                any_signal = True

    if not any_signal:
        return None

    b = np.array(target_gap)

    try:
        dx, *_ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None

    new_params = dict(params)
    for j, pname in enumerate(param_names):
        step = float(dx[j])
        if abs(step) < 1e-9:
            continue
        step = max(-max_log_step, min(max_log_step, step))
        lo_hi = param_ranges.get(pname)
        new_val = params[pname] * math.exp(step)
        if lo_hi is not None:
            lo, hi = lo_hi
            new_val = max(lo, min(hi, new_val))
        new_params[pname] = new_val

    return new_params
