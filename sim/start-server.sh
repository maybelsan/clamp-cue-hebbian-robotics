#!/bin/sh
# RUA server with one simulated SO-101. Then run ./sim/start-mujoco.sh in a 2nd terminal.
# Needs a RUA source checkout (default ~/Projects/rua; override with RUA_CHECKOUT).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
rua=$(cd "${RUA_CHECKOUT:-$HOME/Projects/rua}" && pwd)
[ -d /opt/homebrew/opt/rustup/bin ] && export PATH=/opt/homebrew/opt/rustup/bin:$PATH
mkdir -p /tmp/hebbian-server
# files_directory must be absolute and contain the profile; generate per machine.
config=$(mktemp -t rua-sim-server).json
printf '{"files_directory": "%s/examples/mujoco_sim"}\n' "$rua" > "$config"
cd "$rua"
exec uv run cargo run --locked -p hebbian-rua-server -- serve --local-only-no-remote-cameras \
  --config "$config" --configuration-directory "$here/configuration" \
  --work-directory /tmp/hebbian-server --simulator-connect-seconds 120
