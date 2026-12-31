import json
import math
import os
import time
from typing import List, Optional, Tuple

from agent.operating_point import operating_point
from agent.reasoning_chain import ReasoningChain, SizingTrace, canonical_action_factor
from agent.verification import ResolutionConfidenceVerifier
from agent.verifier import Verifier
from benchmark.sim_wrapper import (
    _find_circuit_dir,
    check_specs,
    clamp_params,
    compute_fom,
    compute_score,
    get_circuit_info,
    simulate,
)
from utils.client import ModelError
from utils.design_objective import feasibility_merit
from utils.structured_output import finite_number, generate_structured


class SimulationBudgetReached(BaseException):
    pass


class SizingReasoningAgent:
    def __init__(self, llm_client=None, verbose: bool = True):

        self.verifier = Verifier()
        self.llm_client = llm_client
        self.verbose = verbose

        self.history = []
        self.llm_calls = 0
        self.output_errors = []
        self.sim_count = 0
        self.trace = None

    def size(
        self,
        circuit_name: str,
        max_sims: int = 50,
        verification_mode: str = "resolution_confidence",
        disable_phase2: bool = False,
        disable_phase3: bool = False,
        disable_physics_init: bool = False,
        enable_joint_update: bool = False,
        sensitivity_policy: str = "auto",
        objective: str = "feasibility",
        final_trial_policy: bool = True,
    ) -> dict:
        if self.llm_client is None:
            raise ValueError("A model client is required")
        if not 1 <= max_sims <= 50:
            raise ValueError("The simulation budget must be between 1 and 50")
        if verification_mode not in ("resolution_confidence", "legacy", "none"):
            raise ValueError("Unknown verifier")
        disable_verifier = verification_mode == "none"
        self.operating_points = {}
        if sensitivity_policy not in ("auto", "defer"):
            raise ValueError("sensitivity_policy must be auto or defer")
        if objective not in ("geometric", "feasibility"):
            raise ValueError("objective must be geometric or feasibility")
        self.objective = objective
        self.final_trial_policy = final_trial_policy
        self.max_sims = max_sims
        self.simulations = []
        self._simulation_cache = {}
        self.initializations = []
        self.pi_context = {}
        self._pi_source_used = "llm"
        self.sensitivity = None
        self._sensitivity_reference = None
        self.verifier = Verifier(disabled=disable_verifier, advisory=verification_mode != "legacy")
        self.proposal_verifier = None
        self.verification_mode = verification_mode
        self.sensitivity_policy = sensitivity_policy

        self._disable_verifier = disable_verifier

        self._sens_delta = 0.2
        self.history = []
        self.llm_calls = 0
        self.output_errors = []
        self.sim_count = 0
        self.trace = SizingTrace(circuit_name=circuit_name)
        start_time = time.time()

        circuit_dir = _find_circuit_dir(circuit_name)
        if circuit_dir is None:
            raise ValueError(f"Circuit not found: {circuit_name}")

        with open(os.path.join(circuit_dir, "config.json"), "r", encoding="utf-8") as f:
            config = json.load(f)

        specs = config["specs"]
        self._config = config
        if verification_mode == "resolution_confidence":
            self.proposal_verifier = ResolutionConfidenceVerifier(config)
        specs_dict = {
            s["name"]: {"target": s["target"], "direction": s["direction"]} for s in specs
        }

        best_params = None
        best_score = -1
        best_results = None
        phases_used = {"analytical": False, "llm_reasoning": False}

        if self.verbose:
            print(f"\n{'=' * 60}")
            print(f"  SizingReasoningAgent: {circuit_name}")
            print(f"  Budget: {max_sims} simulations")
            print(f"{'=' * 60}")
            print("\n--- Phase 1: Analytical Initialization ---")

        import random

        from agent.llm_equation_derive import llm_derive_and_size

        best_init_score, best_init_params, best_init_results = -1, None, None
        best_init_met = False
        for init_i in range(min(3, max(1, max_sims // 10))):
            source = "random" if disable_physics_init else "llm_gmid"
            diagnostics = {}
            try:
                if disable_physics_init:
                    candidate = {
                        p["name"]: random.uniform(p["min"], p["max"]) for p in config["parameters"]
                    }
                else:
                    try:
                        candidate = llm_derive_and_size(
                            circuit_name,
                            self.llm_client,
                            specs_dict,
                            config,
                            diagnostics=diagnostics,
                            previous_attempts=[
                                {k: v for k, v in item.items() if k != "diagnostics"}
                                for item in self.initializations
                            ],
                        )
                    finally:
                        self.llm_calls += diagnostics.get("llm_calls", 1)
                if not candidate:
                    self.initializations.append(
                        {
                            "attempt": init_i,
                            "source": source,
                            "error": "no_candidate",
                            "diagnostics": diagnostics,
                        }
                    )
                    continue
                trial = self._simulate(circuit_name, candidate)
                trial_score = self._score(circuit_name, trial)
                met = check_specs(circuit_name, trial)["met"]
                complete = self._has_complete_measurements(config, trial)
                self.initializations.append(
                    {
                        "attempt": init_i,
                        "source": source,
                        "params": candidate,
                        "score": trial_score,
                        "met": met,
                        "measurement_complete": complete,
                        "missing_measurements": [
                            s["name"] for s in specs if not finite_number(trial.get(s["name"]))
                        ],
                        "results": {k: v for k, v in trial.items() if k != "_raw"},
                        **self._initialization_observation(circuit_name, candidate),
                        "diagnostics": diagnostics,
                    }
                )
                if not complete:
                    continue
                if (met and not best_init_met) or (
                    met == best_init_met and trial_score > best_init_score
                ):
                    best_init_score, best_init_params, best_init_results = (
                        trial_score,
                        candidate,
                        trial,
                    )
                    best_init_met = met
                    self.pi_context = diagnostics.get("derivation", {})
                if met:
                    break
            except (ModelError, OSError):
                raise
            except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                self.initializations.append(
                    {"attempt": init_i, "source": source, "error": type(exc).__name__}
                )
        if best_init_params is None:
            params = {
                p["name"]: (p["min"] * p["max"]) ** 0.5
                if p["min"] > 0
                else (p["min"] + p["max"]) / 2
                for p in config["parameters"]
            }
            results = self._simulate(circuit_name, params)
            self.initializations.append(
                {
                    "source": "range_midpoint",
                    "params": params,
                    "met": check_specs(circuit_name, results)["met"],
                }
            )
        else:
            params, results = best_init_params, best_init_results
        phases_used["analytical"] = not disable_physics_init
        score = self._score(circuit_name, results)
        spec_check = check_specs(circuit_name, results)

        self._record(params, results, score, "analytical_init")
        best_params, best_results, best_score = params, results, score

        if self.verbose:
            self._print_status(0, results, score, spec_check["met"])

        if spec_check["met"]:
            if self.verbose:
                print("  Phase 1 solved it! All specs met.")
            return self._make_result(
                best_params,
                best_results,
                best_score,
                circuit_name,
                phases_used,
                start_time,
                specs_dict,
                config,
            )

        if not self._has_complete_measurements(config, results):
            outcome = self._make_result(
                best_params,
                best_results,
                best_score,
                circuit_name,
                phases_used,
                start_time,
                specs_dict,
                config,
            )
            outcome["termination_reason"] = "no_valid_initialization"
            return outcome

        from agent.sensitivity import compute_sensitivity, sensitivity_to_causality

        max_gap = 0
        for s in specs:
            actual = results.get(s["name"], 0) or 0
            if s["direction"] == "maximize" and s["target"] > 0:
                gap = (s["target"] - actual) / s["target"]
            elif s["direction"] == "minimize" and s["target"] > 0:
                gap = (actual - s["target"]) / s["target"]
            else:
                gap = 0
            max_gap = max(max_gap, gap)

        if sensitivity_policy == "auto" and max_gap > 0.20 and len(params) * 1 < max_sims * 0.4:
            n_sens_sims = len(params)
            if self.verbose:
                print(f"\n--- Sensitivity Analysis ({n_sens_sims} sims, gap={max_gap:.0%}) ---")

            _delta = self._sens_delta
            self.sensitivity = compute_sensitivity(
                circuit_name,
                params,
                delta=_delta,
                timeout=30,
                base_results=results,
                simulator=self._simulate,
            )
            self.causality = sensitivity_to_causality(self.sensitivity)
            self._sensitivity_reference = dict(params)
            self.verifier = Verifier(
                sensitivity=self.sensitivity,
                disabled=getattr(self, "_disable_verifier", False),
                advisory=self.verification_mode != "legacy",
                sensitivity_delta=_delta,
            )
            if self.verbose:
                n_sig = sum(
                    1
                    for p in self.sensitivity
                    for s in self.sensitivity[p]
                    if abs(self.sensitivity[p][s]) >= 0.05
                )
                print(f"  Found {n_sig} significant param->spec relationships")
        else:
            self.sensitivity = None
            self.causality = None
            if self.verbose:
                if sensitivity_policy == "defer":
                    print("\n  Skipping initial sensitivity (policy=defer)")
                elif max_gap <= 0.20:
                    print(f"\n  Skipping sensitivity (gap={max_gap:.0%} <= 20%, small gap)")
                else:
                    print("\n  Skipping sensitivity (too many params vs budget)")

        measured_best = self._best_measured_candidate(config)
        if measured_best is not None:
            probe_rank = (measured_best["met"], measured_best["score"])
            current_rank = (check_specs(circuit_name, best_results)["met"], best_score)
            if probe_rank > current_rank:
                best_params, best_results, best_score = (
                    dict(measured_best["params"]),
                    dict(measured_best["results"]),
                    measured_best["score"],
                )
                params, results, score = best_params, best_results, best_score
            if measured_best["met"]:
                return self._make_result(
                    best_params,
                    best_results,
                    best_score,
                    circuit_name,
                    phases_used,
                    start_time,
                    specs_dict,
                    config,
                )

        use_llm_in_phase2 = not disable_phase2
        mode_label = "LLM" if use_llm_in_phase2 else "disabled"
        if self.verbose:
            print(f"\n--- Phase 2: {mode_label} Reasoning Chain + Verification ---")

        if use_llm_in_phase2:
            phases_used["llm_reasoning"] = True
        stall_count = 0
        phase2_budget = 0 if disable_phase2 else min(max_sims // 2, max_sims - self.sim_count)

        for i in range(phase2_budget):
            if self.sim_count >= max_sims:
                break

            if use_llm_in_phase2:
                chains = self._generate_llm_chains(circuit_name, config, specs, results, params)

                if chains and self.llm_client:
                    for ci, chain in enumerate(chains):
                        self._verify_chain(chain, params, config)
                        failed = [s for s in chain.steps if s.verification.value == "failed"]
                        if failed:
                            error_lines = [
                                f"- {s.description}: {s.verification_detail}" for s in failed
                            ]

                            hint_sensitivity = (
                                self.verifier.sensitivity
                                if getattr(self.proposal_verifier, "refined_error_hints", False)
                                else self.sensitivity
                            )
                            if hint_sensitivity:
                                spec = chain.spec_name
                                hints = []
                                for p in sorted(hint_sensitivity.keys()):
                                    sv = hint_sensitivity[p].get(spec, 0)
                                    if abs(sv) >= 0.1:
                                        hints.append(f"  {p}: ∂{spec}/∂{p} = {sv:+.3f}")
                                if hints:
                                    error_lines.append(
                                        "\nFiltered reference sensitivities (may be stale; use current joint measurements):"
                                        if getattr(
                                            self.proposal_verifier, "refined_error_hints", False
                                        )
                                        else "\nSensitivity data (use THIS to pick correct param+direction):"
                                    )
                                    error_lines.extend(hints)
                            error_fb = "\n".join(error_lines)
                            retry_chains = self._generate_llm_chains(
                                circuit_name,
                                config,
                                specs,
                                results,
                                params,
                                error_feedback=error_fb,
                            )
                            if retry_chains:
                                self._verify_chain(retry_chains[0], params, config)
                                chains[ci] = retry_chains[0]
                            if self.verbose:
                                new_failed = [
                                    s for s in chains[ci].steps if s.verification.value == "failed"
                                ]
                                print(f"  Verify-correct: {len(failed)}->{len(new_failed)} errors")
            if not chains:
                if self.verbose:
                    print(f"  Iter {i + 1}: All specs met (or no chains generated)!")
                break

            for chain in chains:
                if not use_llm_in_phase2:
                    self._verify_chain(chain, params, config)
                self.trace.add_chain(chain)

            all_actions = []
            for chain in chains:
                if chain.is_verified:
                    all_actions.extend(self._bounded_chain_actions(chain))

            if not all_actions and self.sensitivity:
                check_specs(circuit_name, results)
                for s in specs:
                    actual = results.get(s["name"], 0) or 0
                    if s["direction"] == "maximize" and actual < s["target"]:
                        gap = (s["target"] - actual) / max(s["target"], 1e-12)

                        best_p, best_sv = None, 0
                        selected = self._select_sensitivity_action(params, config, s["name"], True)
                        if selected:
                            best_p, best_sv, action_direction = selected
                        if best_p:
                            from agent.sensitivity import compute_action_factor

                            factor = compute_action_factor(
                                (self.sensitivity or {}), best_p, s["name"], gap
                            )
                            all_actions.append(
                                {
                                    "param": best_p,
                                    "direction": action_direction,
                                    "factor": min(factor, 2.0),
                                    "reason": f"sensitivity-driven: ∂{s['name']}/∂{best_p}={best_sv:+.3f}",
                                }
                            )
                            break
                    elif s["direction"] == "minimize" and actual > s["target"]:
                        gap = (actual - s["target"]) / max(s["target"], 1e-12)

                        best_p, best_sv = None, 0
                        selected = self._select_sensitivity_action(params, config, s["name"], False)
                        if selected:
                            best_p, best_sv, action_direction = selected
                        if best_p:
                            from agent.sensitivity import compute_action_factor

                            factor = compute_action_factor(
                                (self.sensitivity or {}), best_p, s["name"], gap
                            )
                            all_actions.append(
                                {
                                    "param": best_p,
                                    "direction": action_direction,
                                    "factor": min(factor, 2.0),
                                    "reason": "sensitivity-driven fallback",
                                }
                            )
                            break

            if not all_actions:
                for chain in chains:
                    if not chain.is_verified:
                        continue
                    for a in chain.actions:
                        a_copy = dict(a)
                        a_copy["factor"] = min(a_copy.get("factor", 1), 1.1)
                        all_actions.append(a_copy)

            new_params = self._apply_actions(params, all_actions[:5], config)

            if self.proposal_verifier is not None:
                new_params, new_results = self._evaluate_proposal(
                    circuit_name, params, results, new_params, config
                )
            else:
                new_results = self._simulate(circuit_name, new_params)
            new_score = self._score(circuit_name, new_results)
            new_check = check_specs(circuit_name, new_results)

            phase_label = "llm_chain" if use_llm_in_phase2 else "rule_chain"
            self._record(new_params, new_results, new_score, phase_label)

            old_met = check_specs(circuit_name, best_results)["met"] if best_results else False
            if (new_check["met"] and not old_met) or (
                new_check["met"] == old_met and new_score > best_score
            ):
                best_params, best_results, best_score = new_params, new_results, new_score
                stall_count = 0
                self.history[-1]["accepted"] = True
            else:
                stall_count += 1
                self.history[-1]["accepted"] = False

            if self.verbose:
                self._print_status(i + 1, new_results, new_score, new_check["met"])

            if new_check["met"]:
                if self.verbose:
                    print(f"  Phase 2 solved it at iter {i + 1}!")
                return self._make_result(
                    best_params,
                    best_results,
                    best_score,
                    circuit_name,
                    phases_used,
                    start_time,
                    specs_dict,
                    config,
                )

            if stall_count >= 5:
                break

            params, results, score = best_params, best_results, best_score

        if self.sim_count < max_sims and not disable_phase3:
            candidate, measured, candidate_score = self._explore_without_llm(
                circuit_name,
                config,
                specs,
                best_params,
                best_results,
                best_score,
                max_sims,
                enable_joint_update=enable_joint_update,
            )
            candidate_met = check_specs(circuit_name, measured)["met"]
            best_met = check_specs(circuit_name, best_results)["met"]
            if (candidate_met and not best_met) or (
                candidate_met == best_met and candidate_score > best_score
            ):
                best_params, best_results, best_score = candidate, measured, candidate_score

        return self._make_result(
            best_params,
            best_results,
            best_score,
            circuit_name,
            phases_used,
            start_time,
            specs_dict,
            config,
        )

    @staticmethod
    def _has_complete_measurements(config, results):
        return (
            isinstance(results, dict)
            and "error" not in results
            and all(finite_number(results.get(spec["name"])) for spec in config["specs"])
        )

    def _score(self, circuit_name, results):
        if getattr(self, "objective", "geometric") == "feasibility":
            return feasibility_merit(
                getattr(self, "_config", None) or get_circuit_info(circuit_name), results
            )
        return compute_score(circuit_name, results)

    def _evaluate_proposal(self, circuit_name, params, results, proposed, config):
        verifier = self.proposal_verifier
        verifier.prepare_proposal(params, results, proposed)
        evidence = verifier.screen(params, results, proposed, self.simulations)
        if evidence["action"] == "reject":
            decision = {
                **evidence,
                "decision": evidence.get("decision", "reject_predicted"),
                "current": dict(params),
                "proposed": dict(proposed),
                "selected": dict(params),
                "current_results": {k: v for k, v in results.items() if k != "_raw"},
                "probe_results": {},
                "selected_results": {k: v for k, v in results.items() if k != "_raw"},
                "probe_fraction": 0.0,
                "actual_spice": 0,
                "at_measurement": self.sim_count,
                "before_violation": float(sum(max(0, -x) for x in verifier.margins(results))),
                "after_violation": float(sum(max(0, -x) for x in verifier.margins(results))),
            }
            verifier.decisions.append(decision)
            return params, results
        fraction = (
            1.0 if evidence["action"] == "direct" else verifier.probe_fraction(params, proposed)
        )
        if (
            getattr(self, "final_trial_policy", False)
            and self.max_sims - self.sim_count == 1
            and evidence["action"] == "probe"
            and fraction < 1.0 - 1e-12
        ):
            changed = [
                i
                for i, value in enumerate(verifier.coordinates(params, proposed))
                if abs(value) > 1e-8
            ]
            upper = (
                verifier.projection_upper(params, results, proposed, changed) if changed else [1.0]
            )
            final_fraction = min(1.0, max(0.0, float(min(upper))))
            final_point = verifier.scale(params, proposed, final_fraction)
            final_key = (
                circuit_name,
                tuple((k, f"{v:.6e}") for k, v in sorted(final_point.items())),
            )
            if final_fraction > fraction + 1e-12 and final_key not in self._simulation_cache:
                evidence = {
                    **evidence,
                    "final_budget_trial": True,
                    "original_probe_fraction": fraction,
                    "reason": evidence.get("reason", "")
                    + "; final SPICE slot tests the bounded proposal instead of an unusable preliminary probe",
                }
                fraction = final_fraction
        probe_params = (
            dict(proposed)
            if abs(fraction - 1) < 1e-12
            else verifier.scale(params, proposed, fraction)
        )
        before_count = self.sim_count
        probe_results = self._simulate(circuit_name, probe_params)
        decision = verifier.project(results, probe_results, fraction)
        decision["preflight"] = evidence
        if evidence["action"] == "direct" and verifier.complete(probe_results):
            error = max(
                abs(float(a - b))
                for a, b in zip(verifier.margins(probe_results), evidence["predicted_margins"])
            )
            decision["preflight_error"] = error
            if error > 0.1:
                verifier.radius = max(math.log(1.05), verifier.radius * 0.5)
        decision.update(
            at_measurement=before_count,
            current=dict(params),
            proposed=dict(proposed),
            probe_fraction=fraction,
            current_results={k: v for k, v in results.items() if k != "_raw"},
            probe_params=probe_params,
            probe_results={k: v for k, v in probe_results.items() if k != "_raw"},
        )
        candidates = [(params, results), (probe_params, probe_results)]
        alpha = decision["fraction"]
        repaired_components = False
        if (
            not repaired_components
            and self.sim_count < self.max_sims
            and verifier.needs_components(
                params, results, proposed, probe_results, fraction, decision
            )
        ):
            component = verifier.component_probe(params, proposed)
            isolated_results = self._simulate(circuit_name, component["params"])
            candidates.append((component["params"], isolated_results))
            decision["component_probe"] = {
                "parameter": verifier.names[component["index"]],
                "fraction": component["fraction"],
                "results": {k: v for k, v in isolated_results.items() if k != "_raw"},
            }
            projection = verifier.project_components(
                params, results, proposed, probe_results, fraction, component, isolated_results
            )
            decision["component_projection"] = projection

            repaired_components = projection is not None
            if projection is not None and self.sim_count < self.max_sims:
                known_loss = min(verifier.selection_risk(results, r) for _, r in candidates)
                projected_loss = projection["robust_risk"]
                if projected_loss < known_loss - 1e-4:
                    projected_params = verifier.apply_weights(
                        params, proposed, projection["weights"]
                    )
                    projected_results = self._simulate(circuit_name, projected_params)
                    candidates.append((projected_params, projected_results))
                    decision["decision"] = "project_components"
                    if verifier.complete(projected_results):
                        error = max(
                            abs(float(a - b))
                            for a, b in zip(
                                verifier.margins(projected_results), projection["predicted_margins"]
                            )
                        )
                        decision["projection_error"] = error
                        if error > 0.1:
                            verifier.radius = max(math.log(1.05), verifier.radius * 0.7)
        if (
            not repaired_components
            and alpha > 0
            and abs(alpha - fraction) > 1e-8
            and self.sim_count < self.max_sims
        ):
            candidate = verifier.scale(params, proposed, alpha)
            measured = self._simulate(circuit_name, candidate)
            candidates.append((candidate, measured))
            decision["tested_fraction"] = alpha

        def rank(item):
            return (
                check_specs(circuit_name, item[1])["met"],
                -verifier.selection_risk(results, item[1]),
            )

        winner, winner_results = max(candidates, key=rank)
        decision.update(
            selected=dict(winner),
            selected_results={k: v for k, v in winner_results.items() if k != "_raw"},
            actual_spice=self.sim_count - before_count,
            selected_met=check_specs(circuit_name, winner_results)["met"],
        )
        if verifier.complete(winner_results):
            decision["after_violation"] = float(
                sum(max(0, -x) for x in verifier.margins(winner_results))
            )
        if hasattr(verifier, "selection_risk"):
            decision["constraint_aware_selection"] = {
                "before_risk": verifier.selection_risk(results, results),
                "retained_risk": verifier.selection_risk(results, winner_results),
                "probe_risk": verifier.selection_risk(results, probe_results)
                if verifier.complete(probe_results)
                else None,
                "newly_violated_by_probe": [
                    s["name"]
                    for s, a, b in zip(
                        verifier.specs, verifier.margins(results), verifier.margins(probe_results)
                    )
                    if a >= 0 and b < 0
                ]
                if verifier.complete(probe_results)
                else [],
            }
        verifier.decisions.append(decision)
        return winner, winner_results

    @staticmethod
    def _bounded_chain_actions(chain):
        observations = [s for s in chain.steps if s.step_type.value == "observation"]
        gap = abs(observations[0].formal.get("gap_pct", 10)) if observations else 10
        maximum = 2.0 if gap > 30 else 1.5 if gap > 15 else 1.2
        actions = [dict(a) for a in chain.actions]
        for action in actions:
            if action.get("factor", 1) > maximum:
                action["factor"] = maximum
        return actions

    def _verify_chain(self, chain, params, config):
        facts = None
        if getattr(self.proposal_verifier, "ground_reasoning_facts", False):
            measured = next(
                (
                    r["results"]
                    for r in reversed(self.simulations)
                    if self.proposal_verifier.key(r["params"]) == self.proposal_verifier.key(params)
                ),
                None,
            )
            if measured is not None:
                facts = {
                    "config": config,
                    "results": measured,
                    "params": params,
                    "proposed": self._apply_actions(
                        params, self._bounded_chain_actions(chain), config
                    ),
                    "reject_noop_proposals": getattr(
                        self.proposal_verifier, "reject_noop_proposals", False
                    ),
                }
        return self.verifier.verify_chain(chain, measurement_context=facts)

    def _best_measured_candidate(self, config, reference_results=None):
        rows = [
            row
            for row in getattr(self, "simulations", [])
            if self._has_complete_measurements(config, row["results"])
        ]
        if reference_results is not None and hasattr(
            getattr(self, "proposal_verifier", None), "measurement_allowed"
        ):
            rows = [
                row
                for row in rows
                if self.proposal_verifier.measurement_allowed(reference_results, row["results"])
            ]
        return max(rows, key=lambda row: (row["met"], row["score"]), default=None)

    def _initialization_observation(self, circuit_name, params):

        return {}

    def _generate_llm_chains(
        self, circuit_name, config, specs, results, params, error_feedback: str = None
    ) -> List[ReasoningChain]:

        prompt = self._build_reasoning_prompt(circuit_name, config, params, results, None, None)

        if error_feedback:
            prompt = (
                f"Your previous reasoning had verification errors:\n{error_feedback}\n\n"
                f"Fix these errors and regenerate. Ensure causality directions are correct.\n\n"
                f"{prompt}"
            )

        try:
            diagnostics = {}

            def count_call():
                self.llm_calls += 1

            names = {p["name"] for p in config["parameters"]}

            def validate(response):
                if not isinstance(response, dict):
                    return "outer response must be an object"
                steps, actions = response.get("reasoning_steps", []), response.get("actions", [])
                if not isinstance(steps, list) or not isinstance(actions, list):
                    return "reasoning_steps and actions must be arrays"
                if any(not isinstance(item, dict) for item in steps + actions):
                    return "each step and action must be an object"
                chosen = [s for s in steps if s.get("type") == "action"] or actions
                if not 1 <= len(chosen) <= 2:
                    return "provide one or two actions"
                for action in chosen:
                    if action.get("param") not in names or action.get("direction") not in (
                        "increase",
                        "decrease",
                    ):
                        return "use a listed parameter and increase or decrease direction"
                    if not finite_number(action.get("factor")) or action["factor"] <= 0:
                        return "action factor must be a positive finite number"
                return None

            try:
                llm_response = generate_structured(
                    self.llm_client,
                    prompt,
                    system=self._reasoning_system_prompt(),
                    temperature=0.3,
                    validate=validate,
                    diagnostics=diagnostics,
                    on_call=count_call,
                )
            finally:
                self.output_errors.extend(
                    {"sim_count": self.sim_count, **e} for e in diagnostics.get("output_errors", [])
                )
            if llm_response is None:
                return []

            chain = self._parse_llm_chain(llm_response, circuit_name)
            return [chain] if chain else []

        except (KeyError, TypeError, ValueError, ArithmeticError) as e:
            if self.verbose:
                print(f"  LLM error: {e}")
            return []

    def _reasoning_system_prompt(self) -> str:

        return "You are an analog circuit expert. Output ONLY valid JSON, no markdown fences, no text before or after."

    def _build_reasoning_prompt(
        self, circuit_name, config, params, results, feedback=None, op_data=None
    ) -> str:

        import json as _json

        clean_results = {k: v for k, v in results.items() if k != "_raw"}

        specs_status = []
        for s in config["specs"]:
            actual = clean_results.get(s["name"])
            missing = not finite_number(actual)
            if missing:
                actual = 0
            met = not missing and (
                (actual >= s["target"]) if s["direction"] == "maximize" else (actual <= s["target"])
            )
            gap = (
                ((s["target"] - actual) / s["target"] * 100)
                if s["direction"] == "maximize" and s["target"] != 0
                else ((actual - s["target"]) / s["target"] * 100)
                if s["target"] != 0
                else 0
            )
            specs_status.append(
                {
                    "name": s["name"],
                    "actual": None if missing else round(actual, 3),
                    "target": s["target"],
                    "direction": s["direction"],
                    "met": met,
                    "gap_pct": round(abs(gap), 1),
                }
            )

        unmet = [s for s in specs_status if not s["met"]]
        critical = max(unmet, key=lambda s: s["gap_pct"]) if unmet else None

        p_ranges = {p["name"]: f"[{p['min']:.2e}, {p['max']:.2e}]" for p in config["parameters"]}

        hist = []
        for h in self.history[-5:]:
            hist.append(
                {
                    "params": h["params"],
                    "results": h["results"],
                    "score": round(h["score"], 5),
                    "accepted": h.get("accepted"),
                    "phase": h.get("phase"),
                }
            )

        with open(
            os.path.join(_find_circuit_dir(circuit_name), "template.sp"), encoding="utf-8"
        ) as handle:
            netlist = handle.read()

        sens_text = ""
        prompt_sensitivity = (
            self.verifier.sensitivity
            if getattr(self, "proposal_verifier", None)
            else getattr(self, "sensitivity", None)
        )
        if prompt_sensitivity:
            sens_lines = [
                "Sensitivity analysis at the initialization point (normalized; may become stale after updates):"
            ]
            for param_name in sorted(prompt_sensitivity.keys()):
                sig = {s: v for s, v in prompt_sensitivity[param_name].items() if abs(v) >= 0.05}
                if sig:
                    effects = ", ".join(f"{s}: {v:+.3f}" for s, v in sig.items())
                    sens_lines.append(f"  {param_name}: {effects}")
            sens_text = "\n".join(sens_lines)

        assessments = self.proposal_verifier.feedback() if self.proposal_verifier else []
        if getattr(self, "proposal_verifier", None) and self.verifier.sensitivity_warnings:
            assessments = assessments + [
                {
                    "unreliable_sensitivity_entries": self.verifier.sensitivity_warnings,
                    "reason": "The finite probe changed these responses by more than 50%; its slope is not reliable local evidence. Entries are omitted from the sensitivity table.",
                    "instruction": "Use current SPICE and operating-point measurements and circuit equations; do not infer an action's direction from these omitted slopes.",
                }
            ]

        example = next((s for s in specs_status if s["direction"] == "minimize"), specs_status[0])
        operator = "<=" if example["direction"] == "minimize" else ">="
        constraint_example = _json.dumps(
            {
                "type": "constraint",
                "constraint": f"{example['name']} {operator} {example['target']}",
                "lhs_value": example["actual"],
                "rhs_value": example["target"],
                "satisfied": example["met"],
            }
        )

        prompt = f"""You are sizing a {circuit_name} circuit (SKY130 130nm process).

NETLIST AND MEASUREMENT DEFINITIONS:
{netlist}

PI derivation for the selected starting point (hypotheses; validate against measurements):
{_json.dumps(getattr(self, "pi_context", {}), ensure_ascii=False)}

Current parameters: {_json.dumps({k: f"{v:.2e}" for k, v in sorted(params.items())})}

Simulation results:
{_json.dumps(specs_status, indent=2)}

{"Most critical gap: " + critical["name"] + f" (actual={critical['actual']}, target={critical['target']}, gap={critical['gap_pct']}%)" if critical else "All specs met!"}

{sens_text}

Parameter ranges: {_json.dumps(p_ranges)}

Recent measured trials, including rejected updates:
{_json.dumps(hist, ensure_ascii=False)}

Joint proposal assessments from recent measurements:
{_json.dumps(assessments, ensure_ascii=False)}

Analyze the circuit and output a reasoning chain as JSON:
{{
  "reasoning_steps": [
    {{"type": "observation", "spec": "{critical["name"] if critical else "gain_dB"}", "actual": {_json.dumps(critical["actual"] if critical else 0)}, "target": {critical["target"] if critical else 0}, "direction": "{critical["direction"] if critical else "maximize"}", "gap_pct": {critical["gap_pct"] if critical else 0}}},
    {{"type": "equation", "lhs": "spec_name", "rhs": "equation_expression", "description": "the equation and why it applies"}},
    {constraint_example},
    {{"type": "diagnosis", "root_cause": "what limits this spec", "mechanism": "physical explanation", "limiting_device": "M1"}},
    {{"type": "action", "param": "param_name", "direction": "increase", "factor": 1.5, "reason": "why this helps", "equation_basis": "the equation"}}
  ],
  "actions": [
    {{"param": "param_name", "direction": "increase", "factor": 1.5, "reason": "why"}}
  ]
}}

Rules:
- Output ONLY valid JSON, no markdown, no explanation
- Use the sensitivity data to choose parameter and direction
- Put equations in rhs strings. Numeric fields must contain evaluated finite numbers, never expressions.
- Keep each explanation to one short sentence; emit a complete JSON object.
- factor should be between 1.05 and 3.0, calculated from the gap and sensitivity
- Execution: increase means new = old * factor; decrease means new = old / factor.
- To reduce a parameter to 80% of its value, use decrease with factor=1.25.
- Check constraints BEFORE suggesting current/power increases
- Focus on the most critical unmet spec
- Preserve already satisfied specifications. Account for coupled current ratios and fixed biases using the netlist.
- Rejected trials were rolled back. Do not repeat them; use their measured response to revise your diagnosis.
- Maximum 2 actions per response"""

        key = (circuit_name, tuple((k, f"{v:.6e}") for k, v in sorted(params.items())))
        op = self.operating_points.get(key, {})

        return (
            prompt
            + "\n\nActual device operating point at the current parameters (from the same SPICE run):\n"
            + json.dumps(op)
            + """
Use these measured currents and transconductances to check PI assumptions before applying small-signal equations.
Use the actual netlist connections, fixed biases, and device voltage headroom to diagnose discrepancies.
The acceptance score rewards reducing unmet specification gaps. Extra margin in a satisfied specification does not compensate for another failing specification.
Keep all existing spec targets and parameter bounds. Propose at most two actions in the existing schema.
"""
        )

    @staticmethod
    def _safe_float(val, default=0.0):

        try:
            return float(val)
        except (ValueError, TypeError):
            return default

    def _parse_llm_chain(self, response: dict, circuit_name: str) -> Optional[ReasoningChain]:

        try:
            steps_data = response.get("reasoning_steps", [])
            actions_data = response.get("actions", [])

            if not steps_data and not actions_data:
                return None

            spec_name = "unknown"
            for s in steps_data:
                if s.get("type") == "observation" and "spec" in s:
                    spec_name = s["spec"]
                    break

            chain = ReasoningChain(
                circuit_name=circuit_name,
                iteration=self.sim_count,
                spec_name=spec_name,
                source="llm",
            )

            for s in steps_data:
                stype = s.get("type", "")
                if stype == "observation":
                    chain.add_observation(
                        spec_name=s.get("spec", ""),
                        actual=self._safe_float(s.get("actual", 0)),
                        target=self._safe_float(s.get("target", 0)),
                        direction=s.get("direction", "maximize"),
                        gap_pct=self._safe_float(s.get("gap_pct", 0)),
                    )
                elif stype == "equation":
                    chain.add_equation(
                        lhs=s.get("lhs", ""),
                        rhs=s.get("rhs", ""),
                        variables=s.get("variables", {}),
                        description=s.get("description", ""),
                    )
                elif stype == "evaluation":
                    chain.add_evaluation(
                        expression=s.get("expression", ""),
                        variables=s.get("variables", {}),
                        result=self._safe_float(s.get("result", 0)),
                        unit=s.get("unit", ""),
                        description=s.get("description", ""),
                    )
                elif stype == "constraint":
                    chain.add_constraint_check(
                        constraint=s.get("constraint", ""),
                        lhs_value=self._safe_float(s.get("lhs_value", 0)),
                        rhs_value=self._safe_float(s.get("rhs_value", 0)),
                        satisfied=bool(s.get("satisfied", False)),
                        description=s.get("description", ""),
                    )
                elif stype == "diagnosis":
                    chain.add_diagnosis(
                        root_cause=s.get("root_cause", ""),
                        mechanism=s.get("mechanism", ""),
                        limiting_device=s.get("limiting_device", ""),
                        description=s.get("description", ""),
                    )
                elif stype == "action":
                    chain.add_action(
                        param=s.get("param", ""),
                        direction=s.get("direction", "increase"),
                        factor=self._safe_float(s.get("factor", 1.2), 1.2),
                        reason=s.get("reason", ""),
                        equation_basis=s.get("equation_basis", ""),
                    )
                elif stype == "side_effect":
                    chain.add_side_effect(
                        action_param=s.get("action_param", ""),
                        affected_spec=s.get("affected_spec", ""),
                        effect=s.get("effect", ""),
                        severity=s.get("severity", "low"),
                    )

            if not chain.actions and actions_data:
                for a in actions_data:
                    chain.add_action(
                        param=a.get("param", ""),
                        direction=a.get("direction", "increase"),
                        factor=self._safe_float(a.get("factor", 1.2), 1.2),
                        reason=a.get("reason", ""),
                        equation_basis=a.get("equation_basis", ""),
                    )

            return chain if chain.actions else None

        except (KeyError, TypeError, ValueError, ArithmeticError) as e:
            if self.verbose:
                print(f"  Chain parse error: {e}")
            return None

    def _explore_without_llm(
        self,
        circuit_name,
        config,
        specs,
        best_params,
        best_results,
        best_score,
        max_sims,
        enable_joint_update: bool = False,
    ) -> Tuple[dict, dict, float]:

        import random

        param_ranges = {p["name"]: (p["min"], p["max"]) for p in config["parameters"]}
        param_names = list(param_ranges.keys())
        joint_stall_count = 0
        JOINT_STALL_THRESHOLD = 3
        attempts = 0

        while self.sim_count < max_sims and attempts < 5 * max_sims:
            attempts += 1
            new_params = dict(best_params)
            check_specs(circuit_name, best_results)
            did_joint = False
            search_sensitivity = self.sensitivity or {}
            has_sens = bool(search_sensitivity)

            if enable_joint_update and has_sens and joint_stall_count >= JOINT_STALL_THRESHOLD:
                from agent.sensitivity import joint_sensitivity_update

                joint_params = joint_sensitivity_update(
                    search_sensitivity,
                    best_params,
                    param_ranges,
                    specs,
                    best_results,
                )
                if joint_params is not None:
                    new_params = joint_params
                    did_joint = True
                else:
                    joint_stall_count = 0

            if not did_joint and has_sens and random.random() < 0.7:
                unmet = []
                for s in specs:
                    actual = best_results.get(s["name"], 0) or 0
                    if s["direction"] == "maximize" and actual < s["target"]:
                        gap = (s["target"] - actual) / max(s["target"], 1e-12)
                        unmet.append((s["name"], gap, "increase"))
                    elif s["direction"] == "minimize" and actual > s["target"]:
                        gap = (actual - s["target"]) / max(s["target"], 1e-12)
                        unmet.append((s["name"], gap, "decrease"))

                if unmet:
                    target_spec, gap_frac, need_dir = max(unmet, key=lambda x: x[1])

                    best_param = None
                    best_sens = 0
                    selected = self._select_sensitivity_action(
                        best_params, config, target_spec, need_dir == "increase"
                    )
                    if selected:
                        best_param, signed_sens, action_direction = selected
                        best_sens = abs(signed_sens)

                    if best_param and abs(best_sens) > 0.01:
                        from agent.sensitivity import compute_action_factor

                        factor = compute_action_factor(
                            search_sensitivity, best_param, target_spec, gap_frac, max_factor=3.0
                        )

                        noise = 10 ** random.gauss(0, 0.03)
                        factor *= noise

                        lo, hi = param_ranges[best_param]
                        search_sensitivity.get(best_param, {}).get(target_spec, 0)
                        if action_direction == "increase":
                            new_params[best_param] = max(
                                lo, min(hi, best_params[best_param] * factor)
                            )
                        else:
                            new_params[best_param] = max(
                                lo, min(hi, best_params[best_param] / factor)
                            )
                    else:
                        k = random.choice(param_names)
                        lo, hi = param_ranges[k]
                        factor = 10 ** random.gauss(0, 0.1)
                        new_params[k] = max(lo, min(hi, best_params[k] * factor))
                else:
                    k = random.choice(param_names)
                    lo, hi = param_ranges[k]
                    factor = 10 ** random.gauss(0, 0.05)
                    new_params[k] = max(lo, min(hi, best_params[k] * factor))
            elif not did_joint:
                n_perturb = random.randint(1, min(2, len(param_names)))
                keys = random.sample(param_names, n_perturb)
                for k in keys:
                    lo, hi = param_ranges[k]
                    factor = 10 ** random.gauss(0, 0.1)
                    new_params[k] = max(lo, min(hi, best_params[k] * factor))

            new_results = self._simulate(circuit_name, new_params)
            new_score = self._score(circuit_name, new_results)
            new_check = check_specs(circuit_name, new_results)

            self._record(
                new_params, new_results, new_score, "joint_update" if did_joint else "sens_explore"
            )

            old_met = check_specs(circuit_name, best_results)["met"] if best_results else False
            improved = (new_check["met"] and not old_met) or (
                new_check["met"] == old_met and new_score > best_score
            )
            if improved:
                best_params, best_results, best_score = new_params, new_results, new_score
                joint_stall_count = 0
                if self.verbose:
                    self._print_status(self.sim_count, new_results, new_score, new_check["met"])
                    if did_joint:
                        print("         joint multi-parameter update improved score")
            elif did_joint:
                joint_stall_count = 0
            elif enable_joint_update:
                joint_stall_count += 1

            if new_check["met"]:
                if self.verbose:
                    print(f"  Sensitivity-guided search found solution at sim {self.sim_count}!")
                return best_params, best_results, best_score

        return best_params, best_results, best_score

    def _record(self, params, results, score, phase):

        self.history.append(
            {
                "params": dict(params),
                "results": {k: v for k, v in results.items() if k != "_raw"},
                "score": score,
                "phase": phase,
            }
        )

    @staticmethod
    def _select_direction(sens, want_increase):
        return "increase" if (sens > 0) == want_increase else "decrease"

    def _select_sensitivity_action(self, params, config, spec, want_increase):
        options = []
        sensitivity = self.sensitivity or {}
        for p in config["parameters"]:
            name = p["name"]
            sens = sensitivity.get(name, {}).get(spec, 0)
            if abs(sens) < 0.01:
                continue
            direction = self._select_direction(sens, want_increase)
            if direction == "increase" and params[name] >= p["max"] * (1 - 1e-9):
                continue
            if direction == "decrease" and params[name] <= p["min"] * (1 + 1e-9):
                continue
            options.append((abs(sens), name, sens, direction))
        if not options:
            return None
        _, name, sens, direction = max(options)
        return name, sens, direction

    @staticmethod
    def _apply_actions(params, actions, config):

        updated = dict(params)
        for action in actions:
            name = action["param"]
            if name not in updated:
                continue
            factor = action.get("factor", 1.5)
            if action["direction"] in ("increase", "decrease"):
                factor = canonical_action_factor(factor)
            if action["direction"] == "increase":
                updated[name] *= factor
            elif action["direction"] == "decrease" and factor > 0:
                updated[name] /= factor
            elif action["direction"] == "set":
                updated[name] = action["value"]
        return clamp_params(updated, config)

    def _simulate(self, circuit_name, params, timeout=30):
        params = clamp_params(params, get_circuit_info(circuit_name))
        key = (circuit_name, tuple((k, f"{v:.6e}") for k, v in sorted(params.items())))
        cache = getattr(self, "_simulation_cache", {})
        if key in cache:
            return cache[key]
        if self.sim_count >= self.max_sims:
            raise SimulationBudgetReached()
        self.sim_count += 1

        def capture(raw):
            self.operating_points[key] = operating_point(raw)

        result = simulate(circuit_name, params, timeout=timeout, on_output=capture)
        if "error" not in result:
            cache[key] = result
        self.simulations.append(
            {
                "index": self.sim_count,
                "params": dict(params),
                "results": result,
                "met": check_specs(circuit_name, result)["met"],
                "score": self._score(circuit_name, result),
            }
        )
        return result

    def _print_status(self, iteration, results, score, all_met):

        metrics = []
        for k, v in results.items():
            if k != "_raw" and isinstance(v, (int, float)):
                if "dB" in k:
                    metrics.append(f"{k}={v:.1f}")
                elif "MHz" in k:
                    metrics.append(f"{k}={v:.1f}")
                elif "deg" in k:
                    metrics.append(f"{k}={v:.0f}")
                elif "uW" in k:
                    metrics.append(f"{k}={v:.0f}")
        status = "YES" if all_met else "no"
        print(f"  [{self.sim_count:3d}] score={score:.3f} {' '.join(metrics)} met={status}")

    def _make_result(
        self,
        best_params,
        best_results,
        best_score,
        circuit_name,
        phases_used,
        start_time,
        specs_dict=None,
        config=None,
    ):

        config = config or get_circuit_info(circuit_name)
        measured_best = self._best_measured_candidate(config, best_results)
        if measured_best is not None and (measured_best["met"], measured_best["score"]) > (
            check_specs(circuit_name, best_results)["met"],
            best_score,
        ):
            best_params, best_results, best_score = (
                dict(measured_best["params"]),
                dict(measured_best["results"]),
                measured_best["score"],
            )
        self.trace.total_sims = self.sim_count
        self.trace.total_llm_calls = self.llm_calls
        n_chains = len(self.trace.chains) if hasattr(self.trace, "chains") else 0
        n_steps = sum(len(c.steps) for c in self.trace.chains) if n_chains > 0 else 0
        n_verified = (
            sum(
                1
                for c in self.trace.chains
                for s in c.steps
                if str(getattr(s, "verification", "")).lower()
                in ("verified", "verificationstatus.verified")
            )
            if n_chains > 0
            else 0
        )

        all_met = check_specs(circuit_name, best_results)["met"]

        init_score = self.history[0]["score"] if self.history else best_score
        init_met = (
            check_specs(circuit_name, self.history[0]["results"])["met"]
            if self.history
            else all_met
        )

        return {
            "best_params": best_params,
            "best_results": {k: v for k, v in best_results.items() if k != "_raw"},
            "best_score": best_score,
            "best_fom": compute_fom(circuit_name, best_results),
            "all_met": all_met,
            "sim_count": self.sim_count,
            "llm_calls": self.llm_calls,
            "n_chains": n_chains,
            "n_steps": n_steps,
            "n_verified": n_verified,
            "history": self.history,
            "phases": phases_used,
            "elapsed_s": time.time() - start_time,
            "trace": self.trace,
            "pi_source": getattr(self, "_pi_source_used", "llm"),
            "initializations": self.initializations,
            "verification_mode": getattr(self, "verification_mode", "legacy"),
            "sensitivity_policy": getattr(self, "sensitivity_policy", "auto"),
            "objective": getattr(self, "objective", "geometric"),
            "final_trial_policy": getattr(self, "final_trial_policy", False),
            "sv_decisions": self.proposal_verifier.decisions
            if getattr(self, "proposal_verifier", None)
            else [],
            "init_score": init_score,
            "init_met": init_met,
        }
