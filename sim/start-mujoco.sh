#!/bin/sh
# MuJoCo physics for the simulated arm; connects to the server's sockets.
set -eu
cd "${RUA_CHECKOUT:-$HOME/Projects/rua}"
exec uv run --locked python examples/mujoco_sim/run.py --socket-directory /tmp/hebbian-server
