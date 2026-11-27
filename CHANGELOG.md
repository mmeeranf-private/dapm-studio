# Changelog

All notable changes to **DAPM Studio** are documented here.

## [0.2.0] - 2026-11-28

### Added
- **Zero-SSH Local Linux Mode (`--local`):** Inspect `/sys/kernel/debug/asoc` and local `amixer`/`tinymix` controls directly on Linux workstations/SBCs (`LocalCollector`, optional `--sudo`).
- **Shareable Diagnostic Bundles (`--bundle` / `Save Bundle (.json)` / `Load Bundle (.json)`):** Capture full graph, controls, DPCM links, PCM `hw_params`, and health triage into a portable `.json` bundle (`GET /api/export/bundle`, `POST /api/snapshot/import`) for offline mailing-list/issue triage.
- **Automated "Why Is It Silent?" Bring-Up Triage (`analyze_card_health` / `GET /api/triage`):** Flags active playback/capture streams failing to reach powered pins (with one-click blocker control fixes), unattached DPCM `FE` DAIs, asymmetric `debugfs` routes, and `dmesg` ASoC/DAPM probe warnings (`Triage` tab).
- **DPCM `FE <-> BE` & PCM `hw_params` View (`DPCM / PCM` tab):** Parses `<card>/dpcm` and extracts `hw_params` rate/channels/format fallback in `dapm_collect.sh` and `SnapshotDirCollector`.
- **Delta UCM Export (`POST /api/export/ucm_diff` / `Delta UCM (A→B)`):** Generates minimal ALSA UCM `EnableSequence` / `DisableSequence` blocks containing only writable controls changed between snapshots A and B.
- **Graphviz DOT Export & Live Transition Highlighting:** `GET /api/export/dot` export and live cyan highlight ring on recently toggled widgets.
- **Target Daemon (`dapmd`) Hardening:** Sorted-merge O(N) diffing, `--tracefs-pipe` poll wakeup, `BYTES` control writes, ASan/UBSan (`make test-asan`), cross-arch `aarch64` QEMU CI, and sample Yocto BitBake recipes (`packaging/yocto/`).

## [0.1.0] - 2026-11-27

Initial public release of **DAPM Studio** (built transparently via human-directed AI-assisted / "vibe-coded" engineering and iterative test-driven refinement).

### Highlights
- **Unified Target Protocol (`protocol/schema.md`):** NDJSON v1 schema over `stdin`/`stdout` (SSH/ADB) shared by both target collectors.
- **Target Collectors:**
  - `target/dapmd/`: C11 daemon (`<sound/asound.h>` ioctls + differential `debugfs` + multi-subdevice `/proc/asound` stream parsing, path-traversal guards, `DESTDIR`/`PREFIX` install support).
  - `target/collector_sh/dapm_collect.sh`: Zero-install POSIX `sh` + single-`awk` target collector (`amixer`/`tinymix` fallback, tested live over SSH on compatible embedded Linux ASoC hardware).
- **Host Backend (`host/backend`):**
  - Zero-dependency Python 3.10+ `asyncio` server (`dapm-studio` CLI via `setuptools`).
  - `debugfs` & ALSA control parser (pre/post-6.10 ASoC routes, 43-char kcontrol truncation, stereo split matching, TLV `dB` ranges, topology cache, path diagnostics, `amixer`/UCM export).
  - Read-only default (`--ro`) for live/offline targets, same-origin CORS/CSRF checks, bounded HTTP/WebSocket framing, and safe SSH target invocation.
- **Host Frontend (`host/frontend`):**
  - React + TypeScript + HiDPI `<canvas>` schematic renderer + `elkjs` Web Worker layout.
  - Auto-discovered **Audio Pipelines**, Flat / Chip Boxes toggle, Horizontal / Vertical flow (`→ Flow` / `↓ Flow`), Curved / Ortho wires, step-by-step upstream/downstream traversal, register map table, and interactive DAPM simulator.
