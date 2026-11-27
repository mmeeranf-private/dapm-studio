# Changelog

All notable changes to **DAPM Studio** are documented here.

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
