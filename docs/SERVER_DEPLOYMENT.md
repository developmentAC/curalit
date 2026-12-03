# CuraLit Server Deployment Guide

This guide explains how to deploy CuraLit on Linux or macOS for shared classroom or team use. The production setup below is Linux-specific.

On Apple Silicon and ARM Linux, the startup script selects amd64 emulation for
the default published CuraLit image. ARM Linux requires Docker to have amd64
emulation configured; emulation can be slower. Custom images retain their
native platform unless `CURALIT_PLATFORM` is set explicitly.

## Overview

CuraLit can run on a server accessible to multiple users on a network. This is ideal for:
- **Classroom settings** where students share a research corpus
- **Team research** with shared PubMed data and results
- **Institutional repositories** for literature-driven AI assistants

## Quick Start (10 minutes)

### 1. Clone and prepare

```bash
git clone https://github.com/developmentAC/curalit.git
cd curalit
```

### 2. Start the server

```bash
# Make accessible from any machine on the network
./start_curalit_server.sh --public --port 5050
```

The script will:
- Bind the web interface to the requested address and port
- Set up Docker containers
- Prompt for PubMed data setup

### 3. Add PubMed data

In a separate terminal:

```bash
# Download and extract a sample dataset
./download_pubmed_data.sh --dest /var/lib/curalit/data
```

Then restart:

```bash
./start_curalit_server.sh stop
CURALIT_DATA_DIR=/var/lib/curalit/data ./start_curalit_server.sh --public --port 5050
```

**Done!** Users can now access `http://<server-hostname>:5050`

The web interface has no built-in authentication. Restrict network access or
use an authenticated reverse proxy before exposing it.

---

## Production Setup (Linux Server)

For a stable, production deployment:

### Hardware Requirements

| Component | Minimum | Recommended |
|-----------|---------|------------|
| CPU | 4 cores | 8+ cores |
| RAM | 16 GB | 32+ GB |
| Storage | 500 GB | 1-2 TB |
| Network | 1 Gbps | 10 Gbps |

**Note:** Ollama (the LLM engine) uses GPU if available. For CPU-only, expect 5-10x slower inference.

### System Setup

```bash
# Update system
sudo apt update && sudo apt upgrade -y

# Install Docker
curl -fsSL https://get.docker.com -o get-docker.sh
sudo sh get-docker.sh
sudo usermod -aG docker $USER
newgrp docker

# Install wget and gzip (for data downloads)
sudo apt install wget gzip -y

# Create persistent data directories
sudo mkdir -p /var/lib/curalit/{data,output}
sudo chown $USER:$USER /var/lib/curalit/{data,output}
chmod 755 /var/lib/curalit/{data,output}
```

### Download PubMed Data

```bash
# Option A: Quick start (single file, ~30 MB)
./download_pubmed_data.sh --dest /var/lib/curalit/data

# Option B: Specific year (e.g., 2024, ~50 GB)
./download_pubmed_data.sh --year 2024 --dest /var/lib/curalit/data

# Option C: Recent updates (~10 GB, newest articles)
./download_pubmed_data.sh --updatefiles --dest /var/lib/curalit/data
```

**Large downloads?** Use a background process:

```bash
# Start download in background
nohup ./download_pubmed_data.sh --year 2024 --dest /var/lib/curalit/data > download.log 2>&1 &

# Monitor progress
tail -f download.log
```

### Start the Server

```bash
# Start with persistent directories
CURALIT_DATA_DIR=/var/lib/curalit/data \
CURALIT_OUT_DIR=/var/lib/curalit/output \
./start_curalit_server.sh --public --port 5050
```

Verify it's running:

```bash
./start_curalit_server.sh status
curl http://localhost:5050
```

### Configure for Automatic Restart

Using systemd (recommended):

```bash
# Create service file
sudo tee /etc/systemd/system/curalit.service > /dev/null <<EOF
[Unit]
Description=CuraLit Research Server
After=docker.service
Requires=docker.service

[Service]
Type=simple
WorkingDirectory=$(pwd)
Environment="CURALIT_DATA_DIR=/var/lib/curalit/data"
Environment="CURALIT_OUT_DIR=/var/lib/curalit/output"
Environment="CURALIT_PORT=5050"
ExecStart=$(pwd)/start_curalit_server.sh --public --port 5050
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

# Enable and start
sudo systemctl daemon-reload
sudo systemctl enable curalit
sudo systemctl start curalit

# Check status
sudo systemctl status curalit
```

Then manage with:

```bash
sudo systemctl start curalit
sudo systemctl stop curalit
sudo systemctl restart curalit
journalctl -u curalit -f  # View logs
```

---

## Multi-Instance Setup

Run multiple CuraLit instances for different projects:

```bash
# Terminal 1: Class A (port 5050)
export COMPOSE_PROJECT_NAME=class-a
export CURALIT_DATA_DIR=/var/lib/curalit/class-a/data
export CURALIT_OUT_DIR=/var/lib/curalit/class-a/output
export CURALIT_PORT=5050
./start_curalit_server.sh --public

# Terminal 2: Class B (port 5051)
export COMPOSE_PROJECT_NAME=class-b
export CURALIT_DATA_DIR=/var/lib/curalit/class-b/data
export CURALIT_OUT_DIR=/var/lib/curalit/class-b/output
export CURALIT_PORT=5051
./start_curalit_server.sh --public
```

Access:
- Class A: `http://server:5050`
- Class B: `http://server:5051`

Use the matching `COMPOSE_PROJECT_NAME` when running `status`, `logs`, `shell`,
or `stop` for each instance.

---

## Network & Security

### Firewall Configuration

For classroom/research networks only:

```bash
# Allow from subnet (e.g., 192.168.1.0/24)
sudo ufw allow from 192.168.1.0/24 to any port 5050

# Allow from specific machine
sudo ufw allow from 192.168.1.100 to any port 5050

# Check rules
sudo ufw status
```

### Reverse Proxy with Authentication (nginx)

For public-facing or multi-user servers, add authentication:

```bash
# Install nginx and tools
sudo apt install nginx apache2-utils -y

# Create password file
sudo htpasswd -c /etc/nginx/.htpasswd researcher
# (Enter password twice)

# Create nginx config
sudo tee /etc/nginx/sites-available/curalit > /dev/null <<'EOF'
server {
    listen 80;
    server_name research.example.edu;

    # Optional: redirect HTTP to HTTPS
    # return 301 https://$server_name$request_uri;

    location / {
        # Authentication required
        auth_basic "CuraLit Access";
        auth_basic_user_file /etc/nginx/.htpasswd;

        # Proxy to CuraLit
        proxy_pass http://localhost:5050;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        
        # For long-running operations
        proxy_read_timeout 1800s;
        proxy_connect_timeout 60s;
    }
}
EOF

# Enable site
sudo ln -sf /etc/nginx/sites-available/curalit /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx
```

Add more users:

```bash
# Add user (without overwriting)
sudo htpasswd /etc/nginx/.htpasswd another_researcher
```

---

## Troubleshooting

### Services won't start

```bash
# Check Docker
docker ps
docker compose ps

# Check logs
./start_curalit_server.sh logs

# Restart
./start_curalit_server.sh stop
./start_curalit_server.sh --public
```

### Out of disk space

```bash
# Check usage
df -h /var/lib/curalit

# Remove old results (keep data!)
rm -rf /var/lib/curalit/output/results_*

# Clean Docker cache
docker system prune
```

### Slow performance

```bash
# Check resource usage
docker stats

# Monitor system
htop

# If CPU-bound: may need more cores or better CPU
# If memory-bound: consider reducing worker count
docker compose down
# Edit docker-compose.yml, adjust gunicorn --workers
```

### Web interface won't load

```bash
# Test from server
curl http://localhost:5050

# Test firewall
sudo ufw status
# May need: sudo ufw allow 5050

# Check if container is healthy
docker compose ps
# STATUS should show "healthy"
```

---

## Maintenance

### Regular tasks

```bash
# View disk usage
du -sh /var/lib/curalit/*

# Backup results
rsync -av /var/lib/curalit/output/ /backup/curalit/

# Update CuraLit image
docker pull obonhamcarter/curalit:0.4.4
docker compose restart

# Clean old downloads
rm -rf /tmp/pubmed_downloads/
```

### Model Management

```bash
# List downloaded models
docker compose exec ollama ollama list

# Remove a model
docker compose exec ollama ollama rm llama3

# Download additional model
docker compose exec ollama ollama pull mistral
```

---

## Support & References

- **CuraLit GitHub:** https://github.com/developmentAC/curalit
- **PubMed FTP:** https://ftp.ncbi.nlm.nih.gov/pubmed/
- **Docker Docs:** https://docs.docker.com/
- **Ollama Models:** https://ollama.ai/library
