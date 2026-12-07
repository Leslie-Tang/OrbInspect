# Project storage audit — 4 December 2026

**No files were deleted.** This audit measures local allocated disk space and distinguishes superseded diagnostic bags from paper evidence and rebuildable outputs.

The project contains about **36.77 GiB** of allocated file blocks. The filesystem currently has approximately **0.88 GiB available**. Directory-block overhead explains small differences from du.

## Best cleanup order

1. Rebuildable files and encoder scratch: approximately **1.02 GiB**. No experimental campaign is selected. Build/install directories need rebuilding before the next corresponding ROS launch.
2. Superseded diagnostic ROS bags: **11.12 GiB**. Keep their audit JSON and capture manifests. Removing these bags gives up replay of failed/intermediate diagnostics, without deleting the final successful v11 recording.
3. Move the successful v11 recording to another filesystem if more space is needed: **13.91 GiB**. Verify a complete copy and checksum before removing its local copy. This raw evidence should be retained.
4. Review byte-identical legacy paper package copies selectively. The duplicate inventory verifies **991.9 MiB** of theoretical redundancy among files ≥1 MiB. Preserve the exact submitted package and at least one canonical original. This overlaps other categories and is not additive.

## Superseded bag binaries

Paths below are under data/results/. Delete only the named bag binary, rather than the whole run directory, to retain diagnostic history.

| File | Allocated size | Why it is a candidate |
|---|---:|---|
| data/results/20261024_ros_mission_capture_v9_complete_diag/rosbag/rosbag_0.mcap | 6.38 GiB | Incomplete diagnostic; image/clock alignment gate failed. |
| data/results/20261024_ros_mission_capture_v6_diag/rosbag/rosbag_0.mcap | 1.97 GiB | Incomplete diagnostic; camera/body transform gate failed; protocol records only 1/9 required targets. |
| data/results/20261024_ros_mission_capture_v8_diag/rosbag/rosbag_0.mcap | 1.13 GiB | Synchronized partial diagnostic, superseded by the successful v11 full route. |
| data/results/20261024_ros_mission_capture_v10_complete_audit/rosbag/rosbag_0.mcap | 0.80 GiB | Synchronized 10x replay; protocol records that the route did not complete. |
| data/results/20261024_ros_mission_capture_v3/rosbag/rosbag_0.mcap | 0.77 GiB | Incomplete recording; image/clock, image/odometry and camera/body transform gates failed. |
| data/results/20261024_ros_mission_capture_v5_diag/rosbag/rosbag_0.mcap | 0.06 GiB | Incomplete diagnostic; mission event and camera/body transform gates failed. |

Total: **11.12 GiB**. The small camera-only and v7 probes are not worth deleting for space.

The successful final run is **not** in this deletion list. Its offline-v2 audit passes all gates and records mission completion with 9/9 requested targets and zero failed actions. The project protocol designates it as the authoritative capture. All inspected bags use zstd-compressed MCAP chunks already.

## Rebuildable artifacts and temporary files

| Candidate | Allocated size | Consequence |
|---|---:|---|
| build | 24.0 MiB | Rebuild from source before reuse; preserve source, editable figures and scientific raw data. |
| install | 8.2 MiB | Rebuild from source before reuse; preserve source, editable figures and scientific raw data. |
| OrbInspect_single/build | 80.1 MiB | Rebuild from source before reuse; preserve source, editable figures and scientific raw data. |
| OrbInspect_single/install | 1.4 MiB | Rebuild from source before reuse; preserve source, editable figures and scientific raw data. |
| OrbInspect_single/OrbInspectLatex/build | 228.3 MiB | Rebuild from source before reuse; preserve source, editable figures and scientific raw data. |
| log | 16.7 MiB | Historical build/test console logs; no mission campaign selected. |
| OrbInspect_single/log | 196.9 MiB | Historical build/test console logs; no mission campaign selected. |
| OrbInspect_single/tmp | 109.9 MiB | Temporary rendered previews; canonical sources and submission package retained. |
| OrbInspect_single/output/submission_audit_20261009/video_pass-0.log.mbtree | 213.8 MiB | Two-pass encoder scratch; final videos retained. |
| OrbInspect_single/output/submission_audit_20261009/video_pass-0.log | 3.0 MiB | Two-pass encoder scratch; final videos retained. |
| paper/figures/system_campaign.tiff | 26.7 MiB | Regenerate from figure script; manuscript includes PDF instead. |
| paper/figures/confirmation.tiff | 29.2 MiB | Regenerate from figure script; manuscript includes PDF instead. |
| paper/figures/pipeline.tiff | 49.9 MiB | Regenerate from figure script; manuscript includes PDF instead. |
| paper/figures/prediction.tiff | 29.2 MiB | Regenerate from figure script; manuscript includes PDF instead. |
| paper/figures/mission_trace.tiff | 31.4 MiB | Regenerate from figure script; manuscript includes PDF instead. |

Total: **1.02 GiB**. Check for any manually added files before clearing entire build directories. A curated submitted archive may contain identical generated outputs; keep the exact submission copy.

## Keep scientific evidence and the current runtime

The data/results area is dominated by ROS recordings. All other result files combined occupy only **1.28 GiB**. Deleting neural datasets, checkpoint fits, saved PNGs, CSVs, transition logs or frozen source snapshots would save relatively little and break result verification. In particular, keep both old retained-state and new imagined-image confirmation runs because the manuscript and audit history depend on them.

Keep data/cache (about 8.5 MiB): it is small and provides the retained full-mesh geometry used by the figure and renderer. Keep .venv-research (878.3 MiB) while this project is active; it provides PyTorch for model replay. It can be recreated, but is not the first cleanup target.

Keep OrbInspect_single/OrbInspectLatex/data/viewpoint_feasibility_pilot, the canonical source mesh/dynamics, first_submit and first_submit.zip, current paper sources/source_data, and final supplementary videos. Do not delete the entire legacy project or the entire output/archive trees.

## Git storage requires separate handling

The .git directory occupies 6.00 GiB, including 3.75 GiB of Git objects and 2.25 GiB of LFS storage. These are repository history and large-file content, not ordinary scratch.

The 1.975-GiB LFS object 81f962360fd845b68608fb4b6d2daa970273a0c0392cb07a84bf02b0574744f6 maps to the original final baseline rosbag. The old tracked working-tree location is absent after reorganization; no second full-size copy was found in this workspace. Do not remove that object.

The working tree currently has 6142 tracked deletions. Do not run blanket Git pruning, reset, or history rewrites as a space-cleaning shortcut. Garbage pack fragments total only approximately 3 MiB and do not solve the storage issue.

## Verified duplicate examples

| Per-file size | Copies | Theoretical redundant space | Example |
|---|---:|---:|---|
| 44.0 MiB | 7 | 264.3 MiB | OrbInspect_single/output/supplementary/OrbInspect_required_target_package_technical_20260906/data/results/ros_rviz_full_planning_demo_corrected_validation002_radius080_20260812/raw/rviz_window_raw.ts |
| 11.8 MiB | 9 | 94.4 MiB | OrbInspect_single/src/orbinspect_description/models/iss_real/meshes/ISS_stationary_rviz.stl |
| 42.4 MiB | 3 | 84.9 MiB | OrbInspect_single/src/orbinspect_description/models/iss_real/meshes/ISS_stationary.glb |
| 9.8 MiB | 7 | 58.6 MiB | OrbInspect_single/output/supplementary/OrbInspect_required_target_package_technical_20260906/data/results/ros_rviz_full_planning_demo_corrected_validation002_radius080_20260812/raw/trajectory.csv |
| 4.3 MiB | 7 | 25.6 MiB | OrbInspect_single/output/supplementary/OrbInspect_required_target_package_technical_20260906/data/results/ros_rviz_full_planning_demo_corrected_validation002_radius080_20260812/raw/control.csv |
| 2.8 MiB | 10 | 25.5 MiB | OrbInspect_single/output/supplementary/OrbInspect_required_target_package_technical_20260906/OrbInspectLatex/figures/ros_key_camera_views_trajectory.pdf |
| 4.2 MiB | 7 | 25.4 MiB | OrbInspect_single/output/supplementary/OrbInspect_required_target_package_technical_20260906/data/results/ros_rviz_full_planning_demo_corrected_validation002_radius080_20260812/raw/safety.csv |
| 8.1 MiB | 4 | 24.2 MiB | OrbInspect_single/first_submit/OrbInspectLatex/figures/fig01_framework/viability_preserving_rollout_adp.svg |

The companion STORAGE_AUDIT_20261204.json lists every verified duplicate group and full candidate paths. SHA-256 equality verifies file content; it does not make every historical submission directory disposable.

## Measurement scope

Read-only directory traversal, allocated-block accounting, MCAP header/metadata inspection, capture-audit and protocol review, source dependency searches, and SHA-256 duplicate comparisons. No experiment was rerun, no data file was rewritten, and no deletion, compression, transfer, or Git maintenance was performed.
