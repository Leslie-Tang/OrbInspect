"""Mathematical verification tests for Theorems 1-3 and multi-TOF passive-safe SOOAs."""

from __future__ import annotations

import math
import random

import numpy as np

from orbinspect_dynamics.hcw_dynamics import HCWDynamics
from orbinspect_guidance.lb_vr_adp import (
    DirectedArc,
    InspectionDecisionState,
    LbVrAdpConfig,
    LbVrAdpPlanner,
    TimeVaryingInspectionProblem,
    exact_time_varying_bellman,
)
from orbinspect_guidance.time_varying_sooa import (
    MultiModeArcConfig,
    MultiModeSooaBuilder,
    OrbitalIlluminationModel,
    hcw_state_transition_matrix,
)


# ---------------------------------------------------------------------------
# Helpers for brute-force independent verification
# ---------------------------------------------------------------------------

def _exhaustive_exact_no_lb(
    problem: TimeVaryingInspectionProblem,
    start_state: InspectionDecisionState,
) -> float:
    """Independent brute-force exact solver with ZERO lower-bound pruning."""
    best = math.inf

    def dfs(state: InspectionDecisionState, g: float) -> None:
        nonlocal best
        if problem.goal_reached(state):
            if g < best:
                best = g
            return
        if state.remaining_hops <= 0:
            return
        for arc in problem.admissible_arcs(state):
            dfs(problem.transition(state, arc), g + arc.stage_cost)

    dfs(start_state, 0.0)
    return best


def _make_random_time_varying_problem(
    seed: int,
    *,
    num_nodes: int = 7,
    num_required: int = 4,
    num_modes: int = 2,
    time_varying: bool = True,
    max_hops: int = 6,
    max_dv: float = 25.0,
    max_time: float = 1500.0,
) -> TimeVaryingInspectionProblem:
    rng = random.Random(seed)
    arcs: list[DirectedArc] = []
    for src in range(num_nodes + 1):
        for dst in range(1, num_nodes + 1):
            if src == dst:
                continue
            if rng.random() > 0.65:
                continue
            base_dist = rng.uniform(15.0, 55.0)
            for m_idx in range(num_modes):
                tof = 90.0 * (m_idx + 1)
                # Longer TOF generally reduces delta-v (astrodynamics trade-off).
                dv = base_dist / (tof / 15.0) * rng.uniform(0.85, 1.15)
                cost = 5.0 * dv + 0.015 * tof + 0.05
                arcs.append(DirectedArc(src, dst, tof, dv, cost, mode_index=m_idx))

    if not time_varying:
        masks = [0] + [rng.randint(0, (1 << num_required) - 1) for _ in range(num_nodes)]
        # Ensure each required target has at least one covering node.
        for r in range(num_required):
            masks[1 + (r % num_nodes)] |= (1 << r)
        return TimeVaryingInspectionProblem(
            num_nodes,
            num_required,
            arcs,
            max_hops=max_hops,
            max_delta_v=max_dv,
            max_time_s=max_time,
            static_masks=masks,
        )

    num_bins = 20
    table: list[list[int]] = [[0] * num_bins for _ in range(num_nodes + 1)]
    for v in range(1, num_nodes + 1):
        base_mask = rng.randint(0, (1 << num_required) - 1)
        if v <= num_required:
            base_mask |= (1 << (v - 1))
        # Simulate rotating illumination window per node.
        open_bin = rng.randint(0, 6)
        close_bin = rng.randint(open_bin + 4, num_bins - 1)
        for b in range(num_bins):
            table[v][b] = base_mask if (open_bin <= b <= close_bin) else 0
    return TimeVaryingInspectionProblem(
        num_nodes,
        num_required,
        arcs,
        max_hops=max_hops,
        max_delta_v=max_dv,
        max_time_s=max_time,
        visibility_table=table,
        time_step_s=90.0,
    )


# ---------------------------------------------------------------------------
# Multi-TOF Passive-Safe SOOA & Illumination Physics Tests
# ---------------------------------------------------------------------------

def test_hcw_closed_form_stm_matches_rk4_free_drift() -> None:
    n = 0.0011313666536110225
    hcw = HCWDynamics(n)
    x0 = (12.0, -35.0, 9.0, -0.04, 0.08, 0.03)
    dt = 0.5
    steps = 1200  # 600 s drift
    x_rk4 = x0
    for _ in range(steps):
        x_rk4 = hcw.rk4_step(x_rk4, (0.0, 0.0, 0.0), dt)
    x_stm = hcw_state_transition_matrix(n, steps * dt) @ np.asarray(x0)
    assert np.allclose(x_stm, x_rk4, atol=1.0e-6, rtol=1.0e-6)


def test_variable_tof_slashes_delta_v_and_passive_audit_rejects_drifting_collision() -> None:
    # Spherical station proxy of radius 10 m centered at origin.
    def sphere_surface_dist(p: tuple[float, float, float]) -> float:
        return math.sqrt(p[0] ** 2 + p[1] ** 2 + p[2] ** 2) - 10.0

    cfg = MultiModeArcConfig(
        enable_passive_safety=True,
        passive_drift_horizon_s=600.0,
        lyapunov_tube_radius=0.25,
    )
    builder = MultiModeSooaBuilder(cfg, surface_distance_fn=sphere_surface_dist)

    src_state = (0.0, -30.0, 0.0, 0.0, 0.0, 0.0)
    dst_pos = (0.0, -30.0, 25.0)
    arc_fast = builder.audit_arc(0, 1, src_state, dst_pos, (0.0, 1.0, 0.0), (0.0, 1.0, -0.6), 90.0)
    arc_slow = builder.audit_arc(0, 1, src_state, dst_pos, (0.0, 1.0, 0.0), (0.0, 1.0, -0.6), 360.0)
    assert arc_fast.feasible
    assert arc_slow.feasible
    # Longer variable-TOF transfer should dramatically reduce delta-v.
    assert arc_slow.delta_v < 0.4 * arc_fast.delta_v

    # Construct a transfer aimed directly toward the station keep-out sphere where
    # free drift from mid-transfer slams into the station, even if active braking stops outside.
    close_src = (0.0, -32.0, 0.0, 0.0, 0.0, 0.0)
    close_dst = (0.0, -14.5, 0.0)  # outside 10 + 0.8 + 2.0 + 0.25 = 13.05 m, but inward velocity drifts in!
    cfg_no_passive = MultiModeArcConfig(enable_passive_safety=False, lyapunov_tube_radius=0.25)
    builder_no_passive = MultiModeSooaBuilder(cfg_no_passive, surface_distance_fn=sphere_surface_dist)
    arc_active_only = builder_no_passive.audit_arc(
        0, 2, close_src, close_dst, (0.0, 1.0, 0.0), (0.0, 1.0, 0.0), 90.0
    )
    arc_passive_checked = builder.audit_arc(
        0, 2, close_src, close_dst, (0.0, 1.0, 0.0), (0.0, 1.0, 0.0), 90.0
    )
    assert arc_active_only.feasible
    assert not arc_passive_checked.feasible
    assert 'passive_drift' in arc_passive_checked.rejection_reasons


def test_orbital_illumination_sun_rotation_eclipse_and_glare() -> None:
    illum = OrbitalIlluminationModel(
        initial_sun_phase_rad=0.0,
        beta_angle_rad=0.0,
        enable_earth_eclipse=True,
        sun_exclusion_angle_deg=25.0,
    )
    # At t=0: Sun is at +x (sub-solar, not in eclipse).
    assert not illum.in_earth_eclipse(0.0)
    assert illum.target_illuminated((10.0, 0.0, 0.0), (1.0, 0.0, 0.0), 0.0)
    assert not illum.target_illuminated((-10.0, 0.0, 0.0), (-1.0, 0.0, 0.0), 0.0)
    # Camera pointing directly at +x (into the Sun) fails anti-glare check.
    assert not illum.camera_avoids_sun_glare((1.0, 0.0, 0.0), 0.0)
    assert illum.camera_avoids_sun_glare((-1.0, 0.0, 0.0), 0.0)

    # Half an orbit later (nt = pi): Sun is at -x (behind Earth -> cylindrical umbra eclipse).
    t_half = math.pi / illum.mean_motion
    assert illum.in_earth_eclipse(t_half)
    assert not illum.target_illuminated((10.0, 0.0, 0.0), (1.0, 0.0, 0.0), t_half)


# ---------------------------------------------------------------------------
# Theorem 1: Fortified Multi-Base Recursive Viability & Monotonicity
# ---------------------------------------------------------------------------

def test_theorem1_fortified_multi_base_recovers_when_greedy_fails_and_is_monotonic() -> None:
    """Construct a closing-window trap where ratio-greedy fails, while LB-VR-ADP succeeds."""
    # Target 0 (bit 1) is ONLY visible at node 1 during bin 0..1 (t <= 180 s).
    # Target 1 (bit 2) is visible at node 2 across all bins, and node 2 is cheaper than node 1!
    # So ratio-greedy greedily goes 0 -> 2 (takes 120 s), then tries 2 -> 1 (arrives at 240 s > 180 s -> eclipse!) -> FAILS!
    # Meanwhile mrv_deadline / fortified rollout goes 0 -> 1 (90 s, catches target 0 before eclipse) -> 2 (210 s, catches target 1) -> SUCCEEDS!
    arcs = (
        DirectedArc(0, 1, tof_s=90.0, delta_v=2.0, stage_cost=12.0),
        DirectedArc(0, 2, tof_s=120.0, delta_v=1.0, stage_cost=7.0),
        DirectedArc(1, 2, tof_s=120.0, delta_v=1.5, stage_cost=9.5),
        DirectedArc(2, 1, tof_s=120.0, delta_v=1.5, stage_cost=9.5),
    )
    # Time step 90 s: bin 0=[0,90), bin 1=[90,180), bin 2=[180,270), bin 3=[270,360)
    vis_table = (
        (0, 0, 0, 0),
        (1, 1, 0, 0),  # node 1 sees target 0 only up to t < 180 s!
        (2, 2, 2, 2),  # node 2 sees target 1 always
    )
    problem = TimeVaryingInspectionProblem(
        num_nodes=2,
        num_required=2,
        arcs=arcs,
        max_hops=4,
        visibility_table=vis_table,
        time_step_s=90.0,
    )

    greedy_only = LbVrAdpPlanner(
        LbVrAdpConfig(lookahead_depth=0, enable_multi_base=False, enable_fortification=False)
    )
    plan_greedy = greedy_only.solve(problem)
    assert not plan_greedy.success

    lb_vr = LbVrAdpPlanner(
        LbVrAdpConfig(lookahead_depth=2, enable_multi_base=True, enable_fortification=True, enable_lb_pruning=True)
    )
    plan_lb = lb_vr.solve(problem)
    assert plan_lb.success
    assert abs(plan_lb.total_cost - 21.5) < 1.0e-9
    assert plan_lb.total_cost <= plan_lb.best_base_cost + 1.0e-9

    # Verify Theorem 1 monotonicity across 20 random time-varying multi-TOF problems.
    for seed in range(20):
        prob = _make_random_time_varying_problem(seed, num_nodes=7, num_required=4)
        plan = lb_vr.solve(prob)
        if math.isfinite(plan.best_base_cost):
            assert plan.success
            assert plan.total_cost <= plan.best_base_cost + 1.0e-9


# ---------------------------------------------------------------------------
# Theorem 2: Admissible Lower Bound & Lossless Pruning Equivalence
# ---------------------------------------------------------------------------

def test_theorem2_lower_bound_admissibility_and_lossless_pruning_equivalence() -> None:
    """Verify V_lb(s) <= V*(s) and pruned rollout == exhaustive rollout across 25 graphs."""
    total_pruned_all = 0
    total_expanded_exhaustive = 0
    total_expanded_pruned = 0

    for seed in range(25):
        prob = _make_random_time_varying_problem(
            100 + seed,
            num_nodes=6,
            num_required=4,
            num_modes=2,
            time_varying=(seed % 2 == 0),
            max_hops=5,
            max_dv=22.0,
            max_time=1200.0,
        )
        s0 = prob.initial_state()
        v_star_brute = _exhaustive_exact_no_lb(prob, s0)
        v_star_bb, _ = exact_time_varying_bellman(prob, initial_state=s0)

        # 1. Exact branch-and-bound using our lower bound must match brute-force exact optimum!
        if math.isfinite(v_star_brute):
            assert abs(v_star_bb - v_star_brute) < 1.0e-9
        else:
            assert not math.isfinite(v_star_bb)

        # 2. Check admissibility at root and all depth-1 successor states.
        states_to_check = [s0] + [prob.transition(s0, a) for a in prob.admissible_arcs(s0)[:8]]
        for st in states_to_check:
            exact_v = _exhaustive_exact_no_lb(prob, st)
            lb = prob.compute_admissible_lower_bound(st)
            if math.isfinite(exact_v):
                assert lb.feasible, f'False infeasibility on seed={seed}'
                assert lb.cost_lb <= exact_v + 1.0e-9, (
                    f'Admissibility violated: lb={lb.cost_lb} > exact={exact_v}'
                )
            elif not lb.feasible:
                assert not math.isfinite(exact_v)

        # 3. Lossless Pruning Equivalence at depth d=2 (fortified multi-base).
        planner_exh = LbVrAdpPlanner(
            LbVrAdpConfig(
                lookahead_depth=2,
                mode='fixed_depth',
                enable_multi_base=True,
                enable_fortification=True,
                enable_lb_pruning=False,
            )
        )
        planner_pruned = LbVrAdpPlanner(
            LbVrAdpConfig(
                lookahead_depth=2,
                mode='fixed_depth',
                enable_multi_base=True,
                enable_fortification=True,
                enable_lb_pruning=True,
            )
        )
        _, _, u_exh, _, exp_exh, _, _ = planner_exh.select_action(prob, s0)
        _, _, u_prn, _, exp_prn, prn_cnt, _ = planner_pruned.select_action(prob, s0)
        if math.isfinite(u_exh):
            assert abs(u_prn - u_exh) < 1.0e-9, (
                f'Pruning changed optimal depth-2 value: pruned={u_prn} vs exh={u_exh}'
            )
        else:
            assert not math.isfinite(u_prn)

        total_pruned_all += prn_cnt
        total_expanded_exhaustive += exp_exh
        total_expanded_pruned += exp_prn

    # Confirm pruning actually saves substantial work across the suite.
    assert total_pruned_all > 0
    assert total_expanded_pruned < total_expanded_exhaustive


# ---------------------------------------------------------------------------
# Theorem 3: Anytime Optimality-Gap Certificate & Online Contingency Recovery
# ---------------------------------------------------------------------------

def test_theorem3_anytime_certified_gap_and_convergence_to_exact_optimum() -> None:
    """Verify L_root <= V* <= U_root under tight budgets and convergence to gap=0."""
    checked = 0
    for seed in range(15):
        prob = _make_random_time_varying_problem(
            200 + seed, num_nodes=7, num_required=4, num_modes=2, max_hops=5
        )
        s0 = prob.initial_state()
        v_star, _ = exact_time_varying_bellman(prob, initial_state=s0)
        if not math.isfinite(v_star):
            continue
        checked += 1

        # Tight expansion budget (anytime truncation).
        tight = LbVrAdpPlanner(
            LbVrAdpConfig(
                mode='anytime_best_first',
                compute_budget_s=1.0,
                max_anytime_expansions=5,
                max_anytime_depth=6,
            )
        )
        _, _, u_tight, lb_tight, _, _, _ = tight.select_action(prob, s0)
        assert lb_tight <= v_star + 1.0e-9
        if math.isfinite(u_tight):
            assert v_star <= u_tight + 1.0e-9
            true_gap = (u_tight - v_star) / max(1.0e-12, v_star)
            cert_gap = (u_tight - lb_tight) / max(1.0e-12, lb_tight)
            assert true_gap <= cert_gap + 1.0e-9

        # Generous budget: should close frontier to exact optimum with gap == 0.
        full = LbVrAdpPlanner(
            LbVrAdpConfig(
                mode='anytime_best_first',
                compute_budget_s=2.0,
                max_anytime_expansions=20000,
                max_anytime_depth=6,
            )
        )
        plan_full = full.solve(prob)
        assert plan_full.success
        assert abs(plan_full.total_cost - v_star) < 1.0e-9
        assert plan_full.root_certified_gap is not None
        assert plan_full.root_certified_gap <= 1.0e-9
    assert checked >= 5


def test_online_contingency_replanning_handles_target_injection_and_node_block() -> None:
    """Verify LB-VR-ADP replans mid-mission after dynamic target injection and node loss."""
    arcs = (
        DirectedArc(0, 1, 90.0, 1.2, 7.5),
        DirectedArc(1, 2, 90.0, 1.0, 6.5),
        DirectedArc(1, 3, 120.0, 1.1, 7.5),
        DirectedArc(2, 4, 90.0, 1.3, 8.0),
        DirectedArc(3, 4, 90.0, 1.0, 6.5),
        DirectedArc(4, 5, 120.0, 1.2, 8.0),
        DirectedArc(3, 5, 120.0, 1.4, 9.0),
    )
    # Targets 0, 1 initially required; target 2 injected online after step 1; node 2 blocked!
    static_masks = (0, 1, 2, 2, 4, 4)
    prob_init = TimeVaryingInspectionProblem(
        num_nodes=5,
        num_required=3,
        arcs=arcs,
        max_hops=6,
        static_masks=static_masks,
        required_mask=0b011,  # targets 0 and 1 initially
    )
    planner = LbVrAdpPlanner(LbVrAdpConfig(mode='anytime_best_first', compute_budget_s=0.2))
    s0 = prob_init.initial_state()
    arc0, tail0, _, _, _, _, _ = planner.select_action(prob_init, s0)
    assert arc0 is not None and arc0.target == 1
    s1 = prob_init.transition(s0, arc0)

    # Online contingency at s1: node 2 is blocked AND target 2 (bit 4) is injected as urgent!
    prob_updated = prob_init.with_updated_requirements(
        extra_required_mask=0b100,
        blocked_nodes=(2,),
    )
    plan_replan = planner.solve(prob_updated, initial_state=s1)
    assert plan_replan.success
    assert all(a.target != 2 for a in plan_replan.arcs)
    assert (plan_replan.covered_mask & 0b111) == 0b111


def test_static_multi_resource_pareto_dominance_preserves_exact_optimum() -> None:
    """Ensure static dominance pruning never discards a costlier fast path needed for time budget."""
    # Node 1 reachable by slow cheap arc (cost=2, tof=300) OR fast pricier arc (cost=5, tof=90).
    # Node 2 requires tof=90 from node 1, and total max_time_s=200 makes ONLY the fast path feasible!
    arcs = (
        DirectedArc(0, 1, 300.0, 0.5, 2.0, mode_index=0),
        DirectedArc(0, 1, 90.0, 1.0, 5.0, mode_index=1),
        DirectedArc(1, 2, 90.0, 1.0, 4.0, mode_index=0),
    )
    prob = TimeVaryingInspectionProblem(
        num_nodes=2,
        num_required=2,
        arcs=arcs,
        max_hops=3,
        max_delta_v=10.0,
        max_time_s=200.0,
        static_masks=(0, 0b01, 0b10),
    )
    planner = LbVrAdpPlanner(
        LbVrAdpConfig(
            mode='anytime_best_first',
            compute_budget_s=0.2,
            max_anytime_depth=6,
            enable_incumbent_polish=False,
        )
    )
    plan = planner.solve(prob)
    assert plan.success
    assert abs(plan.total_cost - 9.0) < 1.0e-9
    assert plan.root_certified_gap is not None and plan.root_certified_gap <= 1.0e-9
