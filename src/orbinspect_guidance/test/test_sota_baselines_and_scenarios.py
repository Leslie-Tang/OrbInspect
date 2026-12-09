"""Unit tests for external SOTA baselines and multi-geometry AST scenario generator."""

from __future__ import annotations

import math

from orbinspect_guidance.ast_benchmark_scenarios import (
    ScenarioConfig,
    build_inspection_scenario,
    build_modular_satellite_mesh,
)
from orbinspect_guidance.lb_vr_adp import (
    DirectedArc,
    LbVrAdpConfig,
    LbVrAdpPlanner,
    TimeVaryingInspectionProblem,
    exact_time_varying_bellman,
)
from orbinspect_guidance.sota_baselines import (
    solve_alns_set_tsp,
    solve_online_nbv,
    solve_shielded_mcts,
    solve_time_varying_milp,
    verify_arc_sequence,
)


def _sample_time_varying_problem() -> TimeVaryingInspectionProblem:
    arcs = (
        DirectedArc(0, 1, 90.0, 2.0, 12.0, 0),
        DirectedArc(0, 1, 180.0, 1.1, 8.2, 1),
        DirectedArc(0, 2, 90.0, 1.4, 9.0, 0),
        DirectedArc(0, 2, 180.0, 0.8, 6.8, 1),
        DirectedArc(1, 2, 90.0, 1.3, 8.5, 0),
        DirectedArc(1, 2, 180.0, 0.7, 6.2, 1),
        DirectedArc(2, 1, 90.0, 1.3, 8.5, 0),
        DirectedArc(2, 3, 90.0, 1.5, 9.5, 0),
        DirectedArc(2, 3, 180.0, 0.9, 7.2, 1),
        DirectedArc(1, 3, 90.0, 1.6, 10.0, 0),
        DirectedArc(3, 1, 90.0, 1.2, 8.0, 0),
        DirectedArc(3, 2, 90.0, 1.1, 7.5, 0),
    )
    # Time step 90 s: node 1 sees target 0 in bins 0..2; node 2 sees target 1 always;
    # node 3 sees target 2 in bins 2..6.
    vis = (
        (0, 0, 0, 0, 0, 0, 0),
        (1, 1, 1, 0, 0, 0, 0),
        (2, 2, 2, 2, 2, 2, 2),
        (0, 0, 4, 4, 4, 4, 4),
    )
    return TimeVaryingInspectionProblem(
        num_nodes=3,
        num_required=3,
        arcs=arcs,
        max_hops=5,
        max_delta_v=12.0,
        max_time_s=600.0,
        visibility_table=vis,
        time_step_s=90.0,
    )


def test_time_varying_milp_matches_exact_bellman_optimum() -> None:
    prob = _sample_time_varying_problem()
    v_star, _ = exact_time_varying_bellman(prob)
    milp_res = solve_time_varying_milp(prob, time_limit_s=5.0)
    assert milp_res.success
    assert milp_res.proven_optimal
    assert abs(milp_res.total_cost - v_star) < 1.0e-6
    ok, cost, _, _, _ = verify_arc_sequence(prob, milp_res.arcs)
    assert ok and abs(cost - v_star) < 1.0e-6


def test_alns_mcts_nbv_return_verified_solutions() -> None:
    prob = _sample_time_varying_problem()
    v_star, _ = exact_time_varying_bellman(prob)

    alns = solve_alns_set_tsp(prob, time_limit_s=0.3, max_iterations=150, seed=1)
    assert alns.success
    assert alns.total_cost >= v_star - 1.0e-9
    assert verify_arc_sequence(prob, alns.arcs)[0]

    mcts = solve_shielded_mcts(prob, compute_budget_per_step_s=0.05, seed=1)
    assert mcts.success
    assert mcts.total_cost >= v_star - 1.0e-9
    assert verify_arc_sequence(prob, mcts.arcs)[0]

    nbv = solve_online_nbv(prob)
    assert verify_arc_sequence(prob, nbv.arcs)[0] == nbv.success


def test_modular_satellite_multi_tof_scenario_end_to_end() -> None:
    mesh = build_modular_satellite_mesh()
    assert len(mesh.triangles) >= 96

    cfg = ScenarioConfig(
        geometry_name='modular_satellite',
        num_required=6,
        num_candidates=18,
        views_per_required=3,
        neighbor_degree=12,
        tof_modes_s=(90.0, 240.0),
        enable_passive_safety=True,
        enable_time_varying_illumination=True,
        seed=17,
    )
    scenario = build_inspection_scenario(mesh, cfg)
    assert scenario.feasible_arcs > 0
    assert len(scenario.candidates) >= 12
    # Every candidate strictly clears vehicle_radius + safety_margin + tube_radius + 1.0 m.
    min_req = (
        scenario.arc_config.vehicle_radius
        + scenario.arc_config.safety_margin
        + scenario.arc_config.lyapunov_tube_radius
        + 1.0
    )
    assert all(c.clearance_m >= min_req - 1.0e-9 for c in scenario.candidates)

    plan = LbVrAdpPlanner(
        LbVrAdpConfig(mode='anytime_best_first', compute_budget_s=0.15)
    ).solve(scenario.problem)
    assert plan.success
    assert math.isfinite(plan.total_delta_v)
    assert verify_arc_sequence(scenario.problem, plan.arcs)[0]
