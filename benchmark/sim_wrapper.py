import json
import math
import os
import re
import shutil
import subprocess
import tempfile

BENCHMARK_DIR = os.path.dirname(os.path.abspath(__file__))
PDK_LIB = os.path.join(BENCHMARK_DIR, "pdk", "sky130_minimal.lib").replace("\\", "/")
CIRCUITS_DIR = os.path.join(BENCHMARK_DIR, "circuits")

NGSPICE = (
    os.getenv("NGSPICE")
    or shutil.which("ngspice_con")
    or ("ngspice_con" if os.name == "nt" else "ngspice")
)


def simulate(circuit_name: str, params: dict, timeout: int = 30, *, on_output=None) -> dict:

    circuit_dir = _find_circuit_dir(circuit_name)
    if circuit_dir is None:
        return {"error": f"Circuit '{circuit_name}' not found"}

    config_path = os.path.join(circuit_dir, "config.json")
    template_path = os.path.join(circuit_dir, "template.sp")

    if not os.path.exists(config_path) or not os.path.exists(template_path):
        return {"error": f"Missing config.json or template.sp in {circuit_dir}"}

    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)
    with open(template_path, "r", encoding="utf-8") as f:
        template = f.read()

    params = clamp_params(params, config)

    netlist = _fill_template(template, params)

    if on_output is not None:
        netlist = re.sub(r"(?mi)^op[ \t]*$", "op\nshow all", netlist, count=1)
    raw_output = _run_ngspice(netlist, timeout)
    if raw_output and on_output is not None:
        on_output(raw_output)
    if raw_output is None:
        return {"error": "ngspice execution failed or timed out"}

    results = _parse_results(raw_output, config)

    if "mirror_error_pct" not in results or results.get("mirror_error_pct") is None:
        raw = results.get("_raw", {})
        iout_meas = raw.get("iout_at_0p9")
        if iout_meas is not None and "Iref" in params:
            iref = params["Iref"]
            results["mirror_error_pct"] = abs(iout_meas - iref) / iref * 100

    return results


def get_circuit_info(circuit_name: str) -> dict:

    circuit_dir = _find_circuit_dir(circuit_name)
    if circuit_dir is None:
        return None
    config_path = os.path.join(circuit_dir, "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_specs(circuit_name: str) -> dict:

    info = get_circuit_info(circuit_name)
    if info is None:
        return None
    return {s["name"]: s for s in info["specs"]}


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def check_specs(circuit_name: str, results: dict) -> dict:

    specs = get_specs(circuit_name)
    if specs is None or "error" in results:
        return {"met": False, "details": {}}

    details = {}
    all_met = True
    for name, spec in specs.items():
        actual = results.get(name)
        if not _finite_number(actual):
            details[name] = {"target": spec["target"], "actual": None, "met": False}
            all_met = False
            continue

        if spec["direction"] == "maximize":
            met = actual >= spec["target"]
        else:
            met = actual <= spec["target"]

        details[name] = {
            "target": spec["target"],
            "actual": actual,
            "direction": spec["direction"],
            "met": met,
        }
        if not met:
            all_met = False

    return {"met": all_met, "details": details}


def compute_fom(circuit_name: str, results: dict) -> float:

    specs = get_specs(circuit_name)
    if specs is None or "error" in results:
        return 0.0

    fom = 1.0
    for name, spec in specs.items():
        actual = results.get(name)
        if not _finite_number(actual) or spec["target"] == 0:
            return 0.0
        ratio = actual / spec["target"]
        if spec["direction"] == "maximize":
            fom *= ratio
        else:
            if ratio <= 0:
                return 0.0
            fom /= ratio
    return fom


def compute_score(circuit_name: str, results: dict) -> float:

    specs = get_specs(circuit_name)
    if specs is None or "error" in results:
        return 0.0

    ratios = []
    for name, spec in specs.items():
        actual = results.get(name)
        if not _finite_number(actual) or spec["target"] == 0:
            return 0.0
        if spec["direction"] == "maximize":
            ratio = actual / spec["target"]
        else:
            ratio = spec["target"] / actual if actual != 0 else 2.0

        ratio = max(0.01, min(ratio, 2.0))
        ratios.append(ratio)

    import math

    return math.exp(sum(math.log(r) for r in ratios) / len(ratios))


def clamp_params(params: dict, config: dict) -> dict:

    valid = {p["name"] for p in config["parameters"]}
    params = {k: v for k, v in params.items() if k in valid}
    if not all(_finite_number(v) for v in params.values()):
        raise ValueError("Expected finite circuit parameters")
    for p in config["parameters"]:
        name = p["name"]
        if name not in params:
            params[name] = p.get("default", p["min"])
        params[name] = max(p["min"], min(p["max"], params[name]))
    return params


def _find_circuit_dir(circuit_name: str) -> str:

    if not re.fullmatch(r"[a-z0-9_]+", circuit_name):
        return None
    for level in ["easy", "medium", "hard"]:
        path = os.path.join(CIRCUITS_DIR, level, circuit_name)
        if os.path.isdir(path):
            return path
    return None


def _fill_template(template: str, params: dict) -> str:

    netlist = template
    for name, value in params.items():
        netlist = netlist.replace("{{" + name + "}}", f"{value:.6e}")

    netlist = netlist.replace("{{PDK_LIB}}", PDK_LIB)
    return netlist


def _run_ngspice(netlist: str, timeout: int) -> str:

    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", suffix=".sp", delete=False, dir=tempfile.gettempdir()
    ) as f:
        f.write(netlist)
        sp_path = f.name

    try:
        proc = subprocess.Popen(
            [NGSPICE, "-b", sp_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=os.path.dirname(sp_path),
            start_new_session=os.name != "nt",
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
            return stdout.decode("utf-8", errors="replace") + stderr.decode(
                "utf-8", errors="replace"
            )
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc.pid)
            proc.kill()
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            return None
    finally:
        try:
            os.unlink(sp_path)
        except OSError:
            pass


def _kill_process_tree(pid):

    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=10
            )
        else:
            import signal

            os.killpg(os.getpgid(pid), signal.SIGKILL)
    except Exception:
        pass


def _parse_results(raw_output: str, config: dict) -> dict:

    results = {}

    value_pattern = re.compile(r"([\w()]+)\s*=\s*([+-]?[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)")

    for match in value_pattern.finditer(raw_output):
        name = match.group(1)
        try:
            value = float(match.group(2))
            if math.isfinite(value):
                results[name] = value
            else:
                results.pop(name, None)
        except ValueError:
            pass

    mapped = {}
    for m in config.get("measurements", []):
        raw_name = m["ngspice_var"]
        spec_name = m["spec_name"]
        scale = m.get("scale", 1.0)
        transform = m.get("transform", None)

        if raw_name in results:
            val = results[raw_name] * scale
            if transform == "abs":
                val = abs(val)
            elif transform == "20log10":
                val = 20 * __import__("math").log10(abs(val)) if val != 0 else -999
            if math.isfinite(val):
                mapped[spec_name] = val

    mapped["_raw"] = results
    return mapped
