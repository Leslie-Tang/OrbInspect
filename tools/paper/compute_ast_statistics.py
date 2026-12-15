#!/usr/bin/env python3
"""Compute mean +/- SD and paired Wilcoxon signed-rank statistics for AST Suites 1-4."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import statistics

from scipy.stats import wilcoxon

ROOT = Path(__file__).resolve().parents[2]


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open('r', encoding='utf-8') as f:
        return list(csv.DictReader(f))


def _mean_sd(vals: list[float]) -> tuple[float | None, float | None]:
    fin = [v for v in vals if math.isfinite(v)]
    if not fin:
        return None, None
    mu = statistics.mean(fin)
    sd = statistics.stdev(fin) if len(fin) >= 2 else 0.0
    return mu, sd


def _paired_wilcoxon(a: list[float], b: list[float]) -> dict[str, object]:
    """Compare paired samples (a = LB-VR-ADP, b = baseline); tests whether a != b and a < b."""
    n = len(a)
    if n < 2:
        return {'n': n, 'mean_a': _mean_sd(a)[0], 'mean_b': _mean_sd(b)[0], 'p_two_sided': None, 'p_less': None}
    diffs = [x - y for x, y in zip(a, b)]
    if all(abs(d) <= 1.0e-12 for d in diffs):
        return {'n': n, 'mean_a': statistics.mean(a), 'mean_b': statistics.mean(b), 'p_two_sided': 1.0, 'p_less': 0.5}
    res_two = wilcoxon(a, b, alternative='two-sided', zero_method='wilcox')
    res_less = wilcoxon(a, b, alternative='less', zero_method='wilcox')
    return {
        'n': n,
        'mean_a': statistics.mean(a),
        'sd_a': statistics.stdev(a) if n >= 2 else 0.0,
        'mean_b': statistics.mean(b),
        'sd_b': statistics.stdev(b) if n >= 2 else 0.0,
        'p_two_sided': float(res_two.pvalue),
        'p_less': float(res_less.pvalue),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description='Compute mean +/- SD and Wilcoxon tests for AST paper.')
    parser.add_argument('--phase2-dir', type=Path, required=True)
    parser.add_argument('--phase3-dir', type=Path, required=True)
    parser.add_argument('--out-json', type=Path, default=None)
    args = parser.parse_args()

    s2_rows = _read_csv(args.phase2_dir / 'raw' / 'factorized_ablation.csv')
    s3_rows = _read_csv(args.phase2_dir / 'raw' / 'scaled_sota.csv')
    s4_rows = _read_csv(args.phase3_dir / 'raw' / 'online_monte_carlo.csv')

    report: dict[str, object] = {
        'phase2_dir': str(args.phase2_dir),
        'phase3_dir': str(args.phase3_dir),
        'suite2_by_method': {},
        'suite3_by_scale': {},
        'suite3_overall_by_method': {},
        'suite3_paired_wilcoxon': {},
        'suite4_by_method': {},
        'suite4_paired_wilcoxon': {},
    }

    # --- Suite 2 ---
    s2_methods = list(dict.fromkeys(r['method'] for r in s2_rows))
    for m in s2_methods:
        sub = [r for r in s2_rows if r['method'] == m]
        succ = [r for r in sub if int(r['success']) == 1]
        c_mu, c_sd = _mean_sd([float(r['total_cost']) for r in succ])
        dv_mu, dv_sd = _mean_sd([float(r['total_delta_v']) for r in succ])
        t_vals = [float(r['elapsed_s']) for r in sub]
        report['suite2_by_method'][m] = {  # type: ignore[index]
            'succ': len(succ), 'n': len(sub),
            'cost_mean': c_mu, 'cost_sd': c_sd,
            'dv_mean': dv_mu, 'dv_sd': dv_sd,
            'time_median': statistics.median(t_vals),
            'time_mean': statistics.mean(t_vals),
        }

    # --- Suite 3 ---
    scales = list(dict.fromkeys(r['scale_label'] for r in s3_rows))
    s3_methods = list(dict.fromkeys(r['method'] for r in s3_rows))
    for sc in scales:
        report['suite3_by_scale'][sc] = {}  # type: ignore[index]
        for m in s3_methods:
            sub = [r for r in s3_rows if r['scale_label'] == sc and r['method'] == m]
            succ = [r for r in sub if int(r['success']) == 1]
            c_mu, c_sd = _mean_sd([float(r['total_cost']) for r in succ])
            dv_mu, dv_sd = _mean_sd([float(r['total_delta_v']) for r in succ])
            t_vals = [float(r['elapsed_s']) for r in sub]
            gaps = [float(r['root_gap']) for r in succ if r.get('root_gap') not in (None, '', 'None')]
            g_mu, g_sd = _mean_sd(gaps)
            report['suite3_by_scale'][sc][m] = {  # type: ignore[index]
                'succ': len(succ), 'n': len(sub),
                'cost_mean': c_mu, 'cost_sd': c_sd,
                'dv_mean': dv_mu, 'dv_sd': dv_sd,
                'time_median': statistics.median(t_vals),
                'time_mean': statistics.mean(t_vals),
                'time_sd': statistics.stdev(t_vals) if len(t_vals) >= 2 else 0.0,
                'gap_mean': g_mu, 'gap_sd': g_sd,
            }

    for m in s3_methods:
        sub = [r for r in s3_rows if r['method'] == m]
        succ = [r for r in sub if int(r['success']) == 1]
        c_mu, c_sd = _mean_sd([float(r['total_cost']) for r in succ])
        dv_mu, dv_sd = _mean_sd([float(r['total_delta_v']) for r in succ])
        t_vals = [float(r['elapsed_s']) for r in sub]
        report['suite3_overall_by_method'][m] = {  # type: ignore[index]
            'succ': len(succ), 'n': len(sub),
            'cost_mean': c_mu, 'cost_sd': c_sd,
            'dv_mean': dv_mu, 'dv_sd': dv_sd,
            'time_median': statistics.median(t_vals),
        }

    # Suite 3 paired Wilcoxon: lb_vr_adp vs shielded_mcts, alns_set_tsp, online_nbv
    s3_idx = {(r['scale_label'], r['seed'], r['method']): r for r in s3_rows}
    s3_keys = sorted({(r['scale_label'], r['seed']) for r in s3_rows})
    for base in ('shielded_mcts', 'alns_set_tsp', 'online_nbv'):
        c_lb, c_b, dv_lb, dv_b, t_lb, t_b = [], [], [], [], [], []
        for sc, sd in s3_keys:
            rl = s3_idx[(sc, sd, 'lb_vr_adp')]
            rb = s3_idx[(sc, sd, base)]
            t_lb.append(float(rl['elapsed_s']))
            t_b.append(float(rb['elapsed_s']))
            if int(rl['success']) == 1 and int(rb['success']) == 1:
                c_lb.append(float(rl['total_cost']))
                c_b.append(float(rb['total_cost']))
                dv_lb.append(float(rl['total_delta_v']))
                dv_b.append(float(rb['total_delta_v']))
        report['suite3_paired_wilcoxon'][f'lb_vs_{base}'] = {  # type: ignore[index]
            'cost': _paired_wilcoxon(c_lb, c_b),
            'delta_v': _paired_wilcoxon(dv_lb, dv_b),
            'runtime': _paired_wilcoxon(t_lb, t_b),
        }

    # --- Suite 4 ---
    s4_methods = list(dict.fromkeys(r['method'] for r in s4_rows))
    for m in s4_methods:
        sub = [r for r in s4_rows if r['method'] == m]
        succ = [r for r in sub if int(r['success']) == 1]
        dv_mu, dv_sd = _mean_sd([float(r['executed_delta_v']) for r in succ])
        lats = [float(r['mean_replan_latency_s']) for r in sub if int(r['replan_count']) > 0]
        l_mu, l_sd = _mean_sd(lats)
        report['suite4_by_method'][m] = {  # type: ignore[index]
            'succ': len(succ), 'n': len(sub),
            'dv_mean': dv_mu, 'dv_sd': dv_sd,
            'lat_mean': l_mu, 'lat_sd': l_sd,
        }

    s4_idx = {(r['geometry'], r['seed'], r['scenario_type'], r['method']): r for r in s4_rows}
    s4_keys = sorted({(r['geometry'], r['seed'], r['scenario_type']) for r in s4_rows})
    for base in ('online_mcts', 'online_nbv'):
        dv_lb, dv_b, l_lb, l_b = [], [], [], []
        for g, sd, st in s4_keys:
            rl = s4_idx[(g, sd, st, 'lb_vr_adp_online')]
            rb = s4_idx[(g, sd, st, base)]
            if int(rl['replan_count']) > 0 and int(rb['replan_count']) > 0:
                l_lb.append(float(rl['mean_replan_latency_s']))
                l_b.append(float(rb['mean_replan_latency_s']))
            if int(rl['success']) == 1 and int(rb['success']) == 1:
                dv_lb.append(float(rl['executed_delta_v']))
                dv_b.append(float(rb['executed_delta_v']))
        report['suite4_paired_wilcoxon'][f'lb_vs_{base}'] = {  # type: ignore[index]
            'exec_dv': _paired_wilcoxon(dv_lb, dv_b),
            'replan_latency': _paired_wilcoxon(l_lb, l_b),
        }

    out_path = args.out_json or (args.phase2_dir / 'ast_statistics.json')
    out_path.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(f'Saved statistics to {out_path}\n')
    print('=== Suite 3 Overall & Paired Wilcoxon ===')
    for m, d in report['suite3_overall_by_method'].items():  # type: ignore[union-attr]
        print(f"  {m:15s}: {d['succ']}/{d['n']} | J={d['cost_mean']} +/- {d['cost_sd']} | dv={d['dv_mean']} +/- {d['dv_sd']} | med_t={d['time_median']:.3f}s")
    for k, d in report['suite3_paired_wilcoxon'].items():  # type: ignore[union-attr]
        c = d['cost']
        dv = d['delta_v']
        rt = d['runtime']
        print(f"  {k}: cost(n={c['n']}, {c['mean_a']:.2f} vs {c['mean_b']:.2f}, p2={c['p_two_sided']:.4g}) | dv(p2={dv['p_two_sided']:.4g}) | time(n={rt['n']}, p2={rt['p_two_sided']:.4g})")
    print('\n=== Suite 4 Overall & Paired Wilcoxon ===')
    for m, d in report['suite4_by_method'].items():  # type: ignore[union-attr]
        print(f"  {m:18s}: {d['succ']}/{d['n']} | dv={d['dv_mean']} +/- {d['dv_sd']} | lat={d['lat_mean']} +/- {d['lat_sd']}")
    for k, d in report['suite4_paired_wilcoxon'].items():  # type: ignore[union-attr]
        dv = d['exec_dv']
        lt = d['replan_latency']
        print(f"  {k}: exec_dv(n={dv['n']}, {dv['mean_a']:.2f} vs {dv['mean_b']:.2f}, p2={dv['p_two_sided']:.4g}) | lat(n={lt['n']}, {lt['mean_a']:.3f} vs {lt['mean_b']:.3f}, p2={lt['p_two_sided']:.4g})")


if __name__ == '__main__':
    main()
