#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/project/data" "$tmp/project/0_out"
cp "$root/start_curalit.sh" "$root/curalit_platform.sh" "$tmp/project/"
printf '<xml/>\n' > "$tmp/project/data/sample.xml"

cat > "$tmp/bin/uname" <<'EOF'
#!/usr/bin/env bash
case "${1:-}" in
    -m) echo "$TEST_ARCH" ;;
    *) echo "$TEST_OS" ;;
esac
EOF

cat > "$tmp/bin/docker" <<'EOF'
#!/usr/bin/env bash
printf '%s|%s\n' "${CURALIT_PLATFORM:-native}" "$*" >> "$TEST_LOG"
case "$*" in
    "compose ps -q curalit") echo test-container ;;
    "inspect -f "* ) echo healthy ;;
esac
EOF

cat > "$tmp/bin/open" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
chmod +x "$tmp/bin/uname" "$tmp/bin/docker" "$tmp/bin/open"
export PATH="$tmp/bin:$PATH" TEST_LOG="$tmp/docker.log"
unset CURALIT_IMAGE CURALIT_PLATFORM

run_case() {
    local expected=$1
    shift
    : > "$TEST_LOG"
    "$@" >/dev/null
    if ! grep -Fx "$expected|compose pull" "$TEST_LOG" >/dev/null \
        || ! grep -Fx "$expected|compose up -d" "$TEST_LOG" >/dev/null; then
        echo "Unexpected platform or missing Compose command; expected $expected" >&2
        cat "$TEST_LOG" >&2
        exit 1
    fi
}

export TEST_OS=Darwin TEST_ARCH=arm64
run_case linux/amd64 "$tmp/project/start_curalit.sh" --skip-models
run_case native env CURALIT_IMAGE=example/custom:latest "$tmp/project/start_curalit.sh" --skip-models
run_case linux/arm64 env CURALIT_PLATFORM=linux/arm64 "$tmp/project/start_curalit.sh" --skip-models
export TEST_ARCH=x86_64
run_case native "$tmp/project/start_curalit.sh" --skip-models
export TEST_OS=Linux TEST_ARCH=aarch64
run_case linux/amd64 "$tmp/project/start_curalit.sh" --skip-models
export TEST_ARCH=x86_64
run_case native "$tmp/project/start_curalit.sh" --skip-models

export TEST_OS=Darwin TEST_ARCH=arm64
: > "$TEST_LOG"
"$tmp/project/start_curalit.sh" status >/dev/null
grep -Fx 'linux/amd64|compose ps' "$TEST_LOG" >/dev/null
echo "Startup platform tests passed."
