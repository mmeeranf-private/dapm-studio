# Roadmap

Long-term engineering plan to harden **DAPM Studio** from `v0.1.0` into a durable Linux ASoC diagnostic workbench.

## Milestone 1 — Core Modularity, C/Daemon Robustness & Test Depth (`v0.2.0` — Completed / In Progress)
- [x] Decompose host collectors (`collectors.py`) into focused modules under `host/backend/dapm_studio/collectors/`.
- [x] Extract canvas hit-testing, Bezier/ortho geometry, and rendering into `host/frontend/src/canvas/` (`geometry.ts`, `renderer.ts`) with dedicated unit tests (`tests/canvas_geometry.test.ts`, `tests/pipelines_and_utils.test.ts`).
- [x] Replace O(N²) diff scanning in `target/dapmd` with sorted-merge O(N) diffing (`dapm_emit_diff_json`).
- [x] Wire live `tracefs` pipe monitoring (`--tracefs-pipe` / `/sys/kernel/tracing/trace_pipe`) with non-blocking `poll()` wakeup.
- [x] Add `BYTES` control writes (`0x..` / `0..255`) in `alsa_ctl_set_value`.
- [x] Add `-fsanitize=address,undefined` (`make test-asan`) verification in local builds and GitHub Actions CI.

## Milestone 2 — Cross-Arch `dapmd` CI, Packaging & Kernel Matrix (`v0.2.0` — Completed / In Progress)
- [x] Add `gcc-aarch64-linux-gnu` + `qemu-user-static` cross-compile and automated test execution in CI.
- [x] Add example Yocto/OpenEmbedded BitBake recipes (`packaging/yocto/dapmd_0.1.0.bb`, `packaging/yocto/dapm-studio_0.1.0.bb`).
- [x] Expand regression fixtures across Linux kernel ASoC eras (5.x / 6.4 / 6.10+) and `tinymix` embedded targets (`test_kernel_matrix.py`).
- [ ] Add Node/Vite offline frontend build parity alongside `bun` and validate native `dapmd` binary execution on physical `arm`/`aarch64` hardware across multiple codec vendors.

## Milestone 3 — Extended Workbench Diagnostics & UI Testing
- [ ] Break `App.tsx` hooks/toolbar out cleanly and add interactive React component tests (canvas actions, register map sorting, control writes, tracer state).
- [x] Add Graphviz `.dot` export (`GET /api/export/dot` + Workbench export button) alongside `amixer` / UCM exports.
- [ ] Highlight live per-transition widget deltas (recently toggled nodes/edges) in real-time WebSocket stream updates.
