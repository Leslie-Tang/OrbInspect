# AST Phase 3 Closed-Loop Nonlinear J2 Online Replanning Summary (20261209_194839)

Total elapsed: 596.9 s | Runs per method: 24 (8 scenarios x 3 contingencies)

## Overall Across All 3 Contingencies & Both Geometries

| Method | Success | Mean Target Cov | Mean Exec $\Delta v$ (m/s) | Mean Replan Latency (s) | Blocked Viol. | Tube Viol. | Mesh Viol. |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `open_loop_static` | 7/24 (29.2%) | 61.1% | 3.33 | 0.000 | 8 | 0 | 0 |
| `online_nbv` | 16/24 (66.7%) | 76.4% | 4.47 | 0.004 | 0 | 0 | 0 |
| `online_mcts` | 24/24 (100.0%) | 100.0% | 3.91 | 1.574 | 0 | 0 | 0 |
| `online_milp` | 1/24 (4.2%) | 6.0% | 8.13 | 5.011 | 0 | 0 | 0 |
| `lb_vr_adp_online` | 24/24 (100.0%) | 100.0% | 3.39 | 0.186 | 0 | 0 | 0 |

## Contingency: `A_target_injection`

| Method | Success | Mean Target Cov | Mean Exec $\Delta v$ (m/s) | Mean Replan Latency (s) | Blocked Viol. |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `open_loop_static` | 0/8 | 63.9% | -- | 0.000 | 0 |
| `online_nbv` | 5/8 | 79.2% | 4.85 | 0.004 | 0 |
| `online_mcts` | 8/8 | 100.0% | 4.07 | 1.532 | 0 |
| `online_milp` | 1/8 | 18.1% | 8.13 | 5.011 | 0 |
| `lb_vr_adp_online` | 8/8 | 100.0% | 3.44 | 0.191 | 0 |

## Contingency: `B_node_invalidation`

| Method | Success | Mean Target Cov | Mean Exec $\Delta v$ (m/s) | Mean Replan Latency (s) | Blocked Viol. |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `open_loop_static` | 0/8 | 20.8% | -- | 0.000 | 8 |
| `online_nbv` | 5/8 | 72.2% | 4.31 | 0.003 | 0 |
| `online_mcts` | 8/8 | 100.0% | 3.82 | 1.626 | 0 |
| `online_milp` | 0/8 | 0.0% | -- | 0.000 | 0 |
| `lb_vr_adp_online` | 8/8 | 100.0% | 3.42 | 0.183 | 0 |

## Contingency: `C_shadow_delay`

| Method | Success | Mean Target Cov | Mean Exec $\Delta v$ (m/s) | Mean Replan Latency (s) | Blocked Viol. |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `open_loop_static` | 7/8 | 98.6% | 3.33 | 0.000 | 0 |
| `online_nbv` | 6/8 | 77.8% | 4.29 | 0.004 | 0 |
| `online_mcts` | 8/8 | 100.0% | 3.86 | 1.564 | 0 |
| `online_milp` | 0/8 | 0.0% | -- | 0.000 | 0 |
| `lb_vr_adp_online` | 8/8 | 100.0% | 3.31 | 0.185 | 0 |