import math
import re


def frequency_resolution(config, template):
    text = "\n".join(line for line in template.splitlines() if not line.lstrip().startswith("*"))
    commands = re.findall(r"(?im)^\s*\.?ac\s+(\w+)\s+(\d+)\s+", text)
    if any(mode.lower() not in ("dec", "oct") for mode, n in commands):
        return {}
    sweeps = set((mode.lower(), int(n)) for mode, n in commands)
    if len(sweeps) != 1:
        return {}
    mode, density = next(iter(sweeps))
    if density <= 0:
        return {}
    ratio = (10.0 if mode == "dec" else 2.0) ** (1.0 / density)
    if not math.isfinite(ratio) or ratio <= 1:
        return {}
    assignments = re.findall(r"(?im)^\s*let\s+(\w+)\s*=\s*([^\r\n]+)", text)
    sampled = set()
    number = r"(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?"
    scale = rf"(?:\s*[*/]\s*{number})?"

    def valid_scale(expr):
        return all(
            math.isfinite(float(v)) and float(v) > 0
            for v in re.findall(rf"[*/]\s*({number})", expr, re.I)
        )

    for name, expr in assignments:
        if valid_scale(expr) and re.fullmatch(
            rf"\s*frequency\s*\[\s*[A-Za-z_]\w*\s*\]{scale}\s*", expr, re.I
        ):
            sampled.add(name.lower())
    for _ in range(len(assignments)):
        previous = len(sampled)
        for name, expr in assignments:
            match = re.fullmatch(rf"\s*([A-Za-z_]\w*){scale}\s*", expr, re.I)
            if match and valid_scale(expr) and match.group(1).lower() in sampled:
                sampled.add(name.lower())
        if len(sampled) == previous:
            break
    for _ in range(len(assignments)):
        invalid = set()
        for name, expr in assignments:
            if name.lower() not in sampled or re.fullmatch(r"\s*0(?:\.0*)?\s*", expr):
                continue
            direct = re.fullmatch(rf"\s*frequency\s*\[\s*[A-Za-z_]\w*\s*\]{scale}\s*", expr, re.I)
            alias = re.fullmatch(rf"\s*([A-Za-z_]\w*){scale}\s*", expr, re.I)
            if not valid_scale(expr) or not (direct or alias and alias.group(1).lower() in sampled):
                invalid.add(name.lower())
        if not invalid:
            break
        sampled -= invalid
    result = {}
    for m in config.get("measurements", []):
        var = m.get("ngspice_var", "").lower()
        if var in sampled:
            result[m["spec_name"]] = {
                "kind": "log_frequency_bin",
                "grid_ratio": ratio,
                "fractional_bin": ratio - 1.0,
                "sweep": mode,
                "points_per_interval": density,
                "ngspice_var": var,
            }
    return result
