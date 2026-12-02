# CuraLit: Local Literature Curation With AI Support

**Literature-Driven LLM Generator for Biomedical Research**

A parsing program written in Rust to curate articles for the creation of research literature reviews and foundational knowledge. Create Custom AI Research Assistants (LLMs) from PubMed Literature corpora.

![logo](graphics/curaLit_logo.png)

[Oliver Bonham-Carter](https://www.oliverbonhamcarter.com/) · with development testing by Vincent Mametjanov

* Email: obonhamcarter at allegheny.edu · [GitHub](https://github.com/developmentAC/curalit)
* Email: vincent.mametjanov at gmail.com · [GitHub](https://github.com/vincentmametjanov)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Rust](https://img.shields.io/badge/rust-%23000000.svg?style=flat&logo=rust&logoColor=white)](https://www.rust-lang.org/)
[![Version](https://img.shields.io/badge/version-0.4.4-blue.svg)](docs/CHANGELOG.md)

CuraLit extracts relevant articles from PubMed XML datasets and turns them into custom, literature-grounded AI assistants (via Ollama), a searchable statistics/visualization report, and a fact-verification database — so you can ask research questions and get answers backed by real, citable articles.

> Looking for full command history and past release notes? See [docs/CHANGELOG.md](docs/CHANGELOG.md). The previous, more detailed README has been archived at [docs/README_legacy_full.md](docs/README_legacy_full.md).

---

## Table of Contents

- [CuraLit: Local Literature Curation With AI Support](#curalit-local-literature-curation-with-ai-support)
  - [Table of Contents](#table-of-contents)
  - [Overview](#overview)
  - [Quick Start with Docker](#quick-start-with-docker)
  - [Server Deployment (for Classrooms & Teams)](#server-deployment-for-classrooms--teams)
  - [Requirements](#requirements)
  - [Installation](#installation)
    - [Download PubMed data](#download-pubmed-data)
  - [The Browser Interface](#the-browser-interface)
  - [Walkthrough: From Keywords to Answers](#walkthrough-from-keywords-to-answers)
    - [Step 1 — Search for articles](#step-1--search-for-articles)
    - [Step 2 — Explore the results](#step-2--explore-the-results)
    - [Step 3 — Build a verification database (recommended)](#step-3--build-a-verification-database-recommended)
    - [Step 4 — Build the RAG index](#step-4--build-the-rag-index)
    - [Step 5 — Ask a question](#step-5--ask-a-question)
    - [(Optional) Step 6 — Fine-tune a dedicated model instead](#optional-step-6--fine-tune-a-dedicated-model-instead)
  - [Command Reference](#command-reference)
  - [Understanding Your Output](#understanding-your-output)
  - [Testing](#testing)
  - [Troubleshooting](#troubleshooting)
  - [Further Documentation](#further-documentation)
  - [License](#license)
  - [Contact](#contact)
    - [A Work In Progress](#a-work-in-progress)

---

## Overview

CuraLit helps researchers:

- **Search** large PubMed datasets by keyword (streaming XML parser — scales to millions of articles)
- **Analyze** the matching corpus with statistics and interactive visualizations
- **Verify** facts with a local SQLite database (prevents AI hallucination of PMIDs/authors/DOIs)
- **Retrieve** grounded answers with RAG (Retrieval-Augmented Generation) — no fine-tuning required
- **Generate** a custom Ollama model fine-tuned on your curated literature (optional, alternative path)

All of this is available either from the command line, or from a **local browser interface** that exposes every command as a simple form.

![network_logo](graphics/network_01.png)
*Figure: interactive keyword/article network visualization.*

![MeSH_logo](graphics/mesh_01.png)
*Figure: frequency analysis of MeSH terms found in matching articles.*

## Quick Start with Docker

The fastest way to try CuraLit: no Rust, Python, Ollama or Qdrant to install. You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (or Docker Engine with the Compose plugin) running.

```bash
git clone https://github.com/developmentAC/curalit.git
cd curalit
./start_curalit.sh
```

The script:

1. checks that Docker is installed and running,
2. creates `data/` (your PubMed XML files) and `0_out/` (your results), copying in a small sample file if `data/` is empty,
3. pulls and starts three containers: CuraLit (`obonhamcarter/curalit:0.4.4`), Qdrant and Ollama,
4. downloads the Ollama models `nomic-embed-text` and `llama3` (about 5 GB, first run only),
5. runs a demo search into `0_out/getting_started/` and opens the browser interface at <http://localhost:5050>.

Day-to-day commands:

| Command | What it does |
|---|---|
| `./start_curalit.sh` | Start everything (fast after the first run) |
| `./start_curalit.sh shell` | Open a command line inside the container, where you run `curalit …` commands |
| `./start_curalit.sh status` | Show which services are running |
| `./start_curalit.sh logs` | Follow the CuraLit logs |
| `./start_curalit.sh stop` | Stop everything; data, results and models are kept |
| `./start_curalit.sh --skip-models` | Start without downloading the Ollama models |

Example session from the command line:

```bash
./start_curalit.sh shell
curalit search -k methanol -k poisoning -d ./data -o myrun
curalit rag-build -c 0_out/myrun/results.csv
curalit rag-generate -q "What treatments are used for methanol poisoning?" -m llama3
exit
```

Notes:

- Place real PubMed `.xml` files in `data/` (see [Download PubMed data](#download-pubmed-data)). Results appear in `0_out/` on your computer.
- Compose uses the web UI from this checkout, so updates to `webui/` take effect when the CuraLit container is restarted. Search and other long-running tasks show a progress page until their results are ready.
- The published image is built for amd64 (Intel/AMD). It runs on Intel Macs, Windows and Linux; Apple Silicon Macs run it through emulation, which is slower.
- Ollama inside Docker on macOS runs on the CPU only, so answers take longer than with a native Ollama install.
- The browser interface has no login and is bound to `localhost` only. See [docs/docker-usage.md](docs/docker-usage.md) for remote servers, running without this repository, and troubleshooting.
- Prefer plain Compose? `docker compose up -d` uses the same [docker-compose.yml](docker-compose.yml); download models with `docker compose exec ollama ollama pull llama3`.

---

## Server Deployment (for Classrooms & Teams)

For shared use across a classroom or research team, run CuraLit on a Linux server accessible from multiple machines.

### Quick Setup for System Admins

```bash
git clone https://github.com/developmentAC/curalit.git
cd curalit

# Start with public network access
./start_curalit_server.sh --public --port 5050
```

The script will:
1. Display the network address where students can access the app
2. Set up persistent data directories
3. Download and start all services
4. Display next steps for adding PubMed data

### Configure Persistent Data Directories

For production servers, use dedicated directories outside the repository:

```bash
# Create directories (as root or with sudo)
sudo mkdir -p /var/lib/curalit/{data,output}
sudo chown $USER:$USER /var/lib/curalit/{data,output}

# Start with absolute paths
CURALIT_DATA_DIR=/var/lib/curalit/data \
CURALIT_OUT_DIR=/var/lib/curalit/output \
./start_curalit_server.sh --public --port 5050
```

This keeps your data separate from the application code and survives repository updates.

### Download PubMed Data

PubMed data is freely available via FTP. System admins should download and prepare it once for all users:

```bash
# Create a temporary directory for downloads
mkdir -p /tmp/pubmed_downloads
cd /tmp/pubmed_downloads

# Option A: Download a specific subset (e.g., baseline year 2024)
# See available files at: https://ftp.ncbi.nlm.nih.gov/pubmed/baseline/
wget -r -np -nH --cut-dirs=2 \
  'ftp://ftp.ncbi.nlm.nih.gov/pubmed/baseline/' \
  --include='pubmed24n*.xml.gz' \
  --limit-rate=5m

# Option B: Download updatefiles (more recent articles, smaller files)
# wget -r -np -nH --cut-dirs=2 \
#   'ftp://ftp.ncbi.nlm.nih.gov/pubmed/updatefiles/' \
#   --include='pubmed24n*.xml.gz' \
#   --limit-rate=5m

# Extract all files
gunzip pubmed24n*.xml.gz

# Move to CuraLit data directory
mv pubmed24n*.xml /var/lib/curalit/data/

# Verify
ls -lh /var/lib/curalit/data/*.xml
```

**Note:** The full PubMed baseline (2024) contains ~37 million articles across ~1,300 files and is ~160 GB. For classroom use, consider:
- **Subset approach:** Download a few specific years or topics
- **Filtering:** Use keyword-based extraction if you have a specific research focus
- **Incremental:** Start with updatefiles (newer, smaller) instead of the full baseline

### Access from Multiple Machines

Once running with `--public`, students and researchers can access the interface from any machine on the network:

```
http://<server-hostname>:5050
http://<server-ip-address>:5050
```

For example, if your server is `research.example.edu`:
- **Browser:** http://research.example.edu:5050
- **Command line access:** `ssh research.example.edu` → `docker compose exec curalit /bin/sh`

### Day-to-Day Server Admin Commands

| Command | What it does |
|---|---|
| `./start_curalit_server.sh --public --port 5050` | Start the server (accessible from network) |
| `./start_curalit_server.sh status` | Show running services and resource usage |
| `./start_curalit_server.sh logs` | Follow real-time logs |
| `./start_curalit_server.sh shell` | Open a shell in the CuraLit container |
| `./start_curalit_server.sh stop` | Stop all services (data is kept) |
| `docker compose restart` | Restart after major updates |

### Running Multiple Instances

To run multiple CuraLit instances on the same server (e.g., for different classes or projects):

```bash
# Instance 1: Class A research
CURALIT_PORT=5050 \
CURALIT_DATA_DIR=/var/lib/curalit/class-a/data \
CURALIT_OUT_DIR=/var/lib/curalit/class-a/output \
./start_curalit_server.sh --public

# Instance 2: Class B research (in a separate terminal or via tmux/screen)
CURALIT_PORT=5051 \
CURALIT_DATA_DIR=/var/lib/curalit/class-b/data \
CURALIT_OUT_DIR=/var/lib/curalit/class-b/output \
./start_curalit_server.sh --public
```

Then each class accesses their own instance:
- Class A: http://server:5050
- Class B: http://server:5051

### Security Considerations

⚠️ **Important:** The browser interface has no built-in authentication. For shared servers:

1. **Network security:**
   - Only expose to your institutional network
   - Use a firewall to restrict access to your subnet
   - Consider running behind a reverse proxy (nginx) with authentication

2. **Data isolation:**
   - Use separate `CURALIT_DATA_DIR` and `CURALIT_OUT_DIR` per project/class
   - Each user's results appear in the shared `0_out/` folder (not private)
   - Treat any uploaded/shared data as accessible to all users

3. **Example: nginx reverse proxy with authentication**
   ```nginx
   server {
       listen 80;
       server_name research.example.edu;
       
       auth_basic "CuraLit Access";
       auth_basic_user_file /etc/nginx/.htpasswd;
       
       location / {
           proxy_pass http://localhost:5050;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
       }
   }
   ```

---

## Requirements

Requirements for building and running CuraLit from source (not needed for Docker):

| Tool | Purpose | Required for |
|---|---|---|
| Rust 1.70+ | Build the `curalit` CLI | Everything |
| [Ollama](https://ollama.ai/) | Run local LLMs and embeddings | RAG, model generation |
| [Qdrant](https://qdrant.tech/) | Vector database | RAG only |
| [uv](https://astral.sh/uv/) | Python dependency management | Visualizations, browser UI |

## Installation

```bash
git clone git@github.com:developmentAC/curalit.git
cd curalit

# Build the CLI (release build recommended)
cargo build --release
# Binary is at target/release/curalit

# Install Python dependencies (visualizations + browser UI)
uv sync
```

### Download PubMed data

Download the PubMed `.xml.gz` files you want to search from the [PubMed Baseline/Updatefiles FTP](https://ftp.ncbi.nlm.nih.gov/pubmed/) archives, extract them (`gunzip`), and place the resulting `.xml` files in `data/`.

---

## The Browser Interface

CuraLit ships with a small local web app that exposes every command (search, stats, model generation, RAG build/query/ask, database build) as a form — no need to remember CLI flags.

```bash
uv run webui/app.py
# then open http://127.0.0.1:5050 in your browser
```

The web UI shells out to your compiled `curalit` binary, so anything you can do on the command line, you can do from the browser. Results, logs, and links to each run's Markdown report are shown directly on the page.

On **Manual steps** and **Zip-to**, select **Show completed CLI commands** to view and copy the commands attempted by jobs opened in that browser. Failed jobs show only the steps attempted. Python and Ollama equivalents are labeled for operations performed through the web app. The commands contain the original keywords and questions, so review them before sharing. They use paths from the execution environment (including container paths under Docker); edit paths and run, model and collection names before using them in a pipeline. Job IDs for the last 50 opened jobs are stored in the browser profile, not in an account.

Zip-to command history also offers **Native-server commands**, using `./target/release/curalit` and project-relative paths. Run them from the project root after `cargo build --release` and `uv sync`, with the Ollama CLI, Ollama server, and Qdrant installed and running. For non-default service addresses, set `OLLAMA_URL` and `OLLAMA_HOST` to the same Ollama URL and `QDRANT_URL` to Qdrant's gRPC URL. External data paths and the placeholder for uploaded packages must be adjusted for the new server; choose fresh run, model and collection names consistently. Use the same PubMed data, software and model versions for comparable results. Generated answers can still vary. Older jobs may have steps whose commands were not recorded and cannot be translated.

### Zip-to and visualizations

Select **Zip-to**, enter keywords and one research question per line, and start the workflow. It searches the PubMed XML files, generates statistics and charts, builds a verification database and RAG index, creates a dedicated Ollama model, and answers each question. The progress page shows the current and completed steps; a failure stops the workflow and displays the command output. The base and embedding models must already be installed in Ollama, and Qdrant must be running.

Each Zip-to run uses a unique output directory, Ollama model and Qdrant collection, so separate runs do not mix their articles. Use the result page's **Ask another question** link to reuse those settings. These models and collections persist and consume storage until an administrator removes them. CuraLit's generated Modelfile configures the base model and system prompt; it does **not** fine-tune the model on the articles. RAG supplies the article context for answers.

To share a run, select **Create a distributable Zip-to package**. The ZIP contains the article CSV, verification database, generated Modelfile and embedding-model setting, not the Ollama weights or Qdrant index. Packages up to 50 MiB can be downloaded from the result page; larger packages stay in `0_out/<run>/zipto-package.zip` for transfer with `scp` or the displayed `wget` command. To use one, upload it in the Zip-to tab and enter new questions. CuraLit creates a new run and model, regenerates statistics and charts, and rebuilds the index; the recipient needs the original base and embedding models installed in Ollama and a running Qdrant. Uploads are limited to 1 GiB compressed and 4 GiB uncompressed; larger exports are saved but cannot be imported without changing those limits. This format is separate from the CLI's model-only and RAG packages. Packages may contain the underlying articles and should be shared only with intended recipients.

Select **Visualizations** to view the generated interactive HTML charts. Existing search runs can also generate or regenerate charts from this tab. The charts use Python packages installed by the project and may need network access for external JavaScript resources.

![](graphics/1_search.png)
A screenshot of the search screen. Statistics can be created from the results.


![](graphics/3_generate_models.png)
A screenshot of the model-building page. Here Ollama models may be created to be used for chatting about the research.

![](graphics/4_build_database.png)
A screenshot of the database construction page. A database is used in the project to ensure that the results remain factual and do not become distorted by the AI component of the project.

![](graphics/6_questions.png)
A screenshot of the screen where the user may interact with an Ollama model to brainstorm ideas, ask questions about methods, refine hypotheses and similar tasks which help to develop a research project.

All bash/CLI commands documented below continue to work exactly as before — the browser interface is an additional, optional way to drive the same functionality.

---

## Walkthrough: From Keywords to Answers

This walkthrough follows the same steps as [sampleRunScripts/quickRunCommands_13_sept_vi.sh](sampleRunScripts/quickRunCommands_13_sept_vi.sh). Every command below can also be run from the [browser interface](#the-browser-interface).

### Step 1 — Search for articles

```bash
curalit search -k "prosthetic" -k "joint" -k "analysis" -d ./data -o myResults
```

This creates a single, simply-named run folder: `0_out/myResults/`, containing:

- `results.csv` — the matched articles
- `stats.json` / `stats.log` — corpus statistics
- `visualize.py` — a ready-to-run visualization script
- `report.md` — a human-readable Markdown summary of this run

### Step 2 — Explore the results

```bash
uv run 0_out/myResults/visualize.py
```

Opens interactive HTML charts (keyword frequency, MeSH terms, journals, and a keyword-article network).

### Step 3 — Build a verification database (recommended)

```bash
curalit db-build -k "prosthetic" -k "joint" -k "analysis" -d ./data -n myResults
```

Creates `0_out/myResults/database.db`, a searchable SQLite database used to verify that any PMIDs/authors/DOIs mentioned by the AI actually exist in your corpus.

### Step 4 — Build the RAG index

```bash
curalit rag-build -c 0_out/myResults/results.csv
```

This embeds your articles (via Ollama's `nomic-embed-text` model) into a local Qdrant vector store, so questions can be answered using the exact text of matching articles.

### Step 5 — Ask a question

```bash
curalit rag-generate -m llama3 \
  -q "Describe a research project concerning prosthetics. Provide several articles to read, comment on them, and give references." \
  --use-db 0_out/myResults/database.db
```

The answer, along with any verified citations, is printed to the terminal **and** appended to `0_out/curalit_articles_report.md` (named after the RAG collection) so you keep a written record of every question you ask.

### (Optional) Step 6 — Fine-tune a dedicated model instead

If you'd rather fine-tune a standalone Ollama model instead of (or in addition to) RAG:

```bash
curalit generate -c 0_out/myResults/results.csv -m my-medical-llm -b llama3
ollama create my-medical-llm -f 0_out/myResults/Modelfile_my-medical-llm
ollama run my-medical-llm
```

---

## Command Reference

| Command | Purpose |
|---|---|
| `curalit search` | Search PubMed XML files for matching articles |
| `curalit stats` | (Re)generate statistics/visualizations from a checkpoint CSV |
| `curalit generate` | Create an Ollama Modelfile + training data from a checkpoint |
| `curalit package` | Package model files into a distributable archive |
| `curalit db-build` | Build a SQLite fact-verification database |
| `curalit rag-build` | Build a RAG vector index from a checkpoint |
| `curalit rag-query` | Retrieve raw passages relevant to a question |
| `curalit rag-generate` | Generate a full, cited answer using RAG (+ optional DB verification) |
| `curalit rag-package` | Package a RAG vector index for distribution |
| `curalit big-help` | Print detailed in-terminal help with examples |

Run `curalit <command> --help` for the full list of flags for any command. See [docs/DATABASE_FEATURE.md](docs/DATABASE_FEATURE.md) for detailed database/fact-verification documentation.

---

## Understanding Your Output

Every command writes into a single, simply-named run directory under `0_out/`:

```
0_out/
  myResults/
    results.csv           # matched articles (checkpoint)
    stats.json            # statistics (machine-readable)
    stats.log             # statistics (human-readable)
    visualize.py           # interactive visualization script
    database.db            # fact-verification database (if built)
    Modelfile_<model>       # Ollama configuration (if generated)
    training_<model>.jsonl  # fine-tuning data (if generated)
    report.md               # Markdown summary of everything run in this folder
```

If you run the same `-o name` twice, CuraLit will not silently overwrite your previous run — it creates `name_2/`, `name_3/`, etc. Use `--resume` to continue writing into the same folder instead.

RAG questions and answers (which aren't tied to a single search run) are appended to `0_out/<collection_name>_report.md` so you have a running transcript of everything you've asked.

---

## Testing

```bash
# Run the full Rust test suite
cargo test

# Run a specific test file
cargo test --test parser_test

# Integration tests requiring live services (Qdrant + Ollama)
cargo test --test rag_integration_test -- --ignored
```

See [tests/README.md](tests/README.md) for details on what each test suite covers.

---

## Troubleshooting

**"No XML files found"** — confirm your `-d/--data-dir` points to a directory containing `.xml` files (not `.xml.gz`).

**RAG commands fail to connect** — make sure Qdrant is running (`docker run -p 6333:6333 -p 6334:6334 -v $(pwd)/qdrant_storage:/qdrant/storage qdrant/qdrant`) and Ollama has the embedding model installed (`ollama pull nomic-embed-text`).

**Browser UI can't find the `curalit` binary** — build it first with `cargo build --release`, or set `CURALIT_BIN=/path/to/curalit` before running `uv run webui/app.py`.

**Too many articles matched** — narrow your keywords or switch from `OR` to `AND` logic (`-l and`).

---

## Further Documentation

- [docs/SERVER_DEPLOYMENT.md](docs/SERVER_DEPLOYMENT.md) — **System admin guide:** deploy CuraLit on a Linux server for classroom/team use, with PubMed data setup
- [docs/docker_running_steps.md](docs/docker_running_steps.md) — step-by-step Docker guide, including Ollama and model setup
- [docs/docker-usage.md](docs/docker-usage.md) — running CuraLit with Docker (servers, remote access, troubleshooting)
- [docs/notes/DATABASE_FEATURE.md](docs/DATABASE_FEATURE.md) — fact-verification database deep dive
- [docs/notes/QUICKSTART.md](docs/QUICKSTART.md) — condensed quick-start guide
- [docs/notes/CHANGELOG.md](docs/CHANGELOG.md) — release history
- [docs/quarto/presentation](docs/quarto/presentation/) — slide deck walkthrough
- [tests/README.md](tests/README.md) — test suite overview
- [docs/notes/README_legacy_full.md](docs/README_legacy_full.md) — the previous, more exhaustive README

## License

MIT — see [opensource.org/licenses/MIT](https://opensource.org/licenses/MIT).

## Contact

Oliver Bonham-Carter — obonhamcarter at allegheny.edu — [oliverbonhamcarter.com](https://www.oliverbonhamcarter.com/)

### A Work In Progress

Check back often to see the evolution of the project!! This project is a work-in-progress. Updates will come periodically.

If you would like to contribute to this project, **then please do!** For instance, if you see some low-hanging fruit or task that you could easily complete, that could add value to the project, then I would love to have your insight.

Otherwise, please create an Issue for bugs or errors. Since I am a teaching faculty member at Allegheny College, I may not have all the time necessary to quickly fix the bugs. I welcome the OpenSource Community to further the development of this project. Much thanks in advance.

If you appreciate this project, please consider clicking the project's _Star_ button. :-)
