import math


def feasibility_merit(config, results):
    if not isinstance(results, dict) or "error" in results:
        return 0.0
    violation = 0.0
    for spec in config["specs"]:
        actual = results.get(spec["name"])
        if (
            not isinstance(actual, (int, float))
            or isinstance(actual, bool)
            or not math.isfinite(actual)
        ):
            return 0.0
        signed = (
            (spec["target"] - actual)
            if spec["direction"] == "maximize"
            else (actual - spec["target"])
        )
        violation += max(0.0, signed / max(abs(spec["target"]), 1e-12))
    return 1.0 / (1.0 + violation)
