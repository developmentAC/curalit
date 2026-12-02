#!/usr/bin/env bash
# download_pubmed_data.sh — download and extract PubMed XML files for CuraLit
#
# This script simplifies downloading PubMed data from NCBI's FTP server.
# It supports both baseline (complete historical data) and updatefiles (recent additions).
#
# Usage:
#   ./download_pubmed_data.sh                           download baseline (single file, recommended for trying)
#   ./download_pubmed_data.sh --baseline                download full baseline (large, ~160GB)
#   ./download_pubmed_data.sh --updatefiles             download recent updatefiles
#   ./download_pubmed_data.sh --year 2024               download specific year
#   ./download_pubmed_data.sh --year 2024 --dest /data  save to custom directory
#   ./download_pubmed_data.sh --help                    show this help
#
# Examples:
#
#   # Quick start: download one baseline file (~30 MB) for testing
#   ./download_pubmed_data.sh
#
#   # Download for a specific year (faster than full baseline)
#   ./download_pubmed_data.sh --year 2024 --dest /var/lib/curalit/data
#
#   # Download recent updatefiles (newer articles, ~10 GB)
#   ./download_pubmed_data.sh --updatefiles --dest /var/lib/curalit/data

set -euo pipefail

# Configuration
DEST_DIR="${DEST_DIR:-./data}"
DOWNLOAD_TYPE="baseline"  # baseline or updatefiles
YEAR=""
DOWNLOAD_ONE_FILE=0  # For quick testing
DOWNLOAD_FULL=0
SPEED_LIMIT="5m"  # 5 MB/s default rate limit

# FTP server
FTP_BASE="ftp://ftp.ncbi.nlm.nih.gov/pubmed"

# Formatting
info() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓ \033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m ! \033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m ✗ \033[0m %s\n' "$*" >&2; exit 1; }

# Parse arguments
while [[ $# -gt 0 ]]; do
    case "$1" in
        --baseline)
            DOWNLOAD_TYPE="baseline"
            DOWNLOAD_FULL=1
            shift
            ;;
        --updatefiles)
            DOWNLOAD_TYPE="updatefiles"
            shift
            ;;
        --year)
            if [[ $# -lt 2 ]]; then
                echo "Error: --year requires an argument" >&2
                exit 1
            fi
            YEAR="$2"
            shift 2
            ;;
        --dest)
            if [[ $# -lt 2 ]]; then
                echo "Error: --dest requires an argument" >&2
                exit 1
            fi
            DEST_DIR="$2"
            shift 2
            ;;
        --speed-limit)
            if [[ $# -lt 2 ]]; then
                echo "Error: --speed-limit requires an argument (e.g., 5m, 10m)" >&2
                exit 1
            fi
            SPEED_LIMIT="$2"
            shift 2
            ;;
        -h|--help|help)
            sed -n '2,46p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            echo "Try: $0 --help" >&2
            exit 1
            ;;
    esac
done

# Check dependencies
command -v wget >/dev/null 2>&1 || die "wget is not installed. Install it with: sudo apt install wget"
command -v gunzip >/dev/null 2>&1 || die "gunzip is not installed. Install it with: sudo apt install gzip"

# Create destination directory
mkdir -p "$DEST_DIR" || die "Could not create directory: $DEST_DIR"
ok "Output directory: $DEST_DIR"

# Calculate FTP paths
if [ "$DOWNLOAD_TYPE" = "baseline" ]; then
    FTP_PATH="$FTP_BASE/baseline"
    if [ -z "$YEAR" ]; then
        PATTERN="pubmed24n0001.xml.gz"  # Single file for quick testing
        DOWNLOAD_ONE_FILE=1
        info "Quick start mode: downloading single sample file"
        info "To download full baseline or specific year, use --baseline or --year 2024"
    elif [ "$YEAR" = "24" ] || [ "$YEAR" = "2024" ]; then
        PATTERN="pubmed24n*.xml.gz"
    else
        YEAR_SHORT="${YEAR: -2}"  # Last 2 digits
        PATTERN="pubmed${YEAR_SHORT}n*.xml.gz"
    fi
else
    FTP_PATH="$FTP_BASE/updatefiles"
    if [ -z "$YEAR" ]; then
        PATTERN="pubmed24n*.xml.gz"  # Recent updates
    else
        YEAR_SHORT="${YEAR: -2}"
        PATTERN="pubmed${YEAR_SHORT}n*.xml.gz"
    fi
fi

# Download
TMP_DIR=$(mktemp -d)
trap "rm -rf $TMP_DIR" EXIT

info "Downloading from: $FTP_PATH"
info "Pattern: $PATTERN"
info "Download speed limited to: $SPEED_LIMIT/s"
warn ""
warn "This may take a while. Download time depends on your connection and file size."
if [ "$DOWNLOAD_FULL" -eq 1 ]; then
    warn "Full baseline is ~160GB. Consider using --year instead."
fi
warn ""

wget -P "$TMP_DIR" -r -np -nH --cut-dirs=2 \
    --include="$PATTERN" \
    --limit-rate="$SPEED_LIMIT" \
    "$FTP_PATH" \
    || die "Download failed. Check your internet connection and FTP access."

# Count downloaded files
FILE_COUNT=$(find "$TMP_DIR" -name "*.xml.gz" | wc -l)
if [ "$FILE_COUNT" -eq 0 ]; then
    die "No files downloaded. Check the pattern and FTP path."
fi

ok "Downloaded $FILE_COUNT file(s)"

# Extract
info "Extracting XML files..."
find "$TMP_DIR" -name "*.xml.gz" -print0 | while IFS= read -r -d '' file; do
    info "Extracting: $(basename "$file")"
    gunzip -c "$file" > "$DEST_DIR/$(basename "${file%.gz}")" || die "Failed to extract $file"
done

ok "Extracted files to: $DEST_DIR"

# Summary
XML_COUNT=$(ls "$DEST_DIR"/*.xml 2>/dev/null | wc -l)
TOTAL_SIZE=$(du -sh "$DEST_DIR" 2>/dev/null | cut -f1)

cat <<EOF

────────────────────────────────────────────────────────────
 ✓ Download complete

 Location: $DEST_DIR
 Files:    $XML_COUNT XML files
 Size:     $TOTAL_SIZE

 Ready to use with CuraLit:
   ./start_curalit_server.sh --public --port 5050
   
 Or with custom data directory:
   CURALIT_DATA_DIR=$DEST_DIR ./start_curalit_server.sh --public
────────────────────────────────────────────────────────────
EOF
