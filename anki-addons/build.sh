#!/usr/bin/env bash
# Package an add-on folder into dist/<name>.ankiaddon.
# If config.local.json exists (gitignored, your real settings), it is merged
# over the public config.json inside the package.
set -euo pipefail
cd "$(dirname "$0")"
name="${1:-notion_2nd_brain}"
mkdir -p dist
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cp -R "$name/." "$tmp/"
rm -rf "$tmp/__pycache__" "$tmp/user_files" "$tmp/meta.json"
if [[ -f config.local.json ]]; then
  python3 - "$tmp/config.json" config.local.json <<'PY'
import json, sys
base = json.load(open(sys.argv[1], encoding="utf-8"))
base.update(json.load(open(sys.argv[2], encoding="utf-8")))
json.dump(base, open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
  echo "merged config.local.json"
fi
rm -f "dist/$name.ankiaddon"
(cd "$tmp" && zip -qr - .) > "dist/$name.ankiaddon"
echo "dist/$name.ankiaddon"
