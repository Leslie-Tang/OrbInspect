"""Generate upgraded Fig 3(c) showing true single-search per-expansion monotonic bounds."""

from __future__ import annotations

import csv
from pathlib import Path
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools' / 'paper'))
from generate_ast_figures import C_BLUE, C_GREEN, C_ORANGE, apply_aegis_style


def main() -> None:
    apply_aegis_style()
    trace_csv = (
        ROOT
        / 'data'
        / 'results'
        / '20261215_165729_cja_supplemental'
        / 'raw'
        / 'single_search_trace.csv'
    )
    rows = list(csv.DictReader(trace_csv.open(encoding='utf-8')))

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(3.42, 1.30), gridspec_kw={'width_ratios': [1.05, 1.15], 'wspace': 0.34}
    )

    # Left: Single-search monotonic (L_i, U_i) vs expansion index i on M12_K5 seed 602
    sub12 = [r for r in rows if r['tier'] == 'M12_K5' and r['seed'] == '602' and r['U'] and r['L']]
    ex = [max(1, int(r['expansion'])) for r in sub12]
    u_vals = [float(r['U']) for r in sub12]
    l_vals = [float(r['L']) for r in sub12]
    ax1.step(ex, u_vals, where='post', color=C_BLUE, lw=1.25, label=r'$U_i$ (incumbent)')
    ax1.step(ex, l_vals, where='post', color=C_GREEN, lw=1.25, ls='--', label=r'$L_i$ (cert. LB)')
    ax1.fill_between(ex, l_vals, u_vals, step='post', color=C_GREEN, alpha=0.12)
    ax1.set_xscale('log')
    ax1.set_xlabel(r'Expansions $i$ ($M{=}12$)')
    ax1.set_ylabel('Cost Bound')
    ax1.set_ylim(18, 45)
    ax1.grid(True, which='major', ls='--', lw=0.4, color='#D8DCE2')
    ax1.legend(
        loc='lower center',
        bbox_to_anchor=(0.5, 1.02),
        ncol=2,
        frameon=False,
        fontsize=5.3,
        columnspacing=0.45,
        handlelength=1.05,
    )

    # Right: Single-search monotonic eps_gap_i vs elapsed time across all 3 scales
    cfgs = [
        ('M12_K5', '602', r'$M{=}12$', C_GREEN, '-'),
        ('M18_K6', '612', r'$M{=}18$', C_ORANGE, '--'),
        ('M33_K9', '101', r'$M{=}33$', C_BLUE, '-.'),
    ]
    for tier, seed, lbl, col, ls in cfgs:
        sub = [r for r in rows if r['tier'] == tier and r['seed'] == seed and r['eps_gap']]
        ts = [max(0.001, float(r['elapsed_s'])) for r in sub]
        gs = [float(r['eps_gap']) for r in sub]
        ax2.step(ts, gs, where='post', color=col, ls=ls, lw=1.2, label=lbl)
    ax2.axvline(0.25, color=C_BLUE, ls=':', lw=0.8)
    ax2.text(0.28, 2.38, '0.25 s', fontsize=5.3, color=C_BLUE, ha='left', va='top')
    ax2.set_xscale('log')
    ax2.set_xlim(0.003, 2.5)
    ax2.set_ylim(-0.05, 2.55)
    ax2.set_xlabel('Elapsed Time (s)')
    ax2.set_ylabel(r'$\varepsilon_{\mathrm{gap},i}$')
    ax2.grid(True, which='major', ls='--', lw=0.4, color='#D8DCE2')
    ax2.legend(
        loc='lower center',
        bbox_to_anchor=(0.5, 1.02),
        ncol=3,
        frameon=False,
        fontsize=5.3,
        columnspacing=0.40,
        handlelength=1.0,
    )

    out_pdf = ROOT / 'OrbInspectCJA' / 'figures' / 'subfigs' / 'fig03c_anytime_gap.pdf'
    fig.savefig(out_pdf, bbox_inches='tight', dpi=300)
    plt.close(fig)
    print('Saved', out_pdf)


if __name__ == '__main__':
    main()
