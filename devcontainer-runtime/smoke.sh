#!/bin/bash
set -euo pipefail
test "$(id -u)" -ne 0
python --version
git --version
cc --version | head -1
make --version | head -1
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
python -m venv "$tmp/venv"
"$tmp/venv/bin/python" -m pip --version
"$tmp/venv/bin/python" -m pip check
printf '#include <stdio.h>\nint main(void){puts("ready");return 0;}\n' > "$tmp/main.c"
cc "$tmp/main.c" -o "$tmp/ready"
test "$("$tmp/ready")" = ready
git -C "$tmp" init --quiet
"$tmp/venv/bin/python" -c 'import json,sys; assert sys.version_info[:2] == (3,12); print(json.dumps({"fixture":"generic-python-build","status":"PASS","version":sys.version.split()[0]}))'
