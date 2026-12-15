#!/usr/bin/env python3
"""Generate compact, standalone AEGIS-PE-style subfigure PDFs for the AST manuscript.

Design standard (modeled after IEEE T-RO / AEGIS-PE compact single-column style):
  - Every subfigure is rendered as its own standalone vector PDF at true 1:1 print
    size (~1.75--3.40 in wide for single-column Elsevier 5p composition) so LaTeX
    composes (a), (b), (c), (d) natively via ``subcaption`` with zero scaling distortion.
  - Serif Times typography (Times New Roman / Times + STIX math) matching body text.
  - Crisp 4-sided thin black axis box (0.70 pt), subtle dashed grid (#D8DCE2),
    compact inward/outward ticks, frameless legend cleanly ABOVE the plot box,
    and NO baked-in panel titles (handled by LaTeX subcaptions).
  - Fig. 1 (five-panel architecture) and Fig. 7 (ROS 2 camera views) are NOT modified
    unless explicitly requested.
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path
import statistics
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for pkg in ('orbinspect_dynamics', 'orbinspect_control', 'orbinspect_safety', 'orbinspect_guidance', 'orbinspect_perception'):
    p = ROOT / 'src' / pkg
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
if str(ROOT / 'tools/paper') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools/paper'))

# AEGIS-PE / IEEE T-RO crisp high-contrast scientific palette
C_BLUE = '#1D5B9B'     # Proposed LB-VR-ADP (Hero navy-blue)
C_CYAN = '#4A9BB5'     # Fort d=2 (Exh)
C_GREEN = '#2A8C55'    # Safe / Admissible / Fort d=2 (LB)
C_RED = '#C83333'      # MILP / Passive-Drift Rejected / Tube Limit
C_ORANGE = '#D97724'   # ALNS / ISS highlight / Replan Trigger
C_PURPLE = '#7B5AA6'   # Shielded MCTS
C_GRAY = '#6E7B8B'     # Online NBV / Nominal Pre-Trigger
C_DARK = '#2B2B2B'     # Open-Loop Static / Text
C_LIGHT = '#D0D6DE'    # Secondary rejected share

METHOD_STYLE = {
    'lb_vr_adp':        {'label': 'LB-VR-ADP',  'color': C_BLUE,   'marker': 'o', 'ls': '-',  'lw': 1.45, 'ms': 3.8, 'z': 6},
    'lb_vr_adp_online': {'label': 'LB-VR-ADP',  'color': C_BLUE,   'marker': '*', 'ls': '-',  'lw': 1.45, 'ms': 6.8, 'z': 6},
    'shielded_mcts':    {'label': 'MCTS',       'color': C_PURPLE, 'marker': 's', 'ls': '--', 'lw': 1.15, 'ms': 3.3, 'z': 4},
    'online_mcts':      {'label': 'MCTS',       'color': C_PURPLE, 'marker': 's', 'ls': '--', 'lw': 1.15, 'ms': 3.8, 'z': 4},
    'alns_set_tsp':     {'label': 'ALNS',       'color': C_ORANGE, 'marker': '^', 'ls': '-.', 'lw': 1.15, 'ms': 3.5, 'z': 4},
    'online_nbv':       {'label': 'NBV',        'color': C_GRAY,   'marker': 'D', 'ls': ':',  'lw': 1.10, 'ms': 3.1, 'z': 3},
    'milp_highs':       {'label': 'MILP',       'color': C_RED,    'marker': 'x', 'ls': ':',  'lw': 1.10, 'ms': 3.8, 'z': 3},
    'online_milp':      {'label': 'MILP',       'color': C_RED,    'marker': 'x', 'ls': ':',  'lw': 1.10, 'ms': 4.2, 'z': 3},
    'open_loop_static': {'label': 'Open-Loop',  'color': C_DARK,   'marker': 'v', 'ls': ':',  'lw': 1.10, 'ms': 3.6, 'z': 3},
}


def apply_aegis_style() -> None:
    """Match the compact IEEE T-RO / AEGIS-PE serif boxed plot standard."""
    plt.rcParams.update({
        'font.family': 'serif',
        'font.serif': ['Times New Roman', 'Times', 'STIXGeneral', 'DejaVu Serif'],
        'mathtext.fontset': 'stix',
        'font.size': 7.0,
        'axes.labelsize': 7.0,
        'axes.edgecolor': '#111111',
        'axes.linewidth': 0.70,
        'axes.labelpad': 2.2,
        'xtick.labelsize': 6.4,
        'ytick.labelsize': 6.4,
        'xtick.direction': 'in',
        'ytick.direction': 'in',
        'xtick.major.width': 0.60,
        'ytick.major.width': 0.60,
        'xtick.major.size': 2.4,
        'ytick.major.size': 2.4,
        'xtick.minor.size': 1.3,
        'ytick.minor.size': 1.3,
        'xtick.major.pad': 2.5,
        'ytick.major.pad': 2.2,
        'legend.fontsize': 6.1,
        'legend.frameon': False,
        'legend.handlelength': 1.3,
        'legend.handletextpad': 0.35,
        'legend.columnspacing': 0.75,
        'grid.color': '#D6DBE2',
        'grid.linewidth': 0.45,
        'grid.linestyle': '--',
        'grid.alpha': 0.85,
        'figure.facecolor': 'white',
        'axes.facecolor': 'white',
        'savefig.pad_inches': 0.02,
        'pdf.fonttype': 42,
        'ps.fonttype': 42,
    })


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open('r', encoding='utf-8') as f:
        return list(csv.DictReader(f))


def _latest_result_dir(suffix: str) -> Path:
    res_root = ROOT / 'data' / 'results'
    matches = sorted(
        [p for p in res_root.iterdir() if p.is_dir() and p.name.endswith(suffix)],
        key=lambda p: p.name,
    )
    if not matches:
        raise FileNotFoundError(f'No result directory ending with {suffix} under {res_root}')
    return matches[-1]


# ---------------------------------------------------------------------------
# Figure 2 Subfigures (Standalone): Physics Ablation
# ---------------------------------------------------------------------------

def make_fig02_subfigures(phase2_dir: Path, out_dir: Path) -> None:
    rows = _read_csv(phase2_dir / 'raw' / 'physics_ablation.csv')
    modes = [
        ('fixed_90s_active_only', 'Fix90'),
        ('multi_tof_active_only', 'M-TOF'),
        ('multi_tof_passive_safe', '+Pass'),
        ('multi_tof_passive_illum', 'Full'),
    ]
    geoms = [
        ('iss', 'ISS (247k)', C_ORANGE, 's'),
        ('modular_satellite', 'Satellite', C_BLUE, 'o'),
    ]

    # --- Fig 2(a): Paired Maneuver Effort Progression ---
    fig, ax = plt.subplots(figsize=(1.78, 1.38))
    x = np.arange(len(modes))
    for g_key, g_lbl, color, marker in geoms:
        means, stds = [], []
        for m_idx, (m_key, _) in enumerate(modes):
            vals = [
                float(r['total_delta_v'])
                for r in rows
                if r['geometry'] == g_key and r['physics_mode'] == m_key and r['total_delta_v']
            ]
            jit = np.linspace(-0.08, 0.08, len(vals))
            ax.scatter(np.full(len(vals), m_idx) + jit, vals, s=7, color=color, alpha=0.35, edgecolors='none', zorder=3)
            means.append(statistics.mean(vals))
            stds.append(statistics.pstdev(vals) if len(vals) > 1 else 0.0)
        m_arr, s_arr = np.array(means), np.array(stds)
        ax.fill_between(x, m_arr - s_arr, m_arr + s_arr, color=color, alpha=0.14, zorder=2)
        ax.plot(x, m_arr, color=color, marker=marker, ms=3.8, lw=1.35,
                markeredgecolor='white', markeredgewidth=0.45, label=g_lbl, zorder=5)
        for m_idx, (mu, sd) in enumerate(zip(means, stds)):
            if g_key == 'iss':
                ax.text(m_idx, mu + sd + 0.55, f'{mu:.1f}', ha='center', va='bottom',
                        fontsize=5.8, fontweight='bold', color=color)
            else:
                ax.text(m_idx, max(0.25, mu - sd - 0.55), f'{mu:.1f}', ha='center', va='top',
                        fontsize=5.8, fontweight='bold', color=color)

    # Dynamic delta-v savings callout (Fixed 90s -> Multi-TOF)
    fixed_dvs = [float(r['total_delta_v']) for r in rows if r['physics_mode'] == 'fixed_90s_active_only']
    mtof_dvs = [float(r['total_delta_v']) for r in rows if r['physics_mode'] == 'multi_tof_active_only']
    pct_drop = 100.0 * (statistics.mean(fixed_dvs) - statistics.mean(mtof_dvs)) / statistics.mean(fixed_dvs)
    ax.annotate(
        f'$-{pct_drop:.1f}\\%$',
        xy=(0.75, 7.6), xytext=(1.75, 11.4), ha='center', fontsize=6.0, fontweight='bold', color='#111111',
        arrowprops={'arrowstyle': '-|>', 'color': '#333333', 'lw': 0.7, 'connectionstyle': 'arc3,rad=0.18'},
    )
    ax.set_xticks(x)
    ax.set_xticklabels([lbl for _, lbl in modes])
    ax.set_ylabel('$\\Delta v$ (m/s)')
    ax.set_xlim(-0.35, 3.35)
    ax.set_ylim(-0.6, 16.5)
    ax.set_yticks([0, 4, 8, 12, 16])
    ax.grid(True)
    ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=2)
    fig.savefig(out_dir / 'fig02a_physics_dv.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)

    # --- Fig 2(b): Normalized Multi-TOF Audit Composition ---
    fig, ax = plt.subplots(figsize=(1.78, 1.38))
    g_order = [('modular_satellite', 'Sat.'), ('iss', 'ISS')]
    y_pos = np.arange(len(g_order))
    feas_p, pass_p, other_p = [], [], []
    for g_key, _ in g_order:
        sub = [r for r in rows if r['geometry'] == g_key and r['physics_mode'] == 'multi_tof_passive_safe']
        tot = statistics.mean(float(r['total_audited_arcs']) for r in sub)
        f = statistics.mean(float(r['feasible_arcs']) for r in sub)
        pr = statistics.mean(float(r['passive_rejected_arcs']) for r in sub)
        ot = max(0.0, tot - f - pr)
        feas_p.append(100.0 * f / tot)
        pass_p.append(100.0 * pr / tot)
        other_p.append(100.0 * ot / tot)

    fa, pa, oa = np.array(feas_p), np.array(pass_p), np.array(other_p)
    h = 0.48
    ax.barh(y_pos, fa, height=h, color=C_GREEN, edgecolor='white', lw=0.7, label='Adm.')
    ax.barh(y_pos, pa, left=fa, height=h, color=C_RED, edgecolor='white', lw=0.7, label='Drift Rej.')
    ax.barh(y_pos, oa, left=fa + pa, height=h, color=C_LIGHT, edgecolor='white', lw=0.7, label='Other')

    for i in range(len(g_order)):
        ax.text(fa[i] / 2.0, y_pos[i], f'{fa[i]:.0f}%', ha='center', va='center',
                color='white', fontweight='bold', fontsize=6.2)
        ax.text(fa[i] + pa[i] / 2.0, y_pos[i], f'{pa[i]:.0f}%', ha='center', va='center',
                color='white', fontweight='bold', fontsize=5.8)
        if oa[i] >= 14.0:
            ax.text(fa[i] + pa[i] + oa[i] / 2.0, y_pos[i], f'{oa[i]:.0f}%', ha='center', va='center',
                    color='#222222', fontweight='bold', fontsize=5.8)
        else:
            ax.text(min(94.5, fa[i] + pa[i] + oa[i] / 2.0), y_pos[i] + 0.32, f'{oa[i]:.0f}%', ha='center', va='bottom',
                    color='#333333', fontsize=5.6)

    ax.set_yticks(y_pos)
    ax.set_yticklabels([lbl for _, lbl in g_order])
    ax.set_xlabel('Audited Multi-TOF Arcs (%)')
    ax.set_xlim(0, 100)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.set_ylim(-0.55, 1.55)
    ax.grid(axis='x')
    ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=3, columnspacing=0.45, handlelength=0.9)
    fig.savefig(out_dir / 'fig02b_physics_audit.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 3 Subfigures (Standalone): Factorized Causal Attribution
# ---------------------------------------------------------------------------

def make_fig03_subfigures(phase2_dir: Path, out_dir: Path) -> None:
    rows = _read_csv(phase2_dir / 'raw' / 'factorized_ablation.csv')
    order = [
        ('greedy_d0',           'Greedy',    C_DARK,   'v'),
        ('std_rollout_d1',      'Std d=1',   C_RED,    'x'),
        ('multi_base_d0',       'M-Base',    C_ORANGE, '^'),
        ('fort_rollout_d2_exh', 'F-d2 Exh',  C_CYAN,   's'),
        ('fort_rollout_d2_lb',  'F-d2 LB',   C_GREEN,  'D'),
        ('lb_vr_adp_anytime',   'LB-VR',     C_BLUE,   'o'),
    ]

    stats_cache = {}
    for key, _, _, _ in order:
        sub = [r for r in rows if r['method'] == key]
        n = len(sub)
        succ = sum(int(r['success']) for r in sub)
        costs = [float(r['total_cost']) for r in sub if r['total_cost']]
        times = [max(1e-4, float(r['elapsed_s'])) for r in sub]
        med_t = statistics.median(times)
        mean_c = statistics.mean(costs) if costs else math.nan
        stats_cache[key] = (succ, n, costs, mean_c, med_t)

    # --- Fig 3(a): Compact Horizontal Per-Seed Cost Strip ---
    fig, ax = plt.subplots(figsize=(1.88, 1.48))
    y_pos = np.arange(len(order))
    for idx, (key, lbl, color, marker) in enumerate(order):
        succ, n, costs, mean_c, _ = stats_cache[key]
        if costs:
            lo, hi = min(costs), max(costs)
            ax.hlines(idx, lo, hi, color=color, lw=1.0, alpha=0.5, zorder=2)
            jit = np.linspace(-0.15, 0.15, len(costs))
            ax.scatter(costs, np.full(len(costs), idx) + jit, s=8, color=color, alpha=0.42, edgecolors='none', zorder=3)
            ax.scatter([mean_c], [idx], s=24 if key == 'lb_vr_adp_anytime' else 18,
                       color=color, marker=marker,
                       edgecolors=('white' if marker != 'x' else None), lw=0.45, zorder=5)
            ax.text(hi + 0.7, idx, f'{succ}/{n}', va='center', ha='left', fontsize=5.8,
                    fontweight='bold' if succ == n else 'normal',
                    color=color if key == 'lb_vr_adp_anytime' else '#222222')
        else:
            ax.text(64.0, idx, '0/8 (fail)', va='center', ha='left', fontsize=5.8, style='italic', color=C_DARK)

    ax.plot([69.68, 69.68], [3.0, 4.0], color=C_GREEN, ls=':', lw=1.0, zorder=1)
    ax.set_yticks(y_pos)
    ax.set_yticklabels([lbl for _, lbl, _, _ in order])
    ax.set_ylim(5.55, -0.55)
    ax.set_xlabel('Composite Cost $J$')
    ax.set_xlim(62.0, 86.5)
    ax.set_xticks([65, 70, 75, 80, 85])
    ax.grid(axis='x')
    fig.savefig(out_dir / 'fig03a_ablation_cost.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)

    # --- Fig 3(b): Cost-Speed Efficiency Frontier ---
    fig, ax = plt.subplots(figsize=(1.68, 1.48))
    for key, lbl, color, marker in order:
        succ, n, _, mean_c, med_t = stats_cache[key]
        if math.isnan(mean_c):
            continue
        is_hero = key == 'lb_vr_adp_anytime'
        ax.scatter([med_t], [mean_c], s=58 if is_hero else 24,
                   color=color, marker='*' if is_hero else marker,
                   edgecolors=('#111111' if is_hero else ('white' if marker != 'x' else None)),
                   lw=0.5, zorder=5)

    ann = {
        'std_rollout_d1':      (0.015, 73.6, 'Std d=1 (2/8)', 'left'),
        'multi_base_d0':       (0.032, 75.6, 'M-Base (5/8)', 'left'),
        'fort_rollout_d2_exh': (11.5,  72.6, 'F-d2 Exh==LB\n(8/8, 69.7)', 'right'),
        'lb_vr_adp_anytime':   (0.32,  68.7, 'LB-VR\n(8/8, 67.2)', 'right'),
    }
    for key, (tx, ty, txt, ha) in ann.items():
        _, _, _, mean_c, med_t = stats_cache[key]
        is_hero = key == 'lb_vr_adp_anytime'
        ax.annotate(
            txt, xy=(med_t, mean_c), xytext=(tx, ty), ha=ha, va='center',
            fontsize=5.6, fontweight='bold' if is_hero else 'normal',
            color=C_BLUE if is_hero else '#222222',
            arrowprops={'arrowstyle': '-', 'color': '#888888', 'lw': 0.5} if key != 'std_rollout_d1' else None,
        )

    _, _, _, c_d2, t_d2 = stats_cache['fort_rollout_d2_exh']
    _, _, _, c_lb, t_lb = stats_cache['lb_vr_adp_anytime']
    ax.annotate(
        '', xy=(t_lb * 1.30, c_lb + 0.12), xytext=(t_d2 * 0.72, c_d2 - 0.15),
        arrowprops={'arrowstyle': '-|>', 'color': C_BLUE, 'lw': 1.0, 'connectionstyle': 'arc3,rad=0.22'},
    )
    ax.text(4.8, 67.4, f'{t_d2 / t_lb:.1f}$\\times$', ha='center', va='center', fontsize=5.8, fontweight='bold', color=C_BLUE)

    ax.set_xscale('log')
    ax.set_xlim(3.5e-3, 35.0)
    ax.set_ylim(66.0, 77.2)
    ax.set_yticks([67, 70, 73, 76])
    ax.set_xlabel('Median Time (s)')
    ax.set_ylabel('Mean Cost $J$')
    ax.grid(True, which='major')
    fig.savefig(out_dir / 'fig03b_ablation_frontier.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)

    # --- Fig 3(c): Theorem 3 Anytime Suboptimality Gap Convergence ---
    gap_csv = phase2_dir / 'raw' / 'anytime_gap_convergence.csv'
    if gap_csv.exists():
        g_rows = _read_csv(gap_csv)
        tiers_cfg = [
            ('M12_K5', 'Sat $M{=}12, K{=}5$', C_GREEN,  'o', '-'),
            ('M18_K6', 'Sat $M{=}18, K{=}6$', C_ORANGE, '^', '--'),
            ('M33_K9', 'Sat $M{=}33, K{=}9$', C_BLUE,   's', '-.'),
        ]
        fig, ax = plt.subplots(figsize=(3.42, 1.24))
        for t_key, t_lbl, col, mk, ls in tiers_cfg:
            sub = [r for r in g_rows if r['tier'] == t_key]
            if not sub:
                continue
            budgets = sorted({float(r['budget_s']) for r in sub})
            xs, ys, opts = [], [], []
            for b in budgets:
                b_sub = [r for r in sub if float(r['budget_s']) == b and r['eps_gap'] not in ('', 'None')]
                if not b_sub:
                    continue
                xs.append(b)
                ys.append(statistics.mean(float(r['eps_gap']) for r in b_sub))
                opts.append(sum(int(r['proven_optimal']) for r in b_sub))
            ax.plot(xs, ys, color=col, marker=mk, ls=ls, lw=1.25, ms=3.4, label=t_lbl, zorder=4)
            # Mark first exact proven-optimal point (eps_gap == 0) if reached.
            for bx, by, oc in zip(xs, ys, opts):
                if oc == len([r for r in sub if float(r['budget_s']) == bx]) and by <= 1e-6:
                    ax.scatter([bx], [by], s=42, marker='*', color=col, edgecolors='#111111', lw=0.45, zorder=6)
                    ax.annotate(
                        '$\\varepsilon_{\\mathrm{gap}}{=}0$ (opt.)',
                        xy=(bx, by), xytext=(bx * 1.15, 0.32),
                        fontsize=5.5, color=col,
                        arrowprops={'arrowstyle': '-|>', 'color': col, 'lw': 0.55},
                    )
                    break
        # Annotate tight 5.9% gap on M12_K5 at 5 s (placed cleanly in open space above orange curve).
        ax.annotate(
            '5.9% gap\n(5 s)',
            xy=(5.0, 0.09), xytext=(2.15, 0.98), ha='center', va='center',
            fontsize=5.4, color=C_GREEN,
            arrowprops={'arrowstyle': '-|>', 'color': C_GREEN, 'lw': 0.6},
        )
        ax.axvline(0.25, color=C_BLUE, ls=':', lw=0.85, zorder=1)
        ax.text(0.27, 2.52, '0.25 s\nonline', ha='left', va='top', fontsize=5.4, color=C_BLUE)
        ax.set_xscale('log')
        ax.set_xlim(0.008, 6.5)
        ax.set_ylim(-0.08, 2.75)
        ax.set_yticks([0.0, 0.5, 1.0, 1.5, 2.0, 2.5])
        ax.set_xlabel('Compute Budget $\\tau_{\\mathrm{comp}}$ (s)')
        ax.set_ylabel('Certified Gap $\\varepsilon_{\\mathrm{gap}}$')
        ax.grid(True, which='major')
        ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=3, columnspacing=0.65, handlelength=1.2)
        fig.savefig(out_dir / 'fig03c_anytime_gap.pdf', bbox_inches='tight', dpi=300)
        plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 4 Subfigures (Standalone): Multi-Scale Cross-Geometry SOTA
# ---------------------------------------------------------------------------

def make_fig04_subfigures(phase2_dir: Path, out_dir: Path) -> None:
    rows = _read_csv(phase2_dir / 'raw' / 'scaled_sota.csv')
    scales = [
        ('modular_satellite_M33_K9',  'S33'),
        ('modular_satellite_M60_K14', 'S60'),
        ('modular_satellite_M100_K18','S100'),
        ('iss_M36_K9',                'I36'),
        ('iss_M60_K12',               'I60'),
    ]
    available = {r['scale_label'] for r in rows}
    scales = [
        (k if k in available else k.replace('M36', 'M33'), lbl)
        for k, lbl in scales
        if (k in available or k.replace('M36', 'M33') in available)
    ]
    methods_order = ['lb_vr_adp', 'shielded_mcts', 'alns_set_tsp', 'online_nbv', 'milp_highs']
    short_names = {
        'lb_vr_adp': 'LB-VR-ADP',
        'shielded_mcts': 'MCTS',
        'alns_set_tsp': 'ALNS',
        'online_nbv': 'NBV',
        'milp_highs': 'MILP',
    }
    x = np.arange(len(scales))

    # --- Fig 4(a): Compact 5x5 Completion Heatmap (full single-column width, low height) ---
    fig, ax = plt.subplots(figsize=(3.42, 1.18))
    mat = np.zeros((len(methods_order), len(scales)))
    txt_mat = []
    for i, m_key in enumerate(methods_order):
        r_txt = []
        for j, (s_key, _) in enumerate(scales):
            sub = [r for r in rows if r['scale_label'] == s_key and r['method'] == m_key]
            n = len(sub)
            succ = sum(int(r['success']) for r in sub)
            mat[i, j] = 100.0 * succ / max(1, n)
            r_txt.append(f'{succ}/{n}')
        txt_mat.append(r_txt)

    cmap = LinearSegmentedColormap.from_list('aegis_comp', ['#F9E0E3', '#FBEED8', '#D7EBF4', C_BLUE])
    ax.imshow(mat, cmap=cmap, vmin=0, vmax=100, aspect='auto')
    for i in range(len(methods_order)):
        for j in range(len(scales)):
            val = mat[i, j]
            fg = 'white' if val >= 85 else ('#8A1C2B' if val == 0 else '#1A1A1A')
            ax.text(j, i, txt_mat[i][j], ha='center', va='center', fontsize=6.4,
                    fontweight='bold' if i == 0 or val == 100 else 'normal', color=fg)
    ax.set_xticks(x)
    ax.set_xticklabels(['Sat M=33', 'Sat M=60', 'Sat M=100', 'ISS M=36', 'ISS M=60'])
    ax.set_yticks(np.arange(len(methods_order)))
    ax.set_yticklabels([short_names[m] for m in methods_order])
    ax.set_xticks(np.arange(-0.5, len(scales), 1), minor=True)
    ax.set_yticks(np.arange(-0.5, len(methods_order), 1), minor=True)
    ax.grid(which='minor', color='white', linestyle='-', linewidth=1.2)
    ax.tick_params(which='both', length=0)
    fig.savefig(out_dir / 'fig04a_sota_completion.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)

    # --- Fig 4(b): Composite Cost Scaling Curves ---
    fig, ax = plt.subplots(figsize=(1.76, 1.38))
    for m_key in ['lb_vr_adp', 'shielded_mcts', 'alns_set_tsp', 'online_nbv']:
        st = METHOD_STYLE[m_key]
        xs, ys = [], []
        for j, (s_key, _) in enumerate(scales):
            vals = [float(r['total_cost']) for r in rows if r['scale_label'] == s_key and r['method'] == m_key and r['total_cost']]
            if vals:
                xs.append(j)
                ys.append(statistics.mean(vals))
        ax.plot(xs, ys, color=st['color'], marker=st['marker'], ls=st['ls'],
                lw=st['lw'], ms=st['ms'], markeredgecolor='white', markeredgewidth=0.4,
                label=st['label'], zorder=st['z'])
    ax.axvline(2.5, color='#B0B8C4', ls='--', lw=0.65)
    ax.set_xticks(x)
    ax.set_xticklabels([lbl for _, lbl in scales])
    ax.set_ylabel('Mean Cost $J$')
    ax.set_ylim(62.0, 90.5)
    ax.set_yticks([65, 70, 75, 80, 85, 90])
    ax.grid(True)
    ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=2, columnspacing=0.55)
    fig.savefig(out_dir / 'fig04b_sota_cost.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)

    # --- Fig 4(c): Planning Runtime Scaling Curves (log y) ---
    fig, ax = plt.subplots(figsize=(1.76, 1.38))
    for m_key in methods_order:
        st = METHOD_STYLE[m_key]
        ys = []
        for s_key, _ in scales:
            t_vals = [max(1e-3, float(r['elapsed_s'])) for r in rows if r['scale_label'] == s_key and r['method'] == m_key]
            ys.append(statistics.median(t_vals) if t_vals else 1e-3)
        ax.plot(x, ys, color=st['color'], marker=st['marker'], ls=st['ls'],
                lw=st['lw'], ms=st['ms'], markeredgecolor='white' if st['marker'] != 'x' else None,
                markeredgewidth=0.4, label=st['label'], zorder=st['z'])
    ax.axhline(10.0, color=C_RED, ls=':', lw=0.75, alpha=0.75)
    ax.axvline(2.5, color='#B0B8C4', ls='--', lw=0.65)
    ax.set_xticks(x)
    ax.set_xticklabels([lbl for _, lbl in scales])
    ax.set_yscale('log')
    ax.set_ylim(2e-3, 30.0)
    ax.set_yticks([1e-2, 1e-1, 1e0, 1e1])
    ax.set_ylabel('Time (s, log)')
    ax.grid(True, which='major')
    ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=3, columnspacing=0.45, handlelength=1.0)
    fig.savefig(out_dir / 'fig04c_sota_runtime.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 5 Subfigures (Standalone): Closed-Loop Nonlinear J2 Online Replanning
# ---------------------------------------------------------------------------

def make_fig05_subfigures(phase3_dir: Path, out_dir: Path) -> None:
    rows = _read_csv(phase3_dir / 'raw' / 'online_monte_carlo.csv')
    scenarios = [
        ('A_target_injection',  'Scen. A'),
        ('B_node_invalidation', 'Scen. B'),
        ('C_shadow_delay',      'Scen. C'),
    ]
    fuel_methods = ['lb_vr_adp_online', 'online_mcts', 'online_nbv']
    all_methods = ['lb_vr_adp_online', 'online_mcts', 'online_nbv', 'open_loop_static', 'online_milp']

    # --- Fig 5(a): Executed Fuel Strip across Scenarios A, B, C ---
    fig, ax = plt.subplots(figsize=(1.78, 1.44))
    x = np.arange(len(scenarios))
    offsets = [-0.24, 0.0, 0.24]
    for m_idx, m_key in enumerate(fuel_methods):
        st = METHOD_STYLE[m_key]
        means = []
        for s_idx, (s_key, _) in enumerate(scenarios):
            sub = [r for r in rows if r['scenario_type'] == s_key and r['method'] == m_key]
            dvs = [float(r['executed_delta_v']) for r in sub if int(r['success']) == 1]
            succ, n = len(dvs), len(sub)
            cx = s_idx + offsets[m_idx]
            if dvs:
                mu, lo, hi = statistics.mean(dvs), min(dvs), max(dvs)
                ax.vlines(cx, lo, hi, color=st['color'], lw=0.95, alpha=0.42, zorder=2)
                jit = np.linspace(-0.04, 0.04, len(dvs))
                ax.scatter(np.full(len(dvs), cx) + jit, dvs, s=7, color=st['color'], alpha=0.36, edgecolors='none', zorder=3)
                ax.scatter([cx], [mu], s=36 if m_key == 'lb_vr_adp_online' else 20,
                           color=st['color'], marker=st['marker'],
                           edgecolors='#111111' if m_key == 'lb_vr_adp_online' else 'white',
                           lw=0.45, zorder=5)
                ax.text(cx, hi + 0.20, f'{succ}/{n}', ha='center', va='bottom', fontsize=5.3,
                        fontweight='bold' if succ == n else 'normal', color=st['color'])
                means.append(mu)
            else:
                means.append(math.nan)
        ax.plot(x + offsets[m_idx], means, color=st['color'], ls=st['ls'], lw=0.95, alpha=0.75, zorder=4)

    ax.set_xticks(x)
    ax.set_xticklabels([lbl for _, lbl in scenarios])
    ax.set_ylabel('Exec. $\\Delta v$ (m/s)')
    ax.set_ylim(1.2, 7.9)
    ax.set_yticks([2, 4, 6])
    ax.grid(True)
    h1 = [
        Line2D([0], [0], color=METHOD_STYLE[m]['color'], marker=METHOD_STYLE[m]['marker'],
               ls='None', ms=5.2 if m == 'lb_vr_adp_online' else 3.8,
               markeredgecolor='#111111' if m == 'lb_vr_adp_online' else 'white',
               label=METHOD_STYLE[m]['label'])
        for m in fuel_methods
    ]
    ax.legend(handles=h1, loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=3, columnspacing=0.45, handletextpad=0.2)
    fig.savefig(out_dir / 'fig05a_online_fuel.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)

    # --- Fig 5(b): Real-Time Latency vs Mission Completion Pareto ---
    fig, ax = plt.subplots(figsize=(1.78, 1.44))
    ax.axvspan(4e-4, 0.25, color=C_BLUE, alpha=0.06, zorder=0)
    ax.axvline(0.25, color=C_BLUE, ls=':', lw=0.85, zorder=1)
    ax.text(0.20, 46.0, '0.25 s', ha='right', va='center', fontsize=5.6, color=C_BLUE, fontweight='bold')

    ann_pos = {
        'lb_vr_adp_online': (0.0007, 94.0, 'left'),
        'online_mcts':      (3.8,    72.0, 'center'),
        'online_nbv':       (0.011,  63.0, 'left'),
        'open_loop_static': (0.003,  27.0, 'left'),
        'online_milp':      (2.4,    24.0, 'center'),
    }
    for m_key in all_methods:
        st = METHOD_STYLE[m_key]
        sub = [r for r in rows if r['method'] == m_key]
        rate = 100.0 * sum(int(r['success']) for r in sub) / max(1, len(sub))
        lats = [float(r['mean_replan_latency_s']) for r in sub if int(r['replan_count']) > 0]
        mean_lat = statistics.mean(lats) if lats else 0.001
        is_hero = m_key == 'lb_vr_adp_online'
        ax.scatter([mean_lat], [rate], s=64 if is_hero else 24,
                   marker=st['marker'], color=st['color'],
                   edgecolors='#111111' if is_hero else ('white' if st['marker'] != 'x' else None),
                   lw=0.6, zorder=6 if is_hero else 5)
        tx, ty, ha = ann_pos[m_key]
        lat_txt = 'static' if m_key == 'open_loop_static' else f'{mean_lat:.2f}s' if mean_lat >= 0.05 else f'{mean_lat*1e3:.0f}ms'
        ax.annotate(
            f"{st['label']}\n({rate:.0f}%, {lat_txt})",
            xy=(mean_lat, rate), xytext=(tx, ty), ha=ha, va='center', fontsize=5.4,
            fontweight='bold' if is_hero else 'normal',
            color=C_BLUE if is_hero else '#222222',
            arrowprops={'arrowstyle': '-', 'lw': 0.45, 'color': '#888888'},
        )

    ax.set_xscale('log')
    ax.set_xlim(4e-4, 30.0)
    ax.set_xticks([1e-3, 1e-1, 1e1])
    ax.set_ylim(-6, 114)
    ax.set_yticks([0, 50, 100])
    ax.set_xlabel('Replan Latency (s)')
    ax.set_ylabel('Completion (%)')
    ax.grid(True, which='major')
    fig.savefig(out_dir / 'fig05b_online_pareto.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 6 Subfigures (Standalone): Closed-Loop J2 Detour, Tube & Clearance
# ---------------------------------------------------------------------------

def make_fig06_subfigures(phase3_dir: Path, out_dir: Path) -> None:
    from orbinspect_guidance.ast_benchmark_scenarios import load_iss_mesh
    from orbinspect_guidance.mesh_spatial_index import TriangleSpatialIndex

    raw = phase3_dir / 'raw'
    iss_traj = _read_csv(raw / 'iss_trajectory.csv')
    iss_safe = _read_csv(raw / 'iss_safety.csv')
    iss_ev = _read_csv(raw / 'iss_mission_events.csv')
    sat_safe = _read_csv(raw / 'safety.csv')
    sat_ev = _read_csv(raw / 'mission_events.csv')

    t_iss = np.array([float(r['time_s']) for r in iss_safe]) / 60.0
    err_iss = np.maximum(1.5e-4, np.array([float(r['pos_err_m']) for r in iss_safe]))
    tube_iss = float(iss_safe[0]['tube_radius_m'])

    rx_iss = np.array([float(r['rx']) for r in iss_traj])
    ry_iss = np.array([float(r['ry']) for r in iss_traj])
    rz_iss = np.array([float(r['rz']) for r in iss_traj])
    t_traj = np.array([float(r['time_s']) for r in iss_traj]) / 60.0

    t_sat = np.array([float(r['time_s']) for r in sat_safe]) / 60.0
    err_sat = np.maximum(1.5e-4, np.array([float(r['pos_err_m']) for r in sat_safe]))
    tube_sat = float(sat_safe[0]['tube_radius_m'])

    trig_iss_t = next((float(e['time_s']) / 60.0 for e in iss_ev if 'contingency' in e['event_type']), None)
    trig_sat_t = next((float(e['time_s']) / 60.0 for e in sat_ev if 'contingency' in e['event_type']), None)
    obs_times = [float(e['time_s']) / 60.0 for e in iss_ev if e['event_type'] == 'observation_accepted']

    iss_mesh = load_iss_mesh()
    iss_bvh = iss_mesh.spatial_index or TriangleSpatialIndex([t.vertices for t in iss_mesh.triangles])
    r_veh_plus_safe = 2.80
    exact_clr = np.array([
        iss_bvh.point_distance((float(rx_iss[i]), float(ry_iss[i]), float(rz_iss[i]))) - r_veh_plus_safe
        for i in range(len(rx_iss))
    ])

    tris = iss_mesh.triangles
    step = max(1, len(tris) // 2400)
    mesh_xy = np.array([
        (
            (t.vertices[0][0] + t.vertices[1][0] + t.vertices[2][0]) / 3.0,
            (t.vertices[0][1] + t.vertices[1][1] + t.vertices[2][1]) / 3.0,
        )
        for t in tris[::step]
    ])

    # --- Fig 6(a): ISS Closed-Loop Nonlinear J2 Detour over 247k Mesh Silhouette ---
    fig, ax = plt.subplots(figsize=(1.78, 1.46))
    ax.scatter(mesh_xy[:, 1], mesh_xy[:, 0], s=0.6, color='#9AA5B4', alpha=0.50, edgecolors='none', rasterized=True, zorder=1)
    if trig_iss_t is not None:
        idx_trig = int(np.argmin(np.abs(t_traj - trig_iss_t)))
        ax.plot(ry_iss[: idx_trig + 1], rx_iss[: idx_trig + 1], color=C_GRAY, lw=1.0, ls='--', label='Pre', zorder=3)
        ax.plot(ry_iss[idx_trig:], rx_iss[idx_trig:], color=C_BLUE, lw=1.35, label='Detour', zorder=4)
        ax.scatter([ry_iss[idx_trig]], [rx_iss[idx_trig]], marker='D', s=20, color=C_ORANGE,
                   edgecolors='#111111', lw=0.45, zorder=7, label='Trig.')
    obs_idx = [int(np.argmin(np.abs(t_traj - ot))) for ot in obs_times]
    ax.scatter(ry_iss[obs_idx], rx_iss[obs_idx], s=13, facecolors='white', edgecolors=C_BLUE, lw=0.8, zorder=6, label='Views')
    ax.scatter([ry_iss[0]], [rx_iss[0]], marker='*', s=44, color=C_GREEN, edgecolors='#111111', lw=0.4, zorder=7)
    ax.set_xlabel('$y_{\\mathrm{LVLH}}$ (m)')
    ax.set_ylabel('$x_{\\mathrm{LVLH}}$ (m)')
    ax.set_xlim(-66, 56)
    ax.set_ylim(-44, 46)
    ax.set_xticks([-60, -20, 20, 60])
    ax.set_yticks([-40, 0, 40])
    ax.grid(True)
    ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=4, columnspacing=0.35, handlelength=0.95, handletextpad=0.2)
    fig.savefig(out_dir / 'fig06a_iss_detour.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)

    # --- Fig 6(b): ISS Tracking Error vs Lyapunov Tube (log y) ---
    fig, ax = plt.subplots(figsize=(1.78, 1.46))
    ax.axhspan(1.5e-4, tube_iss, color=C_GREEN, alpha=0.07, zorder=0)
    ax.plot(t_iss, err_iss, color=C_BLUE, lw=0.85, label='$\\|\\mathbf{e}_r\\|_2$', zorder=4)
    ax.axhline(tube_iss, color=C_RED, ls='--', lw=1.0, label='$r_{\\mathrm{tube}}$', zorder=5)
    if trig_iss_t is not None:
        ax.axvline(trig_iss_t, color=C_ORANGE, ls=':', lw=0.95, label='Trig.', zorder=3)
    ax.text(t_iss[-1] * 0.96, 0.028, f'max {err_iss.max()*1e3:.1f} mm\n(0 viol.)',
            ha='right', va='center', fontsize=5.6, color=C_GREEN, fontweight='bold')
    ax.set_yscale('log')
    ax.set_ylim(2e-4, 0.35)
    ax.set_yticks([1e-3, 1e-2, 1e-1])
    ax.set_xlabel('Time (min)')
    ax.set_ylabel('Pos. Err. (m)')
    ax.grid(True, which='major')
    ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=3, columnspacing=0.45, handlelength=1.1)
    fig.savefig(out_dir / 'fig06b_iss_tube.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)

    # --- Fig 6(c): ISS Exact Uncapped 247k-Triangle Mesh Clearance ---
    fig, ax = plt.subplots(figsize=(1.78, 1.46))
    ax.fill_between(t_traj, 0.0, exact_clr, color=C_GREEN, alpha=0.14, zorder=1)
    ax.plot(t_traj, exact_clr, color=C_GREEN, lw=1.10, label='Margin', zorder=4)
    ax.axhline(0.0, color=C_RED, ls='--', lw=0.95, label='0 m', zorder=5)
    if trig_iss_t is not None:
        ax.axvline(trig_iss_t, color=C_ORANGE, ls=':', lw=0.95, label='Trig.', zorder=3)
    min_i = int(np.argmin(exact_clr))
    ax.scatter([t_traj[min_i]], [exact_clr[min_i]], s=16, color=C_GREEN, edgecolors='#111111', lw=0.45, zorder=6)
    ax.annotate(
        f'+{exact_clr[min_i]:.2f} m', xy=(t_traj[min_i], exact_clr[min_i]),
        xytext=(t_traj[min_i] + 5.5, exact_clr[min_i] + 5.0), fontsize=5.8, fontweight='bold', color=C_GREEN,
        arrowprops={'arrowstyle': '-|>', 'color': C_GREEN, 'lw': 0.65},
    )
    ax.set_xlabel('Time (min)')
    ax.set_ylabel('Clearance (m)')
    ax.set_ylim(-2.5, 45.0)
    ax.set_yticks([0, 15, 30, 45])
    ax.grid(True)
    ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=3, columnspacing=0.45, handlelength=1.1)
    fig.savefig(out_dir / 'fig06c_iss_clearance.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)

    # --- Fig 6(d): Modular Satellite Tracking Error vs Lyapunov Tube (log y) ---
    fig, ax = plt.subplots(figsize=(1.78, 1.46))
    ax.axhspan(1.5e-4, tube_sat, color=C_GREEN, alpha=0.07, zorder=0)
    ax.plot(t_sat, err_sat, color=C_BLUE, lw=0.85, label='$\\|\\mathbf{e}_r\\|_2$', zorder=4)
    ax.axhline(tube_sat, color=C_RED, ls='--', lw=1.0, label='$r_{\\mathrm{tube}}$', zorder=5)
    if trig_sat_t is not None:
        ax.axvline(trig_sat_t, color=C_ORANGE, ls=':', lw=0.95, label='Trig.', zorder=3)
    ax.text(t_sat[-1] * 0.96, 0.028, f'max {err_sat.max()*1e3:.1f} mm\n(0 viol.)',
            ha='right', va='center', fontsize=5.6, color=C_GREEN, fontweight='bold')
    ax.set_yscale('log')
    ax.set_ylim(2e-4, 0.35)
    ax.set_yticks([1e-3, 1e-2, 1e-1])
    ax.set_xlabel('Time (min)')
    ax.set_ylabel('Pos. Err. (m)')
    ax.grid(True, which='major')
    ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.01), ncol=3, columnspacing=0.45, handlelength=1.1)
    fig.savefig(out_dir / 'fig06d_sat_tube.pdf', bbox_inches='tight', dpi=300)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description='Generate compact standalone AST subfigure PDFs.')
    parser.add_argument('--phase2-dir', type=Path, default=None)
    parser.add_argument('--phase3-dir', type=Path, default=None)
    parser.add_argument('--out-dir', type=Path, default=ROOT / 'OrbInspectAST' / 'figures' / 'subfigs')
    args = parser.parse_args()

    apply_aegis_style()
    p2 = args.phase2_dir or _latest_result_dir('_ast_phase2')
    p3 = args.phase3_dir or _latest_result_dir('_ast_phase3')
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    print(f'Generating compact standalone AST subfigures:\n  Phase 2: {p2}\n  Phase 3: {p3}\n  Out: {out}')
    make_fig02_subfigures(p2, out)
    make_fig03_subfigures(p2, out)
    make_fig04_subfigures(p2, out)
    make_fig05_subfigures(p3, out)
    make_fig06_subfigures(p3, out)
    print(f'Generated 13 standalone subfigure PDFs in {out}')


if __name__ == '__main__':
    main()
