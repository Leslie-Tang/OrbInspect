"""Phase 3 AST Closed-Loop Online Replanning Monte Carlo & Trace Campaign.

Evaluates Open-Loop Static, Online NBV, Online MCTS, Online MILP, and
Event-Triggered Online LB-VR-ADP under 10 Hz / 20 Hz closed-loop nonlinear
two-body + J2 dynamics with bounded navigation and thruster disturbances across:
  - Scenario A: Mid-mission anomaly re-tasking (3 urgent required targets injected)
  - Scenario B: Dynamic keep-out / viewpoint invalidation (2 upcoming views blocked)
  - Scenario C: Nonlinear J2 + safety hold delay shifting orbital shadow windows

Saves paper-grade outputs under:
    data/results/<timestamp>_ast_phase3/
      raw/online_monte_carlo.csv
      raw/trajectory.csv
      raw/control.csv
      raw/safety.csv
      raw/planner.csv
      raw/mission_events.csv
      summary.json
      summary.md
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import statistics
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
for pkg in (
    'orbinspect_dynamics',
    'orbinspect_control',
    'orbinspect_safety',
    'orbinspect_guidance',
    'orbinspect_perception',
):
    p = str(ROOT / 'src' / pkg)
    if p not in sys.path:
        sys.path.insert(0, p)

from orbinspect_control.lqr_controller import LQRController
from orbinspect_dynamics.nonlinear_orbital_dynamics import (
    EARTH_MU,
    ChiefOrbitParameters,
    NonlinearOrbitalDynamics,
    estimate_workspace_hcw_residual_bound,
    lvlh_to_chaser_eci,
)
from orbinspect_guidance.ast_benchmark_scenarios import (
    DEFAULT_ISS_GLB_PATH,
    BuiltInspectionScenario,
    ScenarioConfig,
    build_inspection_scenario,
    build_modular_satellite_mesh,
    load_iss_mesh,
)
from orbinspect_guidance.online_replanning_sim import (
    ClosedLoopRunResult,
    ContingencySpec,
    run_closed_loop_online_mission,
)
from orbinspect_guidance.time_varying_sooa import MultiModeArcConfig, MultiModeSooaBuilder
from orbinspect_safety.lyapunov_tube import (
    DisturbanceBounds,
    compute_lyapunov_tube_certificate,
)
import numpy as np


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _export_representative_trace(out_raw: Path, res: ClosedLoopRunResult, prefix: str = '') -> None:
    """Export paper-grade trajectory, control, safety, planner, and event CSVs."""
    traj_rows = []
    ctrl_rows = []
    safety_rows = []
    for s in res.trace:
        traj_rows.append({
            'time_s': s.time_s,
            'rx': s.rx,
            'ry': s.ry,
            'rz': s.rz,
            'vx': s.vx,
            'vy': s.vy,
            'vz': s.vz,
            'ref_rx': s.ref_rx,
            'ref_ry': s.ref_ry,
            'ref_rz': s.ref_rz,
            'pos_err_m': s.pos_err_m,
            'vel_err_m_s': s.vel_err_m_s,
            'active_arc_idx': s.active_arc_idx,
        })
        ctrl_rows.append({
            'time_s': s.time_s,
            'ax': s.ax,
            'ay': s.ay,
            'az': s.az,
            'a_norm': math.sqrt(s.ax ** 2 + s.ay ** 2 + s.az ** 2),
        })
        safety_rows.append({
            'time_s': s.time_s,
            'mesh_clearance_m': s.mesh_clearance_m,
            'pos_err_m': s.pos_err_m,
            'tube_radius_m': s.tube_radius_m,
            'inside_tube': int(s.inside_tube),
        })
    event_rows = [
        {
            'time_s': ev.time_s,
            'step_index': ev.step_index,
            'event_type': ev.event_type,
            'detail': ev.detail,
            'replan_latency_s': ev.replan_latency_s,
        }
        for ev in res.events
    ]
    planner_rows = [
        row for row in event_rows if row['event_type'] in ('initial_plan', 'online_replan')
    ]
    _write_csv(out_raw / f'{prefix}trajectory.csv', traj_rows)
    _write_csv(out_raw / f'{prefix}control.csv', ctrl_rows)
    _write_csv(out_raw / f'{prefix}safety.csv', safety_rows)
    _write_csv(out_raw / f'{prefix}planner.csv', planner_rows)
    _write_csv(out_raw / f'{prefix}mission_events.csv', event_rows)


def _mean_or_none(vals: list[float]) -> float | None:
    fin = [v for v in vals if math.isfinite(v)]
    return statistics.mean(fin) if fin else None


def run_passive_abort_fault_verification(
    sat_mesh,
    iss_mesh,
    *,
    control_dt: float = 0.05,
    drift_horizon_s: float = 600.0,
    drift_dt: float = 5.0,
    max_arcs_per_group: int = 30,
) -> list[dict[str, object]]:
    """Verify passive-abort safety under true nonlinear two-body + J2 thruster cutouts.

    For both Modular Satellite and NASA ISS meshes, compares arcs that passed active-only
    auditing but FAILED Audit 4 (passive_rejected) against arcs that PASSED Audit 4
    (passive_admitted) by injecting a complete thruster cutout (u = 0 for 600 s) at the
    worst strided mid-transfer state, perturbed inside the closed-loop tracking envelope.
    """
    rows: list[dict[str, object]] = []
    rng = np.random.default_rng(2026)

    for geom_name, mesh, seed in (
        ('modular_satellite', sat_mesh, 101),
        ('iss', iss_mesh, 401),
    ):
        standoff = (18.0, 34.0) if geom_name == 'modular_satellite' else (28.0, 46.0)
        init_st = (
            (0.0, -40.0, 10.0, 0.0, 0.0, 0.0)
            if geom_name == 'modular_satellite'
            else (0.0, -58.0, 18.0, 0.0, 0.0, 0.0)
        )
        cfg = ScenarioConfig(
            geometry_name=geom_name,
            num_required=9,
            num_candidates=33 if geom_name == 'modular_satellite' else 36,
            views_per_required=3 if geom_name == 'modular_satellite' else 4,
            neighbor_degree=18 if geom_name == 'modular_satellite' else 24,
            tof_modes_s=(90.0, 180.0, 300.0, 450.0),
            enable_passive_safety=True,
            enable_time_varying_illumination=True,
            initial_sun_phase_rad=0.45 if geom_name == 'modular_satellite' else 1.35,
            beta_angle_rad=math.radians(25.0 if geom_name == 'modular_satellite' else 30.0),
            standoff_min_m=standoff[0],
            standoff_max_m=standoff[1],
            initial_state=init_st,
            max_hops=18,
            max_delta_v=90.0,
            max_time_s=4200.0,
            seed=seed,
        )
        sc = build_inspection_scenario(mesh, cfg)
        a_chief = (EARTH_MU / (sc.arc_config.mean_motion ** 2)) ** (1.0 / 3.0)
        orbit = ChiefOrbitParameters(semi_major_axis=a_chief, enable_j2=True)
        nl_dyn = NonlinearOrbitalDynamics(orbit)
        w_orb = estimate_workspace_hcw_residual_bound(orbit, max_position_radius=80.0, max_speed=2.0)
        bounds = DisturbanceBounds(
            orbital_accel_bound=w_orb,
            actuation_accel_bound=1.5e-4,
            nav_position_bound=0.015,
            nav_velocity_bound=0.0015,
        )
        ctrl = LQRController(
            0.008,
            0.08,
            sc.arc_config.max_acceleration,
            controller_type='lqr',
            mean_motion=orbit.mean_motion,
            control_dt=control_dt,
        )
        cert = compute_lyapunov_tube_certificate(ctrl, bounds)

        builder = MultiModeSooaBuilder(
            sc.arc_config,
            surface_distance_fn=mesh.surface_distance,
            segment_intersects_fn=mesh.spatial_index.intersects_segment,
            capped_distance_fn=mesh.spatial_index.point_distance_capped,
        )
        node_pos = [sc.config.initial_state[:3]] + [c.position for c in sc.candidates]
        node_bore = [(0.0, 1.0, 0.0)] + [c.boresight for c in sc.candidates]

        passive_admitted: list[tuple[int, int, float]] = []
        passive_rejected: list[tuple[int, int, float]] = []
        for src in range(len(node_pos)):
            src_st = (
                sc.config.initial_state
                if src == 0
                else (node_pos[src][0], node_pos[src][1], node_pos[src][2], 0.0, 0.0, 0.0)
            )
            # Sample candidate neighbors deterministically.
            dists = sorted(
                ((math.dist(node_pos[src], node_pos[dst]), dst) for dst in range(1, len(node_pos)) if dst != src)
            )
            for _d, dst in dists[: min(10, len(dists))]:
                for tof in (90.0, 180.0, 300.0):
                    aud = builder.audit_arc(
                        src, dst, src_st, node_pos[dst], node_bore[src], node_bore[dst], tof
                    )
                    if aud.feasible and len(passive_admitted) < max_arcs_per_group:
                        passive_admitted.append((src, dst, tof))
                    elif (
                        not aud.feasible
                        and aud.rejection_reasons == ('passive_drift',)
                        and len(passive_rejected) < max_arcs_per_group
                    ):
                        passive_rejected.append((src, dst, tof))
                if (
                    len(passive_admitted) >= max_arcs_per_group
                    and len(passive_rejected) >= max_arcs_per_group
                ):
                    break
            if (
                len(passive_admitted) >= max_arcs_per_group
                and len(passive_rejected) >= max_arcs_per_group
            ):
                break

        safe_req = sc.arc_config.vehicle_radius + sc.arc_config.safety_margin
        veh_r = sc.arc_config.vehicle_radius
        n_drift_steps = int(round(drift_horizon_s / drift_dt))

        for group_name, arc_list in (
            ('passive_safe_admitted', passive_admitted),
            ('active_only_passive_rejected', passive_rejected),
        ):
            for src, dst, tof in arc_list:
                src_st = (
                    sc.config.initial_state
                    if src == 0
                    else (node_pos[src][0], node_pos[src][1], node_pos[src][2], 0.0, 0.0, 0.0)
                )
                states, _ctrls = builder.solve_minimum_energy_transfer(src_st, node_pos[dst], tof)
                # Inject thruster cutout at midpoint and quarter points; take worst-case min clearance.
                cutout_indices = sorted({len(states) // 4, len(states) // 2, (3 * len(states)) // 4})
                worst_surface_dist = math.inf
                for idx in cutout_indices:
                    x0 = np.asarray(states[idx], dtype=float)
                    # Add realistic closed-loop tracking perturbation (within observed ~10 mm / 2 mm/s
                    # closed-loop error envelope inside E(P, rho_inf)).
                    p_dir = rng.normal(size=3)
                    p_dir /= max(1.0e-12, float(np.linalg.norm(p_dir)))
                    v_dir = rng.normal(size=3)
                    v_dir /= max(1.0e-12, float(np.linalg.norm(v_dir)))
                    x_pert = x0.copy()
                    x_pert[:3] += p_dir * 0.010
                    x_pert[3:6] += v_dir * 0.002
                    chief_eci = orbit.initial_chief_eci()
                    chaser_eci = lvlh_to_chaser_eci(chief_eci, tuple(float(v) for v in x_pert))
                    lvlh = tuple(float(v) for v in x_pert)
                    for _s in range(n_drift_steps):
                        chief_eci, chaser_eci, lvlh = nl_dyn.step_pair(
                            chief_eci, chaser_eci, (0.0, 0.0, 0.0), drift_dt
                        )
                        d_surf = mesh.spatial_index.point_distance_capped(
                            (lvlh[0], lvlh[1], lvlh[2]), safe_req + 10.0
                        )
                        if d_surf < worst_surface_dist:
                            worst_surface_dist = d_surf
                rows.append({
                    'geometry': geom_name,
                    'group': group_name,
                    'src': src,
                    'dst': dst,
                    'tof_s': tof,
                    'min_surface_dist_m': worst_surface_dist,
                    'min_clearance_margin_m': worst_surface_dist - safe_req,
                    'safety_violation': int(worst_surface_dist < safe_req),
                    'mesh_collision': int(worst_surface_dist < veh_r),
                    'tube_radius_m': cert.position_tube_radius,
                })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description='Run AST Phase 3 Online Replanning Validation.')
    parser.add_argument('--step-budget', type=float, default=0.25)
    parser.add_argument('--milp-budget', type=float, default=5.0)
    parser.add_argument('--control-dt', type=float, default=0.05)
    args = parser.parse_args()

    t_all = perf_counter()
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    out_dir = ROOT / 'data' / 'results' / f'{timestamp}_ast_phase3'
    out_raw = out_dir / 'raw'
    out_raw.mkdir(parents=True, exist_ok=True)

    print('Loading modular satellite and full NASA ISS GLB meshes...', flush=True)
    sat_mesh = build_modular_satellite_mesh()
    iss_mesh = load_iss_mesh(ROOT / DEFAULT_ISS_GLB_PATH)

    # Build richly-connected all-solvable scenarios for both geometries.
    scenarios: list[tuple[str, int, object, BuiltInspectionScenario]] = []
    for seed in (101, 102, 103, 104, 105):
        sc = build_inspection_scenario(
            sat_mesh,
            ScenarioConfig(
                geometry_name='modular_satellite',
                num_required=9,
                num_candidates=33,
                views_per_required=3,
                neighbor_degree=18,
                tof_modes_s=(90.0, 180.0, 300.0, 450.0),
                enable_passive_safety=True,
                enable_time_varying_illumination=True,
                standoff_min_m=18.0,
                standoff_max_m=34.0,
                initial_state=(0.0, -40.0, 10.0, 0.0, 0.0, 0.0),
                max_hops=18,
                max_delta_v=80.0,
                max_time_s=4000.0,
                seed=seed,
            ),
        )
        scenarios.append(('modular_satellite', seed, sat_mesh, sc))

    # Full 247,525-triangle ISS scenarios with orbital-dawn pass (initial_sun_phase_rad=1.35)
    # and k_deg=24 for full passive-safe connectivity.
    for seed in (401, 404, 405):
        sc = build_inspection_scenario(
            iss_mesh,
            ScenarioConfig(
                geometry_name='iss',
                num_required=9,
                num_candidates=36,
                views_per_required=4,
                neighbor_degree=24,
                tof_modes_s=(90.0, 180.0, 300.0, 450.0),
                enable_passive_safety=True,
                enable_time_varying_illumination=True,
                initial_sun_phase_rad=1.35,
                beta_angle_rad=math.radians(30.0),
                standoff_min_m=28.0,
                standoff_max_m=46.0,
                initial_state=(0.0, -58.0, 18.0, 0.0, 0.0, 0.0),
                max_hops=18,
                max_delta_v=90.0,
                max_time_s=4200.0,
                seed=seed,
            ),
        )
        print(
            f'[ISS build] seed={seed} M={sc.problem.num_nodes} K={sc.problem.required_mask.bit_count()} '
            f'arcs={sc.feasible_arcs}/{sc.total_audited_arcs} passive_rej={sc.passive_rejected_arcs} ({sc.build_elapsed_s:.1f}s)',
            flush=True,
        )
        scenarios.append(('iss', seed, iss_mesh, sc))

    contingencies = (
        ContingencySpec('A_target_injection', trigger_after_step=2, injected_target_count=3),
        ContingencySpec('B_node_invalidation', trigger_after_step=2, invalidated_upcoming_count=2),
        ContingencySpec('C_shadow_delay', trigger_after_step=2, hold_delay_s=360.0),
    )
    methods = (
        'open_loop_static',
        'online_nbv',
        'online_mcts',
        'online_milp',
        'lb_vr_adp_online',
    )

    rows: list[dict[str, object]] = []
    exported_sat_trace = False
    exported_iss_trace = False

    for geom, seed, mesh, sc in scenarios:
        for spec in contingencies:
            for method in methods:
                want_trace = (
                    method == 'lb_vr_adp_online'
                    and spec.scenario_type == 'B_node_invalidation'
                    and (
                        (geom == 'modular_satellite' and not exported_sat_trace)
                        or (geom == 'iss' and not exported_iss_trace)
                    )
                )
                res = run_closed_loop_online_mission(
                    sc,
                    mesh,  # type: ignore[arg-type]
                    spec,
                    method,
                    seed=seed,
                    step_budget_s=args.step_budget,
                    milp_budget_s=args.milp_budget,
                    control_dt=args.control_dt,
                    record_trace=want_trace,
                )
                if want_trace and res.success:
                    if geom == 'modular_satellite':
                        _export_representative_trace(out_raw, res, prefix='')
                        exported_sat_trace = True
                    elif geom == 'iss':
                        _export_representative_trace(out_raw, res, prefix='iss_')
                        exported_iss_trace = True

                rows.append({
                    'geometry': geom,
                    'seed': seed,
                    'scenario_type': spec.scenario_type,
                    'method': method,
                    'success': int(res.success),
                    'required_total': res.required_total,
                    'required_covered': res.required_covered,
                    'completion_ratio': res.completion_ratio,
                    'executed_delta_v': res.executed_delta_v,
                    'nominal_delta_v': res.nominal_delta_v,
                    'mission_duration_s': res.mission_duration_s,
                    'num_legs': res.num_legs_executed,
                    'replan_count': res.replan_count,
                    'mean_replan_latency_s': res.mean_replan_latency_s,
                    'max_replan_latency_s': res.max_replan_latency_s,
                    'max_tracking_pos_err_m': res.max_tracking_pos_err_m,
                    'lyapunov_tube_radius_m': res.lyapunov_tube_radius_m,
                    'tube_violation_count': res.tube_violation_count,
                    'min_mesh_clearance_m': res.min_mesh_clearance_m,
                    'safety_violation_count': res.safety_violation_count,
                    'blocked_node_violation': int(res.blocked_node_violation),
                })
            print(
                f'  done {geom} seed={seed} {spec.scenario_type}: '
                + ' | '.join(
                    f'{r["method"]}={"OK" if r["success"] else "FAIL"}({r["required_covered"]}/{r["required_total"]})'
                    for r in rows[-len(methods):]
                ),
                flush=True,
            )

    _write_csv(out_raw / 'online_monte_carlo.csv', rows)

    print('Running nonlinear J2 mid-transfer passive-abort thruster-cutout verification...', flush=True)
    fault_rows = run_passive_abort_fault_verification(sat_mesh, iss_mesh, control_dt=args.control_dt)
    _write_csv(out_raw / 'passive_abort_faults.csv', fault_rows)

    fault_summary: dict[str, dict[str, object]] = {}
    for g in ('modular_satellite', 'iss'):
        for grp in ('passive_safe_admitted', 'active_only_passive_rejected'):
            sub = [r for r in fault_rows if r['geometry'] == g and r['group'] == grp]
            if not sub:
                continue
            key = f'{g}__{grp}'
            fault_summary[key] = {
                'n': len(sub),
                'safety_violations': sum(int(r['safety_violation']) for r in sub),
                'mesh_collisions': sum(int(r['mesh_collision']) for r in sub),
                'min_clearance_margin_m': min(float(r['min_clearance_margin_m']) for r in sub),
                'mean_clearance_margin_m': statistics.mean(float(r['min_clearance_margin_m']) for r in sub),
            }

    # Aggregate by (scenario_type, method) and overall by method.
    summary: dict[str, object] = {
        'timestamp': timestamp,
        'control_dt': args.control_dt,
        'control_hz': 1.0 / args.control_dt,
        'total_elapsed_s': perf_counter() - t_all,
        'by_scenario': {},
        'by_geometry_and_method': {},
        'overall_by_method': {},
        'passive_abort_fault_verification': fault_summary,
    }

    def agg(subset: list[dict[str, object]]) -> dict[str, object]:
        n = len(subset)
        succ = sum(int(r['success']) for r in subset)
        succ_rows = [r for r in subset if int(r['success']) == 1]
        return {
            'n': n,
            'success_count': succ,
            'success_rate': succ / n if n else 0.0,
            'mean_completion_ratio': statistics.mean(float(r['completion_ratio']) for r in subset),
            'mean_exec_dv_success': _mean_or_none([float(r['executed_delta_v']) for r in succ_rows]),
            'mean_replan_latency_s': _mean_or_none([float(r['mean_replan_latency_s']) for r in subset if int(r['replan_count']) > 0]),
            'max_tracking_err_m': max((float(r['max_tracking_pos_err_m']) for r in subset), default=0.0),
            'total_tube_violations': sum(int(r['tube_violation_count']) for r in subset),
            'total_safety_violations': sum(int(r['safety_violation_count']) for r in subset),
            'blocked_violations': sum(int(r['blocked_node_violation']) for r in subset),
        }

    by_scen: dict[str, dict[str, object]] = {}
    for spec in contingencies:
        st = spec.scenario_type
        by_scen[st] = {
            m: agg([r for r in rows if r['scenario_type'] == st and r['method'] == m])
            for m in methods
        }
    summary['by_scenario'] = by_scen

    by_geom: dict[str, dict[str, object]] = {}
    for g in ('modular_satellite', 'iss'):
        by_geom[g] = {
            m: agg([r for r in rows if r['geometry'] == g and r['method'] == m])
            for m in methods
        }
    summary['by_geometry_and_method'] = by_geom
    summary['overall_by_method'] = {
        m: agg([r for r in rows if r['method'] == m]) for m in methods
    }

    (out_dir / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')

    md_lines = [
        f'# AST Phase 3 Closed-Loop Nonlinear J2 Online Replanning Summary ({timestamp})',
        '',
        f'Total elapsed: {summary["total_elapsed_s"]:.1f} s | Runs per method: {len(scenarios) * len(contingencies)} ({len(scenarios)} scenarios x 3 contingencies)',
        '',
        '## Overall Across All 3 Contingencies & Both Geometries',
        '',
        '| Method | Success | Mean Target Cov | Mean Exec $\\Delta v$ (m/s) | Mean Replan Latency (s) | Blocked Viol. | Tube Viol. | Mesh Viol. |',
        '| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |',
    ]
    for m in methods:
        s = summary['overall_by_method'][m]  # type: ignore[index]
        dv_s = f'{s["mean_exec_dv_success"]:.2f}' if s['mean_exec_dv_success'] is not None else '--'
        lat_s = f'{s["mean_replan_latency_s"]:.3f}' if s['mean_replan_latency_s'] is not None else '0.000'
        md_lines.append(
            f'| `{m}` | {s["success_count"]}/{s["n"]} ({100*s["success_rate"]:.1f}%) | {100*s["mean_completion_ratio"]:.1f}% | {dv_s} | {lat_s} | {s["blocked_violations"]} | {s["total_tube_violations"]} | {s["total_safety_violations"]} |'
        )

    for spec in contingencies:
        st = spec.scenario_type
        md_lines += [
            '',
            f'## Contingency: `{st}`',
            '',
            '| Method | Success | Mean Target Cov | Mean Exec $\\Delta v$ (m/s) | Mean Replan Latency (s) | Blocked Viol. |',
            '| :--- | :---: | :---: | :---: | :---: | :---: |',
        ]
        for m in methods:
            s = by_scen[st][m]
            dv_s = f'{s["mean_exec_dv_success"]:.2f}' if s['mean_exec_dv_success'] is not None else '--'
            lat_s = f'{s["mean_replan_latency_s"]:.3f}' if s['mean_replan_latency_s'] is not None else '0.000'
            md_lines.append(
                f'| `{m}` | {s["success_count"]}/{s["n"]} | {100*s["mean_completion_ratio"]:.1f}% | {dv_s} | {lat_s} | {s["blocked_violations"]} |'
            )

    md_lines += [
        '',
        '## Nonlinear J2 Mid-Transfer Thruster-Cutout Passive-Abort Verification (600 s Free Drift)',
        '',
        '| Geometry / Arc Group | Audited Arcs | Safety Violations (< 2.8 m) | Mesh Collisions (< 0.8 m) | Min Margin (m) | Mean Margin (m) |',
        '| :--- | :---: | :---: | :---: | :---: | :---: |',
    ]
    for key, fs in fault_summary.items():
        md_lines.append(
            f'| `{key}` | {fs["n"]} | {fs["safety_violations"]}/{fs["n"]} | {fs["mesh_collisions"]}/{fs["n"]} | {fs["min_clearance_margin_m"]:+.2f} | {fs["mean_clearance_margin_m"]:+.2f} |'
        )

    (out_dir / 'summary.md').write_text('\n'.join(md_lines), encoding='utf-8')
    print(f'\nDONE! Saved Phase 3 results to: {out_dir}', flush=True)
    print('\n'.join(md_lines), flush=True)


if __name__ == '__main__':
    main()
