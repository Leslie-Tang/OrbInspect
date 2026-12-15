"""Phase 2 AST Benchmark Runner: Factorized Ablation, Physics Ablation, & Scaled SOTA Study.

Saves reproducible CSV, JSON, and Markdown summaries under:
    data/results/<timestamp>_ast_phase2/
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from datetime import datetime
import json
import math
from pathlib import Path
import statistics
import sys
from time import perf_counter

# Ensure workspace ROS packages are importable when invoked standalone.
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
    build_inspection_scenario,
    build_modular_satellite_mesh,
    load_iss_mesh,
)
from orbinspect_guidance.lb_vr_adp import (
    LbVrAdpConfig,
    LbVrAdpPlanner,
)
from orbinspect_guidance.sota_baselines import (
    solve_alns_set_tsp,
    solve_online_nbv,
    solve_shielded_mcts,
    solve_time_varying_milp,
)


def _mean_finite(vals: list[float]) -> float | None:
    fin = [v for v in vals if math.isfinite(v)]
    return statistics.mean(fin) if fin else None


def _median_finite(vals: list[float]) -> float | None:
    fin = [v for v in vals if math.isfinite(v)]
    return statistics.median(fin) if fin else None


def run_factorized_ablation(
    scenarios: list[tuple[str, int, BuiltInspectionScenario]],
) -> list[dict[str, object]]:
    """Run 2x2x2 causal attribution ablation on identical frozen scenarios."""
    variants: tuple[tuple[str, LbVrAdpConfig], ...] = (
        ('greedy_d0', LbVrAdpConfig(lookahead_depth=0, enable_multi_base=False, enable_fortification=False, enable_lb_pruning=False)),
        ('multi_base_d0', LbVrAdpConfig(lookahead_depth=0, enable_multi_base=True, enable_fortification=False, enable_lb_pruning=False)),
        ('std_rollout_d1', LbVrAdpConfig(lookahead_depth=1, enable_multi_base=False, enable_fortification=False, enable_lb_pruning=False)),
        ('fort_rollout_d2_exh', LbVrAdpConfig(lookahead_depth=2, enable_multi_base=True, enable_fortification=True, enable_lb_pruning=False)),
        ('fort_rollout_d2_lb', LbVrAdpConfig(lookahead_depth=2, enable_multi_base=True, enable_fortification=True, enable_lb_pruning=True)),
        ('lb_vr_adp_anytime', LbVrAdpConfig(mode='anytime_best_first', compute_budget_s=0.25, max_anytime_depth=12)),
    )
    rows: list[dict[str, object]] = []
    for geom, seed, sc in scenarios:
        for vname, cfg in variants:
            plan = LbVrAdpPlanner(cfg).solve(sc.problem)
            rows.append({
                'suite': 'factorized_ablation',
                'geometry': geom,
                'seed': seed,
                'num_nodes': sc.problem.num_nodes,
                'num_required': sc.problem.required_mask.bit_count(),
                'method': vname,
                'success': int(plan.success),
                'total_cost': plan.total_cost if plan.success else None,
                'total_delta_v': plan.total_delta_v if plan.success else None,
                'total_time_s': plan.total_time_s if plan.success else None,
                'num_hops': len(plan.arcs),
                'nodes_expanded': plan.total_nodes_expanded,
                'nodes_pruned': plan.total_nodes_pruned,
                'base_rollouts': plan.total_base_rollouts,
                'root_gap': plan.root_certified_gap,
                'elapsed_s': plan.total_elapsed_s,
            })
    return rows


def run_physics_ablation(
    iss_mesh,
    sat_mesh,
    seeds: tuple[int, ...],
) -> list[dict[str, object]]:
    """Quantify impact of variable-TOF, passive-abort safety, and time-varying illumination."""
    modes = (
        ('fixed_90s_active_only', (90.0,), False, False),
        ('multi_tof_active_only', (90.0, 180.0, 300.0, 450.0), False, False),
        ('multi_tof_passive_safe', (90.0, 180.0, 300.0, 450.0), True, False),
        ('multi_tof_passive_illum', (90.0, 180.0, 300.0, 450.0), True, True),
    )
    planner = LbVrAdpPlanner(
        LbVrAdpConfig(mode='anytime_best_first', compute_budget_s=0.25, max_anytime_depth=14)
    )
    rows: list[dict[str, object]] = []
    for geom_name, mesh in (('modular_satellite', sat_mesh), ('iss', iss_mesh)):
        standoff = (18.0, 34.0) if geom_name == 'modular_satellite' else (28.0, 46.0)
        init_st = (0.0, -40.0, 10.0, 0.0, 0.0, 0.0) if geom_name == 'modular_satellite' else (0.0, -58.0, 18.0, 0.0, 0.0, 0.0)
        sun_phase = 0.45 if geom_name == 'modular_satellite' else 1.35
        beta_rad = math.radians(25.0) if geom_name == 'modular_satellite' else math.radians(30.0)
        k_deg = 18 if geom_name == 'modular_satellite' else 24
        n_cand = 33 if geom_name == 'modular_satellite' else 36
        vpr = 3 if geom_name == 'modular_satellite' else 4
        for seed in seeds:
            for pname, tofs, passive, illum in modes:
                cfg = ScenarioConfig(
                    geometry_name=geom_name,
                    num_required=9,
                    num_candidates=n_cand,
                    views_per_required=vpr,
                    neighbor_degree=k_deg,
                    tof_modes_s=tofs,
                    enable_passive_safety=passive,
                    passive_drift_horizon_s=600.0,
                    enable_time_varying_illumination=illum,
                    initial_sun_phase_rad=sun_phase,
                    beta_angle_rad=beta_rad,
                    standoff_min_m=standoff[0],
                    standoff_max_m=standoff[1],
                    initial_state=init_st,
                    max_hops=18,
                    max_delta_v=90.0,
                    max_time_s=4200.0,
                    seed=seed,
                )
                sc = build_inspection_scenario(mesh, cfg)
                plan = planner.solve(sc.problem)
                rows.append({
                    'suite': 'physics_ablation',
                    'geometry': geom_name,
                    'seed': seed,
                    'physics_mode': pname,
                    'total_audited_arcs': sc.total_audited_arcs,
                    'feasible_arcs': sc.feasible_arcs,
                    'passive_rejected_arcs': sc.passive_rejected_arcs,
                    'tube_rejected_arcs': sc.tube_rejected_arcs,
                    'required_count': sc.problem.required_mask.bit_count(),
                    'success': int(plan.success),
                    'total_cost': plan.total_cost if plan.success else None,
                    'total_delta_v': plan.total_delta_v if plan.success else None,
                    'total_time_s': plan.total_time_s if plan.success else None,
                    'num_hops': len(plan.arcs),
                    'root_gap': plan.root_certified_gap,
                    'elapsed_s': plan.total_elapsed_s,
                    'build_elapsed_s': sc.build_elapsed_s,
                })
    return rows


def run_scaled_sota_benchmark(
    iss_mesh,
    sat_mesh,
    *,
    milp_limit_s: float = 10.0,
    alns_limit_s: float = 1.5,
    step_budget_s: float = 0.20,
) -> list[dict[str, object]]:
    """Compare LB-VR-ADP against NBV, MCTS, ALNS, and HiGHS MILP across scales & geometries."""
    specs = (
        ('modular_satellite', sat_mesh, 33, 9, 18, (101, 102, 103, 104, 105)),
        ('modular_satellite', sat_mesh, 60, 14, 18, (201, 203, 204, 205, 206)),
        ('modular_satellite', sat_mesh, 100, 18, 18, (301, 302, 303, 304, 305)),
        ('iss', iss_mesh, 36, 9, 24, (401, 402, 403, 404, 405)),
        ('iss', iss_mesh, 60, 12, 24, (501, 502, 503, 504, 505)),
    )
    lb_planner = LbVrAdpPlanner(
        LbVrAdpConfig(mode='anytime_best_first', compute_budget_s=step_budget_s, max_anytime_depth=16)
    )

    rows: list[dict[str, object]] = []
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
            prob = sc.problem
            print(
                f'[SOTA] {geom_name} M={prob.num_nodes} K={prob.required_mask.bit_count()} '
                f'seed={seed} arcs={sc.feasible_arcs}/{sc.total_audited_arcs} (built in {sc.build_elapsed_s:.1f}s)',
                flush=True,
            )

            # 1. Online NBV
            res_nbv = solve_online_nbv(prob)
            # 2. Shielded MCTS
            res_mcts = solve_shielded_mcts(prob, compute_budget_per_step_s=step_budget_s, seed=seed)
            # 3. ALNS
            res_alns = solve_alns_set_tsp(prob, time_limit_s=alns_limit_s, seed=seed)
            # 4. Time-Varying MILP
            res_milp = solve_time_varying_milp(prob, time_limit_s=milp_limit_s)
            # 5. LB-VR-ADP (Ours)
            res_lb = lb_planner.solve(prob)

            entries = (
                ('online_nbv', res_nbv.success, res_nbv.total_cost, res_nbv.total_delta_v, res_nbv.total_time_s, len(res_nbv.arcs), res_nbv.elapsed_s, False, None),
                ('shielded_mcts', res_mcts.success, res_mcts.total_cost, res_mcts.total_delta_v, res_mcts.total_time_s, len(res_mcts.arcs), res_mcts.elapsed_s, False, None),
                ('alns_set_tsp', res_alns.success, res_alns.total_cost, res_alns.total_delta_v, res_alns.total_time_s, len(res_alns.arcs), res_alns.elapsed_s, False, None),
                ('milp_highs', res_milp.success, res_milp.total_cost, res_milp.total_delta_v, res_milp.total_time_s, len(res_milp.arcs), res_milp.elapsed_s, res_milp.proven_optimal, res_milp.lower_bound),
                ('lb_vr_adp', res_lb.success, res_lb.total_cost, res_lb.total_delta_v, res_lb.total_time_s, len(res_lb.arcs), res_lb.total_elapsed_s, (res_lb.root_certified_gap == 0.0), res_lb.root_lower_bound),
            )
            for mname, ok, cost, dv, t_tot, hops, elap, opt, lb in entries:
                gap_val = (
                    (cost - lb) / lb
                    if (ok and cost is not None and lb is not None and math.isfinite(lb) and lb > 0.0)
                    else None
                )
                rows.append({
                    'suite': 'scaled_sota',
                    'geometry': geom_name,
                    'scale_label': f'{geom_name}_M{m_nodes}_K{k_req}',
                    'seed': seed,
                    'num_nodes': prob.num_nodes,
                    'num_required': prob.required_mask.bit_count(),
                    'feasible_arcs': sc.feasible_arcs,
                    'method': mname,
                    'success': int(ok),
                    'total_cost': cost if ok else None,
                    'total_delta_v': dv if ok else None,
                    'total_time_s': t_tot if ok else None,
                    'num_hops': hops,
                    'elapsed_s': elap,
                    'proven_optimal': int(opt),
                    'lower_bound': lb if (lb is not None and math.isfinite(lb)) else None,
                    'root_gap': gap_val,
                })
    return rows


def run_anytime_gap_study(sat_mesh) -> list[dict[str, object]]:
    """Verify Theorem 3 monotonic anytime gap tightening and exact finite-graph convergence."""
    budgets = (0.01, 0.02, 0.05, 0.10, 0.25, 0.50, 1.0, 2.0, 5.0)
    tiers = (
        ('M12_K5', 12, 5, 8, (601, 602, 603)),
        ('M18_K6', 18, 6, 10, (611, 612, 613)),
        ('M33_K9', 33, 9, 14, (101, 102, 103)),
    )
    rows: list[dict[str, object]] = []
    for tier_label, m_nodes, k_req, k_deg, seeds in tiers:
        for seed in seeds:
            sc = build_inspection_scenario(
                sat_mesh,
                ScenarioConfig(
                    geometry_name='modular_satellite',
                    num_required=k_req,
                    num_candidates=m_nodes,
                    views_per_required=max(2, m_nodes // max(1, k_req)),
                    neighbor_degree=k_deg,
                    tof_modes_s=(90.0, 240.0, 420.0),
                    enable_passive_safety=True,
                    enable_time_varying_illumination=True,
                    initial_sun_phase_rad=0.45,
                    standoff_min_m=18.0,
                    standoff_max_m=34.0,
                    initial_state=(0.0, -40.0, 10.0, 0.0, 0.0, 0.0),
                    max_hops=max(10, k_req + 4),
                    max_delta_v=80.0,
                    max_time_s=3600.0,
                    seed=seed,
                ),
            )
            prob = sc.problem
            s0 = prob.initial_state()
            for tau_b in budgets:
                planner = LbVrAdpPlanner(
                    LbVrAdpConfig(
                        mode='anytime_best_first',
                        compute_budget_s=tau_b,
                        max_anytime_depth=16,
                        max_anytime_expansions=500000,
                    )
                )
                t0 = perf_counter()
                _arc, _tail, u_val, lb_val, n_exp, n_pruned, _n_roll = planner.select_action(prob, s0)
                elap = perf_counter() - t0
                finite_u = math.isfinite(u_val)
                finite_lb = math.isfinite(lb_val) and lb_val > 0.0
                gap = (u_val - lb_val) / lb_val if (finite_u and finite_lb) else None
                proven = int(finite_u and finite_lb and (u_val - lb_val) <= 1.0e-6)
                rows.append({
                    'suite': 'anytime_gap_study',
                    'tier': tier_label,
                    'seed': seed,
                    'num_nodes': prob.num_nodes,
                    'num_required': prob.required_mask.bit_count(),
                    'budget_s': tau_b,
                    'upper_bound_U': u_val if finite_u else None,
                    'lower_bound_L': lb_val if finite_lb else None,
                    'eps_gap': gap,
                    'proven_optimal': proven,
                    'nodes_expanded': n_exp,
                    'nodes_pruned': n_pruned,
                    'elapsed_s': elap,
                })
    return rows


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = list(rows[0].keys())
    with path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def _summarize_group(rows: list[dict[str, object]], group_key: str) -> dict[str, dict[str, object]]:
    groups: dict[str, list[dict[str, object]]] = {}
    for r in rows:
        groups.setdefault(str(r[group_key]), []).append(r)
    out: dict[str, dict[str, object]] = {}
    for k, items in groups.items():
        n = len(items)
        succ = sum(int(i['success']) for i in items)
        costs = [float(i['total_cost']) for i in items if i['total_cost'] is not None]
        dvs = [float(i['total_delta_v']) for i in items if i['total_delta_v'] is not None]
        times = [float(i['elapsed_s']) for i in items if i['elapsed_s'] is not None]
        entry: dict[str, object] = {
            'n': n,
            'success_count': succ,
            'success_rate': succ / n if n else 0.0,
            'mean_cost': _mean_finite(costs),
            'mean_dv': _mean_finite(dvs),
            'median_runtime_s': _median_finite(times),
            'mean_runtime_s': _mean_finite(times),
        }
        if 'nodes_expanded' in items[0]:
            entry['mean_expanded'] = statistics.mean(int(i['nodes_expanded']) for i in items)
            entry['mean_pruned'] = statistics.mean(int(i['nodes_pruned']) for i in items)
        if 'proven_optimal' in items[0]:
            entry['proven_optimal_count'] = sum(int(i['proven_optimal']) for i in items)
        if 'root_gap' in items[0]:
            gaps = [
                float(i['root_gap'])
                for i in items
                if i['root_gap'] is not None and math.isfinite(float(i['root_gap']))
            ]
            entry['mean_root_gap'] = _mean_finite(gaps)
            entry['min_root_gap'] = min(gaps) if gaps else None
            entry['max_root_gap'] = max(gaps) if gaps else None
        if 'passive_rejected_arcs' in items[0]:
            entry['mean_feasible_arcs'] = statistics.mean(int(i['feasible_arcs']) for i in items)
            entry['mean_passive_rejected'] = statistics.mean(int(i['passive_rejected_arcs']) for i in items)
        out[k] = entry
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description='Run AST Phase 2 Benchmarks.')
    parser.add_argument('--milp-limit', type=float, default=10.0)
    parser.add_argument('--alns-limit', type=float, default=1.5)
    parser.add_argument('--step-budget', type=float, default=0.20)
    parser.add_argument('--reuse-non-sota', type=Path, default=None)
    args = parser.parse_args()

    t_all = perf_counter()
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    out_dir = ROOT / 'data' / 'results' / f'{timestamp}_ast_phase2'
    (out_dir / 'raw').mkdir(parents=True, exist_ok=True)

    print('Loading modular satellite mesh and full NASA ISS GLB mesh...', flush=True)
    sat_mesh = build_modular_satellite_mesh()
    iss_mesh = load_iss_mesh(ROOT / DEFAULT_ISS_GLB_PATH)
    print(f'Loaded satellite ({len(sat_mesh.triangles)} tris) & ISS ({len(iss_mesh.triangles)} tris).', flush=True)

    def _load_existing_csv(path: Path) -> list[dict[str, object]]:
        out: list[dict[str, object]] = []
        with path.open('r', encoding='utf-8') as f:
            for row in csv.DictReader(f):
                parsed: dict[str, object] = {}
                for k, v in row.items():
                    if v in ('', 'None'):
                        parsed[k] = None
                    else:
                        try:
                            parsed[k] = int(v)
                        except ValueError:
                            try:
                                parsed[k] = float(v)
                            except ValueError:
                                parsed[k] = v
                out.append(parsed)
        return out

    if args.reuse_non_sota is not None:
        src_raw = args.reuse_non_sota / 'raw'
        print(f'Reusing frozen Suites 1, 2, 3b from {src_raw}...', flush=True)
        ablation_rows = _load_existing_csv(src_raw / 'factorized_ablation.csv')
        physics_rows = _load_existing_csv(src_raw / 'physics_ablation.csv')
        gap_rows = _load_existing_csv(src_raw / 'anytime_gap_convergence.csv')
        _write_csv(out_dir / 'raw' / 'factorized_ablation.csv', ablation_rows)
        _write_csv(out_dir / 'raw' / 'physics_ablation.csv', physics_rows)
        _write_csv(out_dir / 'raw' / 'anytime_gap_convergence.csv', gap_rows)
    else:
        # Build shared scenarios for Suite 1 (Factorized Ablation).
        ablation_scenarios: list[tuple[str, int, BuiltInspectionScenario]] = []
        for seed in (101, 102, 103, 104, 105):
            sc = build_inspection_scenario(
                sat_mesh,
                ScenarioConfig(
                    geometry_name='modular_satellite',
                    num_required=9,
                    num_candidates=33,
                    views_per_required=3,
                    neighbor_degree=14,
                    tof_modes_s=(90.0, 240.0, 420.0),
                    enable_passive_safety=True,
                    enable_time_varying_illumination=True,
                    initial_sun_phase_rad=0.45,
                    standoff_min_m=18.0,
                    standoff_max_m=34.0,
                    initial_state=(0.0, -40.0, 10.0, 0.0, 0.0, 0.0),
                    max_hops=18,
                    max_delta_v=80.0,
                    max_time_s=4000.0,
                    seed=seed,
                ),
            )
            ablation_scenarios.append(('modular_satellite', seed, sc))
        for seed in (401, 404, 405):
            sc = build_inspection_scenario(
                iss_mesh,
                ScenarioConfig(
                    geometry_name='iss',
                    num_required=9,
                    num_candidates=36,
                    views_per_required=4,
                    neighbor_degree=18,
                    tof_modes_s=(90.0, 240.0, 420.0),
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
            ablation_scenarios.append(('iss', seed, sc))

        print('Running Suite 1: Factorized Causal Ablation...', flush=True)
        ablation_rows = run_factorized_ablation(ablation_scenarios)
        _write_csv(out_dir / 'raw' / 'factorized_ablation.csv', ablation_rows)

        print('Running Suite 2: Astrodynamics Physics Ablation...', flush=True)
        physics_rows = run_physics_ablation(iss_mesh, sat_mesh, seeds=(101, 102, 103))
        _write_csv(out_dir / 'raw' / 'physics_ablation.csv', physics_rows)

    print('Running Suite 3: Multi-Scale & Cross-Geometry SOTA Benchmark (25 scenarios, 5 seeds/scale)...', flush=True)
    sota_rows = run_scaled_sota_benchmark(
        iss_mesh,
        sat_mesh,
        milp_limit_s=args.milp_limit,
        alns_limit_s=args.alns_limit,
        step_budget_s=args.step_budget,
    )
    _write_csv(out_dir / 'raw' / 'scaled_sota.csv', sota_rows)

    if args.reuse_non_sota is None:
        print('Running Suite 3b: Theorem 3 Anytime Gap Convergence Study...', flush=True)
        gap_rows = run_anytime_gap_study(sat_mesh)
        _write_csv(out_dir / 'raw' / 'anytime_gap_convergence.csv', gap_rows)

    # Summarize anytime gap convergence per (tier, budget_s).
    gap_summary: dict[str, dict[str, dict[str, object]]] = {}
    for tier in sorted({str(r['tier']) for r in gap_rows}):
        gap_summary[tier] = {}
        for b in sorted({float(r['budget_s']) for r in gap_rows if r['tier'] == tier}):
            sub = [r for r in gap_rows if r['tier'] == tier and float(r['budget_s']) == b]
            us = [float(r['upper_bound_U']) for r in sub if r['upper_bound_U'] is not None]
            ls = [float(r['lower_bound_L']) for r in sub if r['lower_bound_L'] is not None]
            gs = [float(r['eps_gap']) for r in sub if r['eps_gap'] is not None]
            gap_summary[tier][f'{b:.2f}'] = {
                'n': len(sub),
                'mean_U': _mean_finite(us),
                'mean_L': _mean_finite(ls),
                'mean_gap': _mean_finite(gs),
                'proven_optimal_count': sum(int(r['proven_optimal']) for r in sub),
            }

    # Summarize per suite & scale.
    summary = {
        'timestamp': timestamp,
        'total_elapsed_s': perf_counter() - t_all,
        'factorized_ablation': _summarize_group(ablation_rows, 'method'),
        'physics_ablation': _summarize_group(physics_rows, 'physics_mode'),
        'scaled_sota_overall': _summarize_group(sota_rows, 'method'),
        'scaled_sota_by_scale': {
            scale: _summarize_group(
                [r for r in sota_rows if r['scale_label'] == scale], 'method'
            )
            for scale in sorted({str(r['scale_label']) for r in sota_rows})
        },
        'anytime_gap_study': gap_summary,
    }
    (out_dir / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')

    # Write human-readable summary.md
    lines = [
        f'# AST Phase 2 Benchmark Summary ({timestamp})',
        '',
        f'Total elapsed: {summary["total_elapsed_s"]:.1f} s',
        '',
        '## Suite 1: Factorized Causal Ablation (8 scenarios: 5 Satellite + 3 ISS, 3-TOF, Passive-Safe + Illumination)',
        '',
        '| Method | Success | Mean Cost $J$ | Mean $\\Delta v$ (m/s) | Median Time (s) | Mean Expanded | Mean Pruned | Mean Gap $\\varepsilon_{\\mathrm{gap}}$ |',
        '| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |',
    ]
    for m, s in summary['factorized_ablation'].items():
        c_str = f'{s["mean_cost"]:.2f}' if s['mean_cost'] is not None else '--'
        dv_str = f'{s["mean_dv"]:.2f}' if s['mean_dv'] is not None else '--'
        g_str = f'{s["mean_root_gap"]:.2f}' if s.get('mean_root_gap') is not None else '--'
        lines.append(
            f'| `{m}` | {s["success_count"]}/{s["n"]} | {c_str} | {dv_str} | {s["median_runtime_s"]:.3f} | {s["mean_expanded"]:.0f} | {s["mean_pruned"]:.0f} | {g_str} |'
        )

    lines += [
        '',
        '## Suite 2: Astrodynamics Physics Ablation (6 scenarios: 3 Satellite + 3 ISS, M=33, K=9)',
        '',
        '| Physics Mode | Success | Mean Cost $J$ | Mean $\\Delta v$ (m/s) | Mean Feasible Arcs | Mean Passive Rejected |',
        '| :--- | :---: | :---: | :---: | :---: | :---: |',
    ]
    for m, s in summary['physics_ablation'].items():
        c_str = f'{s["mean_cost"]:.2f}' if s['mean_cost'] is not None else '--'
        dv_str = f'{s["mean_dv"]:.2f}' if s['mean_dv'] is not None else '--'
        lines.append(
            f'| `{m}` | {s["success_count"]}/{s["n"]} | {c_str} | {dv_str} | {s["mean_feasible_arcs"]:.0f} | {s["mean_passive_rejected"]:.0f} |'
        )

    lines += [
        '',
        '## Suite 3: Multi-Scale & Cross-Geometry SOTA Benchmark',
        '',
    ]
    for scale, mdict in summary['scaled_sota_by_scale'].items():
        lines += [
            f'### {scale}',
            '',
            '| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\\Delta v$ (m/s) | Median Time (s) |',
            '| :--- | :---: | :---: | :---: | :---: | :---: |',
        ]
        for m, s in mdict.items():
            c_str = f'{s["mean_cost"]:.2f}' if s['mean_cost'] is not None else '--'
            dv_str = f'{s["mean_dv"]:.2f}' if s['mean_dv'] is not None else '--'
            lines.append(
                f'| `{m}` | {s["success_count"]}/{s["n"]} | {s["proven_optimal_count"]}/{s["n"]} | {c_str} | {dv_str} | {s["median_runtime_s"]:.3f} |'
            )
        lines.append('')

    lines += [
        '## Suite 3b: Theorem 3 Anytime Suboptimality Gap Convergence',
        '',
        '| Tier | Budget (s) | Mean $U$ | Mean $L_{\\mathrm{root}}$ | Mean $\\varepsilon_{\\mathrm{gap}}$ | Proven Opt |',
        '| :--- | :---: | :---: | :---: | :---: | :---: |',
    ]
    for tier, bdict in gap_summary.items():
        for b_str, s in bdict.items():
            u_s = f'{s["mean_U"]:.2f}' if s['mean_U'] is not None else '--'
            l_s = f'{s["mean_L"]:.2f}' if s['mean_L'] is not None else '--'
            g_s = f'{s["mean_gap"]:.3f}' if s['mean_gap'] is not None else '--'
            lines.append(
                f'| `{tier}` | {b_str} | {u_s} | {l_s} | {g_s} | {s["proven_optimal_count"]}/{s["n"]} |'
            )

    (out_dir / 'summary.md').write_text('\n'.join(lines), encoding='utf-8')
    print(f'\nDONE! Saved results to: {out_dir}', flush=True)
    print('\n'.join(lines), flush=True)


if __name__ == '__main__':
    main()
