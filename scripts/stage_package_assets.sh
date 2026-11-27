#!/bin/sh
# SPDX-License-Identifier: MIT
# Stage built frontend assets and target shell collector into host/backend/dapm_studio/_assets
# so Python wheels, system installs, and Yocto/distro packages work without a git checkout.
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ASSETS_DIR="$REPO_ROOT/host/backend/dapm_studio/_assets"

if [ ! -d "$REPO_ROOT/host/frontend/dist" ]; then
  echo "Frontend bundle missing at host/frontend/dist; build it with 'cd host/frontend && bun run build' first." >&2
  exit 1
fi

rm -rf "$ASSETS_DIR"
mkdir -p "$ASSETS_DIR/dist"
cp -R "$REPO_ROOT/host/frontend/dist/." "$ASSETS_DIR/dist/"
cp "$REPO_ROOT/target/collector_sh/dapm_collect.sh" "$ASSETS_DIR/dapm_collect.sh"
chmod 0755 "$ASSETS_DIR/dapm_collect.sh"
echo "Staged package assets in $ASSETS_DIR"
