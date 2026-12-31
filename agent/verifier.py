import ast
import math
import re

from agent.reasoning_chain import (
    ReasoningChain,
    ReasoningStep,
    StepType,
    VerificationStatus,
)


class Verifier:
    def __init__(
        self,
        tech: dict = None,
        sensitivity: dict = None,
        disabled: bool = False,
        advisory: bool = False,
        sensitivity_delta: float = 0.2,
    ):
        self.tech = tech or {}
        self.tolerance = 0.15

        self.sensitivity = sensitivity

        self.disabled = disabled
        self.advisory = advisory
        self.sensitivity_warnings = []
        if advisory and sensitivity is not None:
            self.sensitivity = {}
            for param, metrics in sensitivity.items():
                self.sensitivity[param] = {}
                for spec, value in metrics.items():
                    if not math.isfinite(value) or abs(value * sensitivity_delta) > 0.5:
                        self.sensitivity_warnings.append(f"{param}: {spec}")
                    else:
                        self.sensitivity[param][spec] = value

    def verify_chain(self, chain: ReasoningChain, measurement_context=None) -> ReasoningChain:

        self.measurement_context = measurement_context
        if self.disabled:
            for step in chain.steps:
                step.verification = VerificationStatus.VERIFIED
                step.verification_detail = "verifier disabled"
            return chain
        for step in chain.steps:
            fact_error = self._measurement_error(step)
            if fact_error:
                step.verification = VerificationStatus.FAILED
                step.verification_detail = fact_error
                continue
            self._verify_step(step, chain)
            if (
                self.advisory
                and step.step_type == StepType.ACTION
                and step.verification == VerificationStatus.FAILED
            ):
                step.verification = VerificationStatus.WARNING
                step.verification_detail += (
                    "; evaluate the bounded joint proposal with current measurements"
                )
        return chain

    def _measurement_error(self, step):

        context = getattr(self, "measurement_context", None)
        if not context:
            return None
        specs = {s["name"]: s for s in context["config"]["specs"]}
        measured = context["results"]
        f = step.formal
        if step.step_type == StepType.ACTION and context.get("reject_noop_proposals"):
            current, proposed = context.get("params"), context.get("proposed")
            if (
                current
                and proposed
                and current.keys() == proposed.keys()
                and all(f"{current[name]:.6e}" == f"{proposed[name]:.6e}" for name in current)
            ):
                return (
                    "The entire bounded joint proposal leaves the SPICE netlist unchanged. "
                    "At least one listed parameter is at its bound, the requested factor is1, "
                    "or the changes cancel/round away. Choose a different effective parameter "
                    "or direction; do not repeat the same zero-motion proposal."
                )

        def close(a, b, scale):
            return (
                isinstance(a, (int, float))
                and not isinstance(a, bool)
                and math.isfinite(a)
                and abs(a - b) <= max(abs(b) * 0.01, abs(scale) * 0.001, 1e-12)
            )

        def target_matches(a, b):
            return (
                isinstance(a, (int, float))
                and not isinstance(a, bool)
                and math.isfinite(a)
                and abs(a - b) <= max(abs(b) * 1e-9, 1e-12)
            )

        if step.step_type == StepType.OBSERVATION:
            name = f.get("spec")
            if name not in specs:
                return None
            spec = specs[name]
            if (
                not target_matches(f.get("target"), spec["target"])
                or f.get("direction") != spec["direction"]
            ):
                return f"Authoritative specification: {name} {spec['direction']} target={spec['target']}; do not substitute a different target or direction"
            actual = measured.get(name)
            if actual is not None and not close(f.get("actual"), actual, spec["target"]):
                return f"Authoritative current SPICE measurement: {name}={actual}; use its declared unit"
        if step.step_type == StepType.CONSTRAINT_CHECK:
            text = f.get("constraint", "")
            matching = [
                (s, m)
                for name, s in specs.items()
                if (m := re.match(r"^\s*" + re.escape(name) + r"\s*(<=|>=|[≤≥<>])", text))
            ]
            if len(matching) != 1:
                return None
            spec, expression = matching[0]
            actual = measured.get(spec["name"])
            if actual is None:
                return f"No current SPICE measurement for {spec['name']}; this constraint cannot be certified"
            operator = "<=" if spec["direction"] == "minimize" else ">="
            seen = expression.group(1)
            if seen in ("≤", "≥"):
                seen = {"≤": "<=", "≥": ">="}[seen]
            met = (
                actual <= spec["target"]
                if spec["direction"] == "minimize"
                else actual >= spec["target"]
            )
            reported_met = (
                actual < spec["target"]
                if seen == "<"
                else actual > spec["target"]
                if seen == ">"
                else met
            )
            if (
                seen not in (operator, operator[0])
                or not target_matches(f.get("rhs_value"), spec["target"])
                or not close(f.get("lhs_value"), actual, spec["target"])
                or f.get("satisfied") is not reported_met
            ):
                return f"Authoritative current constraint: {spec['name']}={actual} {operator} {spec['target']}; satisfied={met}. Use this measured value and configured limit, not an assumed budget"
        return None

    def _verify_step(self, step: ReasoningStep, chain: ReasoningChain):

        verifiers = {
            StepType.OBSERVATION: self._verify_observation,
            StepType.EQUATION: self._verify_equation,
            StepType.EVALUATION: self._verify_evaluation,
            StepType.CONSTRAINT_CHECK: self._verify_constraint,
            StepType.ACTION: self._verify_action,
            StepType.SATURATION_GUARD: self._verify_saturation,
            StepType.DIAGNOSIS: self._verify_diagnosis,
            StepType.SIDE_EFFECT: self._verify_side_effect,
        }
        verifier = verifiers.get(step.step_type)
        if verifier:
            verifier(step, chain)
        else:
            step.verification = VerificationStatus.SKIPPED

    def _verify_observation(self, step: ReasoningStep, chain: ReasoningChain):

        f = step.formal
        context = getattr(self, "measurement_context", None)
        if context and f.get("spec") not in {s["name"] for s in context["config"]["specs"]}:
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = "Supplementary observation is not certified by the configured specification measurements"
            return
        actual = f.get("actual", 0)
        target = f.get("target", 0)
        direction = f.get("direction", "maximize")

        if direction == "maximize":
            expected_met = actual >= target
            (target - actual) / target * 100 if target != 0 else 0
        else:
            expected_met = actual <= target
            (actual - target) / target * 100 if target != 0 else 0

        if f.get("met") == expected_met:
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = f"met={expected_met} correct"
        else:
            step.verification = VerificationStatus.FAILED
            step.verification_detail = f"met should be {expected_met}, got {f.get('met')}"

    def _verify_equation(self, step, chain):
        step.verification = VerificationStatus.UNVERIFIABLE
        step.verification_detail = "No handwritten equation reference; SPICE measures the design"

    def _verify_evaluation(self, step: ReasoningStep, chain: ReasoningChain):

        f = step.formal
        expr_str = f.get("expression", "")
        variables = f.get("variables", {})
        claimed_result = f.get("result")

        if claimed_result is None:
            step.verification = VerificationStatus.SKIPPED
            return

        computed = self._safe_eval(expr_str, variables)

        if computed is not None:
            if claimed_result == 0:
                close = abs(computed) < 1e-10
            else:
                relative_error = abs(computed - claimed_result) / abs(claimed_result)
                close = relative_error < self.tolerance

            if close:
                step.verification = VerificationStatus.VERIFIED
                step.verification_detail = f"Computed {computed:.4g} ≈ claimed {claimed_result:.4g}"
            else:
                step.verification = VerificationStatus.FAILED
                error_detail = (
                    f"absolute error: {abs(computed):.4g}"
                    if claimed_result == 0
                    else f"error: {abs(computed - claimed_result) / abs(claimed_result) * 100:.1f}%"
                )
                step.verification_detail = (
                    f"Computed {computed:.4g} ≠ claimed {claimed_result:.4g} ({error_detail})"
                )
        else:
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = f"Could not parse expression: {expr_str}"

    def _verify_constraint(self, step: ReasoningStep, chain: ReasoningChain):

        f = step.formal
        lhs = f.get("lhs_value")
        rhs = f.get("rhs_value")
        claimed_satisfied = f.get("satisfied")

        if lhs is None or rhs is None:
            step.verification = VerificationStatus.SKIPPED
            return

        if not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in (lhs, rhs)
        ) or not isinstance(claimed_satisfied, bool):
            step.verification = VerificationStatus.FAILED
            step.verification_detail = "Constraint checks require finite evaluated numeric values and a Boolean satisfied flag"
            return

        constraint = f.get("constraint", "")
        if "<=" in constraint or "≤" in constraint:
            actual_satisfied = lhs <= rhs
        elif ">=" in constraint or "≥" in constraint:
            actual_satisfied = lhs >= rhs
        elif "<" in constraint:
            actual_satisfied = lhs < rhs
        elif ">" in constraint:
            actual_satisfied = lhs > rhs
        else:
            actual_satisfied = lhs <= rhs

        if claimed_satisfied == actual_satisfied:
            context = getattr(self, "measurement_context", None)
            if context and not any(
                re.match(r"^\s*" + re.escape(s["name"]) + r"\s*(<=|>=|[≤≥<>])", constraint)
                for s in context["config"]["specs"]
            ):
                step.verification = VerificationStatus.UNVERIFIABLE
                step.verification_detail = "The numerical inequality is consistent, but this quantity is not bound to the configured SPICE measurements"
                return
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = f"{lhs:.4g} vs {rhs:.4g}: satisfied={actual_satisfied}"
        else:
            step.verification = VerificationStatus.FAILED
            step.verification_detail = (
                f"Claimed satisfied={claimed_satisfied} but "
                f"{lhs:.4g} vs {rhs:.4g} → actually {actual_satisfied}"
            )

    def _verify_action(self, step: ReasoningStep, chain: ReasoningChain):

        f = step.formal
        param = f.get("param", "")
        direction = f.get("direction", "")
        spec = chain.spec_name
        param.rstrip("0123456789")

        obs_step = None
        for s in chain.steps:
            if s.step_type == StepType.OBSERVATION:
                obs_step = s
                break

        if obs_step is None:
            step.verification = VerificationStatus.UNVERIFIABLE
            return

        spec_direction = obs_step.formal.get("direction", "maximize")
        spec_met = obs_step.formal.get("met", False)

        if spec_met:
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = "Spec already met, action is for optimization"
            return

        need_spec_increase = spec_direction == "maximize"

        if self.sensitivity is not None:
            sens_value = None
            if param in self.sensitivity and spec in self.sensitivity[param]:
                sens_value = self.sensitivity[param][spec]
            if sens_value is not None:
                threshold = 0.05
                if abs(sens_value) < threshold:
                    step.verification = VerificationStatus.WARNING
                    step.verification_detail = (
                        f"[Data-driven] Low sensitivity: ∂{spec}/∂{param} = {sens_value:.3f} ≈ 0"
                    )
                    return

                if direction == "increase":
                    spec_will_increase = sens_value > 0
                else:
                    spec_will_increase = sens_value < 0

                agreed = need_spec_increase == spec_will_increase

                if agreed:
                    step.verification = VerificationStatus.VERIFIED
                    step.verification_detail = (
                        f"[Data-driven] Causality correct: {direction} {param} → "
                        f"∂{spec}/∂{param} = {sens_value:+.3f} → "
                        f"{spec} {'↑' if spec_will_increase else '↓'} (desired)"
                    )
                else:
                    step.verification = VerificationStatus.FAILED
                    step.verification_detail = (
                        f"[Data-driven] Causality violation: {direction} {param} → "
                        f"∂{spec}/∂{param} = {sens_value:+.3f} → "
                        f"{spec} {'↑' if spec_will_increase else '↓'} "
                        f"but need {'↑' if need_spec_increase else '↓'}"
                    )
                return

        step.verification = VerificationStatus.UNVERIFIABLE
        step.verification_detail = "No measured sensitivity for this parameter and specification"

    def _verify_saturation(self, step: ReasoningStep, chain: ReasoningChain):

        f = step.formal
        vds = f.get("vds", 0)
        vov = f.get("vov", 0)
        claimed_sat = f.get("in_saturation", False)

        actual_sat = vds > vov

        if claimed_sat == actual_sat:
            step.verification = VerificationStatus.VERIFIED
            margin = vds - vov
            step.verification_detail = (
                f"Vds={vds * 1e3:.0f}mV {'>' if actual_sat else '<='} "
                f"Vov={vov * 1e3:.0f}mV (margin={margin * 1e3:.0f}mV)"
            )
        else:
            step.verification = VerificationStatus.FAILED
            step.verification_detail = (
                f"Claimed in_saturation={claimed_sat} but "
                f"Vds={vds * 1e3:.0f}mV, Vov={vov * 1e3:.0f}mV → actually {actual_sat}"
            )

    def _verify_diagnosis(self, step: ReasoningStep, chain: ReasoningChain):

        f = step.formal
        mechanism = f.get("mechanism", "")

        if getattr(self, "measurement_context", None):
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = "Physical diagnosis is a hypothesis; relevant vocabulary does not establish correctness"
            return

        spec = chain.spec_name.lower()
        if any(kw in mechanism.lower() for kw in [spec, "gm", "ro", "gain", "gbw", "bw", "power"]):
            step.verification = VerificationStatus.VERIFIED
            step.verification_detail = "Mechanism references relevant circuit quantities"
        else:
            step.verification = VerificationStatus.UNVERIFIABLE
            step.verification_detail = "Cannot automatically verify diagnosis mechanism"

    def _verify_side_effect(self, step, chain):
        step.verification = VerificationStatus.UNVERIFIABLE
        step.verification_detail = "Coupled effects require simulation"

    def _safe_eval(self, expr_str, variables):
        if not isinstance(expr_str, str) or len(expr_str) > 512 or not isinstance(variables, dict):
            return None
        functions = {
            "sqrt": math.sqrt,
            "log": math.log,
            "log10": math.log10,
            "exp": math.exp,
            "abs": abs,
        }

        def number(node):
            if isinstance(node, ast.Constant) and type(node.value) in (float, int):
                return float(node.value)
            if isinstance(node, ast.Name):
                return math.pi if node.id == "pi" else float(variables[node.id])
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
                return (-1 if isinstance(node.op, ast.USub) else 1) * number(node.operand)
            if isinstance(node, ast.BinOp):
                a, b = number(node.left), number(node.right)
                if isinstance(node.op, ast.Add):
                    return a + b
                if isinstance(node.op, ast.Sub):
                    return a - b
                if isinstance(node.op, ast.Mult):
                    return a * b
                if isinstance(node.op, ast.Div):
                    return a / b
                if isinstance(node.op, ast.Pow):
                    return math.pow(a, b)
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and len(node.args) == 1
                and not node.keywords
            ):
                return functions[node.func.id](number(node.args[0]))
            raise ValueError

        try:
            text = expr_str.replace("×", "*").replace("∥", "||").replace("π", "pi")
            text = re.sub(r"^\s*\w+\s*=(?!=)", "", text)
            values = [
                number(ast.parse(part.strip(), mode="eval").body) for part in text.split("||")
            ]
            if len(values) == 1:
                result = values[0]
            elif len(values) == 2:
                result = values[0] * values[1] / sum(values)
            else:
                return None
            return result if math.isfinite(result) else None
        except (KeyError, ValueError, TypeError, SyntaxError, ArithmeticError, RecursionError):
            return None
