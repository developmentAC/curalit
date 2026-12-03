#!/usr/bin/env bash
# start_curalit_server.sh — start CuraLit on a server for shared classroom/team use
#
# This script configures CuraLit to be accessible from multiple machines on a network,
# with persistent storage. Authentication must be configured separately.
#
# Usage:
#   ./start_curalit_server.sh                    start with defaults (port 5050, localhost only)
#   ./start_curalit_server.sh --public           bind to 0.0.0.0 (accessible from any machine)
#   ./start_curalit_server.sh --port 8080        use port 8080 instead of 5050
#   ./start_curalit_server.sh --public --port 8080  both options
#   ./start_curalit_server.sh --skip-models      start without downloading LLM models
#   ./start_curalit_server.sh shell              open a shell inside the container
#   ./start_curalit_server.sh status             show running services
#   ./start_curalit_server.sh logs               follow the logs
#   ./start_curalit_server.sh stop               stop all services (data is kept)
#   ./start_curalit_server.sh --help             show this help
#
# Configuration via environment variables:
#   CURALIT_HOST          bind address (default: 127.0.0.1, use 0.0.0.0 for --public)
#   CURALIT_PORT          port number (default: 5050)
#   CURALIT_MODELS        space-separated model names (default: nomic-embed-text llama3)
#   CURALIT_IMAGE         Docker image name (default: obonhamcarter/curalit:0.4.4)
#   CURALIT_PLATFORM      image platform (default: amd64 emulation on ARM for the published image)
#   CURALIT_DATA_DIR      shared data directory (default: ./data, use absolute path for servers)
#   CURALIT_OUT_DIR       shared output directory (default: ./0_out, use absolute path for servers)
#
# Examples for server admins:
#
#   # Bind to network interface so students can connect from any machine
#   ./start_curalit_server.sh --public --port 5050
#
#   # Use persistent directories (not tied to repo location)
#   CURALIT_DATA_DIR=/var/lib/curalit/data CURALIT_OUT_DIR=/var/lib/curalit/0_out \
#     ./start_curalit_server.sh --public --port 5050
#
#   # Custom port to run multiple instances
#   COMPOSE_PROJECT_NAME=class1 CURALIT_PORT=5051 ./start_curalit_server.sh --public
#   COMPOSE_PROJECT_NAME=class2 CURALIT_PORT=5052 ./start_curalit_server.sh --public

set -euo pipefail

cd "$(dirname "$0")"

# Parse arguments
PUBLIC=0
SKIP_MODELS=0
COMMAND=""
CUSTOM_PORT=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --public)
            PUBLIC=1
            shift
            ;;
        --port)
            if [[ $# -lt 2 ]]; then
                echo "Error: --port requires an argument" >&2
                exit 1
            fi
            CUSTOM_PORT="$2"
            shift 2
            ;;
        --skip-models)
            SKIP_MODELS=1
            shift
            ;;
        shell|status|logs|stop)
            COMMAND="$1"
            shift
            ;;
        -h|--help|help)
            sed -n '2,/^set -euo pipefail/ { /^set -euo pipefail/d; s/^# \{0,1\}//; p; }' "$0"
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            echo "Try: $0 --help" >&2
            exit 1
            ;;
    esac
done

# Configuration
MODELS="${CURALIT_MODELS:-nomic-embed-text llama3}"
PORT="${CUSTOM_PORT:-${CURALIT_PORT:-5050}}"
HOST="${CURALIT_HOST:-127.0.0.1}"

# If --public flag is set, override host binding
if [ "$PUBLIC" -eq 1 ]; then
    HOST="0.0.0.0"
fi

# Support custom data and output directories (for servers, use absolute paths)
DATA_DIR="${CURALIT_DATA_DIR:-./data}"
OUT_DIR="${CURALIT_OUT_DIR:-./0_out}"

source ./curalit_platform.sh
configure_curalit_platform
export CURALIT_SERVER_HOST="$HOST" CURALIT_SERVER_PORT="$PORT"
export CURALIT_SERVER_DATA_DIR="$DATA_DIR" CURALIT_SERVER_OUT_DIR="$OUT_DIR"

# Formatting functions
info() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓ \033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m ! \033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m ✗ \033[0m %s\n' "$*" >&2; exit 1; }

check_docker() {
    command -v docker >/dev/null 2>&1 \
        || die "Docker is not installed. See: https://docs.docker.com/get-docker/"
    docker info >/dev/null 2>&1 \
        || die "Docker is installed but not running. Start Docker Desktop or the Docker daemon."
    docker compose version >/dev/null 2>&1 \
        || die "The 'docker compose' plugin is missing. Install it: https://docs.docker.com/compose/install/"
}

wait_for() {  # wait_for <description> <seconds> <command...>
    local what=$1 secs=$2; shift 2
    printf '    waiting for %s ' "$what"
    for _ in $(seq "$secs"); do
        if "$@" >/dev/null 2>&1; then echo; return 0; fi
        printf '.'; sleep 1
    done
    echo; return 1
}

curalit_healthy() {
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q curalit 2>/dev/null)" 2>/dev/null)" = healthy ]
}

start_server() {
    local skip_models=$1
    check_docker
    ok "Docker is running"
    if [ "$(uname -s)" = Linux ] && [ "${CURALIT_PLATFORM:-}" = linux/amd64 ] \
        && { [ "$(uname -m)" = aarch64 ] || [ "$(uname -m)" = arm64 ]; }; then
        warn "Running amd64 images on ARM Linux requires Docker to have amd64 emulation configured."
    fi

    # Create directories with proper permissions
    mkdir -p "$DATA_DIR" "$OUT_DIR"
    
    # For servers, ensure directories are readable by the Docker container user (UID 1000)
    if [ "$(uname)" = Linux ]; then
        chmod a+rwX "$OUT_DIR" 2>/dev/null || warn "Could not set permissions on $OUT_DIR (may need sudo)"
    fi
    
    # Warn if running on a server without custom paths
    if [ "$PUBLIC" -eq 1 ] && [[ "$DATA_DIR" == ./data* && "$OUT_DIR" == ./0_out* ]]; then
        warn ""
        warn "⚠ Running with --public using repository-local directories."
        warn "  For production servers, use absolute paths:"
        warn "  CURALIT_DATA_DIR=/var/lib/curalit/data CURALIT_OUT_DIR=/var/lib/curalit/0_out \\"
        warn "    $0 --public --port $PORT"
        warn ""
    fi
    
    shopt -s nullglob
    local xml_files=("$DATA_DIR"/*.xml)
    if [ "${#xml_files[@]}" -eq 0 ]; then
        warn "$DATA_DIR has no PubMed XML files."
        if [ -f sample_data/synthetic_pubmed_sample.xml ]; then
            cp sample_data/synthetic_pubmed_sample.xml "$DATA_DIR/"
            warn "Copied sample file. Replace with real PubMed data from https://ftp.ncbi.nlm.nih.gov/pubmed/"
            xml_files=("$DATA_DIR"/*.xml)
        else
            warn "To add PubMed data:"
            warn "  1. Download from: https://ftp.ncbi.nlm.nih.gov/pubmed/baseline/ or updatefiles/"
            warn "  2. Extract: gunzip pubmed*.xml.gz"
            warn "  3. Place in: $DATA_DIR/"
        fi
        warn ""
    fi
    shopt -u nullglob
    ok "Data directory: $DATA_DIR (${#xml_files[@]} XML file(s))"
    ok "Output directory: $OUT_DIR"

    # Display network configuration
    if [ "$PUBLIC" -eq 1 ]; then
        ok "Server mode: listening on all network interfaces"
        info "Access from other machines at http://<server-ip>:$PORT, if the network and firewall allow it."
    else
        ok "Binding to $HOST (use --public for all network interfaces)"
    fi
    if [ "$HOST" != 127.0.0.1 ] && [ "$HOST" != localhost ] && [ "$HOST" != ::1 ]; then
        warn "The web interface has no built-in authentication. Restrict access or use an authenticated proxy."
    fi
    ok "Web interface: http://localhost:$PORT (or http://$HOST:$PORT)"

    info "Downloading Docker images (CuraLit, Qdrant, Ollama)…"
    docker compose pull

    info "Starting services…"
    docker compose up -d

    wait_for "CuraLit" 120 curalit_healthy || die "CuraLit did not start. Check logs: docker compose logs curalit"
    ok "CuraLit is running"
    
    wait_for "Ollama" 60 docker compose exec -T ollama ollama list || die "Ollama did not start. Check logs: docker compose logs ollama"
    ok "Ollama is ready"

    if [ "$skip_models" = yes ]; then
        warn "Skipping model downloads. RAG questions need: $MODELS"
        warn "To download models manually, run:"
        warn "  docker compose exec ollama ollama pull llama3"
        warn "  docker compose exec ollama ollama pull nomic-embed-text"
    else
        for m in $MODELS; do
            if docker compose exec -T ollama ollama list 2>/dev/null | awk 'NR>1{print $1}' | grep -q "^$m\(:\|$\)"; then
                ok "Model $m already available"
            else
                info "Downloading model $m (this can take several minutes)…"
                docker compose exec -T ollama ollama pull "$m" || warn "Failed to download $m (may need to retry)"
            fi
        done
    fi

    # Optional: run a demo search
    if [ "${#xml_files[@]}" -gt 0 ]; then
        info "Running demo search…"
        docker compose exec -T -w /app curalit \
            curalit search -k protein -k study --logic or -d /app/data -o getting_started >/dev/null 2>&1 \
            && ok "Demo results in: $OUT_DIR/getting_started/report.md" \
            || warn "Demo search failed (data may not be in expected format)"
    fi

    cat <<EOF

────────────────────────────────────────────────────────────
 ✓ CuraLit is ready

 Access:  http://localhost:$PORT (when accessible locally)
 Data:    $DATA_DIR
 Results: $OUT_DIR

 Browser interface: form-based access to all commands
 Command line:      docker compose exec curalit /bin/sh

 Examples:
   docker compose exec curalit curalit search -k topic -d /app/data -o myrun
   docker compose exec curalit curalit rag-build -c /app/0_out/myrun/results.csv
   docker compose exec curalit curalit rag-generate -q "your question" -m llama3

 To stop:  ./start_curalit_server.sh stop
────────────────────────────────────────────────────────────
EOF
}

case "${COMMAND}" in
    start|"")
        start_server "$([ "$SKIP_MODELS" -eq 1 ] && echo yes || echo no)"
        ;;
    shell)
        check_docker
        docker compose exec -w /app curalit /bin/sh
        ;;
    status)
        check_docker
        docker compose ps
        ;;
    logs)
        check_docker
        docker compose logs -f curalit
        ;;
    stop)
        check_docker
        docker compose down
        ok "Stopped. Data in $DATA_DIR and results in $OUT_DIR are preserved."
        ;;
esac
