#!/bin/sh
# SPDX-License-Identifier: MIT
set -eu

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DAPMD="${DAPMD_RUNNER:-} $SCRIPT_DIR/../dapmd"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

mkdir -p "$TMP/asoc/DemoCard/dapm" "$TMP/asoc/DemoCard/codec.0/dapm" \
  "$TMP/asound/card0/pcm0p/sub0" "$TMP/asound/card0/pcm0p/sub1"
printf ' 0 [DemoCard       ]: DemoCard - Demo Audio Board\n' > "$TMP/asound/cards"
printf 'Standby\n' > "$TMP/asoc/DemoCard/dapm/bias_level"
printf 'Speaker: Off in 0 out 0\n' > "$TMP/asoc/DemoCard/dapm/Speaker"
printf 'On\n' > "$TMP/asoc/DemoCard/codec.0/dapm/bias_level"
printf 'DAC: On in 1 out 1 - R4(0x1) mask 0x1\n out "static" "Speaker" "(null)"\n' > "$TMP/asoc/DemoCard/codec.0/dapm/DAC"
printf 'name: HiFi Playback\n' > "$TMP/asound/card0/pcm0p/sub0/info"
printf 'state: RUNNING\nrate: 48000\nformat: S24_LE\nchannels: 2\n' > "$TMP/asound/card0/pcm0p/sub0/status"
printf 'name: HiFi Playback 2\n' > "$TMP/asound/card0/pcm0p/sub1/info"
printf 'closed\n' > "$TMP/asound/card0/pcm0p/sub1/status"

$DAPMD --version | grep -q "^dapmd "
if $DAPMD --card "../escape" >/dev/null 2>&1; then
  echo "Expected invalid --card to fail" >&2
  exit 1
fi

OUT_LIST="$($DAPMD --debugfs-root "$TMP/asoc" --proc-asound "$TMP/asound" --list-cards)"
printf '%s\n' "$OUT_LIST" | python3 -c '
import json, sys
msgs = [json.loads(line) for line in sys.stdin if line.strip()]
assert msgs[0]["type"] == "hello"
assert msgs[1]["type"] == "cards"
assert msgs[1]["cards"][0]["debugfs_name"] == "DemoCard"
assert msgs[1]["cards"][0]["alsa_index"] == 0
print("list-cards ok")
'

OUT_SNAP="$($DAPMD --debugfs-root "$TMP/asoc" --proc-asound "$TMP/asound" --card DemoCard --oneshot)"
printf '%s\n' "$OUT_SNAP" | python3 -c '
import json, sys
msgs = [json.loads(line) for line in sys.stdin if line.strip()]
snap = [m for m in msgs if m["type"] == "snapshot"][0]
assert snap["card"] == "DemoCard"
assert snap["bias_levels"]["codec.0"] == "On"
assert len(snap["widgets"]) == 2
assert len(snap["streams"]) == 2
assert {s["subdevice"] for s in snap["streams"]} == {0, 1}
assert any(s["state"] == "RUNNING" for s in snap["streams"])
print("oneshot snapshot ok")
'

# Test interactive --stdio differential diff + traversal guard when select_card is unsafe
OUT_DIFF="$(
  {
    sleep 0.2
    printf 'Speaker: On in 1 out 0\n in  "static" "DAC" "codec.0"\n' > "$TMP/asoc/DemoCard/dapm/Speaker"
    sleep 0.25
    printf '{"id":8,"cmd":"select_card","card":"../../etc"}\n'
    printf '{"id":9,"cmd":"ping"}\n'
    printf '{"id":10,"cmd":"quit"}\n'
  } | $DAPMD --stdio --debugfs-root "$TMP/asoc" --proc-asound "$TMP/asound" --card DemoCard --interval-ms 80
)"
printf '%s\n' "$OUT_DIFF" | python3 -c '
import json, sys
msgs = [json.loads(line) for line in sys.stdin if line.strip()]
diffs = [m for m in msgs if m["type"] == "dapm_diff"]
assert len(diffs) >= 1, f"Expected dapm_diff, got {msgs}"
assert diffs[0]["changed_widgets"][0]["name"] == "Speaker"
assert any(m.get("type") == "error" and m.get("id") == 8 for m in msgs)
assert any(m.get("type") == "pong" and m.get("id") == 9 for m in msgs)
print("stdio diff + ping ok")
'

# Test O(N) widget addition/removal diff + instant --tracefs-pipe wakeup with slow 5s poll interval
FIFO="$TMP/trace_pipe"
mkfifo "$FIFO"
OUT_TRACE="$(
  {
    sleep 0.15
    rm -f "$TMP/asoc/DemoCard/codec.0/dapm/DAC"
    printf 'AddedWidget: On in 0 out 0\n' > "$TMP/asoc/DemoCard/dapm/AddedWidget"
    printf 'kworker-1 [000] .... 1.0: snd_soc_dapm_widget_power: widget=AddedWidget\n' > "$FIFO"
    sleep 0.15
    printf '{"id":11,"cmd":"quit"}\n'
  } | $DAPMD --stdio --debugfs-root "$TMP/asoc" --proc-asound "$TMP/asound" --card DemoCard --tracefs-pipe "$FIFO" --interval-ms 5000
)"
printf '%s\n' "$OUT_TRACE" | python3 -c '
import json, sys
msgs = [json.loads(line) for line in sys.stdin if line.strip()]
hello = msgs[0]
assert hello["capabilities"]["tracefs"] is True
diffs = [m for m in msgs if m["type"] == "dapm_diff"]
assert len(diffs) >= 1, f"Expected immediate tracefs-triggered diff, got {msgs}"
assert any(w["name"] == "AddedWidget" for w in diffs[0]["changed_widgets"])
assert any(w["name"] == "DAC" for w in diffs[0]["removed_widgets"])
print("tracefs wakeup + add/remove diff ok")
'
