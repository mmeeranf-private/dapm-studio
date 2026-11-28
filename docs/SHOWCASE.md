# DAPM Studio in Action — Real Linux ASoC Workflows

Engineers debugging Linux ASoC audio typically juggle raw `/sys/kernel/debug/asoc` text files, 400+ line `amixer contents` dumps, `dmesg` logs, and `/proc/asound` status files across SSH sessions.

**DAPM Studio turns that wall of kernel text into a live, searchable EDA schematic with automated silent-path triage and minimal ALSA UCM generation.**

![DAPM Studio Schematic & Bring-Up Triage Preview](images/dapm-schematic-showcase.svg)

---

## Try It in 10 Seconds (Zero Hardware Needed)

```bash
git clone https://github.com/mmeeranf-private/dapm-studio.git
cd dapm-studio
cd host/frontend && bun install && bun run build && cd ../backend
python3 -m dapm_studio.server --port 8765
# Open http://127.0.0.1:8765
```

> Running directly on a Linux workstation or SBC? Swap `--port 8765` for `--local --port 8765` (add `--sudo` if `/sys/kernel/debug/asoc` needs root).

---

## Scenario 1 — *"Playback Is Running, Why Is There Zero Sound?"*

**The traditional grind:** `aplay` reports `RUNNING`, but the speakers or headphones are silent. You manually `cat` a dozen files under `/sys/kernel/debug/asoc/<card>/<codec>/dapm/`, trace widget `in` / `out` strings by hand, and grep `amixer contents` trying to guess which mixer switch is muted (or truncated at Linux's 43-character kcontrol limit).

**With DAPM Studio:** Click any **Triage** badge in the top bar (or open **Triage** in the bottom console). DAPM Studio correlates active PCM streams, DAPM pin power states, DPCM links, and kernel `dmesg` probe warnings automatically:

```json
{
  "severity": "error",
  "category": "silent_stream",
  "title": "Active Playback Reaches No Powered Output Pin",
  "detail": "Playback cannot reach Headphone Jack: Route 'Playback Switch' from HP Mux -> Left Headphone PGA is disconnected.",
  "node_id": "cs42l51.0-004a::Left Headphone PGA",
  "edge_id": "cs42l51.0-004a::HP Mux--[Playback Switch]-->cs42l51.0-004a::Left Headphone PGA",
  "suggested_control": "Headphone Playback Switch",
  "suggested_value": true
}
```

- **Locate** zooms the canvas straight onto the unpowered blocker widget (`Left Headphone PGA`).
- **Fix** sends the resolved control change (`Headphone Playback Switch`) — resolving ALSA stereo splits (`Left`/`Right`), enum MUX items, and 43-character kernel kcontrol truncations (`SNDRV_CTL_ELEM_ID_NAME_MAXLEN`).

---

## Scenario 2 — *"I Got Audio Working — Now Write the Minimal ALSA UCM Config"*

**The traditional grind:** After toggling dozens of controls in `alsamixer`, `alsactl store` dumps hundreds of unrelated hardware defaults into `asound.state`. Turning that into a clean UCM `EnableSequence` / `DisableSequence` requires diffing massive state files by hand.

**With DAPM Studio:**
1. Click **Save** (`baseline`) in **Diff & Export**.
2. Flip your routing MUX or switch cleanly in the UI (live changes highlight with a cyan transition ring on canvas).
3. Click **Save** (`speaker_on`), then click **Delta UCM (A→B)**.

Output generated directly from the simulator (`Embedded-Audio-DK`, 13 controls total -> 1 modified control):

```text
# Delta UCM sequences (1 control(s) changed)
EnableSequence [
	cset "name='Speaker Mux' 'Output Mixer'"
]

DisableSequence [
	cset "name='Speaker Mux' 'None'"
]
```

Need a static diagram for design docs or commit messages instead? Export **Graphviz DOT** (`/api/export/dot`):

```dot
digraph "Embedded-Audio-DK" {
  rankdir=LR;
  node [shape=box, style=filled, fontname="monospace", fontsize=10];
  "__ROOT__::Headphone Jack" [label="Headphone Jack\n(__ROOT__ | OUTPUT_PIN)", color="#34d399", fillcolor="#182420", fontcolor="#e6e7eb"];
  "cs42l51.0-004a::HP Mux" [label="HP Mux\n(cs42l51.0-004a | MUX)", color="#34d399", fillcolor="#182420", fontcolor="#e6e7eb"];
  "cs42l51.0-004a::Left DAC" [label="Left DAC\n(cs42l51.0-004a | DAC)", color="#34d399", fillcolor="#182420", fontcolor="#e6e7eb"];
```

---

## Scenario 3 — *Shareable Offline Triage Without Target Hardware (`--bundle`)*

**The traditional grind:** Asking someone on `alsa-devel` or a GitHub issue why their board has no audio means scrolling through truncated `alsa-info.sh` pastebins where half the DAPM topology isn't visible.

**With DAPM Studio:**
- On the target (via `--ssh` or `--local`), click **Save Bundle (.json)** (`GET /api/export/bundle`).
- Attach `card_bundle.json` to an issue or mailing-list thread.
- Any maintainer can inspect the entire graph, registers, DPCM links, PCM `hw_params`, controls, and triage findings locally in locked read-only mode:

```bash
python3 -m dapm_studio.server --bundle ./card_bundle.json --port 8765
```

Or drop it straight into an open browser session using **Load Bundle (.json)**.

---

## Scenario 4 — *Embedded Boards with Zero Toolchain (`sh` or Static C `dapmd`)*

Whether your target runs full Debian/Ubuntu or a stripped Buildroot/Yocto `initramfs` with BusyBox and `tinymix`, DAPM Studio connects over the same NDJSON protocol:

```mermaid
flowchart LR
    T1["Local Linux Host\n--local (Zero SSH)"] --> P["Canonical Fusion Engine\n(Parser + Kcontrol Resolver +\nTopologyCache + Health Triage)"]
    T2["SSH Zero-Install Target\n--ssh user@board (POSIX sh + awk)"] --> P
    T3["Embedded Rootfs Daemon\ndapmd (C11 ioctl + tracefs)"] --> P
    T4["Offline Triage Artifact\n--bundle *.json / --snapshot-dir"] --> P
    P --> UI["HiDPI EDA Canvas UI\n(ELK Worker + Live Transitions)"]
    P --> EX["UCM Delta / amixer / DOT / Bundle"]
```

| Deployment Mode | Command | Target Requirements | Write Safety |
|---|---|---|---|
| **Interactive Simulator** | `dapm-studio --port 8765` | None (runs offline) | Read-Write simulator |
| **Local Linux Machine** | `dapm-studio --local [--sudo]` | `sh`, `awk`, `/sys/kernel/debug/asoc` | Read-Only by default (`--rw` opt-in) |
| **Remote Board (Zero-Install)** | `dapm-studio --ssh root@host` | POSIX `sh`, `awk`, `amixer` or `tinymix` | Read-Only by default (`--rw` opt-in) |
| **Remote Board (`dapmd`)** | `dapm-studio --ssh root@host --ssh-mode dapmd` | Cross-compiled C11 `dapmd` (`51 KB` unstripped on `x86_64`) | Read-Only by default |
| **Offline Bundle / Snapshot** | `dapm-studio --bundle cap.json` | None | Locked Read-Only |

---

## Architecture Highlights for Complex SoCs & Kernels

- **Topology Memory Across Mute/Unmute Cycles:** The kernel hides disconnected MUX/Mixer paths from `debugfs` while off. `TopologyCache` remembers previously observed edges as `learned_inactive` dashed wires so **Path Tracer** still points directly at the muted switch that hid the route.
- **Pre-6.10 vs. Linux 6.10+ Route Parsers:** Handles both legacy 2-field `debugfs` routes (`in "ctl" "Widget"`) and modern 3-field component-qualified routes (`in "ctl" "Widget" "(null)"`), plus legacy long `reg=... shift=... mask=... val=... invert=...` register strings.
- **Scale & Performance:** ELK layout runs asynchronously in a Web Worker, reuses cached layout geometry across power toggles, and processes large 250-widget multi-codec/SOF graphs smoothly.

---

## Want to Capture Live Browser Screenshots for Your Repo?

After starting `python3 -m dapm_studio.server --port 8765` locally:
1. Open `http://127.0.0.1:8765` at `1440×900` (with dark OS theme).
2. Capture **Active** view, click `Headphone Playback Switch` **OFF** in **ALSA Controls** to showcase **Triage (1)** in red, and click **Delta UCM (A→B)** in **Diff & Export** — swap the resulting `.png` captures right into `docs/images/`.
