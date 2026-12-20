#!/bin/bash
# Use only exported files from exact revisions. Neither checkout is modified.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
mkdir -p .local
felix=ab1c196f0f592f7471d9c6a073fedd52edd5e5d3
rua=e355e7e63ba29861c4d5cf6b7386dd0fd6083b11
source="${RUA_CHECKOUT:-$PWD/../../rua-sim}"
if ! git cat-file -e "$felix^{commit}" 2>/dev/null; then
  git fetch --no-tags --depth=1 origin "$felix"
fi
if ! git -C "$source" cat-file -e "$rua^{commit}" 2>/dev/null; then
  source="$PWD/.local/rua"
  git init --quiet "$source"
  git -C "$source" fetch --no-tags --depth=1 https://github.com/Hebbian-Robotics/rua.git "$rua"
fi
git -C .. archive "$felix" app/server/{director,signals,sessionLog,memory}.ts app/package.json app/LICENSE app/native robot/{gestures,service}.py | tar -x -C .local
git -C "$source" archive "$rua" robots/so101 | tar -x -C .local
# Never export a networked robotClient. The unmodified Director can propose
# a reaction, but this isolated transport discards it before it reaches a robot.
cp no-motion.ts .local/app/server/robotClient.ts
echo "Prepared Desk Buddy ${felix:0:7} and Hebbian SO-101 ${rua:0:7} for local simulation"
