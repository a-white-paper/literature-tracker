#!/usr/bin/env bash
# Run on an Ubuntu x64 runner. Only the pinned GGUF file is shared across runs.
set -euo pipefail
work=$(mktemp -d)
trap 'if [[ -n "$server" ]]; then kill "$server" 2>/dev/null || true; fi' EXIT
server=""
model="$HOME/.cache/literature-ai/Qwen3-4B-Q4_K_M.gguf"
mkdir -p "$(dirname "$model")"
verify() {
  echo "$1  $2" | sha256sum --check --status
}
download() {
  curl -fsSL --retry 2 --connect-timeout 15 --max-time 180 "$1" -o "$2"
}
digest=7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5
if [[ ! -f "$model" ]] || ! verify "$digest" "$model"; then
  download "https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf" "$work/model"
  verify "$digest" "$work/model"
  mv "$work/model" "$model"
fi
download "https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-x64.tar.gz" "$work/llama.tar.gz"
verify 9dfd06783e12d2d03db426fa77497f380acea847b8b3ce1c24b9d6b11b401e9b "$work/llama.tar.gz"
tar xzf "$work/llama.tar.gz" -C "$work"
binary=$(find "$work" -type f -name llama-server -print -quit)
test -x "$binary"
# Keep inference local and pass no GitHub credentials to the model server.
env -i PATH="$PATH" LD_LIBRARY_PATH="$(dirname "$binary")" "$binary" \
  --model "$model" --alias Qwen3-4B-Q4_K_M --host 127.0.0.1 --port 18089 \
  --jinja --ctx-size 8192 --parallel 1 --threads "$(nproc)" >"$work/server.log" 2>&1 &
server=$!
for attempt in {1..60}; do
  if ! kill -0 "$server" 2>/dev/null; then tail -20 "$work/server.log"; exit 1; fi
  if curl -fs http://127.0.0.1:18089/health >/dev/null; then
    python scripts/enrich_ai.py --local --limit "$1"
    exit 0
  fi
  sleep 1
done
echo "::error::Local model failed to start."
exit 1
