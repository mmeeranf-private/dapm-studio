# DAPM Studio Target-to-Host Protocol (NDJSON v1)

All target collectors (`dapmd` static C daemon and `dapm_collect.sh` POSIX shell collector) speak line-delimited JSON (**NDJSON**) over `stdin`/`stdout` (typically inside a multiplexed `ssh` or `adb shell` session) or an optional localhost socket.

## 1. Host -> Target Commands

Each command is one JSON line terminated by `\n`:

```json
{"id": 1, "cmd": "list_cards"}
{"id": 2, "cmd": "select_card", "card": "STM32MP15-DK"}
{"id": 3, "cmd": "snapshot", "card": "STM32MP15-DK"}
{"id": 4, "cmd": "set_ctl", "card_index": 0, "numid": 12, "name": "HP Mux", "values": ["DAC"]}
{"id": 5, "cmd": "ping"}
```

## 2. Target -> Host Messages

### `hello`
Sent immediately on startup with target capabilities and collector identity.
```json
{
  "type": "hello",
  "protocol_version": 1,
  "collector": "dapmd",
  "arch": "aarch64",
  "capabilities": {
    "debugfs": true,
    "raw_ctl_ioctl": true,
    "alsactl_monitor": false,
    "amixer": false,
    "tinymix": false,
    "tracefs": true
  }
}
```

### `cards`
Enumerates available ASoC `debugfs` cards mapped to ALSA card indices.
```json
{
  "type": "cards",
  "id": 1,
  "cards": [
    {
      "debugfs_name": "STM32MP15-DK",
      "alsa_index": 0,
      "alsa_id": "STM32MP15DK",
      "longname": "STM32MP15-DK"
    }
  ]
}
```

### `snapshot`
Full card state snapshot (either raw text blobs from `collector_sh` or pre-structured JSON from `dapmd`).
```json
{
  "type": "snapshot",
  "id": 3,
  "card": "STM32MP15-DK",
  "alsa_index": 0,
  "timestamp_ms": 1732660000123,
  "bias_levels": {"__ROOT__": "Standby", "cs42l51.0-004a": "On"},
  "widgets": [
    {
      "component": "cs42l51.0-004a",
      "name": "Left DAC",
      "raw": "Left DAC: On in 1 out 1 - R4(0x2) mask 0x2\n stream HiFi Playback active\n out \"static\" \"Left Output Mixer\" \"cs42l51.0-004a\"\n in \"static\" \"AIF1 Playback\" \"soc-i2s-dsp\""
    }
  ],
  "controls_format": "dapmd_json",
  "controls": [],
  "streams": [],
  "dpcm_raw": "optional raw <card>/dpcm FE<->BE state text",
  "probe_warnings": ["optional ASoC/DAPM dmesg warning lines"]
}
```

### `dapm_diff`
Differential widget update emitted by `dapmd` when only a subset of widgets changed.
```json
{
  "type": "dapm_diff",
  "card": "STM32MP15-DK",
  "timestamp_ms": 1732660000450,
  "changed_widgets": [
    {"component": "cs42l51.0-004a", "name": "Left DAC", "raw": "..."}
  ],
  "removed_widgets": [],
  "bias_levels": {"cs42l51.0-004a": "Standby"}
}
```

### `ctl_event`
Async ALSA control change event (from `SNDRV_CTL_IOCTL_SUBSCRIBE_EVENTS` or `alsactl monitor`).
```json
{
  "type": "ctl_event",
  "card_index": 0,
  "numid": 12,
  "name": "HP Mux",
  "mask": 1,
  "values": ["Line Bypass"]
}
```

### `ctl_ack` / `error`
Confirmation or error for a host command (`id` matches request `id`).
```json
{"type": "ctl_ack", "id": 4, "ok": true, "numid": 12, "values": ["DAC"]}
{"type": "error", "id": 4, "code": "EACCES", "message": "Permission denied writing /dev/snd/controlC0"}
```
