#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> [1/2] Building Vue 3 frontend (web/dist)..."
cd "$ROOT/web"
if [ ! -d node_modules ]; then
  if command -v pnpm >/dev/null 2>&1; then
    pnpm install
  else
    npm install
  fi
fi

if command -v pnpm >/dev/null 2>&1; then
  pnpm run build
else
  npm run build
fi
touch "$ROOT/web/dist/.gitkeep"

echo "==> [2/2] Embedding web/dist into Go single binary (bin/cpp-ticket)..."
cd "$ROOT"
mkdir -p bin
go build -trimpath -ldflags="-s -w" -o bin/cpp-ticket ./cmd/cpp-ticket

echo "==> Build complete: $ROOT/bin/cpp-ticket"
ls -lh "$ROOT/bin/cpp-ticket"
