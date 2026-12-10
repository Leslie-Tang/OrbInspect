# AST Phase 3 20 Hz Closed-Loop Nonlinear J2 Validation (20261210_221730)

| Method | Success | Scen A | Scen B | Scen C | Mean Exec dv (m/s) | Mean Replan Lat (s) | Replans | Max Err (mm) | Tube Viol | Mesh Viol | Blocked |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| open_loop_static | 7/24 (29.2%) | 0/8 | 0/8 | 7/8 | 3.24 | -- | 0.00 | 4.27 | 0 | 0 | 8 |
| online_nbv | 16/24 (66.7%) | 5/8 | 5/8 | 6/8 | 4.30 | 0.004 | 1.04 | 4.49 | 0 | 0 | 0 |
| online_mcts | 22/24 (91.7%) | 8/8 | 7/8 | 7/8 | 3.40 | 1.738 | 1.08 | 4.41 | 0 | 0 | 0 |
| online_milp | 1/24 (4.2%) | 1/8 | 0/8 | 0/8 | 4.94 | 5.012 | 0.17 | 3.72 | 0 | 0 | 0 |
| lb_vr_adp_online | 24/24 (100.0%) | 8/8 | 8/8 | 8/8 | 3.35 | 0.259 | 1.04 | 4.24 | 0 | 0 | 0 |

## Passive-Abort Nonlinear J2 Thruster-Cutout Verification (600 s Free Drift)

| Group | N | Safety Viol (<2.8m) | Mesh Coll (<0.8m) | Min Margin (m) | Mean Margin (m) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| modular_satellite__passive_safe_admitted | 30 | 0/30 | 0/30 | +4.03 | +9.65 |
| modular_satellite__active_only_passive_rejected | 30 | 10/30 | 6/30 | -2.80 | +4.79 |
| iss__passive_safe_admitted | 30 | 0/30 | 0/30 | +0.15 | +8.83 |
| iss__active_only_passive_rejected | 30 | 7/30 | 5/30 | -2.68 | +5.72 |