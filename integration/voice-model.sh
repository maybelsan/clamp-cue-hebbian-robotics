#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
mkdir -p .local
cd .local
model=ggml-tiny.en-q5_1.bin
digest=c77c5766f1cef09b6b7d47f21b546cbddd4157886b3b5d6d4f709e91e66c7c2b
if [[ ! -e "$model" ]]; then
  curl -fsSL --retry 2 --max-time 200 "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$model" -o "$model.part"
  echo "$digest  $model.part" | shasum -a 256 -c -
  mv "$model.part" "$model"
fi
echo "$digest  $model" | shasum -a 256 -c -
