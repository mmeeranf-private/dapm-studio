#!/bin/sh
# SPDX-License-Identifier: MIT
# Fast zero-install POSIX sh target collector for DAPM Studio.
# Uses a single awk pass for all widgets/bias/streams to minimize fork overhead on embedded CPUs.
set -eu

DEBUGFS_ROOT="${DAPM_DEBUGFS_ROOT:-/sys/kernel/debug/asoc}"
PROC_ASOUND="${DAPM_PROC_ASOUND:-/proc/asound}"
CARD="${1:-}"

case "$CARD" in
  */*|*\\*|.|..)
    printf '{"type":"error","id":0,"code":"EINVAL","message":"Invalid card name"}\n'
    exit 2
    ;;
esac

json_escape_stdin() {
  awk 'BEGIN { ORS=""; first=1 }
  {
    if (!first) printf "\\n"
    first=0
    gsub(/[\001-\007\013\016-\037]/, "")
    n=length($0)
    for (i=1; i<=n; i++) {
      c=substr($0, i, 1)
      if (c == "\\") printf "\\\\"
      else if (c == "\"") printf "\\\""
      else if (c == "\b") printf "\\b"
      else if (c == "\f") printf "\\f"
      else if (c == "\t") printf "\\t"
      else if (c != "\r") printf "%s", c
    }
  }'
}

find_alsa_index() {
  target="$1"
  if [ -r "$PROC_ASOUND/cards" ]; then
    awk -v tgt="$target" '
      /^[[:space:]]*[0-9]+[[:space:]]*\[/ {
        idx=$1
        total++
        last_idx=idx
        if (index($0, "[" tgt "]") > 0 || index($0, "- " tgt) > 0) {
          print idx
          found=1
          exit
        }
      }
      END {
        if (!found) {
          if (total == 1) print last_idx
          else print -1
        }
      }
    ' "$PROC_ASOUND/cards"
  else
    echo -1
  fi
}

if [ ! -d "$DEBUGFS_ROOT" ]; then
  printf '{"type":"error","id":0,"code":"NO_DEBUGFS","message":"Missing %s"}\n' "$DEBUGFS_ROOT"
  exit 1
fi

if [ -z "$CARD" ]; then
  for d in "$DEBUGFS_ROOT"/*; do
    [ -d "$d" ] || continue
    CARD="$(basename "$d")"
    break
  done
fi

if [ -z "$CARD" ] || [ ! -d "$DEBUGFS_ROOT/$CARD" ]; then
  printf '{"type":"error","id":0,"code":"NO_CARD","message":"No ASoC card found in %s"}\n' "$DEBUGFS_ROOT"
  exit 1
fi

ALSA_IDX="$(find_alsa_index "$CARD")"
HAS_AMIXER=false; command -v amixer >/dev/null 2>&1 && HAS_AMIXER=true
HAS_TINYMIX=false; command -v tinymix >/dev/null 2>&1 && HAS_TINYMIX=true
HAS_MON=false; command -v alsactl >/dev/null 2>&1 && HAS_MON=true

printf '{"type":"hello","protocol_version":1,"collector":"collector_sh","arch":"%s","capabilities":{"debugfs":true,"raw_ctl_ioctl":false,"alsactl_monitor":%s,"amixer":%s,"tinymix":%s,"tracefs":false}}\n' \
  "$(uname -m)" "$HAS_MON" "$HAS_AMIXER" "$HAS_TINYMIX"

CARD_DIR="$DEBUGFS_ROOT/$CARD"

# Emit header + bias_levels + widgets + streams in ONE single awk process
{
  printf 'CARD\t%s\t%s\n' "$CARD" "$ALSA_IDX"

  if [ -r "$CARD_DIR/dapm/bias_level" ]; then
    printf 'B\t__ROOT__\t%s\n' "$CARD_DIR/dapm/bias_level"
  elif [ -r "$CARD_DIR/bias_level" ]; then
    printf 'B\t__ROOT__\t%s\n' "$CARD_DIR/bias_level"
  fi
  if [ -d "$CARD_DIR/dapm" ]; then
    for f in "$CARD_DIR/dapm"/*; do
      [ -f "$f" ] || continue
      wname="${f##*/}"
      [ "$wname" = "bias_level" ] && continue
      [ "$wname" = "dapm_pop_time" ] && continue
      printf 'W\t__ROOT__\t%s\t%s\n' "$wname" "$f"
    done
  fi

  for cdir in "$CARD_DIR"/*; do
    [ -d "$cdir" ] || continue
    cname="${cdir##*/}"
    [ "$cname" = "dapm" ] && continue
    if [ -r "$cdir/dapm/bias_level" ]; then
      printf 'B\t%s\t%s\n' "$cname" "$cdir/dapm/bias_level"
    elif [ -r "$cdir/bias_level" ]; then
      printf 'B\t%s\t%s\n' "$cname" "$cdir/bias_level"
    fi
    if [ -d "$cdir/dapm" ]; then
      for f in "$cdir/dapm"/*; do
        [ -f "$f" ] || continue
        wname="${f##*/}"
        [ "$wname" = "bias_level" ] && continue
        [ "$wname" = "dapm_pop_time" ] && continue
        printf 'W\t%s\t%s\t%s\n' "$cname" "$wname" "$f"
      done
    fi
  done

  if [ "$ALSA_IDX" -ge 0 ] 2>/dev/null && [ -d "$PROC_ASOUND/card$ALSA_IDX" ]; then
    for pdir in "$PROC_ASOUND/card$ALSA_IDX"/pcm*; do
      [ -d "$pdir" ] || continue
      pname="${pdir##*/}"
      case "$pname" in
        pcm*p) dir="playback"; dev="${pname#pcm}"; dev="${dev%p}" ;;
        pcm*c) dir="capture"; dev="${pname#pcm}"; dev="${dev%c}" ;;
        *) continue ;;
      esac
      for sdir in "$pdir"/sub*; do
        [ -d "$sdir" ] || continue
        subname="${sdir##*/}"
        subdev="${subname#sub}"
        case "$subdev" in
          ""|*[!0-9]*) continue ;;
        esac
        sfile="$sdir/status"
        ifile="$sdir/info"
        hfile="$sdir/hw_params"
        [ -r "$sfile" ] || continue
        printf 'S\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$dev" "$subdev" "$dir" "$pname" "$ifile" "$sfile" "$hfile"
      done
    done
  fi
} | awk -F'\t' '
function jesc(s,    n, i, c, res) {
  res = ""
  gsub(/[\001-\007\013\016-\037]/, "", s)
  n = length(s)
  for (i = 1; i <= n; i++) {
    c = substr(s, i, 1)
    if (c == "\\") res = res "\\\\"
    else if (c == "\"") res = res "\\\""
    else if (c == "\b") res = res "\\b"
    else if (c == "\f") res = res "\\f"
    else if (c == "\t") res = res "\\t"
    else if (c != "\r") res = res c
  }
  return res
}
function read_all(path,    ln, acc, first) {
  acc = ""
  first = 1
  while ((getline ln < path) > 0) {
    if (!first) acc = acc "\\n"
    first = 0
    acc = acc jesc(ln)
  }
  close(path)
  return acc
}
BEGIN {
  nb = 0; nw = 0; ns = 0
}
$1 == "CARD" {
  card = $2; alsa_idx = $3
}
$1 == "B" {
  comp = $2; path = $3
  if ((getline lv < path) > 0) {
    gsub(/[\r\n]/, "", lv)
    b_comp[nb] = comp; b_val[nb] = lv; nb++
  }
  close(path)
}
$1 == "W" {
  w_comp[nw] = $2; w_name[nw] = $3; w_raw[nw] = read_all($4); nw++
}
$1 == "S" {
  s_dev[ns] = $2; s_sub[ns] = $3; s_dir[ns] = $4; s_name[ns] = $5; s_ifile[ns] = $6; s_sfile[ns] = $7; s_hfile[ns] = $8; ns++
}
END {
  printf "{\"type\":\"snapshot\",\"id\":0,\"collector\":\"collector_sh\",\"card\":\"%s\",\"alsa_index\":%s,\"bias_levels\":{", jesc(card), alsa_idx
  for (i = 0; i < nb; i++) {
    if (i > 0) printf ","
    printf "\"%s\":\"%s\"", jesc(b_comp[i]), jesc(b_val[i])
  }
  printf "},\"widgets\":["
  for (i = 0; i < nw; i++) {
    if (i > 0) printf ","
    printf "{\"component\":\"%s\",\"name\":\"%s\",\"raw\":\"%s\"}", jesc(w_comp[i]), jesc(w_name[i]), w_raw[i]
  }
  printf "],\"streams\":["
  for (i = 0; i < ns; i++) {
    if (i > 0) printf ","
    sname = s_name[i]
    if ((s_ifile[i] != "") && (getline ln < s_ifile[i]) >= 0) {
      close(s_ifile[i])
      while ((getline ln < s_ifile[i]) > 0) {
        if (ln ~ /^(name|id):/) {
          sub(/^[^:]*:[[:space:]]*/, "", ln)
          if (ln != "") { sname = ln; break }
        }
      }
      close(s_ifile[i])
    }
    state = "CLOSED"; rate = ""; ch = ""; fmt = ""
    while ((getline ln < s_sfile[i]) > 0) {
      if (ln ~ /^state:/) { sub(/^state:[[:space:]]*/, "", ln); state = ln }
      else if (ln ~ /^rate:/) { sub(/^rate:[[:space:]]*/, "", ln); rate = int(ln) }
      else if (ln ~ /^channels:/) { sub(/^channels:[[:space:]]*/, "", ln); ch = int(ln) }
      else if (ln ~ /^format:/) { sub(/^format:[[:space:]]*/, "", ln); fmt = ln }
    }
    close(s_sfile[i])
    if (state != "CLOSED" && s_hfile[i] != "" && (getline ln < s_hfile[i]) >= 0) {
      close(s_hfile[i])
      while ((getline ln < s_hfile[i]) > 0) {
        if (rate == "" && ln ~ /^rate:/) { sub(/^rate:[[:space:]]*/, "", ln); rate = int(ln) }
        else if (ch == "" && ln ~ /^channels:/) { sub(/^channels:[[:space:]]*/, "", ln); ch = int(ln) }
        else if (fmt == "" && ln ~ /^format:/) { sub(/^format:[[:space:]]*/, "", ln); fmt = ln }
      }
      close(s_hfile[i])
    }
    gsub(/[\r\n]/, "", sname); gsub(/[\r\n]/, "", state); gsub(/[\r\n]/, "", fmt)
    printf "{\"device\":%s,\"subdevice\":%s,\"direction\":\"%s\",\"name\":\"%s\",\"state\":\"%s\"", s_dev[i], s_sub[i], s_dir[i], jesc(sname), jesc(state)
    if (rate != "") printf ",\"rate\":%s", rate
    if (ch != "") printf ",\"channels\":%s", ch
    if (fmt != "") printf ",\"format\":\"%s\"", jesc(fmt)
    printf "}"
  }
  printf "]"
}'

if [ -r "$CARD_DIR/dpcm" ]; then
  printf ',"dpcm_raw":"'
  json_escape_stdin < "$CARD_DIR/dpcm"
  printf '"'
fi

DMESG_WARNS="$( (dmesg 2>/dev/null || true) | grep -iE 'asoc:|dapm|unknown pin|no source widget|failed to add route' | tail -n 20 || true )"
if [ -n "$DMESG_WARNS" ]; then
  printf ',"probe_warnings":['
  FIRST_W=1
  printf '%s\n' "$DMESG_WARNS" | while IFS= read -r wline; do
    [ -n "$wline" ] || continue
    if [ "$FIRST_W" -eq 0 ]; then printf ','; fi
    FIRST_W=0
    printf '"%s"' "$(printf '%s' "$wline" | json_escape_stdin)"
  done
  printf ']'
else
  printf ',"probe_warnings":[]'
fi

if [ "$HAS_AMIXER" = "true" ] && [ "$ALSA_IDX" -ge 0 ] 2>/dev/null; then
  CTL_ERR="$(mktemp 2>/dev/null || echo "")"
  printf ',"controls_format":"amixer_text","controls":"'
  if [ -n "$CTL_ERR" ]; then
    (amixer -c "$ALSA_IDX" contents 2>"$CTL_ERR" || true) | json_escape_stdin
    printf '"'
    if [ -s "$CTL_ERR" ]; then
      printf ',"controls_warning":"'
      json_escape_stdin < "$CTL_ERR"
      printf '"'
    fi
    rm -f "$CTL_ERR"
  else
    (amixer -c "$ALSA_IDX" contents 2>/dev/null || true) | json_escape_stdin
    printf '"'
  fi
  printf '}\n'
elif [ "$HAS_TINYMIX" = "true" ]; then
  printf ',"controls_format":"tinymix_text","controls":"'
  if [ "$ALSA_IDX" -ge 0 ] 2>/dev/null; then
    (tinymix -D "$ALSA_IDX" contents 2>/dev/null || true) | json_escape_stdin
  else
    (tinymix contents 2>/dev/null || true) | json_escape_stdin
  fi
  printf '"}\n'
else
  printf ',"controls_format":"dapmd_json","controls":[]}\n'
fi
