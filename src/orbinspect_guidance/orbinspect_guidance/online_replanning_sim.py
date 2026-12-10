"""Closed-loop nonlinear two-body + J2 online replanning simulator (Phase 3 AST).

Couples:
  - High-fidelity ECI two-body + J2 truth propagation (20 Hz, dt = 0.05 s)
  - Bounded navigation position/velocity estimation noise & thruster dispersion
  - Discrete CW LQR trajectory tracking + Lyapunov tracking-tube verification
  - Event-triggered online contingency replanning across three realistic scenarios:
      A. Mid-mission anomaly re-tasking (new urgent required targets injected)
      B. Mid-mission dynamic keep-out / viewpoint invalidation
      C. Nonlinear J2 + tracking/hold delay inducing orbital shadow-window shift

Compares Open-Loop Static Plan, Online NBV, Online MCTS, Online MILP (re-solve),
and Online Event-Triggered LB-VR-ADP on identical perturbed executions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
from time import perf_counter

import numpy as np

from orbinspect_control.lqr_controller import LQRController
from orbinspect_dynamics.hcw_dynamics import HCWDynamics
from orbinspect_dynamics.nonlinear_orbital_dynamics import (
    EARTH_MU,
    ChiefOrbitParameters,
    NonlinearOrbitalDynamics,
    estimate_workspace_hcw_residual_bound,
    lvlh_to_chaser_eci,
)
from orbinspect_guidance.ast_benchmark_scenarios import (
    BuiltInspectionScenario,
)
from orbinspect_guidance.lb_vr_adp import (
    DirectedArc,
    InspectionDecisionState,
    LbVrAdpConfig,
    LbVrAdpPlanner,
    TimeVaryingInspectionProblem,
    _verify_tail,
)
from orbinspect_guidance.offline_coverage_planner import IssMeshGeometry
from orbinspect_guidance.sota_baselines import (
    solve_online_nbv,
    solve_shielded_mcts,
    solve_time_varying_milp,
)
from orbinspect_guidance.time_varying_sooa import MultiModeSooaBuilder
from orbinspect_safety.lyapunov_tube import (
    DisturbanceBounds,
    LyapunovTubeCertificate,
    compute_lyapunov_tube_certificate,
)


@dataclass(frozen=True)
class ContingencySpec:
    """Definition of one mid-mission online contingency event."""

    scenario_type: str  # 'A_target_injection', 'B_node_invalidation', 'C_shadow_delay'
    trigger_after_step: int = 2
    # Scenario A: extra target indices to inject online (initial mission excludes them).
    injected_target_count: int = 3
    # Scenario B: number of upcoming planned target nodes to invalidate online.
    invalidated_upcoming_count: int = 2
    # Scenario C: orbital hold/safing delay (s) shifting solar illumination windows.
    hold_delay_s: float = 360.0


@dataclass(frozen=True)
class OnlineTraceSample:
    """One recorded closed-loop state/control/safety sample (subsampled for CSV export)."""

    time_s: float
    rx: float
    ry: float
    rz: float
    vx: float
    vy: float
    vz: float
    ref_rx: float
    ref_ry: float
    ref_rz: float
    pos_err_m: float
    vel_err_m_s: float
    tube_radius_m: float
    inside_tube: bool
    ax: float
    ay: float
    az: float
    mesh_clearance_m: float
    active_arc_idx: int


@dataclass(frozen=True)
class MissionEventRecord:
    """Structured log entry for replanning triggers, contingencies, and observations."""

    time_s: float
    step_index: int
    event_type: str
    detail: str
    replan_latency_s: float = 0.0


@dataclass(frozen=True)
class ClosedLoopRunResult:
    """Full metrics and optional trajectory trace from one closed-loop execution."""

    method: str
    scenario_type: str
    geometry: str
    seed: int
    success: bool
    required_total: int
    required_covered: int
    completion_ratio: float
    executed_delta_v: float
    nominal_delta_v: float
    mission_duration_s: float
    num_legs_executed: int
    replan_count: int
    mean_replan_latency_s: float
    max_replan_latency_s: float
    max_tracking_pos_err_m: float
    lyapunov_tube_radius_m: float
    tube_violation_count: int
    min_mesh_clearance_m: float
    safety_violation_count: int
    blocked_node_violation: bool
    events: tuple[MissionEventRecord, ...]
    trace: tuple[OnlineTraceSample, ...] = ()


def _prepare_initial_problem_for_contingency(
    base_problem: TimeVaryingInspectionProblem,
    spec: ContingencySpec,
) -> tuple[TimeVaryingInspectionProblem, int]:
    """Return (initial_problem_before_trigger, extra_required_mask_for_A)."""
    if spec.scenario_type != 'A_target_injection':
        return base_problem, 0

    req_bits = [
        r for r in range(base_problem.num_required)
        if base_problem.required_mask & (1 << r)
    ]
    n_inject = min(spec.injected_target_count, max(1, len(req_bits) // 3))
    # Hold out the last n_inject required targets until mid-mission anomaly detection!
    injected_bits = req_bits[-n_inject:]
    extra_mask = 0
    for r in injected_bits:
        extra_mask |= (1 << r)
    init_req_mask = base_problem.required_mask & ~extra_mask
    if base_problem._is_static:
        init_prob = TimeVaryingInspectionProblem(
            base_problem.num_nodes,
            base_problem.num_required,
            base_problem.arcs,
            max_hops=base_problem.max_hops,
            max_delta_v=base_problem.max_delta_v,
            max_time_s=base_problem.max_time_s,
            static_masks=base_problem._raw_static_masks,
            required_mask=init_req_mask,
        )
    else:
        init_prob = TimeVaryingInspectionProblem(
            base_problem.num_nodes,
            base_problem.num_required,
            base_problem.arcs,
            max_hops=base_problem.max_hops,
            max_delta_v=base_problem.max_delta_v,
            max_time_s=base_problem.max_time_s,
            visibility_table=base_problem._raw_vis_table,
            time_step_s=base_problem.time_step_s,
            required_mask=init_req_mask,
        )
    return init_prob, extra_mask


def _plan_from_state(
    method: str,
    problem: TimeVaryingInspectionProblem,
    state: InspectionDecisionState,
    *,
    step_budget_s: float = 0.25,
    milp_budget_s: float = 5.0,
    seed: int = 0,
    incumbent_tail: tuple[DirectedArc, ...] = (),
) -> tuple[tuple[DirectedArc, ...], float]:
    """Run one planner call from ``state`` and return (planned_arcs, elapsed_s)."""
    t0 = perf_counter()
    if method == 'lb_vr_adp_online' or method == 'open_loop_static':
        planner = LbVrAdpPlanner(
            LbVrAdpConfig(
                mode='anytime_best_first',
                compute_budget_s=step_budget_s,
                max_anytime_depth=14,
            )
        )
        _arc, tail, _u, _lb, _e, _p, _r = planner.select_action(
            problem, state, incumbent_tail=incumbent_tail
        )
        return tail, perf_counter() - t0
    if method == 'online_nbv':
        res = solve_online_nbv(problem, initial_state=state)
        return res.arcs, perf_counter() - t0
    if method == 'online_mcts':
        res = solve_shielded_mcts(
            problem,
            initial_state=state,
            compute_budget_per_step_s=step_budget_s,
            seed=seed,
        )
        return res.arcs, perf_counter() - t0
    if method == 'online_milp':
        res = solve_time_varying_milp(
            problem,
            initial_state=state,
            time_limit_s=milp_budget_s,
        )
        return res.arcs, perf_counter() - t0
    raise ValueError(f'unknown method: {method}')


def run_closed_loop_online_mission(
    scenario: BuiltInspectionScenario,
    mesh: IssMeshGeometry,
    spec: ContingencySpec,
    method: str,
    *,
    seed: int = 0,
    step_budget_s: float = 0.25,
    milp_budget_s: float = 5.0,
    control_dt: float = 0.05,
    record_trace: bool = False,
    trace_stride: int | None = None,  # default: 1 Hz trace export
    disturbance_bounds: DisturbanceBounds | None = None,
) -> ClosedLoopRunResult:
    """Simulate a full closed-loop nonlinear two-body+J2 inspection mission with contingencies.

    Event-Triggered Viability Replanning (Theorem 4):
      - ``open_loop_static`` computes ONE nominal plan at t=0 and executes it
        without online replanning.
      - ``lb_vr_adp_online`` monitors the carried fortified tail after every leg
        and upon any contingency event (target injection, keep-out update, or
        clock/shadow shift); whenever the carried tail loses certification or
        requirements change, it triggers online LB-VR-ADP replanning in <0.25 s.
      - ``online_nbv``, ``online_mcts``, and ``online_milp`` replan online upon
        the exact same contingency trigger for fair head-to-head comparison.
    """
    if trace_stride is None:
        trace_stride = max(1, int(round(1.0 / control_dt)))
    rng = np.random.default_rng(seed + 1000)
    # Match chief semi-major axis exactly to the scenario's HCW mean motion.
    a_chief = (EARTH_MU / (scenario.arc_config.mean_motion ** 2)) ** (1.0 / 3.0)
    orbit = ChiefOrbitParameters(semi_major_axis=a_chief, enable_j2=True)
    w_orb = estimate_workspace_hcw_residual_bound(orbit, max_position_radius=80.0, max_speed=2.0)
    bounds = disturbance_bounds or DisturbanceBounds(
        orbital_accel_bound=w_orb,
        actuation_accel_bound=1.5e-4,
        nav_position_bound=0.015,
        nav_velocity_bound=0.0015,
    )
    ctrl = LQRController(
        0.008,
        0.08,
        scenario.arc_config.max_acceleration,
        controller_type='lqr',
        mean_motion=orbit.mean_motion,
        control_dt=control_dt,
    )
    tube_cert: LyapunovTubeCertificate = compute_lyapunov_tube_certificate(ctrl, bounds)

    # Setup initial problem (before mid-mission contingency trigger).
    init_problem, extra_req_mask = _prepare_initial_problem_for_contingency(
        scenario.problem, spec
    )
    active_problem = init_problem
    final_required_mask = scenario.problem.required_mask

    # Prepare nominal transfer trajectory reconstructor on the same HCW model.
    sooa_builder = MultiModeSooaBuilder(
        scenario.arc_config,
        surface_distance_fn=mesh.surface_distance,
        capped_distance_fn=mesh.spatial_index.point_distance_capped,
    )
    node_positions = [scenario.config.initial_state[:3]] + [
        c.position for c in scenario.candidates
    ]

    # Initial planning at t = 0.
    dec_state = active_problem.initial_state(start_time_s=0.0)
    planned_tail, init_lat = _plan_from_state(
        method,
        active_problem,
        dec_state,
        step_budget_s=step_budget_s,
        milp_budget_s=milp_budget_s,
        seed=seed,
    )

    events: list[MissionEventRecord] = [
        MissionEventRecord(
            time_s=0.0,
            step_index=0,
            event_type='initial_plan',
            detail=f'method={method} legs={len(planned_tail)} req={active_problem.required_mask.bit_count()}',
            replan_latency_s=init_lat,
        )
    ]
    replan_latencies: list[float] = []
    replan_count = 0

    # Initialize continuous nonlinear two-body + J2 ECI truth state.
    nl_dyn = NonlinearOrbitalDynamics(orbit)
    hcw = HCWDynamics(orbit.mean_motion)
    chief_eci = orbit.initial_chief_eci()
    true_lvlh = tuple(float(x) for x in scenario.config.initial_state)
    chaser_eci = lvlh_to_chaser_eci(chief_eci, true_lvlh)

    sim_time = 0.0
    exec_dv = 0.0
    nom_dv = 0.0
    max_pos_err = 0.0
    tube_violations = 0
    min_mesh_clear = math.inf
    safety_violations = 0
    blocked_nodes_active: set[int] = set()
    blocked_node_violation = False
    contingency_triggered = False

    trace_samples: list[OnlineTraceSample] = []
    legs_executed = 0
    safe_dist_req = scenario.arc_config.vehicle_radius + scenario.arc_config.safety_margin
    sample_counter = 0

    while len(planned_tail) > 0 and dec_state.remaining_hops > 0:
        arc = planned_tail[0]
        remaining_tail = planned_tail[1:]

        # Check if an open-loop static plan enters a dynamically blocked node!
        if arc.target in blocked_nodes_active:
            blocked_node_violation = True
            events.append(
                MissionEventRecord(
                    time_s=sim_time,
                    step_index=legs_executed,
                    event_type='blocked_node_violation',
                    detail=f'entered invalidated node {arc.target}',
                )
            )
            break

        # Reconstruct nominal piecewise-constant HCW transfer controls (dt_arc = 3.0 s)
        # and track them closed-loop at 20 Hz (dt = 0.05 s) under nonlinear J2 + disturbances!
        src_nom = (
            node_positions[arc.source][0],
            node_positions[arc.source][1],
            node_positions[arc.source][2],
            0.0,
            0.0,
            0.0,
        ) if arc.source > 0 else tuple(float(x) for x in scenario.config.initial_state)
        dst_pos = node_positions[arc.target]
        _arc_states, arc_controls = sooa_builder.solve_minimum_energy_transfer(
            src_nom, dst_pos, arc.tof_s
        )
        nom_dv += arc.delta_v

        dt_arc = scenario.arc_config.integration_dt
        substeps_per_arc_step = max(1, int(round(dt_arc / control_dt)))
        nom_state = src_nom

        # Track the leg closed-loop under nonlinear two-body + J2 + nav/actuation noise.
        for ctrl_idx in range(len(arc_controls)):
            u_ff = (
                float(arc_controls[ctrl_idx, 0]),
                float(arc_controls[ctrl_idx, 1]),
                float(arc_controls[ctrl_idx, 2]),
            )
            for _sub in range(substeps_per_arc_step):
                # Bounded navigation estimation noise.
                np_dir = rng.normal(size=3)
                np_dir /= max(1.0e-12, float(np.linalg.norm(np_dir)))
                nv_dir = rng.normal(size=3)
                nv_dir /= max(1.0e-12, float(np.linalg.norm(nv_dir)))
                meas_lvlh = (
                    true_lvlh[0] + float(np_dir[0]) * bounds.nav_position_bound,
                    true_lvlh[1] + float(np_dir[1]) * bounds.nav_position_bound,
                    true_lvlh[2] + float(np_dir[2]) * bounds.nav_position_bound,
                    true_lvlh[3] + float(nv_dir[0]) * bounds.nav_velocity_bound,
                    true_lvlh[4] + float(nv_dir[1]) * bounds.nav_velocity_bound,
                    true_lvlh[5] + float(nv_dir[2]) * bounds.nav_velocity_bound,
                )
                u_cmd = ctrl.compute_control(
                    meas_lvlh,
                    nom_state[:3],
                    reference_velocity=nom_state[3:6],
                    feedforward_acceleration=u_ff,
                )
                # Bounded thruster dispersion.
                ua_dir = rng.normal(size=3)
                ua_dir /= max(1.0e-12, float(np.linalg.norm(ua_dir)))
                u_actual = (
                    u_cmd[0] + float(ua_dir[0]) * bounds.actuation_accel_bound,
                    u_cmd[1] + float(ua_dir[1]) * bounds.actuation_accel_bound,
                    u_cmd[2] + float(ua_dir[2]) * bounds.actuation_accel_bound,
                )

                nom_state = hcw.rk4_step(nom_state, u_ff, control_dt)
                chief_eci, chaser_eci, true_lvlh = nl_dyn.step_pair(
                    chief_eci, chaser_eci, u_actual, control_dt
                )
                sim_time += control_dt
                exec_dv += math.sqrt(
                    u_cmd[0] ** 2 + u_cmd[1] ** 2 + u_cmd[2] ** 2
                ) * control_dt

                err_vec = np.asarray(true_lvlh) - np.asarray(nom_state)
                pos_err = float(np.linalg.norm(err_vec[:3]))
                vel_err = float(np.linalg.norm(err_vec[3:6]))
                if pos_err > max_pos_err:
                    max_pos_err = pos_err
                inside_tube = (
                    tube_cert.is_inside_invariant_set(err_vec)
                    and pos_err <= tube_cert.position_tube_radius + 1.0e-9
                )
                if not inside_tube:
                    tube_violations += 1

                # Sample mesh clearance every 1 s (20 steps) to keep 247k-tri ISS fast.
                if sample_counter % trace_stride == 0:
                    d_surf = mesh.spatial_index.point_distance_capped(
                        (true_lvlh[0], true_lvlh[1], true_lvlh[2]), safe_dist_req + 12.0
                    )
                    clearance = d_surf - safe_dist_req
                    if clearance < min_mesh_clear:
                        min_mesh_clear = clearance
                    if clearance < 0.0:
                        safety_violations += 1
                    if record_trace:
                        trace_samples.append(
                            OnlineTraceSample(
                                time_s=sim_time,
                                rx=true_lvlh[0],
                                ry=true_lvlh[1],
                                rz=true_lvlh[2],
                                vx=true_lvlh[3],
                                vy=true_lvlh[4],
                                vz=true_lvlh[5],
                                ref_rx=nom_state[0],
                                ref_ry=nom_state[1],
                                ref_rz=nom_state[2],
                                pos_err_m=pos_err,
                                vel_err_m_s=vel_err,
                                tube_radius_m=tube_cert.position_tube_radius,
                                inside_tube=inside_tube,
                                ax=u_cmd[0],
                                ay=u_cmd[1],
                                az=u_cmd[2],
                                mesh_clearance_m=clearance,
                                active_arc_idx=legs_executed,
                            )
                        )
                sample_counter += 1

        # Update decision state upon arrival (evaluate true arrival time illumination!).
        # Note: use true_problem (scenario.problem) visibility at sim_time so credit reflects reality.
        gained = scenario.problem.visible_mask_at(arc.target, sim_time)
        dec_state = InspectionDecisionState(
            node=arc.target,
            covered_mask=dec_state.covered_mask | gained,
            visited_mask=dec_state.visited_mask | (1 << (arc.target - 1)),
            time_s=sim_time,
            remaining_dv=max(0.0, dec_state.remaining_dv - arc.delta_v),
            remaining_time=max(0.0, active_problem.max_time_s - sim_time),
            remaining_hops=dec_state.remaining_hops - 1,
        )
        legs_executed += 1
        events.append(
            MissionEventRecord(
                time_s=sim_time,
                step_index=legs_executed,
                event_type='observation_accepted',
                detail=f'node={arc.target} tof={arc.tof_s:.0f}s gained={gained.bit_count()} cov={(dec_state.covered_mask & final_required_mask).bit_count()}/{final_required_mask.bit_count()}',
            )
        )

        # Check mid-mission contingency trigger!
        triggered_now = False
        if not contingency_triggered and legs_executed == spec.trigger_after_step:
            contingency_triggered = True
            triggered_now = True

            if spec.scenario_type == 'A_target_injection':
                active_problem = active_problem.with_updated_requirements(
                    extra_required_mask=extra_req_mask
                )
                events.append(
                    MissionEventRecord(
                        time_s=sim_time,
                        step_index=legs_executed,
                        event_type='contingency_target_injection',
                        detail=f'injected={extra_req_mask.bit_count()} new_req_total={active_problem.required_mask.bit_count()}',
                    )
                )

            elif spec.scenario_type == 'B_node_invalidation':
                # Block the next k upcoming planned viewpoints (if still remaining) to force a detour!
                upcoming = [
                    a.target for a in remaining_tail[:spec.invalidated_upcoming_count]
                ]
                blocked_nodes_active.update(upcoming)
                active_problem = active_problem.with_updated_requirements(
                    blocked_nodes=tuple(blocked_nodes_active)
                )
                events.append(
                    MissionEventRecord(
                        time_s=sim_time,
                        step_index=legs_executed,
                        event_type='contingency_node_invalidation',
                        detail=f'blocked_nodes={sorted(blocked_nodes_active)}',
                    )
                )

            elif spec.scenario_type == 'C_shadow_delay':
                # Simulate a station-keeping safety-filter / safing hold shifting orbital clock
                # (and advancing Earth-orbit Sun phase in LVLH by n * hold_delay_s!) using the
                # SAME LQR controller and control_dt so Theorem 4's E(P, rho_inf) stays valid.
                hold_steps = max(1, int(round(spec.hold_delay_s / control_dt)))
                hold_ref = (
                    node_positions[arc.target][0],
                    node_positions[arc.target][1],
                    node_positions[arc.target][2],
                    0.0,
                    0.0,
                    0.0,
                )
                # Feedforward station-keeping acceleration to hold rest at r_hold in HCW:
                # r_ddot = 0 => u_ff = [-3 n^2 x, 0, +n^2 z].
                n_orb = orbit.mean_motion
                u_hold_ff = (
                    -3.0 * (n_orb ** 2) * hold_ref[0],
                    0.0,
                    (n_orb ** 2) * hold_ref[2],
                )
                for _ in range(hold_steps):
                    np_dir = rng.normal(size=3)
                    np_dir /= max(1.0e-12, float(np.linalg.norm(np_dir)))
                    nv_dir = rng.normal(size=3)
                    nv_dir /= max(1.0e-12, float(np.linalg.norm(nv_dir)))
                    meas_h = (
                        true_lvlh[0] + float(np_dir[0]) * bounds.nav_position_bound,
                        true_lvlh[1] + float(np_dir[1]) * bounds.nav_position_bound,
                        true_lvlh[2] + float(np_dir[2]) * bounds.nav_position_bound,
                        true_lvlh[3] + float(nv_dir[0]) * bounds.nav_velocity_bound,
                        true_lvlh[4] + float(nv_dir[1]) * bounds.nav_velocity_bound,
                        true_lvlh[5] + float(nv_dir[2]) * bounds.nav_velocity_bound,
                    )
                    u_h = ctrl.compute_control(
                        meas_h,
                        hold_ref[:3],
                        reference_velocity=(0.0, 0.0, 0.0),
                        feedforward_acceleration=u_hold_ff,
                    )
                    ua_dir = rng.normal(size=3)
                    ua_dir /= max(1.0e-12, float(np.linalg.norm(ua_dir)))
                    u_h_act = (
                        u_h[0] + float(ua_dir[0]) * bounds.actuation_accel_bound,
                        u_h[1] + float(ua_dir[1]) * bounds.actuation_accel_bound,
                        u_h[2] + float(ua_dir[2]) * bounds.actuation_accel_bound,
                    )
                    chief_eci, chaser_eci, true_lvlh = nl_dyn.step_pair(
                        chief_eci, chaser_eci, u_h_act, control_dt
                    )
                    sim_time += control_dt
                    exec_dv += math.sqrt(u_h[0] ** 2 + u_h[1] ** 2 + u_h[2] ** 2) * control_dt
                    err_h = np.asarray(true_lvlh) - np.asarray(hold_ref)
                    pos_err_h = float(np.linalg.norm(err_h[:3]))
                    if pos_err_h > max_pos_err:
                        max_pos_err = pos_err_h
                    if not (
                        tube_cert.is_inside_invariant_set(err_h)
                        and pos_err_h <= tube_cert.position_tube_radius + 1.0e-9
                    ):
                        tube_violations += 1
                dec_state = InspectionDecisionState(
                    node=dec_state.node,
                    covered_mask=dec_state.covered_mask,
                    visited_mask=dec_state.visited_mask,
                    time_s=sim_time,
                    remaining_dv=dec_state.remaining_dv,
                    remaining_time=max(0.0, active_problem.max_time_s - sim_time),
                    remaining_hops=dec_state.remaining_hops,
                )
                events.append(
                    MissionEventRecord(
                        time_s=sim_time,
                        step_index=legs_executed,
                        event_type='contingency_shadow_delay',
                        detail=f'hold_delay={spec.hold_delay_s:.0f}s new_time={sim_time:.1f}s',
                    )
                )

        # Check goal completion against the true active required mask!
        if active_problem.goal_reached(dec_state) and (
            not contingency_triggered or (dec_state.covered_mask & final_required_mask) == final_required_mask
        ):
            break

        # Event-Triggered Online Replanning Check (Theorem 4):
        if method == 'open_loop_static':
            planned_tail = remaining_tail
            continue

        # Check whether carried tail is still certified viable under updated active_problem & sim_time!
        tail_still_viable = (
            len(remaining_tail) > 0
            and math.isfinite(_verify_tail(active_problem, dec_state, remaining_tail))
        )
        # Pure event-triggered replanning (Theorem 4 Part 2), identical across all online methods:
        # trigger ONLY when a contingency fires or the carried tail loses viability certification.
        need_replan = triggered_now or (not tail_still_viable)

        if need_replan and not active_problem.goal_reached(dec_state):
            new_tail, lat = _plan_from_state(
                method,
                active_problem,
                dec_state,
                step_budget_s=step_budget_s,
                milp_budget_s=milp_budget_s,
                seed=seed + legs_executed,
                incumbent_tail=remaining_tail if tail_still_viable else (),
            )
            replan_count += 1
            replan_latencies.append(lat)
            events.append(
                MissionEventRecord(
                    time_s=sim_time,
                    step_index=legs_executed,
                    event_type='online_replan',
                    detail=f'trigger={"contingency" if triggered_now else ("viability_loss" if not tail_still_viable else "periodic")} new_legs={len(new_tail)}',
                    replan_latency_s=lat,
                )
            )
            planned_tail = new_tail
        else:
            planned_tail = remaining_tail

    req_total = final_required_mask.bit_count()
    req_cov = (dec_state.covered_mask & final_required_mask).bit_count()
    success = (req_cov == req_total) and (not blocked_node_violation) and (safety_violations == 0)

    return ClosedLoopRunResult(
        method=method,
        scenario_type=spec.scenario_type,
        geometry=scenario.config.geometry_name,
        seed=seed,
        success=success,
        required_total=req_total,
        required_covered=req_cov,
        completion_ratio=req_cov / max(1, req_total),
        executed_delta_v=exec_dv,
        nominal_delta_v=nom_dv,
        mission_duration_s=sim_time,
        num_legs_executed=legs_executed,
        replan_count=replan_count,
        mean_replan_latency_s=(
            sum(replan_latencies) / len(replan_latencies) if replan_latencies else 0.0
        ),
        max_replan_latency_s=max(replan_latencies) if replan_latencies else 0.0,
        max_tracking_pos_err_m=max_pos_err,
        lyapunov_tube_radius_m=tube_cert.position_tube_radius,
        tube_violation_count=tube_violations,
        min_mesh_clearance_m=min_mesh_clear if math.isfinite(min_mesh_clear) else 0.0,
        safety_violation_count=safety_violations,
        blocked_node_violation=blocked_node_violation,
        events=tuple(events),
        trace=tuple(trace_samples),
    )
