# DAPM Studio

Live host-side ASoC DAPM graph visualizer, controller, and diagnostic workbench for embedded Linux audio targets (`MIT` License).

Repository: [github.com/mmeeranf-private/dapm-studio](https://github.com/mmeeranf-private/dapm-studio)

## Architecture

- **`protocol/schema.md`** — Unified NDJSON target-to-host protocol shared by all collectors.
- **`host/backend/`** — Python 3.10+ zero-dependency `asyncio` core engine (`debugfs` parser, `amixer`/`tinymix` parsers, ALSA `kcontrol` resolver, widget classifier, persistent topology cache, path diagnostics, interactive DAPM simulator, same-origin HTTP/WebSocket API).
- **`host/frontend/`** — React + TypeScript + HiDPI HTML5 `<canvas>` EDA schematic + `elkjs` Web Worker UI (built with `bun`).
- **`target/dapmd/`** — Lightweight C target daemon using raw `<sound/asound.h>` ioctls and differential `debugfs` (`--stdio` over SSH/ADB). Supports cross-compilation and `DESTDIR`/`PREFIX` packaging.
- **`target/collector_sh/`** — Zero-install POSIX `sh` target collector emitting the same NDJSON schema.

## Quick Start

### 1. Build Frontend (`bun`)
```bash
cd host/frontend
bun install --frozen-lockfile
bun run build
```

### 2. Optional: Stage Assets & Install Host Package
```bash
./scripts/stage_package_assets.sh
pip install --no-build-isolation --no-deps ./host/backend
dapm-studio --version
```

### 3. Run in Interactive Simulator Mode (No Hardware Required)
```bash
cd host/backend
python3 -m dapm_studio.server --port 8765
# Open http://127.0.0.1:8765
```

### 4. Run Against an Embedded Target Over SSH
Live targets start in **read-only (`--ro`) mode by default**. Pass `--rw` only when you intentionally want to write mixer controls, or `--lock-ro` to forbid toggling to writable mode from the UI.

- **Zero-install shell mode (uses `amixer` / `tinymix` + `debugfs`):**
  ```bash
  python3 -m dapm_studio.server --ssh root@192.168.1.50 --card STM32MP15-DK --port 8765
  ```
- **Target `dapmd` daemon mode (recommended for Yocto/distro images):**
  Build & install `dapmd` on the target image (`make -C target/dapmd CROSS_COMPILE=aarch64-linux-gnu- install DESTDIR=/path/to/rootfs PREFIX=/usr`), then run:
  ```bash
  python3 -m dapm_studio.server --ssh root@192.168.1.50 --ssh-mode dapmd --card STM32MP15-DK --port 8765
  ```
  For ad-hoc development where `/usr/bin/dapmd` is not pre-installed, pass `--deploy-dapmd` to stage a matching binary into a private `0700` remote temp directory that is removed on exit.
- **Offline `debugfs` Snapshot Directory:**
  ```bash
  python3 -m dapm_studio.server --snapshot-dir /path/to/saved/card_dir --port 8765
  ```

## Security & Access Model

- Binds to `127.0.0.1` by default, disables wildcard CORS (`Access-Control-Allow-Origin`), and enforces same-site/loopback `Origin` checks on mutating endpoints and WebSocket handshakes.
- Live target sessions (`--ssh`, `--dapmd-local`) and `--snapshot-dir` default to read-only inspection.

## Running Tests
```bash
make -C target/dapmd clean test
cd host/backend && python3 -m unittest discover -s tests -v
cd host/frontend && bun run typecheck && bun test
```

## Provenance, Transparency & Validation Scope

**Built via human-directed AI-assisted ("vibe-coded") development.**
DAPM Studio was architected, iterated, and debugged rapidly in collaboration with AI coding agents. We want maintainers, distro packagers, and embedded audio engineers to have an accurate picture of what this means for review and production use:

- **Verified today:**
  - Host Python parser, control resolver, path diagnostics, simulator, and HTTP/WebSocket unit + integration suites (`unittest`).
  - Frontend TypeScript typechecks, ELK layout/pipeline discovery tests, and bundle build (`bun`).
  - Target C daemon (`dapmd`) compiled with `-std=c11 -Wall -Wextra -Werror` and tested on host with wrapped `<sound/asound.h>` `ioctl`/`read` mocks and synthetic `debugfs`/`procfs` trees.
  - Zero-install POSIX `sh` collector (`dapm_collect.sh`) tried live over read-only SSH on compatible multi-codec ASoC Linux hardware.
- **Known limits / not yet tested:**
  - `dapmd` has not yet been cross-compiled and executed on physical `arm`/`aarch64` hardware or tested across a broad matrix of kernel versions (pre-6.10 vs. newer ASoC `debugfs` layouts, SOF, HDA, etc.).
  - `debugfs` text formats in Linux ASoC (`soc-dapm.c`) are not a stable ABI; parser heuristics may need adjustments on unfamiliar codec/DSP drivers.
  - Contributions, bug reports, and real-hardware test logs are welcome via [GitHub Issues](https://github.com/mmeeranf-private/dapm-studio/issues).
