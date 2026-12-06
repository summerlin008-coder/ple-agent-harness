#!/usr/bin/env bash
set -euo pipefail

# Non-destructive 1-command remux script to layer Google Flow Music BGM underneath
# the narrated PLE Agent Harness V5 demo video without re-encoding video frames.
# Usage:
#   ./scripts/remux_flow_bgm.sh path/to/flow_music_bgm.mp3 [output_mp4]

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INPUT_MP4="${REPO_ROOT}/demo_assets/ple_agent_harness_demo.mp4"
BGM_PATH="${1:-}"
OUTPUT_MP4="${2:-${REPO_ROOT}/demo_assets/ple_agent_harness_demo_with_bgm.mp4}"

if [[ -z "${BGM_PATH}" ]]; then
  echo "Usage: $0 <flow_music_bgm.(mp3|wav|m4a)> [output_mp4]" >&2
  exit 1
fi
if [[ ! -f "${INPUT_MP4}" ]]; then
  echo "Error: demo MP4 not found at ${INPUT_MP4}" >&2
  exit 1
fi
if [[ ! -f "${BGM_PATH}" ]]; then
  echo "Error: BGM audio file not found at ${BGM_PATH}" >&2
  exit 1
fi

FFMPEG_BIN="$(command -v ffmpeg || true)"
if [[ -z "${FFMPEG_BIN}" ]]; then
  FALLBACK_FFMPEG="$(find "${HOME}/.gemini/antigravity/brain" -path "*/demo-recorder/node_modules/ffmpeg-static/ffmpeg" -type f 2>/dev/null | head -n 1 || true)"
  if [[ -n "${FALLBACK_FFMPEG}" && -x "${FALLBACK_FFMPEG}" ]]; then
    FFMPEG_BIN="${FALLBACK_FFMPEG}"
  else
    echo "Error: ffmpeg binary not found in PATH or scratch ffmpeg-static." >&2
    exit 1
  fi
fi

# Extract exact video duration using ffmpeg stderr metadata so fade-out aligns cleanly
DURATION="$("${FFMPEG_BIN}" -i "${INPUT_MP4}" 2>&1 | sed -n 's/.*Duration: \([0-9]*\):\([0-9]*\):\([0-9.]*\).*/\1*3600+\2*60+\3/p' | bc | head -n 1)"
if [[ -z "${DURATION}" ]]; then
  DURATION="120"
fi
FADE_OUT_START="$(python3 -c "print(max(0.0, float('${DURATION}') - 2.5))")"

echo "Remuxing ${INPUT_MP4} + BGM ${BGM_PATH} (duration=${DURATION}s, fade_out=${FADE_OUT_START}s) -> ${OUTPUT_MP4}"

"${FFMPEG_BIN}" -y \
  -i "${INPUT_MP4}" \
  -stream_loop -1 -i "${BGM_PATH}" \
  -filter_complex "\
[0:a]aformat=sample_rates=48000:channel_layouts=stereo[voice];\
[1:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.085,afade=t=in:st=0:d=1.5,afade=t=out:st=${FADE_OUT_START}:d=2.5[bgm_raw];\
[bgm_raw][voice]sidechaincompress=threshold=0.025:ratio=4:attack=40:release=350[bgm_ducked];\
[voice][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]" \
  -map 0:v -map "[aout]" \
  -c:v copy -c:a aac -b:a 192k -movflags +faststart -shortest \
  "${OUTPUT_MP4}"

echo "Wrote BGM-remuxed demo: ${OUTPUT_MP4}"
ls -lh "${OUTPUT_MP4}"
