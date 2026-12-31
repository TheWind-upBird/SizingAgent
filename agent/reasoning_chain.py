import math
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List


def canonical_action_factor(factor: float) -> float:

    value = float(factor)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Action factor must be finite and positive")
    magnitude = value if value >= 1 else 1.0 / value
    if not math.isfinite(magnitude):
        raise ValueError("Action factor reciprocal overflow")
    return magnitude


class StepType(Enum):
    OBSERVATION = "observation"
    EQUATION = "equation"
    EVALUATION = "evaluation"
    CONSTRAINT_CHECK = "constraint"
    DIAGNOSIS = "diagnosis"
    ACTION = "action"
    SIDE_EFFECT = "side_effect"
    SATURATION_GUARD = "saturation"


class VerificationStatus(Enum):
    VERIFIED = "verified"
    FAILED = "failed"
    UNVERIFIABLE = "unverifiable"
    WARNING = "warning"
    SKIPPED = "skipped"


@dataclass
class ReasoningStep:
    step_type: StepType
    description: str
    formal: Dict[str, Any]
    verification: VerificationStatus = VerificationStatus.SKIPPED
    verification_detail: str = ""

    def to_dict(self) -> dict:
        return {
            "type": self.step_type.value,
            "description": self.description,
            "formal": self.formal,
            "verified": self.verification.value,
            "detail": self.verification_detail,
        }


@dataclass
class ReasoningChain:
    circuit_name: str
    iteration: int
    spec_name: str
    steps: List[ReasoningStep] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)
    source: str = "rule"

    actions: List[Dict] = field(default_factory=list)

    @property
    def is_verified(self) -> bool:

        for step in self.steps:
            if step.verification == VerificationStatus.FAILED:
                return False
        return True

    @property
    def verification_summary(self) -> str:

        counts = {}
        for step in self.steps:
            status = step.verification.value
            counts[status] = counts.get(status, 0) + 1
        parts = [f"{v}:{k}" for k, v in sorted(counts.items())]
        return " | ".join(parts)

    def add_observation(
        self, spec_name: str, actual: float, target: float, direction: str, gap_pct: float
    ) -> "ReasoningChain":

        met = (actual >= target) if direction == "maximize" else (actual <= target)
        self.steps.append(
            ReasoningStep(
                step_type=StepType.OBSERVATION,
                description=f"{spec_name} = {actual:.4g} vs target {target:.4g} "
                f"({'MET' if met else f'GAP {gap_pct:+.1f}%'})",
                formal={
                    "spec": spec_name,
                    "actual": actual,
                    "target": target,
                    "direction": direction,
                    "gap_pct": gap_pct,
                    "met": met,
                },
            )
        )
        return self

    def add_equation(
        self, lhs: str, rhs: str, variables: Dict[str, str], description: str = ""
    ) -> "ReasoningChain":

        self.steps.append(
            ReasoningStep(
                step_type=StepType.EQUATION,
                description=description or f"{lhs} = {rhs}",
                formal={
                    "lhs": lhs,
                    "rhs": rhs,
                    "variables": variables,
                },
            )
        )
        return self

    def add_evaluation(
        self,
        expression: str,
        variables: Dict[str, float],
        result: float,
        unit: str = "",
        description: str = "",
    ) -> "ReasoningChain":

        self.steps.append(
            ReasoningStep(
                step_type=StepType.EVALUATION,
                description=description or f"{expression} = {result:.4g} {unit}",
                formal={
                    "expression": expression,
                    "variables": variables,
                    "result": result,
                    "unit": unit,
                },
            )
        )
        return self

    def add_constraint_check(
        self,
        constraint: str,
        lhs_value: float,
        rhs_value: float,
        satisfied: bool,
        description: str = "",
    ) -> "ReasoningChain":

        self.steps.append(
            ReasoningStep(
                step_type=StepType.CONSTRAINT_CHECK,
                description=description
                or f"Check: {constraint} → {'SATISFIED' if satisfied else 'VIOLATED'}",
                formal={
                    "constraint": constraint,
                    "lhs_value": lhs_value,
                    "rhs_value": rhs_value,
                    "satisfied": satisfied,
                },
            )
        )
        return self

    def add_diagnosis(
        self, root_cause: str, mechanism: str, limiting_device: str = "", description: str = ""
    ) -> "ReasoningChain":

        self.steps.append(
            ReasoningStep(
                step_type=StepType.DIAGNOSIS,
                description=description or f"Root cause: {root_cause}",
                formal={
                    "root_cause": root_cause,
                    "mechanism": mechanism,
                    "limiting_device": limiting_device,
                },
            )
        )
        return self

    def add_action(
        self, param: str, direction: str, factor: float, reason: str, equation_basis: str = ""
    ) -> "ReasoningChain":

        reported_factor = factor
        factor = canonical_action_factor(factor)
        action = {
            "param": param,
            "direction": direction,
            "factor": factor,
            "reason": reason,
            "equation_basis": equation_basis,
        }
        if factor != reported_factor:
            action["reported_factor"] = reported_factor
        self.steps.append(
            ReasoningStep(
                step_type=StepType.ACTION,
                description=f"{direction} {param} by {factor}x: {reason}",
                formal=action,
            )
        )
        self.actions.append(action)
        return self

    def add_side_effect(
        self,
        action_param: str,
        affected_spec: str,
        effect: str,
        severity: str = "low",
        description: str = "",
    ) -> "ReasoningChain":

        self.steps.append(
            ReasoningStep(
                step_type=StepType.SIDE_EFFECT,
                description=description or f"Side effect of {action_param}: {effect}",
                formal={
                    "action_param": action_param,
                    "affected_spec": affected_spec,
                    "effect": effect,
                    "severity": severity,
                },
            )
        )
        return self

    def add_saturation_guard(
        self, device: str, vds: float, vov: float, in_saturation: bool, description: str = ""
    ) -> "ReasoningChain":

        self.steps.append(
            ReasoningStep(
                step_type=StepType.SATURATION_GUARD,
                description=description
                or f"{device}: Vds={vds * 1e3:.0f}mV vs "
                f"Vov={vov * 1e3:.0f}mV → "
                f"{'IN SAT' if in_saturation else 'WARNING: may leave saturation'}",
                formal={
                    "device": device,
                    "vds": vds,
                    "vov": vov,
                    "in_saturation": in_saturation,
                    "margin": vds - vov,
                },
            )
        )
        return self

    def to_dict(self) -> dict:
        return {
            "circuit": self.circuit_name,
            "iteration": self.iteration,
            "spec": self.spec_name,
            "source": self.source,
            "steps": [s.to_dict() for s in self.steps],
            "actions": self.actions,
            "verified": self.is_verified,
            "verification_summary": self.verification_summary,
        }


@dataclass
class SizingTrace:
    circuit_name: str
    chains: List[ReasoningChain] = field(default_factory=list)
    total_sims: int = 0
    total_llm_calls: int = 0

    def add_chain(self, chain: ReasoningChain):
        self.chains.append(chain)
