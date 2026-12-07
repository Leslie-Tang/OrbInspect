# Storage cleanup completed

The user authorized deletion of unnecessary data identified in the preceding storage audit. Cleanup completed successfully.

- Approximately **12.16 GiB** of filesystem space recovered.
- Approximately **13.04 GiB** available immediately after cleanup.
- Six superseded diagnostic MCAP binaries removed: v3, v5, v6, v8, v9, and v10.
- Explicitly listed build/install outputs, historical build logs, temporary PDF previews, two-pass encoder statistics, and five regenerable TIFF exports removed.
- All selected paths verified absent; **100,675** other files and symlinks verified unchanged by path, inode, size, mode, mtime and link target where applicable.

The successful final v11 MCAP, retained audit reports, all research experiment datasets/checkpoints/images/CSVs/source snapshots, canonical geometry and dynamics, earlier submission archives, manuscript PDFs and editable figure sources, Python environment, Git objects and LFS content remain intact. Duplicate historical packages were not deleted wholesale.

Each removed diagnostic recording now has a RAW_RECORDING_REMOVED.md note. Its retained metadata describes the original recording and does not imply the binary still exists. Replaying those six diagnostics is no longer available locally.

ROS build/install directories must be regenerated before the corresponding ROS launches. Removed TIFFs can be regenerated from the existing figure scripts; the manuscript uses the retained PDF figures. No rebuild or experiment rerun was performed during cleanup.

The original STORAGE_AUDIT_20261204 files are the pre-cleanup inventory. The companion STORAGE_CLEANUP_20261204.json records exact removed paths and per-file details.
