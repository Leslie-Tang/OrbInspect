# AST Phase 2 Benchmark Summary (20261214_142350)

Total elapsed: 627.9 s

## Suite 1: Factorized Causal Ablation (8 scenarios: 5 Satellite + 3 ISS, 3-TOF, Passive-Safe + Illumination)

| Method | Success | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) | Mean Expanded | Mean Pruned | Mean Gap $\varepsilon_{\mathrm{gap}}$ |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `greedy_d0` | 0/8 | -- | -- | 0.001 | 0 | 0 | -- |
| `multi_base_d0` | 5/8 | 75.43 | 4.72 | 0.016 | 0 | 0 | 2.68 |
| `std_rollout_d1` | 2/8 | 73.74 | 5.81 | 0.010 | 3 | 0 | 1.54 |
| `fort_rollout_d2_exh` | 8/8 | 69.68 | 3.31 | 16.015 | 312 | 0 | 3.27 |
| `fort_rollout_d2_lb` | 8/8 | 69.68 | 3.31 | 16.274 | 250 | 1328 | 1.73 |
| `lb_vr_adp_anytime` | 8/8 | 67.20 | 3.06 | 0.775 | 366 | 5728 | 1.35 |

## Suite 2: Astrodynamics Physics Ablation (6 scenarios: 3 Satellite + 3 ISS, M=33, K=9)

| Physics Mode | Success | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Mean Feasible Arcs | Mean Passive Rejected |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `fixed_90s_active_only` | 6/6 | 66.80 | 9.71 | 512 | 0 |
| `multi_tof_active_only` | 6/6 | 52.35 | 4.34 | 2378 | 0 |
| `multi_tof_passive_safe` | 6/6 | 51.17 | 4.22 | 1835 | 542 |
| `multi_tof_passive_illum` | 6/6 | 65.84 | 3.50 | 2027 | 624 |

## Suite 3: Multi-Scale & Cross-Geometry SOTA Benchmark

### iss_M36_K9

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 3/5 | 0/5 | 73.74 | 5.90 | 0.006 |
| `shielded_mcts` | 5/5 | 0/5 | 69.39 | 5.42 | 1.801 |
| `alns_set_tsp` | 5/5 | 0/5 | 67.61 | 5.29 | 1.500 |
| `milp_highs` | 0/5 | 0/5 | -- | -- | 10.012 |
| `lb_vr_adp` | 5/5 | 0/5 | 68.26 | 5.43 | 0.612 |

### iss_M60_K12

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 0/5 | 0/5 | -- | -- | 0.004 |
| `shielded_mcts` | 5/5 | 0/5 | 73.90 | 6.01 | 2.001 |
| `alns_set_tsp` | 5/5 | 0/5 | 74.13 | 5.84 | 1.500 |
| `milp_highs` | 0/5 | 0/5 | -- | -- | 10.022 |
| `lb_vr_adp` | 5/5 | 0/5 | 73.50 | 6.11 | 0.779 |

### modular_satellite_M100_K18

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 2/5 | 0/5 | 81.01 | 3.26 | 0.007 |
| `shielded_mcts` | 3/5 | 0/5 | 72.97 | 2.72 | 2.602 |
| `alns_set_tsp` | 4/5 | 0/5 | 87.44 | 5.15 | 1.501 |
| `milp_highs` | 0/5 | 0/5 | -- | -- | 13.981 |
| `lb_vr_adp` | 5/5 | 0/5 | 69.05 | 2.15 | 0.871 |

### modular_satellite_M33_K9

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 5/5 | 0/5 | 79.84 | 2.90 | 0.007 |
| `shielded_mcts` | 5/5 | 0/5 | 68.34 | 2.07 | 1.801 |
| `alns_set_tsp` | 5/5 | 0/5 | 76.96 | 3.07 | 1.501 |
| `milp_highs` | 0/5 | 0/5 | -- | -- | 10.014 |
| `lb_vr_adp` | 5/5 | 0/5 | 64.25 | 1.52 | 0.671 |

### modular_satellite_M60_K14

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 2/5 | 0/5 | 84.80 | 3.18 | 0.004 |
| `shielded_mcts` | 4/5 | 0/5 | 69.87 | 2.36 | 2.201 |
| `alns_set_tsp` | 5/5 | 0/5 | 78.63 | 3.57 | 1.502 |
| `milp_highs` | 0/5 | 0/5 | -- | -- | 10.024 |
| `lb_vr_adp` | 5/5 | 0/5 | 64.67 | 1.61 | 0.750 |

## Suite 3b: Theorem 3 Anytime Suboptimality Gap Convergence

| Tier | Budget (s) | Mean $U$ | Mean $L_{\mathrm{root}}$ | Mean $\varepsilon_{\mathrm{gap}}$ | Proven Opt |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `M12_K5` | 0.01 | 38.54 | 22.05 | 0.803 | 0/3 |
| `M12_K5` | 0.02 | 38.54 | 22.52 | 0.712 | 0/3 |
| `M12_K5` | 0.05 | 38.54 | 24.80 | 0.554 | 0/3 |
| `M12_K5` | 0.10 | 38.54 | 26.59 | 0.450 | 0/3 |
| `M12_K5` | 0.25 | 38.54 | 28.58 | 0.350 | 0/3 |
| `M12_K5` | 0.50 | 38.54 | 30.29 | 0.273 | 0/3 |
| `M12_K5` | 1.00 | 38.54 | 31.86 | 0.210 | 0/3 |
| `M12_K5` | 2.00 | 38.51 | 33.66 | 0.145 | 0/3 |
| `M12_K5` | 5.00 | 38.51 | 36.40 | 0.059 | 0/3 |
| `M18_K6` | 0.01 | 41.18 | 19.28 | 1.171 | 0/3 |
| `M18_K6` | 0.02 | 41.18 | 20.31 | 1.064 | 0/3 |
| `M18_K6` | 0.05 | 41.18 | 22.54 | 0.892 | 0/3 |
| `M18_K6` | 0.10 | 41.18 | 24.15 | 0.769 | 0/3 |
| `M18_K6` | 0.25 | 41.18 | 25.77 | 0.636 | 0/3 |
| `M18_K6` | 0.50 | 41.18 | 26.47 | 0.557 | 0/3 |
| `M18_K6` | 1.00 | 41.18 | 27.69 | 0.488 | 0/3 |
| `M18_K6` | 2.00 | 40.67 | 29.46 | 0.381 | 0/3 |
| `M18_K6` | 5.00 | 40.67 | 31.24 | 0.303 | 0/3 |
| `M33_K9` | 0.01 | 71.71 | 20.76 | 2.453 | 0/3 |
| `M33_K9` | 0.02 | 70.56 | 21.26 | 2.318 | 0/3 |
| `M33_K9` | 0.05 | 70.56 | 22.19 | 2.185 | 0/3 |
| `M33_K9` | 0.10 | 71.52 | 23.38 | 2.058 | 0/3 |
| `M33_K9` | 0.25 | 71.40 | 24.81 | 1.878 | 0/3 |
| `M33_K9` | 0.50 | 71.52 | 26.15 | 1.736 | 0/3 |
| `M33_K9` | 1.00 | 70.56 | 26.96 | 1.622 | 0/3 |
| `M33_K9` | 2.00 | 71.52 | 27.95 | 1.558 | 0/3 |
| `M33_K9` | 5.00 | 71.24 | 29.29 | 1.438 | 0/3 |