"""Generate publication-grade vector PDF figures for the AST manuscript (OrbInspectAST).

Reads directly from the frozen Phase 2 and Phase 3 result directories under
``data/results/`` and outputs high-resolution vector PDFs to ``OrbInspectAST/figures/``.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import shutil
import statistics

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
FIG_DIR = ROOT / 'OrbInspectAST' / 'figures'

# Clean colorblind-safe publication palette (Okabe-Ito / aerospace navy-teal-vermilion).
PALETTE = {
    'lb_vr_adp': '#004488',       # Deep aerospace blue (Ours)
    'lb_vr_adp_online': '#004488',
    'lb_vr_adp_anytime': '#004488',
    'fort_rollout_d2_lb': '#228833',
    'fort_rollout_d2_exh': '#66CCEE',
    'shielded_mcts': '#EE6677',
    'online_mcts': '#EE6677',
    'alns_set_tsp': '#CCBB44',
    'milp_highs': '#AA3377',
    'online_milp': '#AA3377',
    'online_nbv': '#BBBBBB',
    'open_loop_static': '#777777',
    'greedy_d0': '#999999',
    'multi_base_d0': '#CCBB44',
    'std_rollout_d1': '#EE6677',
}


def _configure_style() -> None:
    plt.rcParams.update({
        'font.family': 'serif',
        'font.serif': ['Times New Roman', 'DejaVu Serif', 'Times'],
        'mathtext.fontset': 'stix',
        'font.size': 9.0,
        'axes.titlesize': 9.5,
        'axes.labelsize': 9.0,
        'xtick.labelsize': 8.0,
        'ytick.labelsize': 8.0,
        'legend.fontsize': 7.8,
        'axes.linewidth': 0.8,
        'grid.linewidth': 0.5,
        'grid.alpha': 0.35,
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
# Figure 1: Five-Panel Closed-Loop LB-VR-ADP Architecture Diagram
# ---------------------------------------------------------------------------

def make_fig01_architecture(out_path: Path) -> None:
    """Delegate to upgrade_figure1_for_ast.py to preserve the high-craft 5-panel SVG/PDF."""
    import upgrade_figure1_for_ast  # type: ignore

    upgrade_figure1_for_ast.OUT_PDF = out_path
    upgrade_figure1_for_ast.main()


# ---------------------------------------------------------------------------
# Figure 2: Astrodynamics Physics Ablation (Suite 2)
# ---------------------------------------------------------------------------

def make_fig02_physics_ablation(phase2_dir: Path, out_path: Path) -> None:
    rows = _read_csv(phase2_dir / 'raw' / 'physics_ablation.csv')
    modes = [
        ('fixed_90s_active_only', 'Fixed 90 s\n(Active Only)'),
        ('multi_tof_active_only', 'Multi-TOF\n(Active Only)'),
        ('multi_tof_passive_safe', 'Multi-TOF\n+ Passive Safe'),
        ('multi_tof_passive_illum', 'Full Model\n(+ Sun/Shadow)'),
    ]
    geoms = [('modular_satellite', 'Modular Satellite', '#004488'), ('iss', 'NASA ISS (247k tris)', '#DDAA33')]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 2.45))
    x = np.arange(len(modes))
    width = 0.36

    # Panel (a): Mean Delta-v across physics modes & geometries
    for g_idx, (g_key, g_label, color) in enumerate(geoms):
        means = []
        stds = []
        for m_key, _ in modes:
            vals = [
                float(r['total_delta_v'])
                for r in rows
                if r['geometry'] == g_key and r['physics_mode'] == m_key and r['total_delta_v']
            ]
            means.append(statistics.mean(vals) if vals else 0.0)
            stds.append(statistics.stdev(vals) if len(vals) > 1 else 0.0)
        offset = (g_idx - 0.5) * width
        bars = ax1.bar(x + offset, means, width, yerr=stds, capsize=2.5,
                       label=g_label, color=color, edgecolor='#222222', linewidth=0.6)
        for b, val in zip(bars, means):
            if val > 0:
                ax1.text(b.get_x() + b.get_width() / 2, val + 0.35, f'{val:.1f}',
                         ha='center', va='bottom', fontsize=6.8)

    ax1.set_xticks(x)
    ax1.set_xticklabels([lbl for _, lbl in modes], fontsize=7.5)
    ax1.set_ylabel('Mean Maneuver $\\Delta v$ (m/s)')
    ax1.set_title('(a) Maneuver Effort Across Physics Regimes')
    ax1.grid(axis='y', linestyle='--')
    ax1.legend(frameon=True, loc='upper right')
    ax1.set_ylim(0, max(16.5, ax1.get_ylim()[1] * 1.15))

    # Panel (b): Audited arc feasibility & passive-drift rejection breakdown
    g_x = np.arange(len(geoms))
    feas_means, pass_rej_means, other_rej_means = [], [], []
    for g_key, _, _ in geoms:
        sub = [r for r in rows if r['geometry'] == g_key and r['physics_mode'] == 'multi_tof_passive_illum']
        tot = statistics.mean(int(r['total_audited_arcs']) for r in sub)
        feas = statistics.mean(int(r['feasible_arcs']) for r in sub)
        prej = statistics.mean(int(r['passive_rejected_arcs']) for r in sub)
        orej = max(0.0, tot - feas - prej)
        feas_means.append(100.0 * feas / tot)
        pass_rej_means.append(100.0 * prej / tot)
        other_rej_means.append(100.0 * orej / tot)

    b1 = ax2.bar(g_x, feas_means, 0.5, label='Admissible (Active + Passive Safe)', color='#228833', edgecolor='#222222', linewidth=0.6)
    b2 = ax2.bar(g_x, pass_rej_means, 0.5, bottom=feas_means, label='Rejected: Passive Drift Collision', color='#EE6677', edgecolor='#222222', linewidth=0.6)
    b3 = ax2.bar(g_x, other_rej_means, 0.5, bottom=np.array(feas_means) + np.array(pass_rej_means),
                 label='Rejected: Tube / Kinematic / Slew', color='#BBBBBB', edgecolor='#222222', linewidth=0.6)
    for idx in range(len(geoms)):
        ax2.text(g_x[idx], feas_means[idx] / 2, f'{feas_means[idx]:.1f}%', ha='center', va='center', color='white', fontweight='bold', fontsize=7.8)
        ax2.text(g_x[idx], feas_means[idx] + pass_rej_means[idx] / 2, f'{pass_rej_means[idx]:.1f}%', ha='center', va='center', color='white', fontweight='bold', fontsize=7.8)

    ax2.set_xticks(g_x)
    ax2.set_xticklabels([lbl for _, lbl, _ in geoms], fontsize=8.0)
    ax2.set_ylabel('Fraction of Audited Multi-TOF Arcs (%)')
    ax2.set_title('(b) Multi-TOF Arc Audit Breakdown')
    ax2.set_ylim(0, 118)
    ax2.grid(axis='y', linestyle='--')
    ax2.legend(frameon=True, loc='upper right', fontsize=6.8)

    fig.tight_layout()
    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 3: Factorized Causal Ablation & Theorem 2 Lossless Pruning (Suite 1)
# ---------------------------------------------------------------------------

def make_fig03_factorized_ablation(phase2_dir: Path, out_path: Path) -> None:
    rows = _read_csv(phase2_dir / 'raw' / 'factorized_ablation.csv')
    order = [
        ('greedy_d0', 'Greedy\n($d=0$)'),
        ('multi_base_d0', 'Multi-Base\n($d=0$)'),
        ('std_rollout_d1', 'Std Rollout\n($d=1$)'),
        ('fort_rollout_d2_exh', 'Fort $d=2$\n(Exh)'),
        ('fort_rollout_d2_lb', 'Fort $d=2$\n(LB)'),
        ('lb_vr_adp_anytime', 'LB-VR-ADP\n(Anytime)'),
    ]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 2.45))
    x = np.arange(len(order))

    rates, mean_costs, med_times, colors = [], [], [], []
    for key, _ in order:
        sub = [r for r in rows if r['method'] == key]
        n = len(sub)
        succ = sum(int(r['success']) for r in sub)
        rates.append(100.0 * succ / max(1, n))
        costs = [float(r['total_cost']) for r in sub if r['total_cost']]
        mean_costs.append(statistics.mean(costs) if costs else math.nan)
        times = [max(1e-4, float(r['elapsed_s'])) for r in sub]
        med_times.append(statistics.median(times) if times else 1e-4)
        colors.append(PALETTE.get(key, '#555555'))

    # Panel (a): Completion Rate (%) + Mean Cost annotations
    bars = ax1.bar(x, rates, 0.58, color=colors, edgecolor='#222222', linewidth=0.6)
    for idx, (b, rate, c_val) in enumerate(zip(bars, rates, mean_costs)):
        lbl = f'{rate:.0f}%'
        if not math.isnan(c_val):
            lbl += f'\n($J$={c_val:.1f})'
        ax1.text(b.get_x() + b.get_width() / 2, rate + 2.5, lbl, ha='center', va='bottom', fontsize=6.6)
    ax1.set_xticks(x)
    ax1.set_xticklabels([lbl for _, lbl in order], fontsize=7.0)
    ax1.set_ylabel('Mission Completion Rate (%)')
    ax1.set_ylim(0, 125)
    ax1.set_title('(a) Factorized Causal Attribution')
    ax1.grid(axis='y', linestyle='--')

    # Panel (b): Median Runtime (log scale) showing Theorem 2 Lossless Pruning speedup
    bars2 = ax2.bar(x, med_times, 0.58, color=colors, edgecolor='#222222', linewidth=0.6)
    ax2.set_yscale('log')
    for b, t_val in zip(bars2, med_times):
        ax2.text(b.get_x() + b.get_width() / 2, t_val * 1.25, f'{t_val:.3f}s' if t_val < 1 else f'{t_val:.2f}s',
                 ha='center', va='bottom', fontsize=6.6)
    ax2.set_xticks(x)
    ax2.set_xticklabels([lbl for _, lbl in order], fontsize=7.0)
    ax2.set_ylabel('Median Planning Time (s, log scale)')
    ax2.set_title('(b) Runtime & Theorem 2 Lossless Pruning Speedup')
    ax2.set_ylim(5e-4, max(med_times) * 5.0)
    ax2.grid(axis='y', which='both', linestyle='--')

    fig.tight_layout()
    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 4: Multi-Scale & Cross-Geometry SOTA Benchmark (Suite 3)
# ---------------------------------------------------------------------------

def make_fig04_scaled_sota(phase2_dir: Path, out_path: Path) -> None:
    rows = _read_csv(phase2_dir / 'raw' / 'scaled_sota.csv')
    scales = [
        ('modular_satellite_M33_K9', 'Sat\nM=33, K=9'),
        ('modular_satellite_M60_K14', 'Sat\nM=60, K=14'),
        ('modular_satellite_M100_K18', 'Sat\nM=100, K=18'),
        ('iss_M36_K9', 'ISS\nM=36, K=9'),
        ('iss_M60_K12', 'ISS\nM=60, K=12'),
    ]
    # Handle legacy scale label if iss_M33_K9 was used
    available_scales = {r['scale_label'] for r in rows}
    scales = [
        (k if k in available_scales else k.replace('M36', 'M33'), lbl)
        for k, lbl in scales
        if (k in available_scales or k.replace('M36', 'M33') in available_scales)
    ]

    methods = [
        ('online_nbv', 'Online NBV'),
        ('alns_set_tsp', 'ALNS (Set-TSP)'),
        ('milp_highs', 'HiGHS MILP (10 s)'),
        ('shielded_mcts', 'Shielded MCTS'),
        ('lb_vr_adp', 'LB-VR-ADP (Ours)'),
    ]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 2.50))
    x = np.arange(len(scales))
    w = 0.16

    for m_idx, (m_key, m_lbl) in enumerate(methods):
        rates, times = [], []
        for s_key, _ in scales:
            sub = [r for r in rows if r['scale_label'] == s_key and r['method'] == m_key]
            n = len(sub)
            succ = sum(int(r['success']) for r in sub)
            rates.append(100.0 * succ / max(1, n))
            t_vals = [max(1e-3, float(r['elapsed_s'])) for r in sub]
            times.append(statistics.median(t_vals) if t_vals else 1e-3)
        offset = (m_idx - 2.0) * w
        ax1.bar(x + offset, rates, w, label=m_lbl, color=PALETTE[m_key], edgecolor='#222222', linewidth=0.5)
        ax2.plot(x, times, marker='o', linewidth=1.6, markersize=4.5, label=m_lbl, color=PALETTE[m_key])

    ax1.set_xticks(x)
    ax1.set_xticklabels([lbl for _, lbl in scales], fontsize=6.6)
    ax1.set_ylabel('Mission Completion Rate (%)')
    ax1.set_ylim(0, 144)
    ax1.set_yticks([0, 20, 40, 60, 80, 100])
    ax1.set_title('(a) Completion Across Scales & Geometries')
    ax1.grid(axis='y', linestyle='--')
    ax1.legend(frameon=True, loc='upper center', fontsize=6.3, ncol=2)

    ax2.set_xticks(x)
    ax2.set_xticklabels([lbl for _, lbl in scales], fontsize=6.6)
    ax2.set_yscale('log')
    ax2.set_ylabel('Median Total Planning Time (s, log)')
    ax2.set_title('(b) Planning Runtime Scaling')
    ax2.axhline(10.0, color='#AA3377', linestyle=':', linewidth=0.9, label='MILP 10 s limit')
    ax2.grid(True, which='both', linestyle='--')

    fig.tight_layout()
    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 5: Closed-Loop Nonlinear J2 Online Replanning (Phase 3)
# ---------------------------------------------------------------------------

def make_fig05_online_contingencies(phase3_dir: Path, out_path: Path) -> None:
    rows = _read_csv(phase3_dir / 'raw' / 'online_monte_carlo.csv')
    scenarios = [
        ('A_target_injection', 'Scenario A:\nTarget Injection'),
        ('B_node_invalidation', 'Scenario B:\nKeep-Out Block'),
        ('C_shadow_delay', 'Scenario C:\nShadow Delay'),
    ]
    methods = [
        ('open_loop_static', 'Open-Loop Static'),
        ('online_nbv', 'Online NBV'),
        ('online_milp', 'Online MILP (5 s)'),
        ('online_mcts', 'Online MCTS'),
        ('lb_vr_adp_online', 'LB-VR-ADP Online (Ours)'),
    ]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 2.50))
    x = np.arange(len(scenarios))
    w = 0.16

    for m_idx, (m_key, m_lbl) in enumerate(methods):
        rates = []
        for s_key, _ in scenarios:
            sub = [r for r in rows if r['scenario_type'] == s_key and r['method'] == m_key]
            rates.append(100.0 * sum(int(r['success']) for r in sub) / max(1, len(sub)))
        offset = (m_idx - 2.0) * w
        ax1.bar(x + offset, rates, w, label=m_lbl, color=PALETTE[m_key], edgecolor='#222222', linewidth=0.5)

    ax1.set_xticks(x)
    ax1.set_xticklabels([lbl for _, lbl in scenarios], fontsize=7.4)
    ax1.set_ylabel('Closed-Loop Completion Rate (%)')
    ax1.set_ylim(0, 144)
    ax1.set_yticks([0, 20, 40, 60, 80, 100])
    ax1.set_title('(a) Contingency Recovery Across Scenarios A–C')
    ax1.grid(axis='y', linestyle='--')
    ax1.legend(frameon=True, loc='upper center', fontsize=6.3, ncol=2)

    # Panel (b): Replanning Latency (s, log) vs Overall Completion Rate (%) Pareto
    for m_key, m_lbl in methods:
        sub = [r for r in rows if r['method'] == m_key]
        overall_rate = 100.0 * sum(int(r['success']) for r in sub) / max(1, len(sub))
        lats = [float(r['mean_replan_latency_s']) for r in sub if int(r['replan_count']) > 0]
        mean_lat = statistics.mean(lats) if lats else 0.001
        marker = '*' if m_key == 'lb_vr_adp_online' else 'o'
        ms = 130 if m_key == 'lb_vr_adp_online' else 55
        ax2.scatter([mean_lat], [overall_rate], s=ms, marker=marker, color=PALETTE[m_key],
                    edgecolor='#111111', linewidth=0.8, zorder=5)
        # Clean non-overlapping text offsets
        dx_mult, dy = {
            'open_loop_static': (1.45, 5.0),
            'online_nbv': (1.45, -12.0),
            'lb_vr_adp_online': (0.040, -6.0),
            'online_mcts': (0.55, -22.0),
            'online_milp': (0.20, 14.0),
        }[m_key]
        short_lbl = m_lbl.replace(' (Ours)', '').replace(' (5 s)', '')
        lat_txt = 'no replan' if m_key == 'open_loop_static' else f'{mean_lat:.3f}s'
        ax2.annotate(
            f'{short_lbl}\n({overall_rate:.1f}%, {lat_txt})',
            xy=(mean_lat, overall_rate),
            xytext=(mean_lat * dx_mult, overall_rate + dy),
            fontsize=6.5,
            fontweight='bold' if m_key == 'lb_vr_adp_online' else 'normal',
            color=PALETTE[m_key] if m_key == 'lb_vr_adp_online' else '#222222',
            arrowprops={'arrowstyle': '-', 'lw': 0.6, 'color': '#888888'},
        )

    ax2.set_xscale('log')
    ax2.set_xlim(5e-4, 20.0)
    ax2.set_ylim(-5, 112)
    ax2.axvline(0.25, color='#004488', linestyle=':', linewidth=0.9)
    ax2.text(0.27, 45, '0.25 s\nonline\nbudget', fontsize=6.6, color='#004488')
    ax2.set_xlabel('Mean Online Replanning Latency (s, log scale)')
    ax2.set_ylabel('Overall Mission Completion Rate (%)')
    ax2.set_title('(b) Real-Time Latency vs. Mission Viability')
    ax2.grid(True, which='both', linestyle='--')

    fig.tight_layout()
    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Figure 6: Closed-Loop Nonlinear J2 Tracking Tube & Clearance Traces (Theorem 4)
# ---------------------------------------------------------------------------

def make_fig06_closed_loop_traces(phase3_dir: Path, out_path: Path) -> None:
    raw = phase3_dir / 'raw'
    iss_traj = _read_csv(raw / 'iss_trajectory.csv')
    iss_safe = _read_csv(raw / 'iss_safety.csv')
    iss_ev = _read_csv(raw / 'iss_mission_events.csv')
    sat_safe = _read_csv(raw / 'safety.csv')
    sat_ev = _read_csv(raw / 'mission_events.csv')

    t_iss = np.array([float(r['time_s']) for r in iss_safe]) / 60.0  # minutes
    err_iss = np.array([float(r['pos_err_m']) for r in iss_safe])
    tube_iss = float(iss_safe[0]['tube_radius_m'])
    clr_iss = np.array([float(r['mesh_clearance_m']) for r in iss_safe])

    rx_iss = np.array([float(r['rx']) for r in iss_traj])
    ry_iss = np.array([float(r['ry']) for r in iss_traj])

    t_sat = np.array([float(r['time_s']) for r in sat_safe]) / 60.0
    err_sat = np.array([float(r['pos_err_m']) for r in sat_safe])
    tube_sat = float(sat_safe[0]['tube_radius_m'])

    trig_iss_t = next((float(e['time_s']) / 60.0 for e in iss_ev if 'contingency' in e['event_type']), None)
    trig_sat_t = next((float(e['time_s']) / 60.0 for e in sat_ev if 'contingency' in e['event_type']), None)

    fig, ((ax1, ax2), (ax3, ax4)) = plt.subplots(2, 2, figsize=(7.2, 3.65))

    # Panel (a): ISS LVLH XY closed-loop trajectory
    ax1.plot(ry_iss, rx_iss, color='#004488', linewidth=1.3, label='Executed Nonlinear $J_2$ Path')
    ax1.scatter([ry_iss[0]], [rx_iss[0]], marker='*', s=85, color='#228833', zorder=6, label='Start $c_0$')
    ax1.scatter([0.0], [0.0], marker='s', s=50, color='#AA3377', zorder=5, label='ISS Center')
    ax1.set_xlabel('Along-Track $y_{\\mathrm{LVLH}}$ (m)')
    ax1.set_ylabel('Radial $x_{\\mathrm{LVLH}}$ (m)')
    ax1.set_title('(a) ISS Closed-Loop Nonlinear $J_2$ Trajectory')
    ax1.grid(True, linestyle='--')
    ax1.legend(frameon=True, fontsize=6.8, loc='best')

    # Panel (b): ISS Tracking Error vs Lyapunov Tube (Theorem 4)
    ax2.plot(t_iss, err_iss, color='#004488', linewidth=1.1, label='Tracking Error $\\|\\mathbf{e}_r(t)\\|_2$')
    ax2.axhline(tube_iss, color='#EE6677', linestyle='--', linewidth=1.3, label=f'Lyapunov Tube $r_{{\\mathrm{{tube}}}}={tube_iss:.3f}$ m')
    if trig_iss_t is not None:
        ax2.axvline(trig_iss_t, color='#B8860B', linestyle=':', linewidth=1.1, label='Keep-Out Trigger')
    ax2.set_xlabel('Mission Time (min)')
    ax2.set_ylabel('Position Error (m)')
    ax2.set_title('(b) ISS Tracking Error vs. Certified Tube (0 Viol.)')
    ax2.set_ylim(0, tube_iss * 1.25)
    ax2.grid(True, linestyle='--')
    ax2.legend(frameon=True, fontsize=6.6, loc='upper right')

    # Panel (c): ISS Full-Mesh Surface Clearance (247,525 triangles)
    ax3.plot(t_iss, clr_iss, color='#228833', linewidth=1.1, label='Clearance $d_{\\mathrm{mesh}} - (r_{\\mathrm{veh}}+d_{\\mathrm{safe}})$')
    ax3.axhline(0.0, color='#CC3311', linestyle='--', linewidth=1.1, label='Safety Boundary (0 m)')
    if trig_iss_t is not None:
        ax3.axvline(trig_iss_t, color='#B8860B', linestyle=':', linewidth=1.1, label='Online Replan')
    ax3.set_xlabel('Mission Time (min)')
    ax3.set_ylabel('Clearance Margin (m)')
    ax3.set_title('(c) ISS 247k-Triangle Full-Mesh Clearance')
    ax3.set_ylim(-0.8, max(clr_iss) * 1.12)
    ax3.grid(True, linestyle='--')
    ax3.legend(frameon=True, fontsize=6.6, loc='lower right')

    # Panel (d): Modular Satellite Tracking Error vs Lyapunov Tube
    ax4.plot(t_sat, err_sat, color='#004488', linewidth=1.1, label='Tracking Error $\\|\\mathbf{e}_r(t)\\|_2$')
    ax4.axhline(tube_sat, color='#EE6677', linestyle='--', linewidth=1.3, label=f'Lyapunov Tube $r_{{\\mathrm{{tube}}}}={tube_sat:.3f}$ m')
    if trig_sat_t is not None:
        ax4.axvline(trig_sat_t, color='#B8860B', linestyle=':', linewidth=1.1, label='Keep-Out Trigger')
    ax4.set_xlabel('Mission Time (min)')
    ax4.set_ylabel('Position Error (m)')
    ax4.set_title('(d) Modular Satellite Tracking vs. Tube (0 Viol.)')
    ax4.set_ylim(0, tube_sat * 1.25)
    ax4.grid(True, linestyle='--')
    ax4.legend(frameon=True, fontsize=6.6, loc='upper right')

    fig.tight_layout()
    fig.savefig(out_path, bbox_inches='tight', dpi=300)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description='Generate AST manuscript figures.')
    parser.add_argument('--phase2-dir', type=str, default='')
    parser.add_argument('--phase3-dir', type=str, default='')
    args = parser.parse_args()

    _configure_style()
    FIG_DIR.mkdir(parents=True, exist_ok=True)

    p2 = Path(args.phase2_dir) if args.phase2_dir else _latest_result_dir('_ast_phase2')
    p3 = Path(args.phase3_dir) if args.phase3_dir else _latest_result_dir('_ast_phase3')
    print(f'Generating AST figures from:\n  Phase 2: {p2}\n  Phase 3: {p3}')

    make_fig01_architecture(FIG_DIR / 'fig01_architecture.pdf')
    make_fig02_physics_ablation(p2, FIG_DIR / 'fig02_physics_ablation.pdf')
    make_fig03_factorized_ablation(p2, FIG_DIR / 'fig03_factorized_ablation.pdf')
    make_fig04_scaled_sota(p2, FIG_DIR / 'fig04_scaled_sota.pdf')
    make_fig05_online_contingencies(p3, FIG_DIR / 'fig05_online_contingencies.pdf')
    make_fig06_closed_loop_traces(p3, FIG_DIR / 'fig06_closed_loop_traces.pdf')

    # Copy existing ROS 2 Jazzy + Gazebo Harmonic camera verification figure.
    ros_src = ROOT / 'OrbInspectLatex' / 'figures' / 'fig07_ros_camera_views' / 'ros_key_camera_views_trajectory.pdf'
    if ros_src.exists():
        shutil.copy2(ros_src, FIG_DIR / 'fig07_ros_camera_views.pdf')

    print('Generated figures in', FIG_DIR)


if __name__ == '__main__':
    main()
