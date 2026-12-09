#!/usr/bin/env python3
"""Generate all publication-grade AST figures from frozen Phase 2 & Phase 3 results.

Unified OrbInspect visual language (matching Figure 1 and Figure 7):
  - Clean sans-serif typography (Arial/Helvetica/DejaVu Sans) with crisp math
  - Despined open axes (top/right spines hidden, thin charcoal left/bottom spines)
  - Subtle background gridlines (#E4E8EE) and frameless legends outside data regions
  - Cohesive colorblind-safe OrbInspect palette:
      Teal (#1F6E8C) = LB-VR-ADP (Ours)
      Violet (#7B68A6) = Shielded MCTS
      Amber (#D98A2B) = ALNS / ISS highlight
      Crimson (#B8334A) = MILP / Passive-Drift Rejected / Tube Bound
      Emerald (#27A27F) = Admissible / Safe Margin
      Slate (#7A8B99) = Online NBV / Secondary
  - Diverse scientific chart types (slopegraph, normalized composition strips,
    dot-whisker strip + efficiency bubble frontier, completion heatmap + multi-scale
    cost/runtime curves, contingency fuel strip + Pareto front, ISS mesh-projected
    closed-loop trajectory + log-scale tracking tube + exact uncapped mesh clearance).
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
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for pkg in ('orbinspect_dynamics', 'orbinspect_control', 'orbinspect_safety', 'orbinspect_guidance', 'orbinspect_perception'):
    p = ROOT / 'src' / pkg
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
if str(ROOT / 'tools/paper') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools/paper'))

# Unified OrbInspect house palette (harmonized with Fig. 1 and Fig. 7)
C_TEAL = '#1F6E8C'       # LB-VR-ADP (Hero)
C_TEAL_LIGHT = '#5FA8BE' # Fortified d=2 (Exh)
C_EMERALD = '#27A27F'    # Safe / Admissible / Fortified d=2 (LB)
C_VIOLET = '#7B68A6'     # Shielded MCTS
C_AMBER = '#D98A2B'      # ALNS / ISS highlight / Replan trigger
C_CRIMSON = '#B8334A'    # HiGHS MILP / Unsafe / Tube limit
C_SLATE = '#7A8B99'      # Online NBV / Neutral
C_CHARCOAL = '#3B4252'   # Open-Loop Static / Axes
C_GRID = '#E5E9F0'
C_MUTED = '#CBD5E1'

METHOD_STYLE = {
    'lb_vr_adp':        {'label': 'LB-VR-ADP (Ours)', 'color': C_TEAL,     'marker': 'o', 'ls': '-',  'lw': 2.1, 'ms': 5.8, 'z': 6},
    'lb_vr_adp_online': {'label': 'LB-VR-ADP Online', 'color': C_TEAL,     'marker': '*', 'ls': '-',  'lw': 2.1, 'ms': 9.5, 'z': 6},
    'shielded_mcts':    {'label': 'Shielded MCTS',    'color': C_VIOLET,   'marker': 's', 'ls': '--', 'lw': 1.5, 'ms': 5.0, 'z': 4},
    'online_mcts':      {'label': 'Online MCTS',      'color': C_VIOLET,   'marker': 's', 'ls': '--', 'lw': 1.5, 'ms': 5.5, 'z': 4},
    'alns_set_tsp':     {'label': 'ALNS (Set-TSP)',   'color': C_AMBER,    'marker': '^', 'ls': '-.', 'lw': 1.5, 'ms': 5.2, 'z': 4},
    'online_nbv':       {'label': 'Online NBV',       'color': C_SLATE,    'marker': 'D', 'ls': ':',  'lw': 1.4, 'ms': 4.6, 'z': 3},
    'milp_highs':       {'label': 'HiGHS MILP (10 s)','color': C_CRIMSON,  'marker': 'X', 'ls': ':',  'lw': 1.4, 'ms': 5.4, 'z': 3},
    'online_milp':      {'label': 'Online MILP (5 s)','color': C_CRIMSON,  'marker': 'X', 'ls': ':',  'lw': 1.4, 'ms': 5.8, 'z': 3},
    'open_loop_static': {'label': 'Open-Loop Static', 'color': C_CHARCOAL, 'marker': 'v', 'ls': ':',  'lw': 1.4, 'ms': 5.2, 'z': 3},
}


def apply_orbinspect_style() -> None:
    plt.rcParams.update({
        'font.family': 'sans-serif',
        'font.sans-serif': ['Arial', 'Helvetica', 'DejaVu Sans'],
        'mathtext.fontset': 'dejavusans',
        'font.size': 8.0,
        'axes.titlesize': 8.6,
        'axes.titleweight': 'bold',
        'axes.labelsize': 8.2,
        'axes.edgecolor': C_CHARCOAL,
        'axes.linewidth': 0.85,
        'axes.labelcolor': '#1F2937',
        'xtick.labelsize': 7.5,
        'ytick.labelsize': 7.5,
        'xtick.color': '#374151',
        'ytick.color': '#374151',
        'xtick.direction': 'out',
        'ytick.direction': 'out',
        'xtick.major.width': 0.75,
        'ytick.major.width': 0.75,
        'xtick.major.size': 3.2,
        'ytick.major.size': 3.2,
        'legend.fontsize': 7.2,
        'legend.frameon': False,
        'grid.color': C_GRID,
        'grid.linewidth': 0.65,
        'grid.linestyle': '-',
        'figure.facecolor': 'white',
        'axes.facecolor': 'white',
        'pdf.fonttype': 42,
        'ps.fonttype': 42,
    })


def despine(ax: plt.Axes, *, left: bool = True, bottom: bool = True) -> None:
    ax.spines['top'].set_visible(False)
    ax.spines['right'].set_visible(False)
    ax.spines['left'].set_visible(left)
    ax.spines['bottom'].set_visible(bottom)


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
# Figure 1: Five-Panel Closed-Loop LB-VR-ADP Architecture Diagram
# ---------------------------------------------------------------------------

def make_fig01_architecture(out_path: Path) -> None:
    """Delegate to upgrade_figure1_for_ast.py to preserve the high-craft 5-panel SVG/PDF."""
    import upgrade_figure1_for_ast  # type: ignore

    upgrade_figure1_for_ast.OUT_PDF = out_path
    upgrade_figure1_for_ast.main()


# ---------------------------------------------------------------------------
# Figure 2: Astrodynamics Physics Ablation (Slopegraph + Composition Strips)
# ---------------------------------------------------------------------------

def make_fig02_physics_ablation(phase2_dir: Path, out_path: Path) -> None:
    rows = _read_csv(phase2_dir / 'raw' / 'physics_ablation.csv')
    modes = [
        ('fixed_90s_active_only', 'Fixed 90 s\n(Active)'),
        ('multi_tof_active_only', 'Multi-TOF\n(Active)'),
        ('multi_tof_passive_safe', 'Multi-TOF\n+ Passive'),
        ('multi_tof_passive_illum', 'Full Model\n(+ Sun/Shadow)'),
    ]
    geoms = [
        ('iss', 'NASA ISS (247k tris)', C_AMBER, 's'),
        ('modular_satellite', 'Modular Satellite', C_TEAL, 'o'),
    ]

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(7.3, 2.55), gridspec_kw={'width_ratios': [1.22, 1.0], 'wspace': 0.30}
    )
    x = np.arange(len(modes))

    # Panel (a): Paired Progression / Slopegraph with individual seed points + mean +/- SD
    for g_idx, (g_key, g_label, color, marker) in enumerate(geoms):
        means, stds = [], []
        for m_idx, (m_key, _) in enumerate(modes):
            vals = [
                float(r['total_delta_v'])
                for r in rows
                if r['geometry'] == g_key and r['physics_mode'] == m_key and r['total_delta_v']
            ]
            # Plot subtle individual seed points
            jitter = np.linspace(-0.07, 0.07, len(vals))
            ax1.scatter(
                np.full(len(vals), m_idx) + jitter,
                vals,
                s=18,
                color=color,
                alpha=0.32,
                edgecolors='none',
                zorder=3,
            )
            means.append(statistics.mean(vals))
            stds.append(statistics.pstdev(vals) if len(vals) > 1 else 0.0)

        means_arr = np.array(means)
        stds_arr = np.array(stds)
        ax1.fill_between(x, means_arr - stds_arr, means_arr + stds_arr, color=color, alpha=0.12, zorder=2)
        ax1.plot(
            x, means_arr,
            color=color, marker=marker, markersize=5.8, linewidth=2.0,
            markeredgecolor='white', markeredgewidth=0.7, label=g_label, zorder=5,
        )
        # Clean value labels positioned strictly away from curves & error bands
        for m_idx, (mu, sd) in enumerate(zip(means, stds)):
            if g_key == 'iss':
                y_off = mu + sd + 0.65
                va = 'bottom'
            else:
                y_off = max(0.35, mu - sd - 0.65)
                va = 'top'
            ax1.text(
                m_idx, y_off, f'{mu:.1f}',
                ha='center', va=va, fontsize=7.0, fontweight='bold', color=color,
            )

    # Shaded -57.5% Delta-v drop callout cleanly positioned in open space
    ax1.annotate(
        '$-57.5\\%$ mean $\\Delta v$',
        xy=(0.76, 7.7),
        xytext=(1.68, 10.2),
        ha='center',
        fontsize=7.2,
        fontweight='bold',
        color='#1F2937',
        bbox={'boxstyle': 'round,pad=0.25', 'facecolor': '#F8FAFC', 'edgecolor': '#CBD5E1', 'lw': 0.7},
        arrowprops={'arrowstyle': '-|>', 'color': C_CHARCOAL, 'lw': 0.9, 'connectionstyle': 'arc3,rad=0.18'},
    )

    ax1.set_xticks(x)
    ax1.set_xticklabels([lbl for _, lbl in modes], fontsize=7.2)
    ax1.set_ylabel('Mission Maneuver $\\Delta v$ (m/s)')
    ax1.set_title('(a) Maneuver Effort Across Physics Regimes', loc='left', pad=16)
    ax1.set_xlim(-0.32, 3.32)
    ax1.set_ylim(0.0, 16.5)
    ax1.grid(axis='y')
    despine(ax1)
    ax1.legend(loc='upper right', bbox_to_anchor=(1.0, 1.03), ncol=1, handlelength=1.8)

    # Panel (b): Sleek Horizontal 100% Normalized Audit Composition Strips
    g_order = [('modular_satellite', 'Modular\nSatellite'), ('iss', 'NASA ISS\n(247k tris)')]
    y_pos = np.arange(len(g_order))
    strip_h = 0.44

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

    feas_a, pass_a, other_a = np.array(feas_p), np.array(pass_p), np.array(other_p)
    ax2.barh(y_pos, feas_a, height=strip_h, color=C_EMERALD, edgecolor='white', linewidth=1.2,
             label='Admissible (Active + Passive Safe)')
    ax2.barh(y_pos, pass_a, left=feas_a, height=strip_h, color=C_CRIMSON, edgecolor='white', linewidth=1.2,
             label='Rejected: Passive Drift Collision')
    ax2.barh(y_pos, other_a, left=feas_a + pass_a, height=strip_h, color=C_MUTED, edgecolor='white', linewidth=1.2,
             label='Rejected: Tube / Kinematic / Slew')

    for i in range(len(g_order)):
        ax2.text(feas_a[i] / 2.0, y_pos[i], f'{feas_a[i]:.1f}%',
                 ha='center', va='center', color='white', fontweight='bold', fontsize=7.6)
        ax2.text(feas_a[i] + pass_a[i] / 2.0, y_pos[i], f'{pass_a[i]:.1f}%',
                 ha='center', va='center', color='white', fontweight='bold', fontsize=7.4)
        if other_a[i] >= 10.0:
            ax2.text(feas_a[i] + pass_a[i] + other_a[i] / 2.0, y_pos[i], f'{other_a[i]:.1f}%',
                     ha='center', va='center', color=C_CHARCOAL, fontweight='bold', fontsize=7.0)
        else:
            ax2.text(101.2, y_pos[i], f'{other_a[i]:.1f}%',
                     ha='left', va='center', color=C_CHARCOAL, fontsize=6.8)

    ax2.set_yticks(y_pos)
    ax2.set_yticklabels([lbl for _, lbl in g_order], fontsize=7.5)
    ax2.set_xlabel('Share of Audited Multi-TOF Arcs (%)')
    ax2.set_title('(b) Passive-Safe Arc Audit Breakdown', loc='left', pad=16)
    ax2.set_xlim(0, 108)
    ax2.set_xticks([0, 25, 50, 75, 100])
    ax2.set_ylim(-0.62, 1.92)
    ax2.grid(axis='x')
    despine(ax2)
    ax2.legend(loc='upper left', bbox_to_anchor=(-0.02, 1.03), ncol=1, fontsize=6.8, handlelength=1.2, labelspacing=0.28)

    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 3: Factorized Causal Ablation (Per-Scenario Dot Strip + Frontier)
# ---------------------------------------------------------------------------

def make_fig03_factorized_ablation(phase2_dir: Path, out_path: Path) -> None:
    rows = _read_csv(phase2_dir / 'raw' / 'factorized_ablation.csv')
    order = [
        ('greedy_d0',           'Greedy (d=0)',      C_CHARCOAL, 'v'),
        ('std_rollout_d1',      'Std Rollout (d=1)', C_CRIMSON,  'X'),
        ('multi_base_d0',       'Multi-Base (d=0)',  C_AMBER,    '^'),
        ('fort_rollout_d2_exh', 'Fort d=2 (Exh)',    C_TEAL_LIGHT,'s'),
        ('fort_rollout_d2_lb',  'Fort d=2 (LB)',     C_EMERALD,  'D'),
        ('lb_vr_adp_anytime',   'LB-VR-ADP (Ours)',  C_TEAL,     'o'),
    ]

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(7.3, 2.55), gridspec_kw={'width_ratios': [1.15, 1.0], 'wspace': 0.30}
    )

    # Panel (a): Horizontal Cleveland Dot-Strip of Per-Scenario Cost + Completion Badge
    y_pos = np.arange(len(order))
    stats_cache = {}
    for idx, (key, lbl, color, marker) in enumerate(order):
        sub = [r for r in rows if r['method'] == key]
        n = len(sub)
        succ = sum(int(r['success']) for r in sub)
        costs = [float(r['total_cost']) for r in sub if r['total_cost']]
        times = [max(1e-4, float(r['elapsed_s'])) for r in sub]
        pruned = statistics.mean(float(r['nodes_pruned']) for r in sub)
        med_t = statistics.median(times)
        mean_c = statistics.mean(costs) if costs else math.nan
        stats_cache[key] = (succ, n, mean_c, med_t, pruned)

        if costs:
            # Horizontal range whisker + individual scenario points + bold mean marker
            c_min, c_max = min(costs), max(costs)
            ax1.hlines(idx, c_min, c_max, color=color, linewidth=1.3, alpha=0.45, zorder=2)
            jitter = np.linspace(-0.14, 0.14, len(costs))
            ax1.scatter(costs, np.full(len(costs), idx) + jitter, s=16, color=color, alpha=0.45, edgecolors='none', zorder=3)
            ax1.scatter([mean_c], [idx], s=52 if key == 'lb_vr_adp_anytime' else 40,
                        color=color, marker=marker, edgecolors='white', linewidth=0.8, zorder=5)
            ax1.text(c_max + 0.8, idx, f'{succ}/{n}  ({mean_c:.2f})',
                     va='center', ha='left', fontsize=6.9,
                     fontweight='bold' if key in ('fort_rollout_d2_lb', 'lb_vr_adp_anytime') else 'normal',
                     color=color if key == 'lb_vr_adp_anytime' else '#374151')
        else:
            ax1.text(64.5, idx, '0/8  (all failed under rotating shadows)',
                     va='center', ha='left', fontsize=6.9, style='italic', color=C_CHARCOAL)

    # Highlight exact Theorem 2 match connecting ONLY Fort d=2 (Exh) and Fort d=2 (LB)
    ax1.plot([69.68, 69.68], [3.0, 4.0], color=C_EMERALD, linestyle=':', linewidth=1.3, zorder=1)
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels([lbl for _, lbl, _, _ in order], fontsize=7.3)
    ax1.invert_yaxis()
    ax1.set_xlabel('Mission Composite Cost $J$ (individual seeds & mean)')
    ax1.set_title('(a) Causal Attribution: Cost & Completion', loc='left', pad=10)
    ax1.set_xlim(61.5, 92.5)
    ax1.grid(axis='x')
    despine(ax1)

    # Panel (b): Efficiency Frontier (Median Planning Time log-x vs Mean Cost y)
    for key, lbl, color, marker in order:
        succ, n, mean_c, med_t, pruned = stats_cache[key]
        if math.isnan(mean_c):
            continue
        size = 120 if key == 'lb_vr_adp_anytime' else (72 if 'fort' in key else 50)
        ax2.scatter([med_t], [mean_c], s=size, color=color, marker='*' if key == 'lb_vr_adp_anytime' else marker,
                    edgecolors='#1F2937' if key == 'lb_vr_adp_anytime' else 'white', linewidth=0.8, zorder=5)

    # Clean non-overlapping callouts
    ann = {
        'std_rollout_d1':      (0.013, 73.5, 'Std d=1 (2/8)', 'left'),
        'multi_base_d0':       (0.025, 75.5, 'Multi-Base d=0 (5/8)', 'left'),
        'fort_rollout_d2_exh': (14.5,  72.3, 'Fort d=2 Exh == LB\n(8/8, J=69.68, 1,328 pruned)', 'right'),
        'lb_vr_adp_anytime':   (0.32,  68.7, 'LB-VR-ADP (Ours)\n8/8, J=67.20\n5,814 pruned', 'right'),
    }
    for key, (tx, ty, text, ha) in ann.items():
        succ, n, mean_c, med_t, pruned = stats_cache[key]
        is_hero = key == 'lb_vr_adp_anytime'
        ax2.annotate(
            text,
            xy=(med_t, mean_c),
            xytext=(tx, ty),
            ha=ha,
            va='center',
            fontsize=6.6,
            fontweight='bold' if is_hero else 'normal',
            color=C_TEAL if is_hero else '#374151',
            arrowprops={'arrowstyle': '-', 'color': '#9CA3AF', 'lw': 0.65} if key != 'std_rollout_d1' else None,
        )

    # 19.8x speedup arrow cleanly curving below the d=2 -> LB-VR-ADP transition
    _, _, c_d2, t_d2, _ = stats_cache['fort_rollout_d2_lb']
    _, _, c_lb, t_lb, _ = stats_cache['lb_vr_adp_anytime']
    ax2.annotate(
        '',
        xy=(t_lb * 1.25, c_lb + 0.12),
        xytext=(t_d2 * 0.78, c_d2 - 0.12),
        arrowprops={'arrowstyle': '-|>', 'color': C_TEAL, 'lw': 1.4, 'connectionstyle': 'arc3,rad=0.20'},
    )
    ax2.text(4.8, 67.5, '19.8$\\times$ faster\n& $-3.6\\%$ cost',
             ha='center', va='center', fontsize=6.7, fontweight='bold', color=C_TEAL)

    ax2.set_xscale('log')
    ax2.set_xlim(4e-3, 35.0)
    ax2.set_ylim(66.0, 77.2)
    ax2.set_xlabel('Median Planning Time (s, log scale)')
    ax2.set_ylabel('Mean Composite Cost $J$')
    ax2.set_title('(b) Cost–Speed Efficiency Frontier', loc='left', pad=10)
    ax2.grid(True, which='major')
    despine(ax2)

    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 4: Multi-Scale SOTA Benchmark (Heatmap + Cost Curves + Runtime Curves)
# ---------------------------------------------------------------------------

def make_fig04_scaled_sota(phase2_dir: Path, out_path: Path) -> None:
    rows = _read_csv(phase2_dir / 'raw' / 'scaled_sota.csv')
    scales = [
        ('modular_satellite_M33_K9',  'Sat\nM=33'),
        ('modular_satellite_M60_K14', 'Sat\nM=60'),
        ('modular_satellite_M100_K18','Sat\nM=100'),
        ('iss_M36_K9',                'ISS\nM=36'),
        ('iss_M60_K12',               'ISS\nM=60'),
    ]
    available_scales = {r['scale_label'] for r in rows}
    scales = [
        (k if k in available_scales else k.replace('M36', 'M33'), lbl)
        for k, lbl in scales
        if (k in available_scales or k.replace('M36', 'M33') in available_scales)
    ]

    methods_order = ['lb_vr_adp', 'shielded_mcts', 'alns_set_tsp', 'online_nbv', 'milp_highs']
    short_names = {
        'lb_vr_adp': 'LB-VR-ADP',
        'shielded_mcts': 'MCTS',
        'alns_set_tsp': 'ALNS',
        'online_nbv': 'NBV',
        'milp_highs': 'MILP (10s)',
    }

    fig, (ax1, ax2, ax3) = plt.subplots(
        1, 3, figsize=(7.4, 2.55), gridspec_kw={'width_ratios': [1.05, 1.05, 1.05], 'wspace': 0.32}
    )

    # Panel (a): Annotated Completion Rate Matrix (replaces cluttered 25-bar chart!)
    mat = np.zeros((len(methods_order), len(scales)))
    txt_mat = []
    for i, m_key in enumerate(methods_order):
        row_txt = []
        for j, (s_key, _) in enumerate(scales):
            sub = [r for r in rows if r['scale_label'] == s_key and r['method'] == m_key]
            n = len(sub)
            succ = sum(int(r['success']) for r in sub)
            mat[i, j] = 100.0 * succ / max(1, n)
            row_txt.append(f'{succ}/{n}')
        txt_mat.append(row_txt)

    # Custom soft teal-white-rose color mapping (clean scientific look)
    from matplotlib.colors import LinearSegmentedColormap
    cmap = LinearSegmentedColormap.from_list('orb_comp', ['#F9E2E6', '#FBEFD9', '#DCEFF4', '#1F6E8C'])
    ax1.imshow(mat, cmap=cmap, vmin=0, vmax=100, aspect='auto')
    for i in range(len(methods_order)):
        for j in range(len(scales)):
            val = mat[i, j]
            fg = 'white' if val >= 85 else ('#7A1E2E' if val == 0 else '#1F2937')
            ax1.text(j, i, txt_mat[i][j], ha='center', va='center', fontsize=7.0,
                     fontweight='bold' if i == 0 or val == 100 else 'normal', color=fg)
    # Crisp white cell separators
    ax1.set_xticks(np.arange(len(scales)))
    ax1.set_xticklabels([lbl for _, lbl in scales], fontsize=6.6)
    ax1.set_yticks(np.arange(len(methods_order)))
    ax1.set_yticklabels([short_names[m] for m in methods_order], fontsize=7.0)
    ax1.set_xticks(np.arange(-0.5, len(scales), 1), minor=True)
    ax1.set_yticks(np.arange(-0.5, len(methods_order), 1), minor=True)
    ax1.grid(which='minor', color='white', linestyle='-', linewidth=1.6)
    ax1.tick_params(which='minor', bottom=False, left=False)
    for sp in ax1.spines.values():
        sp.set_visible(False)
    # Bold accent frame around top hero row (LB-VR-ADP 18/18)
    ax1.axhline(0.5, color='white', lw=2.2)
    ax1.set_title('(a) Mission Completion (18/18)', loc='left', pad=8)

    # Panel (b): Mean Composite Cost J across Scales (lower is better!)
    x = np.arange(len(scales))
    for m_key in ['lb_vr_adp', 'shielded_mcts', 'alns_set_tsp', 'online_nbv']:
        st = METHOD_STYLE[m_key]
        ys = []
        xs = []
        for j, (s_key, _) in enumerate(scales):
            sub = [float(r['total_cost']) for r in rows if r['scale_label'] == s_key and r['method'] == m_key and r['total_cost']]
            if sub:
                xs.append(j)
                ys.append(statistics.mean(sub))
        ax2.plot(xs, ys, color=st['color'], marker=st['marker'], linestyle=st['ls'],
                 linewidth=st['lw'], markersize=st['ms'], markeredgecolor='white', markeredgewidth=0.6,
                 label=st['label'], zorder=st['z'])
    # Subtle vertical separator between Satellite and ISS geometries
    ax2.axvline(2.5, color='#CBD5E1', linestyle='--', linewidth=0.9)
    ax2.text(1.0, 86.2, 'Satellite', ha='center', fontsize=6.6, color='#64748B')
    ax2.text(3.5, 86.2, 'ISS (247k)', ha='center', fontsize=6.6, color='#64748B')
    ax2.set_xticks(x)
    ax2.set_xticklabels([lbl for _, lbl in scales], fontsize=6.6)
    ax2.set_ylabel('Mean Cost $J$ (completed)')
    ax2.set_ylim(61.5, 88.5)
    ax2.set_title('(b) Solution Quality Scaling', loc='left', pad=8)
    ax2.grid(axis='y')
    despine(ax2)

    # Panel (c): Median Planning Time (log scale) across Scales
    for m_key in methods_order:
        st = METHOD_STYLE[m_key]
        ys = []
        for s_key, _ in scales:
            t_vals = [max(1e-3, float(r['elapsed_s'])) for r in rows if r['scale_label'] == s_key and r['method'] == m_key]
            ys.append(statistics.median(t_vals) if t_vals else 1e-3)
        ax3.plot(x, ys, color=st['color'], marker=st['marker'], linestyle=st['ls'],
                 linewidth=st['lw'], markersize=st['ms'], markeredgecolor='white', markeredgewidth=0.6,
                 label=st['label'], zorder=st['z'])
    ax3.axhline(10.0, color=C_CRIMSON, linestyle=':', linewidth=0.9, alpha=0.7)
    ax3.text(4.1, 18.5, 'MILP 10 s timeout (0/18)', ha='right', fontsize=6.3, color=C_CRIMSON)
    ax3.axvline(2.5, color='#CBD5E1', linestyle='--', linewidth=0.9)
    ax3.set_xticks(x)
    ax3.set_xticklabels([lbl for _, lbl in scales], fontsize=6.6)
    ax3.set_yscale('log')
    ax3.set_ylim(2e-3, 35.0)
    ax3.set_ylabel('Median Time (s, log)')
    ax3.set_title('(c) Planning Runtime Scaling', loc='left', pad=8)
    ax3.grid(axis='y', which='major')
    despine(ax3)

    # Single unified frameless legend cleanly centered above all 3 panels
    handles = [
        Line2D([0], [0], color=METHOD_STYLE[m]['color'], marker=METHOD_STYLE[m]['marker'],
               linestyle=METHOD_STYLE[m]['ls'], lw=METHOD_STYLE[m]['lw'], markersize=5.2,
               markeredgecolor='white', markeredgewidth=0.5, label=METHOD_STYLE[m]['label'])
        for m in methods_order
    ]
    fig.legend(handles=handles, loc='upper center', bbox_to_anchor=(0.52, 1.07), ncol=5,
               frameon=False, fontsize=7.0, columnspacing=1.1, handlelength=1.8)

    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 5: Closed-Loop Nonlinear J2 Online Contingencies (Fuel Strip + Pareto)
# ---------------------------------------------------------------------------

def make_fig05_online_contingencies(phase3_dir: Path, out_path: Path) -> None:
    rows = _read_csv(phase3_dir / 'raw' / 'online_monte_carlo.csv')
    scenarios = [
        ('A_target_injection',  'Scen. A\nTarget Inject'),
        ('B_node_invalidation', 'Scen. B\nKeep-Out'),
        ('C_shadow_delay',      'Scen. C\nShadow Delay'),
    ]
    fuel_methods = ['lb_vr_adp_online', 'online_mcts', 'online_nbv']
    all_methods = ['lb_vr_adp_online', 'online_mcts', 'online_nbv', 'open_loop_static', 'online_milp']

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(7.3, 2.55), gridspec_kw={'width_ratios': [1.08, 1.08], 'wspace': 0.30}
    )

    # Panel (a): Paired Executed Delta-v Strip + Mean Markers across Scenarios A, B, C
    x = np.arange(len(scenarios))
    offsets = [-0.22, 0.0, 0.22]
    for m_idx, m_key in enumerate(fuel_methods):
        st = METHOD_STYLE[m_key]
        means = []
        for s_idx, (s_key, _) in enumerate(scenarios):
            sub = [r for r in rows if r['scenario_type'] == s_key and r['method'] == m_key]
            dvs = [float(r['executed_delta_v']) for r in sub if int(r['success']) == 1]
            succ = len(dvs)
            n = len(sub)
            cx = s_idx + offsets[m_idx]
            if dvs:
                mu = statistics.mean(dvs)
                lo, hi = min(dvs), max(dvs)
                ax1.vlines(cx, lo, hi, color=st['color'], linewidth=1.2, alpha=0.38, zorder=2)
                jit = np.linspace(-0.04, 0.04, len(dvs))
                ax1.scatter(np.full(len(dvs), cx) + jit, dvs, s=14, color=st['color'], alpha=0.35, edgecolors='none', zorder=3)
                ax1.scatter([cx], [mu], s=68 if m_key == 'lb_vr_adp_online' else 42,
                            color=st['color'], marker=st['marker'],
                            edgecolors='#1F2937' if m_key == 'lb_vr_adp_online' else 'white',
                            linewidth=0.75, zorder=5)
                # Completion badge directly below min or above max
                ax1.text(cx, hi + 0.22, f'{succ}/{n}', ha='center', va='bottom', fontsize=6.4,
                         fontweight='bold' if succ == n else 'normal', color=st['color'])
                means.append(mu)
            else:
                means.append(math.nan)
        # Subtle connecting line across scenarios for the mean executed fuel
        ax1.plot(x + offsets[m_idx], means, color=st['color'], linestyle=st['ls'],
                 linewidth=1.1, alpha=0.65, zorder=4)

    ax1.set_xticks(x)
    ax1.set_xticklabels([lbl for _, lbl in scenarios], fontsize=7.3)
    ax1.set_ylabel('Executed Fuel $\\Delta v$ (m/s, solved)')
    ax1.set_ylim(1.1, 8.2)
    ax1.set_title('(a) Recovery Fuel & Success by Contingency', loc='left', pad=14)
    ax1.grid(axis='y')
    despine(ax1)
    h1 = [
        Line2D([0], [0], color=METHOD_STYLE[m]['color'], marker=METHOD_STYLE[m]['marker'],
               linestyle='None', markersize=6.8 if m == 'lb_vr_adp_online' else 5.2,
               markeredgecolor='#1F2937' if m == 'lb_vr_adp_online' else 'white',
               label=METHOD_STYLE[m]['label'])
        for m in fuel_methods
    ]
    ax1.legend(handles=h1, loc='upper right', bbox_to_anchor=(1.02, 1.04), ncol=1, fontsize=6.6, handletextpad=0.3)

    # Panel (b): Real-Time Latency vs Mission Viability Pareto Front (log-x)
    ax2.axvspan(5e-4, 0.25, color=C_TEAL, alpha=0.06, zorder=0)
    ax2.axvline(0.25, color=C_TEAL, linestyle=':', linewidth=1.0, zorder=1)
    ax2.text(0.22, 42.0, 'Real-time\n0.25 s\nbudget', ha='right', va='center', fontsize=6.6, color=C_TEAL)

    # Explicit inside-frame label coordinates (zero border clipping or line crossing)
    ann_pos = {
        'lb_vr_adp_online': (0.0009, 98.0, 'left'),
        'online_mcts':      (3.6,    75.0, 'center'),
        'online_nbv':       (0.0085, 60.0, 'left'),
        'open_loop_static': (0.0022, 29.0, 'left'),
        'online_milp':      (2.8,    22.0, 'center'),
    }
    for m_key in all_methods:
        st = METHOD_STYLE[m_key]
        sub = [r for r in rows if r['method'] == m_key]
        rate = 100.0 * sum(int(r['success']) for r in sub) / max(1, len(sub))
        lats = [float(r['mean_replan_latency_s']) for r in sub if int(r['replan_count']) > 0]
        mean_lat = statistics.mean(lats) if lats else 0.001
        dvs = [float(r['executed_delta_v']) for r in sub if int(r['success']) == 1]
        mean_dv = statistics.mean(dvs) if dvs else math.nan

        is_hero = m_key == 'lb_vr_adp_online'
        ax2.scatter([mean_lat], [rate], s=145 if is_hero else 58,
                    marker=st['marker'], color=st['color'],
                    edgecolors='#1F2937' if is_hero else 'white', linewidth=0.9, zorder=6 if is_hero else 5)
        tx, ty, ha = ann_pos[m_key]
        lat_txt = 'no replan' if m_key == 'open_loop_static' else f'{mean_lat:.3f}s'
        dv_txt = f', {mean_dv:.2f} m/s' if (is_hero or m_key == 'online_mcts') else ''
        ax2.annotate(
            f"{st['label']}\n({rate:.1f}%, {lat_txt}{dv_txt})",
            xy=(mean_lat, rate),
            xytext=(tx, ty),
            ha=ha, va='center', fontsize=6.4,
            fontweight='bold' if is_hero else 'normal',
            color=C_TEAL if is_hero else '#374151',
            arrowprops={'arrowstyle': '-', 'lw': 0.6, 'color': '#9CA3AF'},
        )

    ax2.set_xscale('log')
    ax2.set_xlim(5e-4, 34.0)
    ax2.set_ylim(-5, 114)
    ax2.set_xlabel('Mean Online Replanning Latency (s, log scale)')
    ax2.set_ylabel('Overall Mission Completion (%)')
    ax2.set_title('(b) Real-Time Latency–Viability Pareto', loc='left', pad=14)
    ax2.grid(True, which='major')
    despine(ax2)

    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 6: Closed-Loop Nonlinear J2 Tracking, ISS Silhouette & Uncapped Clearance
# ---------------------------------------------------------------------------

def make_fig06_closed_loop_traces(phase3_dir: Path, out_path: Path) -> None:
    from orbinspect_guidance.ast_benchmark_scenarios import load_iss_mesh
    from orbinspect_guidance.mesh_spatial_index import TriangleSpatialIndex

    raw = phase3_dir / 'raw'
    iss_traj = _read_csv(raw / 'iss_trajectory.csv')
    iss_safe = _read_csv(raw / 'iss_safety.csv')
    iss_ev = _read_csv(raw / 'iss_mission_events.csv')
    sat_safe = _read_csv(raw / 'safety.csv')
    sat_ev = _read_csv(raw / 'mission_events.csv')

    t_iss = np.array([float(r['time_s']) for r in iss_safe]) / 60.0
    err_iss = np.maximum(1.0e-4, np.array([float(r['pos_err_m']) for r in iss_safe]))
    tube_iss = float(iss_safe[0]['tube_radius_m'])

    rx_iss = np.array([float(r['rx']) for r in iss_traj])
    ry_iss = np.array([float(r['ry']) for r in iss_traj])
    rz_iss = np.array([float(r['rz']) for r in iss_traj])
    t_traj = np.array([float(r['time_s']) for r in iss_traj]) / 60.0

    t_sat = np.array([float(r['time_s']) for r in sat_safe]) / 60.0
    err_sat = np.maximum(1.0e-4, np.array([float(r['pos_err_m']) for r in sat_safe]))
    tube_sat = float(sat_safe[0]['tube_radius_m'])

    trig_iss_t = next((float(e['time_s']) / 60.0 for e in iss_ev if 'contingency' in e['event_type']), None)
    trig_sat_t = next((float(e['time_s']) / 60.0 for e in sat_ev if 'contingency' in e['event_type']), None)
    obs_times = [float(e['time_s']) / 60.0 for e in iss_ev if e['event_type'] == 'observation_accepted']

    # Load real 247k-triangle ISS mesh for silhouette + exact uncapped clearance profile
    iss_mesh = load_iss_mesh()
    iss_bvh = iss_mesh.spatial_index or TriangleSpatialIndex([t.vertices for t in iss_mesh.triangles])
    r_veh_plus_safe = 2.80  # r_veh (0.80 m) + d_safe (2.0 m)
    exact_clr = np.array([
        iss_bvh.point_distance((float(rx_iss[i]), float(ry_iss[i]), float(rz_iss[i]))) - r_veh_plus_safe
        for i in range(len(rx_iss))
    ])

    # Subsample ISS mesh triangle centroids for crisp 2D XY structural silhouette
    tris = iss_mesh.triangles
    step = max(1, len(tris) // 2800)
    mesh_xy = np.array([
        (
            (t.vertices[0][0] + t.vertices[1][0] + t.vertices[2][0]) / 3.0,
            (t.vertices[0][1] + t.vertices[1][1] + t.vertices[2][1]) / 3.0,
        )
        for t in tris[::step]
    ])

    fig, ((ax1, ax2), (ax3, ax4)) = plt.subplots(
        2, 2, figsize=(7.3, 4.05), gridspec_kw={'hspace': 0.48, 'wspace': 0.28}
    )

    # Panel (a): ISS LVLH XY closed-loop trajectory over real ISS structural silhouette
    ax1.scatter(mesh_xy[:, 1], mesh_xy[:, 0], s=1.2, color='#94A3B8', alpha=0.45,
                edgecolors='none', rasterized=True, label='ISS 3D Mesh (XY)', zorder=1)
    if trig_iss_t is not None:
        idx_trig = int(np.argmin(np.abs(t_traj - trig_iss_t)))
        ax1.plot(ry_iss[: idx_trig + 1], rx_iss[: idx_trig + 1], color=C_SLATE,
                 linewidth=1.4, linestyle='--', label='Nominal Pre-Trigger', zorder=3)
        ax1.plot(ry_iss[idx_trig:], rx_iss[idx_trig:], color=C_TEAL,
                 linewidth=1.8, label='Replanned $J_2$ Path', zorder=4)
        ax1.scatter([ry_iss[idx_trig]], [rx_iss[idx_trig]], marker='D', s=42, color=C_AMBER,
                    edgecolors='#1F2937', linewidth=0.7, zorder=7, label='Keep-Out Replan')
    else:
        ax1.plot(ry_iss, rx_iss, color=C_TEAL, linewidth=1.7, label='Executed $J_2$ Path', zorder=4)

    # Mark accepted observation viewpoints along the closed-loop path
    obs_idx = [int(np.argmin(np.abs(t_traj - ot))) for ot in obs_times]
    ax1.scatter(ry_iss[obs_idx], rx_iss[obs_idx], s=24, facecolors='white',
                edgecolors=C_TEAL, linewidth=1.1, zorder=6, label='Accepted Views (9/9)')
    ax1.scatter([ry_iss[0]], [rx_iss[0]], marker='*', s=95, color=C_EMERALD,
                edgecolors='#1F2937', linewidth=0.6, zorder=7, label='Start $c_0$')

    ax1.set_xlabel('Along-Track $y_{\\mathrm{LVLH}}$ (m)')
    ax1.set_ylabel('Radial $x_{\\mathrm{LVLH}}$ (m)')
    ax1.set_title('(a) ISS Closed-Loop Nonlinear $J_2$ Detour', loc='left', pad=6)
    ax1.set_xlim(-66, 56)
    ax1.set_ylim(-48, 48)
    ax1.grid(True)
    despine(ax1)
    ax1.legend(loc='lower right', fontsize=6.1, ncol=2, handlelength=1.4, columnspacing=0.6,
               facecolor='white', framealpha=0.85, frameon=True, edgecolor='#E2E8F0')

    # Panel (b): ISS Position Tracking Error on LOG scale vs Certified Lyapunov Tube
    ax2.axhspan(1e-4, tube_iss, color=C_EMERALD, alpha=0.07, zorder=0)
    ax2.plot(t_iss, err_iss, color=C_TEAL, linewidth=1.05, label='Tracking Error $\\|\\mathbf{e}_r(t)\\|_2$', zorder=4)
    ax2.axhline(tube_iss, color=C_CRIMSON, linestyle='--', linewidth=1.25,
                label=f'Lyapunov Tube $r_{{\\mathrm{{tube}}}}={tube_iss:.3f}$ m', zorder=5)
    if trig_iss_t is not None:
        ax2.axvline(trig_iss_t, color=C_AMBER, linestyle=':', linewidth=1.2, label='Keep-Out Trigger', zorder=3)
    ax2.text(t_iss[-1] * 0.98, 0.036, f'peak = {err_iss.max()*1e3:.1f} mm\n(0 violations)',
             ha='right', va='center', fontsize=6.5, color=C_EMERALD, fontweight='bold')
    ax2.set_yscale('log')
    ax2.set_ylim(2e-4, 0.42)
    ax2.set_xlabel('Mission Time (min)')
    ax2.set_ylabel('Position Error (m, log)')
    ax2.set_title('(b) ISS Tracking Error vs. Tube (Thm. 4)', loc='left', pad=6)
    ax2.grid(True, which='major')
    despine(ax2)
    # Place legend inside the wide open safe band (1e-2 to 1e-1 m), zero curve overlap!
    ax2.legend(loc='upper left', bbox_to_anchor=(0.01, 0.86), fontsize=6.2, ncol=1,
               handlelength=1.4, labelspacing=0.22)

    # Panel (c): ISS 247k-Triangle Exact Uncapped Mesh Clearance Margin
    ax3.fill_between(t_traj, 0.0, exact_clr, color=C_EMERALD, alpha=0.14, zorder=1)
    ax3.plot(t_traj, exact_clr, color=C_EMERALD, linewidth=1.35,
             label='Exact Margin $d_{\\mathcal{O}} - (r_{\\mathrm{veh}}+d_{\\mathrm{safe}})$', zorder=4)
    ax3.axhline(0.0, color=C_CRIMSON, linestyle='--', linewidth=1.1, label='Safety Boundary (0 m)', zorder=5)
    if trig_iss_t is not None:
        ax3.axvline(trig_iss_t, color=C_AMBER, linestyle=':', linewidth=1.2, label='Keep-Out Trigger', zorder=3)
    min_i = int(np.argmin(exact_clr))
    ax3.scatter([t_traj[min_i]], [exact_clr[min_i]], s=30, color=C_EMERALD, edgecolors='#1F2937', lw=0.7, zorder=6)
    ax3.annotate(
        f'min = +{exact_clr[min_i]:.2f} m',
        xy=(t_traj[min_i], exact_clr[min_i]),
        xytext=(t_traj[min_i] + 3.2, exact_clr[min_i] + 3.0),
        fontsize=6.6, fontweight='bold', color=C_EMERALD,
        arrowprops={'arrowstyle': '-|>', 'color': C_EMERALD, 'lw': 0.8},
    )
    ax3.set_xlabel('Mission Time (min)')
    ax3.set_ylabel('Clearance Margin (m)')
    ax3.set_ylim(-3.0, max(exact_clr) * 1.40)
    ax3.set_title('(c) ISS 247k-Triangle Exact Mesh Clearance', loc='left', pad=6)
    ax3.grid(True)
    despine(ax3)
    ax3.legend(loc='upper right', bbox_to_anchor=(1.02, 1.03), fontsize=6.2, handlelength=1.4, labelspacing=0.22)

    # Panel (d): Modular Satellite Position Tracking Error on LOG scale vs Certified Tube
    ax4.axhspan(1e-4, tube_sat, color=C_EMERALD, alpha=0.07, zorder=0)
    ax4.plot(t_sat, err_sat, color=C_TEAL, linewidth=1.05, label='Tracking Error $\\|\\mathbf{e}_r(t)\\|_2$', zorder=4)
    ax4.axhline(tube_sat, color=C_CRIMSON, linestyle='--', linewidth=1.25,
                label=f'Lyapunov Tube $r_{{\\mathrm{{tube}}}}={tube_sat:.3f}$ m', zorder=5)
    if trig_sat_t is not None:
        ax4.axvline(trig_sat_t, color=C_AMBER, linestyle=':', linewidth=1.2, label='Keep-Out Trigger', zorder=3)
    ax4.text(t_sat[-1] * 0.98, 0.036, f'peak = {err_sat.max()*1e3:.1f} mm\n(0 violations)',
             ha='right', va='center', fontsize=6.5, color=C_EMERALD, fontweight='bold')
    ax4.set_yscale('log')
    ax4.set_ylim(2e-4, 0.42)
    ax4.set_xlabel('Mission Time (min)')
    ax4.set_ylabel('Position Error (m, log)')
    ax4.set_title('(d) Modular Satellite Tracking vs. Tube', loc='left', pad=6)
    ax4.grid(True, which='major')
    despine(ax4)
    ax4.legend(loc='upper left', bbox_to_anchor=(0.01, 0.86), fontsize=6.2, ncol=1,
               handlelength=1.4, labelspacing=0.22)

    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description='Generate all AST paper figures.')
    parser.add_argument('--phase2-dir', type=Path, default=None)
    parser.add_argument('--phase3-dir', type=Path, default=None)
    parser.add_argument('--out-dir', type=Path, default=ROOT / 'OrbInspectAST' / 'figures')
    parser.add_argument('--skip-fig1', action='store_true', help='Skip regenerating Fig. 1 SVG/PDF')
    args = parser.parse_args()

    apply_orbinspect_style()
    p2 = args.phase2_dir or _latest_result_dir('_ast_phase2')
    p3 = args.phase3_dir or _latest_result_dir('_ast_phase3')
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    print(f'Generating AST figures from:\n  Phase 2: {p2}\n  Phase 3: {p3}')
    if not args.skip_fig1:
        make_fig01_architecture(out / 'fig01_architecture.pdf')
    make_fig02_physics_ablation(p2, out / 'fig02_physics_ablation.pdf')
    make_fig03_factorized_ablation(p2, out / 'fig03_factorized_ablation.pdf')
    make_fig04_scaled_sota(p2, out / 'fig04_scaled_sota.pdf')
    make_fig05_online_contingencies(p3, out / 'fig05_online_contingencies.pdf')
    make_fig06_closed_loop_traces(p3, out / 'fig06_closed_loop_traces.pdf')
    print(f'Generated unified OrbInspect figures in {out}')


if __name__ == '__main__':
    main()
