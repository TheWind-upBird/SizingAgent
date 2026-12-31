import json
import math
import os
from typing import Optional

from benchmark.sim_wrapper import _find_circuit_dir
from utils.structured_output import finite_number, generate_structured


def _range_midpoint(p):
    return math.sqrt(p["min"] * p["max"]) if p["min"] > 0 else (p["min"] + p["max"]) / 2


def llm_derive_and_size(
    circuit_name: str,
    llm_client,
    specs_dict: dict,
    config: dict,
    diagnostics=None,
    previous_attempts=None,
) -> Optional[dict]:

    circuit_dir = _find_circuit_dir(circuit_name)
    if circuit_dir is None:
        return None

    template_path = os.path.join(circuit_dir, "template.sp")
    with open(template_path, "r", encoding="utf-8", errors="replace") as f:
        template = f.read()

    specs_desc = "\n".join(
        f"  - {s['name']}: target={s['target']}, direction={s['direction']}"
        for s in config["specs"]
    )
    params_list = [p["name"] for p in config["parameters"]]
    params_desc = "\n".join(
        f"  - {p['name']}: [{p['min']:.2e}, {p['max']:.2e}]" for p in config["parameters"]
    )

    wl_params = [p for p in params_list if p.startswith("W") or p.startswith("L")]
    [p for p in params_list if p not in wl_params]

    vdd = config.get("vdd", 1.8)
    if diagnostics is None:
        diagnostics = {}

    prompt = f"""You are an expert analog circuit designer. Analyze this SPICE netlist on SKY130 130nm.

NETLIST:
{template}

TARGET SPECS:
{specs_desc}

TUNABLE PARAMETERS (with allowed ranges):
{params_desc}

VDD = {vdd}V

TASK: Derive the circuit equations and compute initial parameter values.

Previous initialization attempts and their actual SPICE measurements:
{json.dumps(previous_attempts or [], ensure_ascii=False)}
Use these measurements to revise a failed operating point. Avoid repeating a failed candidate.
Treat measurement definitions in the netlist as the meaning of the targets.

CRITICAL: Start from the POWER BUDGET. This is the most common mistake.

Think step by step:
1. Identify the circuit topology and count how many current branches draw from VDD
2. **POWER FIRST**, if a power target exists: Read its measurement definition in the netlist.
   Compute the allowed current for the branches included in that measurement: I_budget = power_target / VDD.
   For quiescent control power, exclude load current from this budget and account for load current separately.
   Then divide by number of branches to get Ibias. Use 70% of max (safety margin).
   Example: power<=500uW, VDD=1.8V, 2 branches → Ibias = 0.7 * 500e-6 / (2 * 1.8) = 97uA
3. Write the key small-signal equation for EACH spec
4. From target specs + the Ibias you computed, work backwards to find gm targets
5. Size transistors: gm = 2*Id/Vov, choose Vov=0.15V, then W/L = 2*Id/(mu_cox*Vov^2)
6. For minimize specs (power, Vout_min), ensure your values are WELL BELOW target, not at boundary

SKY130 device data:
  NMOS: mu_cox=222uA/V2, Vth=0.57V, lambda=0.083/V (at L=1um)
  PFET: mu_cox=47uA/V2, Vth=0.93V, lambda=0.04/V (at L=1um)
  gm = 2*Id/Vov, where Vov = Vgs - Vth (typically 0.1-0.2V for moderate inversion)
  W/L = 2*Id / (mu_cox * Vov^2)

Output ONLY this JSON:
{{
  "topology": "name of the circuit type",
  "equations": {{
    "spec_name": "equation string"
  }},
  "transistor_sizing": [
    {{
      "param_W": "W1",
      "param_L": "L1",
      "device_type": "nmos or pfet",
      "gm_target": 0.001,
      "Id_budget": 5e-05,
      "L_choice": 1e-06,
      "reasoning": "why this gm and Id"
    }}
  ],
  "other_params": {{
    "Ibias": 5e-05,
    "Cc": 2e-12
  }},
  "reasoning": "brief overall analysis"
}}

RULES:
- Every W and L parameter must appear in transistor_sizing
- Every non-W/L parameter must appear in other_params
- gm_target in Siemens (S), Id_budget in Amps (A), L_choice in meters (m)
- other_params values in SI units
- All values must be numbers, not strings
- Emit one complete JSON object. Escape newlines inside strings. Keep reasoning concise.
- Account for fixed input biases, headroom, and current ratios in the actual netlist.
- The program maps gm_target/Id_budget to width using a device lookup table. Equations are approximate priors.
- SELF-CHECK before output: verify gm = 2*Id/Vov gives enough GBW = gm/(2*pi*CL)
- SELF-CHECK: verify the power of the branches included in the specified measurement is below its target.
- Use shorter L (0.5um) for speed-critical devices, longer L (1-2um) for gain-critical
- Output ONLY the JSON"""

    system = "You are an expert analog circuit designer. Derive equations and size transistors. Output only JSON."

    def validate(response):
        if not isinstance(response, dict) or not isinstance(
            response.get("transistor_sizing"), list
        ):
            return "transistor_sizing must be an array in the outer object"
        for item in response["transistor_sizing"]:
            if not isinstance(item, dict):
                return "each transistor entry must be an object"
            for field in ("gm_target", "Id_budget", "L_choice"):
                if not finite_number(item.get(field)) or item[field] <= 0:
                    return field + " must be a positive finite number"
        other = response.get("other_params", {})
        if not isinstance(other, dict) or any(not finite_number(v) for v in other.values()):
            return "other_params must contain finite numeric values"
        return None

    response = generate_structured(
        llm_client,
        prompt,
        system=system,
        temperature=0.2,
        validate=validate,
        diagnostics=diagnostics,
    )

    if (
        not isinstance(response, dict)
        or "error" in response
        or not isinstance(response.get("transistor_sizing"), list)
    ):
        diagnostics["error"] = "invalid_initialization_schema"
        return None
    diagnostics["derivation"] = response

    params = {}
    param_ranges = {p["name"]: (p["min"], p["max"]) for p in config["parameters"]}

    transistor_sizing = response.get("transistor_sizing", [])
    for t in transistor_sizing:
        if not isinstance(t, dict):
            continue
        try:
            w_name = t.get("param_W", "")
            l_name = t.get("param_L", "")
            dev_type = t.get("device_type", "nmos")
            gm_target = float(t.get("gm_target", 0.5e-3))
            id_budget = float(t.get("Id_budget", 50e-6))
            l_choice = float(t.get("L_choice", 1e-6))

            W, L = _size_with_gmid(dev_type, gm_target, id_budget, l_choice)

            if w_name and w_name in param_ranges:
                lo, hi = param_ranges[w_name]
                params[w_name] = max(lo, min(hi, W))
            if l_name and l_name in param_ranges:
                lo, hi = param_ranges[l_name]
                params[l_name] = max(lo, min(hi, L))
        except (ValueError, TypeError, KeyError):
            continue

    other = response.get("other_params", {})
    if not isinstance(other, dict):
        other = {}
    for k, v in other.items():
        if k in param_ranges:
            try:
                v = float(v)
                lo, hi = param_ranges[k]
                params[k] = max(lo, min(hi, v))
            except (ValueError, TypeError):
                pass

    diagnostics["missing_parameters"] = []
    for p in config["parameters"]:
        if p["name"] not in params:
            diagnostics["missing_parameters"].append(p["name"])
            params[p["name"]] = _range_midpoint(p)

    return params


def _size_with_gmid(dev_type: str, gm_target: float, id_budget: float, l: float = 1e-6) -> tuple:

    try:
        from agent.gmid_lut import GmIdLUT

        lut = GmIdLUT()
        w, l_out, _ = lut.size_transistor(dev_type, gm_target, id_budget, l)
        return w, l_out
    except ValueError:
        pass

    SKY130 = {
        "nmos": {"mu_cox": 222e-6, "vth": 0.57},
        "pfet": {"mu_cox": 47e-6, "vth": 0.93},
    }
    dev_key = "pfet" if "pfet" in dev_type or "pmos" in dev_type else "nmos"
    mu_cox = SKY130[dev_key]["mu_cox"]

    if gm_target <= 0:
        gm_target = 0.5e-3
    vov = 2 * id_budget / gm_target
    vov = max(0.05, min(vov, 0.4))

    wl = 2 * id_budget / (mu_cox * vov**2)
    w = wl * l
    w = max(0.42e-6, min(w, 100e-6))

    return w, l
