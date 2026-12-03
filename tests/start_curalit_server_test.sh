#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/project/sample_data"
cp "$root/start_curalit_server.sh" "$root/curalit_platform.sh" "$tmp/project/"
printf '<xml/>\n' > "$tmp/project/sample_data/synthetic_pubmed_sample.xml"

cat > "$tmp/bin/uname" <<'EOF'
#!/usr/bin/env bash
case "${1:-}" in
    -m) echo "$TEST_ARCH" ;;
    *) echo "$TEST_OS" ;;
esac
EOF
cat > "$tmp/bin/docker" <<'EOF'
#!/usr/bin/env bash
printf '%s|%s|%s|%s|%s|%s\n' "${CURALIT_PLATFORM:-native}" \
    "$CURALIT_SERVER_HOST" "$CURALIT_SERVER_PORT" \
    "$CURALIT_SERVER_DATA_DIR" "$CURALIT_SERVER_OUT_DIR" "$*" >> "$TEST_LOG"
case "$*" in
    "compose ps -q curalit") echo test-container ;;
    "inspect -f "*) echo healthy ;;
esac
EOF
chmod +x "$tmp/bin/uname" "$tmp/bin/docker"
export PATH="$tmp/bin:$PATH" TEST_LOG="$tmp/docker.log"
unset CURALIT_IMAGE CURALIT_PLATFORM CURALIT_HOST CURALIT_PORT CURALIT_DATA_DIR CURALIT_OUT_DIR

run_case() {
    local platform=$1 host=$2 port=$3 data=$4 out=$5
    shift 5
    : > "$TEST_LOG"
    "$@" > "$tmp/output"
    for command in 'compose pull' 'compose up -d'; do
        if ! grep -Fx "$platform|$host|$port|$data|$out|$command" "$TEST_LOG" >/dev/null; then
            echo "Missing expected Compose call: $command" >&2
            cat "$TEST_LOG" >&2
            exit 1
        fi
    done
    grep -F 'curalit search -k protein -k study --logic or -d /app/data -o getting_started' "$TEST_LOG" >/dev/null
}

export TEST_OS=Darwin TEST_ARCH=arm64
run_case linux/amd64 127.0.0.1 5050 ./data ./0_out "$tmp/project/start_curalit_server.sh" --skip-models
test -f "$tmp/project/data/synthetic_pubmed_sample.xml"
run_case linux/amd64 0.0.0.0 8080 "$tmp/custom data" "$tmp/custom output" \
    env CURALIT_DATA_DIR="$tmp/custom data" CURALIT_OUT_DIR="$tmp/custom output" \
    "$tmp/project/start_curalit_server.sh" --public --port 8080 --skip-models
grep -F 'no built-in authentication' "$tmp/output" >/dev/null
test -f "$tmp/custom data/synthetic_pubmed_sample.xml"
run_case native 127.0.0.1 5050 ./data ./0_out \
    env CURALIT_IMAGE=example/custom:latest "$tmp/project/start_curalit_server.sh" --skip-models
run_case linux/arm64 127.0.0.1 5050 ./data ./0_out \
    env CURALIT_PLATFORM=linux/arm64 "$tmp/project/start_curalit_server.sh" --skip-models
run_case linux/amd64 0.0.0.0 9090 ./data ./0_out \
    env CURALIT_HOST=0.0.0.0 CURALIT_PORT=9090 "$tmp/project/start_curalit_server.sh" --skip-models
grep -F 'no built-in authentication' "$tmp/output" >/dev/null
export TEST_ARCH=x86_64
run_case native 127.0.0.1 5050 ./data ./0_out "$tmp/project/start_curalit_server.sh" --skip-models
export TEST_OS=Linux TEST_ARCH=x86_64
run_case native 127.0.0.1 5050 ./data ./0_out "$tmp/project/start_curalit_server.sh" --skip-models
export TEST_ARCH=aarch64
run_case linux/amd64 127.0.0.1 5050 ./data ./0_out "$tmp/project/start_curalit_server.sh" --skip-models
grep -F 'requires Docker to have amd64 emulation configured' "$tmp/output" >/dev/null

: > "$TEST_LOG"
"$tmp/project/start_curalit_server.sh" status >/dev/null
grep -Fx 'linux/amd64|127.0.0.1|5050|./data|./0_out|compose ps' "$TEST_LOG" >/dev/null

mkdir -p "$tmp/empty"
rm "$tmp/project/sample_data/synthetic_pubmed_sample.xml"
: > "$TEST_LOG"
env CURALIT_DATA_DIR="$tmp/empty" "$tmp/project/start_curalit_server.sh" --skip-models > "$tmp/output"
grep -F '0 XML file(s)' "$tmp/output" >/dev/null
if grep -F 'curalit search' "$TEST_LOG" >/dev/null; then
    echo "Demo search should not run without XML data" >&2
    exit 1
fi
echo "Server startup tests passed."
