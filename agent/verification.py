import math
from pathlib import Path

import numpy as np

from agent.constraint_projection import bounded_projection
from agent.measurement_resolution import frequency_resolution
from benchmark.sim_wrapper import _find_circuit_dir, clamp_params
from utils.structured_output import finite_number


class ProposalVerifier:
    def __init__(self, config):
        self.config = config
        self.names = [p["name"] for p in config["parameters"]]
        self.specs = config["specs"]
        self.radius = math.log(1.5)
        self.decisions = []

    @staticmethod
    def key(params):
        return tuple((name, f"{value:.6e}") for name, value in sorted(params.items()))

    def complete(self, results):
        return (
            isinstance(results, dict)
            and "error" not in results
            and all(finite_number(results.get(s["name"])) for s in self.specs)
        )

    def margins(self, results):
        return np.array(
            [
                (1 if s["direction"] == "maximize" else -1)
                * (results[s["name"]] - s["target"])
                / max(abs(s["target"]), 1e-12)
                for s in self.specs
            ]
        )

    def coordinates(self, reference, params):
        return np.array(
            [
                math.log(params[p["name"]] / reference[p["name"]])
                if p["min"] > 0
                else (params[p["name"]] - reference[p["name"]]) / max(p["max"] - p["min"], 1e-12)
                for p in self.config["parameters"]
            ]
        )

    def scale(self, current, proposal, fraction):
        return clamp_params(
            {
                p["name"]: current[p["name"]]
                * (proposal[p["name"]] / current[p["name"]]) ** fraction
                if p["min"] > 0
                else current[p["name"]] + fraction * (proposal[p["name"]] - current[p["name"]])
                for p in self.config["parameters"]
            },
            self.config,
        )

    def recovery_fraction(self, current_results, measured_results):
        if not self.complete(current_results):
            return None
        if not self.complete(measured_results):
            return 0.5
        before = self.margins(current_results)
        after = self.margins(measured_results)
        if np.all(after >= 0):
            return None
        lower, upper = 0.0, 1.0
        for start, slope in zip(before, after - before):
            if abs(slope) < 1e-12:
                if start < 0:
                    return None
            elif slope > 0:
                lower = max(lower, -float(start / slope))
            else:
                upper = min(upper, -float(start / slope))
        if upper <= lower or upper <= 0 or lower >= 1:
            return None
        fraction = (max(0, lower) + min(1, upper)) / 2
        return fraction if 0.01 < fraction < 0.99 else None


class DirectionalVerifier(ProposalVerifier):
    def __init__(
        self, config, *, probe_log_step=math.log(1.1), curvature=0.2, rejection_margin=0.002
    ):
        super().__init__(config)
        self.probe_log_step = probe_log_step
        self.curvature = curvature
        self.rejection_margin = rejection_margin

    def probe_fraction(self, current, proposed):
        displacement = self.coordinates(current, proposed)
        length = float(np.max(np.abs(displacement)))
        return min(1.0, self.probe_log_step / length) if length > 1e-12 else 1.0

    def screen(self, current, results, proposed, observations):

        fallback = {"action": "probe", "reason": "insufficient calibrated local evidence"}
        if not self.complete(results):
            return fallback
        direction = self.coordinates(current, proposed)
        active = np.abs(direction) > 1e-8
        if not np.any(active) or float(np.max(np.abs(direction))) > self.radius:
            return fallback
        base = self.margins(results)
        points = {}
        for row in observations[-100:]:
            if not self.complete(row["results"]):
                continue
            dx = self.coordinates(current, row["params"])
            if np.any(np.abs(dx[~active]) > 1e-6) or np.max(np.abs(dx)) > self.radius:
                continue
            if np.linalg.norm(dx) > 1e-8:
                points[self.key(row["params"])] = (dx[active], self.margins(row["results"]) - base)
        if len(points) < 2:
            return fallback
        x, y = map(np.array, zip(*points.values()))
        weights = np.exp(-np.sum(x * x, axis=1) / self.radius**2)
        u, singular, vt = np.linalg.svd(x * np.sqrt(weights[:, None]), full_matrices=False)
        rank = int(np.sum(singular > max(singular[0] * 1e-5, 1e-10)))
        if rank == 0 or len(x) < rank + 1:
            return fallback
        target = direction[active]
        basis = vt[:rank]
        if np.linalg.norm(target - (target @ basis.T) @ basis) > max(
            1e-8, np.linalg.norm(target) * 1e-3
        ):
            return fallback
        inverse = basis.T @ np.diag(1 / singular[:rank] ** 2) @ basis
        leverage = float(target @ inverse @ target)
        if leverage > 2:
            return fallback
        coefficients = basis.T @ (
            (u[:, :rank].T @ (y * np.sqrt(weights[:, None]))) / singular[:rank, None]
        )
        residual = y - x @ coefficients
        influence = np.sum(u[:, :rank] ** 2, axis=1)
        if float(np.max(influence)) > 0.95:
            return fallback
        loo = residual / np.maximum(1e-6, 1 - influence[:, None])
        error = np.sqrt(np.average(loo * loo, axis=0, weights=weights))
        change = target @ coefficients
        prediction = base + change
        reliable = (
            np.isfinite(error) & (error <= 0.1) & (error <= np.maximum(0.005, np.abs(change) * 0.2))
        )
        uncertainty = np.maximum(error, 0.002) * math.sqrt(1 + leverage) + np.abs(change) * 0.05
        before_loss = float(np.maximum(0, -base).sum())
        optimistic_loss = float(
            np.maximum(0, -(prediction[reliable] + uncertainty[reliable])).sum()
        )
        evidence = {
            "predicted_margins": prediction.tolist(),
            "uncertainty": uncertainty.tolist(),
            "reliable_specifications": [s["name"] for s, ok in zip(self.specs, reliable) if ok],
            "nearby_measurements": len(x),
            "identified_rank": rank,
        }
        if np.any(reliable) and optimistic_loss > before_loss + self.rejection_margin:
            return {
                **evidence,
                "action": "reject",
                "reason": "calibrated optimistic response still worsens total violation",
            }
        pessimistic_loss = float(np.maximum(0, -(prediction - uncertainty)).sum())
        protects_satisfied = bool(np.all((prediction - uncertainty)[base >= 0] >= 0))
        if (
            np.all(reliable)
            and protects_satisfied
            and pessimistic_loss < before_loss - max(1e-4, before_loss * 0.02)
        ):
            return {
                **evidence,
                "action": "direct",
                "reason": "all-spec calibrated bounds support useful full step",
            }
        return {**evidence, **fallback}

    def feedback(self):
        feedback = []
        for row in self.decisions[-2:]:
            feedback.append(
                {
                    "decision": row["decision"],
                    "reason": row.get("reason"),
                    "joint_proposal": {
                        k: {
                            "before": row["current"][k],
                            "requested": v,
                            "retained": row["selected"][k],
                        }
                        for k, v in row["proposed"].items()
                        if abs(v - row["current"][k]) > max(1e-20, abs(v) * 1e-8)
                    },
                    "probe_metrics": row["probe_results"],
                    "retained_metrics": row["selected_results"],
                    "probe_fraction": row["probe_fraction"],
                    "extra_spice": row["actual_spice"],
                    "blocking_specifications": row.get("blocking_specifications", []),
                    "required_fraction_for_unmet_specs": row.get(
                        "required_fraction_for_unmet_specs", {}
                    ),
                    "safe_fraction_for_satisfied_specs": row.get(
                        "safe_fraction_for_satisfied_specs", {}
                    ),
                    "direction_cannot_close_gap_without_breaking_constraints": row.get(
                        "incompatible_constraints", False
                    ),
                    "new_measurement_was_taken": row["actual_spice"] > 0,
                    "local_projection_error": row.get(
                        "projection_error", row.get("preflight_error")
                    ),
                    "instruction": "The probe measures the whole joint direction, not independent parameter derivatives. If it was rejected, change the physical adjustment rather than repeating the same harmful direction.",
                }
            )
        return feedback

    def project(self, current_results, probe_results, fraction, *, maximum_fraction=1.0):

        if not self.complete(current_results):
            return {"decision": "defer", "fraction": 1.0, "reason": "missing current measurement"}
        if not self.complete(probe_results):
            return {
                "decision": "reject",
                "fraction": 0.0,
                "reason": "small joint probe did not converge",
            }
        before = self.margins(current_results)
        measured = self.margins(probe_results)
        base_loss = float(np.maximum(0, -before).sum())
        probe_loss = float(np.maximum(0, -measured).sum())
        record = {
            "before_violation": base_loss,
            "probe_violation": probe_loss,
            "probe_fraction": fraction,
            "measured_joint_change": (measured - before).tolist(),
        }
        if np.all(measured >= 0):
            return {**record, "decision": "probe_feasible", "fraction": fraction}
        if fraction >= 1 - 1e-9:
            repair = self.recovery_fraction(current_results, probe_results)
            if repair is not None:
                return {
                    **record,
                    "decision": "repair",
                    "fraction": repair,
                    "reason": "measured endpoints bracket an all-spec feasible interval",
                }
        if fraction >= maximum_fraction - 1e-9:
            return {**record, "decision": "measured", "fraction": fraction}
        slope = (measured - before) / fraction
        required, safe = {}, {}
        for spec, start, response in zip(self.specs, before, slope):
            if start < 0 and response > 1e-12:
                required[spec["name"]] = max(0, -float(start / response))
            if start >= 0 and response < -1e-12:
                safe[spec["name"]] = max(0, -float(start / response))
        record.update(
            required_fraction_for_unmet_specs=required,
            safe_fraction_for_satisfied_specs=safe,
            blocking_specifications=[name for name, maximum in safe.items() if maximum < 1],
            incompatible_constraints=bool(
                required and safe and max(required.values()) > min(safe.values())
            ),
        )

        candidates = {fraction, maximum_fraction}
        for start, response in zip(before, slope):
            if abs(response) > 1e-12:
                root = -float(start / response)
                if fraction < root < maximum_fraction:
                    candidates.add(root)
        ordered = sorted(candidates)
        candidates.update((a + b) / 2 for a, b in zip(ordered, ordered[1:]))
        ranked = []
        optimistic = []
        for alpha in sorted(candidates):
            predicted = before + alpha * slope
            uncertainty = self.curvature * np.abs(slope) * max(0, alpha - fraction)
            loss = float(np.maximum(0, -predicted).sum())
            optimistic.append(float(np.maximum(0, -(predicted + uncertainty)).sum()))
            risk = float(np.maximum(0, -predicted + uncertainty).sum())
            risk += float(np.maximum(0, -predicted[before >= 0]).sum())
            feasible = bool(np.all(predicted - uncertainty >= 0))

            clearance = float(np.min(predicted)) if feasible else 0.0
            ranked.append((not feasible, risk, -clearance, -alpha, alpha, predicted, loss))
        if probe_loss >= base_loss - 1e-6 and min(optimistic) >= base_loss + self.rejection_margin:
            return {
                **record,
                "decision": "reject",
                "fraction": 0.0,
                "reason": "even optimistic continuation increases total specification violation",
            }
        best = min(ranked, key=lambda row: row[:4])
        if best[-1] >= probe_loss - 1e-4 or best[4] <= fraction + 1e-6:
            return {
                **record,
                "decision": "keep_probe",
                "fraction": fraction,
                "reason": "no supported larger step improves the measured probe",
            }
        return {
            **record,
            "decision": "continue",
            "fraction": best[4],
            "predicted_margins": best[5].tolist(),
            "predicted_violation": best[-1],
            "robust_feasible": not best[0],
        }


class ProjectedVerifier(DirectionalVerifier):
    def projection_upper(self, current, results, proposed, changed):
        direction = self.coordinates(current, proposed)
        return np.array([min(1.0, self.radius / abs(direction[i])) for i in changed])

    def needs_components(self, current, results, proposed, probe_results, fraction, plan):
        changed = np.flatnonzero(np.abs(self.coordinates(current, proposed)) > 1e-8)
        if len(changed) != 2 or plan["decision"] in ("probe_feasible", "repair", "accept_measured"):
            return False
        if not self.complete(probe_results):
            return True
        before, after = self.margins(results), self.margins(probe_results)
        gain = float(np.maximum(0, -before).sum() - np.maximum(0, -after).sum())
        nonimproving = np.any((before < -1e-6) & (after <= before + 1e-6))
        return bool(
            nonimproving
            or plan.get("incompatible_constraints")
            or gain <= max(1e-4, float(np.maximum(0, -before).sum()) * 0.02)
        )

    def component_probe(self, current, proposed):
        direction = self.coordinates(current, proposed)
        changed = np.flatnonzero(np.abs(direction) > 1e-8)
        if len(changed) != 2:
            return None

        index = min(changed, key=lambda i: abs(direction[i]))
        fraction = min(1.0, self.probe_log_step / abs(direction[index]))
        point = dict(current)
        point[self.names[index]] = self.scale(current, proposed, fraction)[self.names[index]]
        return {"params": point, "fraction": fraction, "index": int(index)}

    def apply_weights(self, current, proposed, weights):
        point = dict(current)
        for name, fraction in weights.items():
            point[name] = self.scale(current, proposed, fraction)[name]
        return point

    def project_components(
        self,
        current,
        results,
        proposed,
        joint_results,
        joint_fraction,
        component,
        component_results,
    ):
        if not all(self.complete(r) for r in (results, joint_results, component_results)):
            return None
        direction = self.coordinates(current, proposed)
        changed = np.flatnonzero(np.abs(direction) > 1e-8)
        if len(changed) != 2:
            return None
        base = self.margins(results)
        isolated = component["index"]
        other = next(i for i in changed if i != isolated)
        first = (self.margins(component_results) - base) / component["fraction"]
        second = (self.margins(joint_results) - base) / joint_fraction - first
        columns = {isolated: first, other: second}
        jacobian = np.column_stack([columns[i] for i in changed])
        solution = bounded_projection(
            base,
            jacobian,
            curvature=self.curvature,
            upper=self.projection_upper(current, results, proposed, changed),
            constraint_penalty=getattr(self, "constraint_penalty", 0.0),
            preserve_met=getattr(self, "preserve_met_constraints", False),
        )
        if solution is None:
            return None
        return {
            **solution,
            "weights": {self.names[i]: float(w) for i, w in zip(changed, solution["weights"])},
            "response_columns": {self.names[i]: columns[i].tolist() for i in changed},
            "specification_order": [s["name"] for s in self.specs],
        }

    def feedback(self):
        rows = super().feedback()
        for output, source in zip(rows, self.decisions[-2:]):
            if "component_probe" in source:
                output["isolated_component_measurement"] = source["component_probe"]
                output["two_action_projection"] = source.get("component_projection")
                output["instruction"] += (
                    " An isolated component was measured separately at the same starting point; use it to diagnose which part of the proposed combination caused the conflict."
                )
        return rows


class CalibratedVerifier(ProjectedVerifier):
    def prepare_proposal(self, current, results, proposed):
        self.context = (dict(current), dict(results), dict(proposed))

    def projection_upper(self, current, results, proposed, changed):
        direction = self.coordinates(current, proposed)
        gap = max(0.0, float(np.max(-self.margins(results))))
        factor = 2.0 if gap > 0.30 else 1.5 if gap > 0.15 else 1.2
        step = min(self.radius, math.log(factor))
        upper = []
        for index in changed:
            parameter = self.config["parameters"][index]
            name = parameter["name"]
            bound = parameter["max"] if direction[index] > 0 else parameter["min"]
            endpoint = {**current, name: bound}
            remaining = abs(self.coordinates(current, endpoint)[index])
            allowed = step
            if parameter["min"] <= 0:
                endpoint_value = (
                    current[name] * factor
                    if current[name] * direction[index] > 0
                    else current[name] / factor
                )
                allowed = abs(endpoint_value - current[name]) / max(
                    parameter["max"] - parameter["min"], 1e-12
                )
            upper.append(min(step, allowed, remaining) / abs(direction[index]))
        return np.array(upper)

    def probe_fraction(self, current, proposed):
        displacement = self.coordinates(current, proposed)
        length = float(np.max(np.abs(displacement)))
        return min(1.0, min(self.probe_log_step, self.radius) / length) if length > 1e-12 else 1.0

    def project(self, current_results, probe_results, fraction, *, maximum_fraction=1.0):
        if hasattr(self, "context"):
            current, results, proposed = self.context
            changed = np.flatnonzero(np.abs(self.coordinates(current, proposed)) > 1e-8)
            if len(changed):
                maximum_fraction = float(
                    np.min(self.projection_upper(current, results, proposed, changed))
                )
        decision = super().project(
            current_results, probe_results, fraction, maximum_fraction=maximum_fraction
        )
        decision["maximum_fraction"] = maximum_fraction
        return decision

    def feedback(self):
        rows = super().feedback()
        for output in rows:
            output["step_calibration"] = (
                "Magnitudes may be recomputed from measured responses, within the same gap-dependent factor caps (1.2/1.5/2.0) and parameter bounds used by the original agent. No coordinate or direction is invented."
            )
        return rows


class ConstraintAwareVerifier(CalibratedVerifier):
    ground_reasoning_facts = True
    constraint_penalty = 1.0
    refined_error_hints = True

    def selection_risk(self, reference, candidate):
        if not self.complete(candidate):
            return float("inf")
        before, after = self.margins(reference), self.margins(candidate)
        return float(
            np.maximum(0, -after).sum()
            + self.constraint_penalty * np.maximum(0, -after[before >= 0]).sum()
        )

    def measurement_allowed(self, reference, candidate):
        if not self.complete(reference):
            return self.complete(candidate)
        return (
            self.selection_risk(reference, candidate)
            <= self.selection_risk(reference, reference) + 1e-10
        )

    def probe_fraction(self, current, proposed):
        fraction = super().probe_fraction(current, proposed)
        if hasattr(self, "context"):
            _, results, _ = self.context
            changed = np.flatnonzero(np.abs(self.coordinates(current, proposed)) > 1e-8)
            if len(changed):
                fraction = min(
                    fraction,
                    float(np.min(self.projection_upper(current, results, proposed, changed))),
                )
        return fraction

    def component_probe(self, current, proposed):
        point = super().component_probe(current, proposed)
        if point and hasattr(self, "context"):
            _, results, _ = self.context
            upper = float(self.projection_upper(current, results, proposed, [point["index"]])[0])
            point["fraction"] = min(point["fraction"], upper)
            point["params"][self.names[point["index"]]] = self.scale(
                current, proposed, point["fraction"]
            )[self.names[point["index"]]]
        return point

    def screen(self, current, results, proposed, observations):
        evidence = super().screen(current, results, proposed, observations)
        if evidence["action"] == "probe" and "predicted_margins" in evidence:
            before = self.margins(results)
            optimistic = np.array(evidence["predicted_margins"]) + np.array(evidence["uncertainty"])
            reliable = np.array(
                [s["name"] in evidence["reliable_specifications"] for s in self.specs]
            )
            risk = float(
                np.maximum(0, -optimistic[reliable]).sum()
                + self.constraint_penalty
                * np.maximum(0, -optimistic[reliable & (before >= 0)]).sum()
            )
            if risk > float(np.maximum(0, -before).sum()) + self.rejection_margin:
                evidence.update(
                    action="reject",
                    reason="even calibrated optimistic progress does not compensate the loss of satisfied specifications",
                )
        return evidence

    def needs_components(self, current, results, proposed, probe_results, fraction, plan):
        changed = np.flatnonzero(np.abs(self.coordinates(current, proposed)) > 1e-8)
        return super().needs_components(
            current, results, proposed, probe_results, fraction, plan
        ) or (
            len(changed) == 2
            and self.selection_risk(results, probe_results)
            > self.selection_risk(results, results) + 1e-6
        )

    def project(self, results, probe_results, fraction, **kwargs):
        plan = super().project(results, probe_results, fraction, **kwargs)
        if (
            self.complete(probe_results)
            and self.selection_risk(results, probe_results)
            > self.selection_risk(results, results) + 1e-6
        ):
            before, after = self.margins(results), self.margins(probe_results)
            violated = (before >= 0) & (after < 0)
            if np.any(violated):
                crossing = min(
                    float(a / (a - b)) * fraction for a, b in zip(before[violated], after[violated])
                )
                alpha = 0.8 * crossing
                plan.update(
                    decision="constraint_backtrack" if alpha > 1e-6 else "reject",
                    fraction=alpha if alpha > 1e-6 else 0,
                    reason="measured loss of a satisfied constraint outweighs useful progress",
                    newly_violated_specifications=[
                        s["name"] for s, bad in zip(self.specs, violated) if bad
                    ],
                )
        return plan

    def feedback(self):
        rows = super().feedback()
        for output, source in zip(rows, self.decisions[-2:]):
            output["constraint_aware_selection"] = source.get("constraint_aware_selection")
            output["instruction"] += (
                " A smaller total gap alone does not justify losing a satisfied specification. Use the actual retained state and repair the conflicting physical adjustment."
            )
        return rows


class ResolutionConfidenceVerifier(ConstraintAwareVerifier):
    model_error_floor = 0.0

    def _calibrate_interval(self, current, evidence):
        uncertainty = np.maximum(evidence["uncertainty"], self.model_error_floor)

        for d in self.decisions[-20:]:
            e = d.get("preflight", {})
            if (
                e.get("action") != "direct"
                or "predicted_margins" not in e
                or not self.complete(d.get("probe_results"))
            ):
                continue
            if np.max(np.abs(self.coordinates(current, d["current"]))) > self.radius:
                continue
            uncertainty = np.maximum(
                uncertainty,
                1.25 * np.abs(self.margins(d["probe_results"]) - np.array(e["predicted_margins"])),
            )
        return {
            **evidence,
            "uncertainty": uncertainty.tolist(),
            "confidence_floor": self.model_error_floor,
        }

    def __init__(self, config, *, template=None):
        super().__init__(config)
        if template is None:
            directory = _find_circuit_dir(config["name"]) if config.get("name") else None
            path = Path(directory) / "template.sp" if directory else None
            template = path.read_text(encoding="utf-8") if path and path.is_file() else ""
        self.measurement_resolution = frequency_resolution(config, template)

    def _screen(self, current, results, original):
        evidence = original
        if "predicted_margins" not in evidence:
            return evidence
        evidence = self._calibrate_interval(current, evidence)
        base = self.margins(results)
        pred = np.array(evidence["predicted_margins"])
        unc = np.array(evidence["uncertainty"])
        floors = {}
        for i, s in enumerate(self.specs):
            name = s["name"]
            resolution = self.measurement_resolution.get(name)
            if not resolution or results[name] <= 0 or not s["target"]:
                continue
            sign = 1 if s["direction"] == "maximize" else -1
            actual = s["target"] + sign * pred[i] * abs(s["target"])
            width = (
                max(abs(results[name]), abs(actual))
                * resolution["fractional_bin"]
                / abs(s["target"])
            )
            unc[i] = max(unc[i], width)
            floors[name] = width
        reliable = np.array([s["name"] in evidence["reliable_specifications"] for s in self.specs])
        gap = float(np.maximum(0, -base).sum())
        evidence = {**evidence, "uncertainty": unc.tolist(), "measurement_bin_uncertainty": floors}
        optimistic = pred + unc
        worst = pred - unc
        risk = float(
            np.maximum(0, -optimistic[reliable]).sum()
            + self.constraint_penalty * np.maximum(0, -optimistic[reliable & (base >= 0)]).sum()
        )
        if np.any(reliable) and risk > gap + self.rejection_margin:
            return {
                **evidence,
                "action": "reject",
                "reason": "even measurement-resolution-aware optimistic bounds worsen constraint risk",
            }
        if (
            np.all(reliable)
            and np.all(worst[base >= 0] >= 0)
            and np.maximum(0, -worst).sum() < gap - max(1e-4, 0.02 * gap)
        ):
            return {
                **evidence,
                "action": "direct",
                "reason": "all-spec bounds including measurement granularity support the proposed measurement",
            }
        return {
            **evidence,
            "action": "probe",
            "reason": "prediction does not clear measurement resolution and local model uncertainty",
        }

    def screen(self, current, results, proposed, observations):
        original = super().screen(current, results, proposed, observations)
        corrected = self._screen(current, results, original)
        if corrected["action"] == original["action"]:
            corrected["reason"] = original["reason"]
        return corrected
