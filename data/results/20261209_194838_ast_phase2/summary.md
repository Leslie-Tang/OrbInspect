# AST Phase 2 Benchmark Summary (20261209_194838)

Total elapsed: 834.8 s

## Suite 1: Factorized Causal Ablation (9 scenarios: 6 Satellite + 3 ISS, M=33, K=9, 3-TOF, Passive-Safe + Illumination)

| Method | Success | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) | Mean Expanded | Mean Pruned |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `greedy_d0` | 0/8 | -- | -- | 0.001 | 0 | 0 |
| `multi_base_d0` | 5/8 | 75.43 | 4.72 | 0.015 | 0 | 0 |
| `std_rollout_d1` | 2/8 | 73.74 | 5.81 | 0.008 | 3 | 0 |
| `fort_rollout_d2_exh` | 8/8 | 69.68 | 3.31 | 15.247 | 312 | 0 |
| `fort_rollout_d2_lb` | 8/8 | 69.68 | 3.31 | 15.581 | 250 | 1328 |
| `lb_vr_adp_anytime` | 8/8 | 67.20 | 3.06 | 0.772 | 372 | 5814 |

## Suite 2: Astrodynamics Physics Ablation (6 scenarios: 3 Satellite + 3 ISS, M=33, K=9)

| Physics Mode | Success | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Mean Feasible Arcs | Mean Passive Rejected |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `fixed_90s_active_only` | 6/6 | 66.32 | 9.63 | 553 | 0 |
| `multi_tof_active_only` | 6/6 | 50.41 | 4.09 | 2418 | 0 |
| `multi_tof_passive_safe` | 6/6 | 51.13 | 4.27 | 1835 | 583 |
| `multi_tof_passive_illum` | 6/6 | 65.84 | 3.50 | 2027 | 669 |

## Suite 3: Multi-Scale & Cross-Geometry SOTA Benchmark

### iss_M36_K9

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 2/3 | 0/3 | 76.87 | 6.11 | 0.006 |
| `shielded_mcts` | 3/3 | 0/3 | 71.44 | 5.75 | 2.251 |
| `alns_set_tsp` | 3/3 | 0/3 | 67.94 | 5.30 | 1.500 |
| `milp_highs` | 0/3 | 0/3 | -- | -- | 10.011 |
| `lb_vr_adp` | 3/3 | 0/3 | 67.79 | 5.41 | 0.770 |

### iss_M60_K12

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 0/2 | 0/2 | -- | -- | 0.004 |
| `shielded_mcts` | 2/2 | 0/2 | 72.88 | 5.79 | 2.376 |
| `alns_set_tsp` | 2/2 | 0/2 | 76.54 | 5.79 | 1.501 |
| `milp_highs` | 0/2 | 0/2 | -- | -- | 10.020 |
| `lb_vr_adp` | 2/2 | 0/2 | 71.10 | 6.09 | 0.869 |

### modular_satellite_M100_K18

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 1/3 | 0/3 | 83.20 | 2.92 | 0.007 |
| `shielded_mcts` | 2/3 | 0/3 | 66.83 | 1.96 | 2.752 |
| `alns_set_tsp` | 2/3 | 0/3 | 80.82 | 4.08 | 1.501 |
| `milp_highs` | 0/3 | 0/3 | -- | -- | 14.100 |
| `lb_vr_adp` | 3/3 | 0/3 | 69.09 | 2.27 | 1.082 |

### modular_satellite_M33_K9

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 5/5 | 0/5 | 79.84 | 2.90 | 0.007 |
| `shielded_mcts` | 5/5 | 0/5 | 69.94 | 2.26 | 2.251 |
| `alns_set_tsp` | 5/5 | 0/5 | 76.96 | 3.07 | 1.501 |
| `milp_highs` | 0/5 | 0/5 | -- | -- | 10.013 |
| `lb_vr_adp` | 5/5 | 0/5 | 64.28 | 1.52 | 0.828 |

### modular_satellite_M60_K14

| Method | Success | Proven Opt | Mean Cost $J$ | Mean $\Delta v$ (m/s) | Median Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `online_nbv` | 2/5 | 0/5 | 84.80 | 3.18 | 0.005 |
| `shielded_mcts` | 5/5 | 0/5 | 74.73 | 3.06 | 2.753 |
| `alns_set_tsp` | 5/5 | 0/5 | 78.63 | 3.57 | 1.500 |
| `milp_highs` | 0/5 | 0/5 | -- | -- | 10.023 |
| `lb_vr_adp` | 5/5 | 0/5 | 64.67 | 1.61 | 0.896 |
