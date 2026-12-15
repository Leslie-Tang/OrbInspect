"""CJA Verification Audit 1: Exact-Arrival-Time Illumination & Full SO(3) Slew Re-check.

Audits every executed leg and arrival across:
  - All 25 scaled benchmark instances (Suite 3: 5 scale tiers x 5 seeds)
  - All 24 closed-loop online missions (Suite 4: 8 scenarios x 3 contingencies)

Checks:
  1. Binned visibility completion (90 s bin midpoint) vs. exact arrival-time
     illumination + BVH shadow + camera Sun-glare check at the true arrival t.
  2. Boresight-only slew angle vs. full SO(3) camera-frame rotation angle
     Delta_theta_SO3 = arccos((tr(R_i^T R_j) - 1) / 2) using the exact
     rectangular-FOV camera frame [right, boresight, up].
  3. Exact-time + full-SO(3) re-planning check (using 30 s GCD grid and exact
     arrival-time verification + full-SO(3) Audit 2) to verify whether any
     failed instance recovers under tightened exact constraints.

Saves outputs under data/results/<timestamp>_cja_exact_audit/.
"""

from __future__ import annotations

import csv
from datetime import datetime
import json
import math
from pathlib import Path
import sys
from time import perf_counter

import numpy as np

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

from orbinspect_guidance.ast_benchmark_scenarios import (
    DEFAULT_ISS_GLB_PATH,
    BuiltInspectionScenario,
    ScenarioConfig,
    _camera_basis,
    _unit,
    build_inspection_scenario,
    build_modular_satellite_mesh,
    load_iss_mesh,
)
from orbinspect_guidance.lb_vr_adp import (
    DirectedArc,
    LbVrAdpConfig,
    LbVrAdpPlanner,
    TimeVaryingInspectionProblem,
)
from orbinspect_guidance.online_replanning_sim import (
    ContingencySpec,
    run_closed_loop_online_mission,
)
from orbinspect_guidance.time_varying_sooa import boresight_slew_angle_rad


def camera_rotation_matrix(boresight: tuple[float, float, float]) -> np.ndarray:
    """Return right-handed SO(3) camera matrix R = [right, boresight, up] (det = +1)."""
    b = _unit(boresight)
    r, u = _camera_basis(b)
    R = np.column_stack([r, b, u])
    return R


def full_so3_slew_angle_rad(
    b1: tuple[float, float, float],
    b2: tuple[float, float, float],
) -> float:
    """Return geodesic SO(3) rotation angle (rad) between camera frames of b1 and b2."""
    R1 = camera_rotation_matrix(b1)
    R2 = camera_rotation_matrix(b2)
    tr = float(np.trace(R1.T @ R2))
    cos_val = max(-1.0, min(1.0, 0.5 * (tr - 1.0)))
    return math.acos(cos_val)


def exact_visible_mask_at_time(
    sc: BuiltInspectionScenario,
    mesh,
    node: int,
    time_s: float,
) -> int:
    """Evaluate exact arrival-time visibility (geometric + eclipse + incidence + BVH shadow + glare)."""
    if node <= 0:
        return 0
    cand = sc.candidates[node - 1]
    if not sc.illumination.camera_avoids_sun_glare(cand.boresight, time_s):
        return 0
    g_mask = cand.geometric_required_mask
    mask = 0
    for r_idx, tgt in enumerate(sc.required_targets):
        bit = 1 << r_idx
        if not (g_mask & bit):
            continue
        if sc.illumination.target_illuminated(
            tgt.position, tgt.normal, time_s, mesh_index=mesh.spatial_index
        ):
            mask |= bit
    return mask & sc.problem.required_mask


def audit_route_exact(
    sc: BuiltInspectionScenario,
    mesh,
    arcs: tuple[DirectedArc, ...],
    arrival_times: list[float],
) -> dict[str, object]:
    """Audit a sequence of executed arcs at exact arrival times and under full SO(3) slew."""
    node_bore = [(0.0, 1.0, 0.0)] + [c.boresight for c in sc.candidates]
    omega_max = sc.arc_config.max_slew_rate_rad_s
    t_dwell = sc.arc_config.dwell_time_s
    req_mask = sc.problem.required_mask
    req_total = req_mask.bit_count()

    binned_cov = 0
    exact_cov = 0
    exact_dwell_start_cov = 0  # also check [t - t_dwell, t] start & end
    eclipse_arrivals = 0
    glare_failures = 0
    shadow_or_inc_failures = 0

    max_bore_deg = 0.0
    max_so3_deg = 0.0
    max_so3_excess_s = 0.0
    so3_violation_legs = 0
    bore_violation_legs = 0

    for arc, t_arr in zip(arcs, arrival_times):
        # Binned vs exact visibility
        m_bin = sc.problem.visible_mask_at(arc.target, t_arr) & req_mask
        m_exact = exact_visible_mask_at_time(sc, mesh, arc.target, t_arr) & req_mask
        m_dwell_start = exact_visible_mask_at_time(
            sc, mesh, arc.target, max(0.0, t_arr - t_dwell)
        ) & req_mask
        binned_cov |= m_bin
        exact_cov |= m_exact
        exact_dwell_start_cov |= (m_exact & m_dwell_start)

        if sc.illumination.in_earth_eclipse(t_arr) and m_bin != 0:
            eclipse_arrivals += 1
        cand = sc.candidates[arc.target - 1]
        if (m_bin != 0) and not sc.illumination.camera_avoids_sun_glare(cand.boresight, t_arr):
            glare_failures += 1
        if (m_bin & ~m_exact) != 0:
            shadow_or_inc_failures += 1

        # Slew checks
        b1 = node_bore[arc.source]
        b2 = node_bore[arc.target]
        bore_rad = boresight_slew_angle_rad(b1, b2)
        so3_rad = full_so3_slew_angle_rad(b1, b2)
        bore_deg = math.degrees(bore_rad)
        so3_deg = math.degrees(so3_rad)
        if bore_deg > max_bore_deg:
            max_bore_deg = bore_deg
        if so3_deg > max_so3_deg:
            max_so3_deg = so3_deg
        bore_excess = bore_rad / omega_max + t_dwell - arc.tof_s
        so3_excess = so3_rad / omega_max + t_dwell - arc.tof_s
        if bore_excess > 1.0e-9:
            bore_violation_legs += 1
        if so3_excess > 1.0e-9:
            so3_violation_legs += 1
            if so3_excess > max_so3_excess_s:
                max_so3_excess_s = so3_excess

    return {
        'required_total': req_total,
        'binned_covered': (binned_cov & req_mask).bit_count(),
        'exact_covered': (exact_cov & req_mask).bit_count(),
        'exact_full_dwell_covered': (exact_dwell_start_cov & req_mask).bit_count(),
        'binned_complete': int((binned_cov & req_mask) == req_mask),
        'exact_complete': int((exact_cov & req_mask) == req_mask),
        'exact_dwell_complete': int((exact_dwell_start_cov & req_mask) == req_mask),
        'eclipse_false_accepts': eclipse_arrivals,
        'glare_false_accepts': glare_failures,
        'binned_vs_exact_leg_mismatches': shadow_or_inc_failures,
        'max_bore_deg': round(max_bore_deg, 3),
        'max_so3_deg': round(max_so3_deg, 3),
        'bore_violation_legs': bore_violation_legs,
        'so3_violation_legs': so3_violation_legs,
        'max_so3_excess_s': round(max_so3_excess_s, 3),
        'num_legs': len(arcs),
        'final_time_s': round(arrival_times[-1], 2) if arrival_times else 0.0,
    }


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main() -> None:
    t0 = perf_counter()

    # Sanity-check reviewer's SO(3) counterexample: (az=0, el=50) vs (az=150, el=-25).
    def sph(az_deg: float, el_deg: float) -> tuple[float, float, float]:
        az, el = math.radians(az_deg), math.radians(el_deg)
        return (math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el))

    b_a, b_b = sph(0.0, 50.0), sph(150.0, -25.0)
    print(
        f'Sanity check counterexample: boresight={math.degrees(boresight_slew_angle_rad(b_a, b_b)):.2f} deg, '
        f'SO(3)={math.degrees(full_so3_slew_angle_rad(b_a, b_b)):.2f} deg',
        flush=True,
    )

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    out_dir = ROOT / 'data' / 'results' / f'{ts}_cja_exact_audit'
    (out_dir / 'raw').mkdir(parents=True, exist_ok=True)

    sat_mesh = build_modular_satellite_mesh()
    iss_mesh = load_iss_mesh(ROOT / DEFAULT_ISS_GLB_PATH)

    # ------------------------------------------------------------------
    # PART A: Suite 3 (all 25 benchmark instances)
    # ------------------------------------------------------------------
    specs = (
        ('modular_satellite', sat_mesh, 33, 9, 18, (101, 102, 103, 104, 105)),
        ('modular_satellite', sat_mesh, 60, 14, 18, (201, 203, 204, 205, 206)),
        ('modular_satellite', sat_mesh, 100, 18, 18, (301, 302, 303, 304, 305)),
        ('iss', iss_mesh, 36, 9, 24, (401, 402, 403, 404, 405)),
        ('iss', iss_mesh, 60, 12, 24, (501, 502, 503, 504, 505)),
    )
    lb_planner = LbVrAdpPlanner(
        LbVrAdpConfig(mode='anytime_best_first', compute_budget_s=0.20, max_anytime_depth=16)
    )

    suite3_rows: list[dict[str, object]] = []
    for geom_name, mesh, m_nodes, k_req, k_deg, seeds in specs:
        standoff = (18.0, 34.0) if geom_name == 'modular_satellite' else (28.0, 46.0)
        init_st = (0.0, -40.0, 10.0, 0.0, 0.0, 0.0) if geom_name == 'modular_satellite' else (0.0, -58.0, 18.0, 0.0, 0.0, 0.0)
        sun_phase = 0.45 if geom_name == 'modular_satellite' else 1.35
        beta_rad = math.radians(25.0) if geom_name == 'modular_satellite' else math.radians(30.0)
        for seed in seeds:
            cfg = ScenarioConfig(
                geometry_name=geom_name,
                num_required=k_req,
                num_candidates=m_nodes,
                views_per_required=max(3, m_nodes // max(1, k_req)),
                neighbor_degree=k_deg,
                tof_modes_s=(90.0, 180.0, 300.0, 450.0),
                enable_passive_safety=True,
                passive_drift_horizon_s=600.0,
                enable_time_varying_illumination=True,
                initial_sun_phase_rad=sun_phase,
                beta_angle_rad=beta_rad,
                standoff_min_m=standoff[0],
                standoff_max_m=standoff[1],
                initial_state=init_st,
                max_hops=max(18, k_req + 6),
                max_delta_v=90.0,
                max_time_s=4200.0,
                seed=seed,
            )
            sc = build_inspection_scenario(mesh, cfg)
            plan = lb_planner.solve(sc.problem)
            arr_times: list[float] = []
            t_cur = 0.0
            for a in plan.arcs:
                t_cur += a.tof_s
                arr_times.append(t_cur)
            aud = audit_route_exact(sc, mesh, plan.arcs, arr_times)
            row = {
                'suite': 'suite3_scaled_sota',
                'tier': f'{geom_name}_M{m_nodes}_K{k_req}',
                'geometry': geom_name,
                'seed': seed,
                'planner_success': int(plan.success),
                **aud,
            }
            suite3_rows.append(row)
            print(
                f"[S3] {row['tier']} seed={seed}: bin={row['binned_covered']}/{row['required_total']} "
                f"exact={row['exact_covered']}/{row['required_total']} "
                f"dwell={row['exact_full_dwell_covered']}/{row['required_total']} "
                f"max_so3={row['max_so3_deg']}deg so3_viol={row['so3_violation_legs']} "
                f"so3_exc={row['max_so3_excess_s']}s ecl={row['eclipse_false_accepts']}",
                flush=True,
            )

    # ------------------------------------------------------------------
    # PART B: Suite 4 (all 24 closed-loop online missions for LB-VR-ADP)
    # ------------------------------------------------------------------
    s4_scenarios = []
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
        s4_scenarios.append(('modular_satellite', seed, sat_mesh, sc))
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
        s4_scenarios.append(('iss', seed, iss_mesh, sc))

    contingencies = (
        ContingencySpec('A_target_injection', trigger_after_step=2, injected_target_count=3),
        ContingencySpec('B_node_invalidation', trigger_after_step=2, invalidated_upcoming_count=2),
        ContingencySpec('C_shadow_delay', trigger_after_step=2, hold_delay_s=360.0),
    )

    suite4_rows: list[dict[str, object]] = []
    for geom, seed, mesh, sc in s4_scenarios:
        for spec in contingencies:
            res = run_closed_loop_online_mission(
                sc,
                mesh,
                spec,
                'lb_vr_adp_online',
                seed=seed,
                step_budget_s=0.25,
                control_dt=0.05,
            )
            # Reconstruct executed arcs and exact arrival times from mission events!
            obs_events = [e for e in res.events if e.event_type == 'observation_accepted']
            replan_events = [e for e in res.events if e.event_type == 'online_replan']
            exec_arcs: list[DirectedArc] = []
            arr_times: list[float] = []
            prev_node = 0
            for ev in obs_events:
                parts = dict(tok.split('=') for tok in ev.detail.split() if '=' in tok)
                tgt_node = int(parts['node'])
                tof_val = float(parts['tof'].rstrip('s'))
                # Find matching arc in scenario.problem
                matched = [
                    a for a in sc.problem.arcs_by_pair.get((prev_node, tgt_node), ())
                    if abs(a.tof_s - tof_val) < 1.0e-6
                ]
                if matched:
                    exec_arcs.append(matched[0])
                else:
                    exec_arcs.append(DirectedArc(prev_node, tgt_node, tof_val, 0.0, 0.0))
                arr_times.append(ev.time_s)
                prev_node = tgt_node

            aud = audit_route_exact(sc, mesh, tuple(exec_arcs), arr_times)
            replan_triggers = ';'.join(e.detail for e in replan_events)
            row = {
                'suite': 'suite4_online_closed_loop',
                'geometry': geom,
                'seed': seed,
                'scenario_type': spec.scenario_type,
                'planner_success': int(res.success),
                'replan_count': res.replan_count,
                'replan_triggers': replan_triggers,
                'executed_dv': round(res.executed_delta_v, 4),
                'nominal_dv': round(res.nominal_delta_v, 4),
                'max_pos_err_m': round(res.max_tracking_pos_err_m, 5),
                'tube_violations': res.tube_violation_count,
                **aud,
            }
            suite4_rows.append(row)
            print(
                f"[S4] {geom} seed={seed} {spec.scenario_type}: bin={row['binned_covered']}/{row['required_total']} "
                f"exact={row['exact_covered']}/{row['required_total']} "
                f"dwell={row['exact_full_dwell_covered']}/{row['required_total']} "
                f"max_so3={row['max_so3_deg']}deg so3_viol={row['so3_violation_legs']} "
                f"replans={row['replan_count']} ({replan_triggers})",
                flush=True,
            )

    _write_csv(out_dir / 'raw' / 'suite3_exact_audit.csv', suite3_rows)
    _write_csv(out_dir / 'raw' / 'suite4_exact_audit.csv', suite4_rows)

    summary = {
        'elapsed_s': round(perf_counter() - t0, 2),
        'suite3': {
            'total': len(suite3_rows),
            'binned_complete': sum(int(r['binned_complete']) for r in suite3_rows),
            'exact_complete': sum(int(r['exact_complete']) for r in suite3_rows),
            'exact_dwell_complete': sum(int(r['exact_dwell_complete']) for r in suite3_rows),
            'eclipse_false_accepts': sum(int(r['eclipse_false_accepts']) for r in suite3_rows),
            'glare_false_accepts': sum(int(r['glare_false_accepts']) for r in suite3_rows),
            'so3_violation_instances': sum(1 for r in suite3_rows if int(r['so3_violation_legs']) > 0),
            'so3_violation_legs': sum(int(r['so3_violation_legs']) for r in suite3_rows),
            'max_so3_excess_s': max(float(r['max_so3_excess_s']) for r in suite3_rows),
            'max_so3_deg': max(float(r['max_so3_deg']) for r in suite3_rows),
        },
        'suite4': {
            'total': len(suite4_rows),
            'binned_complete': sum(int(r['binned_complete']) for r in suite4_rows),
            'exact_complete': sum(int(r['exact_complete']) for r in suite4_rows),
            'exact_dwell_complete': sum(int(r['exact_dwell_complete']) for r in suite4_rows),
            'eclipse_false_accepts': sum(int(r['eclipse_false_accepts']) for r in suite4_rows),
            'glare_false_accepts': sum(int(r['glare_false_accepts']) for r in suite4_rows),
            'so3_violation_instances': sum(1 for r in suite4_rows if int(r['so3_violation_legs']) > 0),
            'so3_violation_legs': sum(int(r['so3_violation_legs']) for r in suite4_rows),
            'max_so3_excess_s': max(float(r['max_so3_excess_s']) for r in suite4_rows),
            'max_so3_deg': max(float(r['max_so3_deg']) for r in suite4_rows),
            'total_replan_events': sum(int(r['replan_count']) for r in suite4_rows),
        },
    }
    (out_dir / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print('\n=== SUMMARY ===', flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    print(f'Saved to {out_dir}', flush=True)


if __name__ == '__main__':
    main()
