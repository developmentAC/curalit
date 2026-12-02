"""CuraLit Web UI

A small Flask app that exposes CuraLit's CLI functionality (search, stats,
generate, RAG build/query/generate, and database build) through a browser
form. It works by shelling out to the compiled `curalit` binary, so it
requires no changes to the Rust codebase logic itself.

Run with:
    uv run webui/app.py
or:
    python webui/app.py
"""

from __future__ import annotations

import csv
import json
import os
import re
import shlex
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile
import zlib
from contextlib import closing
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, url_for
from werkzeug.exceptions import RequestEntityTooLarge

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "0_out"
WEBUI_ROOT = Path(__file__).resolve().parent

app = Flask(
    __name__,
    template_folder=str(WEBUI_ROOT / "templates"),
    static_folder=str(WEBUI_ROOT / "static"),
    static_url_path="/static",
)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB keyword file upload cap


def find_curalit_binary() -> str:
    """Locate the compiled curalit binary, preferring release over debug."""
    env_bin = os.environ.get("CURALIT_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin
    for candidate in (
        REPO_ROOT / "target" / "release" / "curalit",
        REPO_ROOT / "target" / "debug" / "curalit",
    ):
        if candidate.exists():
            return str(candidate)
    return "curalit"  # fall back to PATH


CURALIT_BIN = find_curalit_binary()


def run_process(cmd: list[str]) -> dict:
    """Run a command and capture its output."""
    try:
        result = subprocess.run(
            cmd,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=1800,
        )
        return {
            "command": shlex.join(cmd),
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
    except FileNotFoundError:
        return {
            "command": shlex.join(cmd),
            "returncode": -1,
            "stdout": "",
            "stderr": (
                f"Could not find executable '{cmd[0]}'."
                + (" Build it first with: cargo build --release" if cmd[0] == CURALIT_BIN else "")
            ),
        }
    except subprocess.TimeoutExpired:
        return {
            "command": shlex.join(cmd),
            "returncode": -1,
            "stdout": "",
            "stderr": "Command timed out after 30 minutes.",
        }


def run_command(args: list[str]) -> dict:
    """Run a curalit subcommand and capture its output."""
    return run_process([CURALIT_BIN, *args])


JOBS_LOCK = threading.Lock()
DURATIONS_FILE = OUT_DIR / ".webui_durations.json"
JOBS_DIR = OUT_DIR / ".webui_jobs"
PACKAGE_UPLOAD_LIMIT = 1024 * 1024 * 1024
PACKAGE_EXPANDED_LIMIT = 4 * 1024 * 1024 * 1024
PACKAGE_BROWSER_LIMIT = 50 * 1024 * 1024
PACKAGE_NAME = "zipto-package.zip"
PACKAGE_MODELFILE_LIMIT = 1024 * 1024


def load_durations() -> dict[str, list[float]]:
    try:
        return json.loads(DURATIONS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def record_duration(title: str, seconds: float) -> None:
    with JOBS_LOCK:
        data = load_durations()
        data[title] = (data.get(title, []) + [seconds])[-10:]
        try:
            DURATIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
            DURATIONS_FILE.write_text(json.dumps(data))
        except OSError:
            pass


def _get_job_file(job_id: str) -> Path:
    """Get the file path for storing job state."""
    return JOBS_DIR / f"{job_id}.json"


def _save_job(job_id: str, job: dict) -> None:
    """Atomically publish job state for all web workers."""
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=JOBS_DIR, delete=False) as temp:
            temp_path = Path(temp.name)
            json.dump(job, temp, default=str)
        os.replace(temp_path, _get_job_file(job_id))
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _load_job(job_id: str) -> dict | None:
    """Load job state from file."""
    try:
        return json.loads(_get_job_file(job_id).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _job_worker(job_id: str, args: list[str], executable: str | None = None) -> None:
    result = run_process([executable, *args]) if executable else run_command(args)
    job = _load_job(job_id)
    if job:
        job["result"] = result
        job["finished"] = time.time()
        _save_job(job_id, job)
        elapsed = job["finished"] - job["started"]
        if result["returncode"] == 0:
            record_duration(job["title"], elapsed)


def create_job(title: str) -> str:
    job_id = uuid.uuid4().hex
    history = load_durations().get(title, [])
    job = {
        "title": title,
        "started": time.time(),
        "finished": None,
        "result": None,
        "estimate": statistics.median(history) if history else None,
    }
    _save_job(job_id, job)
    return job_id


def start_job(title: str, args: list[str], executable: str | None = None):
    """Run a command in the background and redirect to its progress page."""
    job_id = create_job(title)
    threading.Thread(target=_job_worker, args=(job_id, args, executable), daemon=True).start()
    return redirect(url_for("job_page", job_id=job_id))


def job_status(job_id: str) -> dict:
    job = _load_job(job_id)
    if job is None:
        abort(404)
    done = job["result"] is not None
    elapsed = (job["finished"] or time.time()) - job["started"]
    estimate = job["estimate"]
    if done:
        percent, remaining = 100.0, 0.0
    elif estimate:
        # Cap below 100% until the process actually exits.
        percent = min(elapsed / estimate * 100, 95.0)
        remaining = max(estimate - elapsed, 0.0)
    else:
        percent, remaining = None, None
    return {
        "done": done,
        "title": job["title"],
        "elapsed": elapsed,
        "percent": percent,
        "remaining": remaining,
        "estimated": estimate is not None,
        "stage": job.get("stage"),
        "completed_stages": job.get("completed_stages", []),
    }


BROWSE_ROOTS = [Path.home().resolve(), REPO_ROOT.resolve()]


def _browse_allowed(path: Path) -> bool:
    return any(path.is_relative_to(root) for root in BROWSE_ROOTS)


def keywords_from_form(form, files) -> list[str]:
    """Collect keywords typed in a text field (comma/newline separated)."""
    raw = form.get("keywords", "")
    keywords = [k.strip() for k in raw.replace(",", "\n").splitlines() if k.strip()]
    return keywords


def save_keywords_file(files) -> str | None:
    """Save an uploaded keywords file and return its path, if provided."""
    upload = files.get("keywords_file")
    if upload and upload.filename:
        dest_dir = OUT_DIR / "uploads"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / upload.filename
        upload.save(dest)
        return str(dest)
    return None


def list_run_reports() -> list[dict]:
    """Find report.md files under 0_out/ for display in the UI."""
    reports = []
    if OUT_DIR.exists():
        for report in sorted(OUT_DIR.glob("*/report.md")):
            reports.append({"name": report.parent.name, "path": str(report)})
        for report in sorted(OUT_DIR.glob("*_report.md")):
            reports.append({"name": report.stem, "path": str(report)})
    return reports


def create_ollama_model(model_name: str, modelfile: Path) -> dict:
    """Create the generated Modelfile through Ollama's HTTP API."""
    content = modelfile.read_text(encoding="utf-8")
    base = re.search(r"^FROM\s+(\S+)\s*$", content, re.MULTILINE)
    system = re.search(r'^SYSTEM\s+"""(.*?)"""', content, re.MULTILINE | re.DOTALL)
    template = re.search(r'^TEMPLATE\s+"""(.*?)"""', content, re.MULTILINE | re.DOTALL)
    if not base or not system or not template:
        raise ValueError("The generated Modelfile is missing FROM, SYSTEM, or TEMPLATE.")
    parameters = {}
    for key, value in re.findall(r"^PARAMETER\s+(\w+)\s+(\S+)\s*$", content, re.MULTILINE):
        try:
            parameters[key] = int(value)
        except ValueError:
            try:
                parameters[key] = float(value)
            except ValueError:
                parameters[key] = value
    body = {
        "model": model_name,
        "from": base.group(1),
        "system": system.group(1).strip(),
        "template": template.group(1).strip(),
        "parameters": parameters,
        "stream": False,
    }
    url = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/") + "/api/create"
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=1800) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        with error:
            detail = error.read().decode("utf-8", errors="replace")
        raise ValueError(f"Ollama returned HTTP {error.code}: {detail}") from error
    if data.get("status") != "success":
        raise ValueError(f"Ollama did not create the model: {data}")
    cli = shlex.join(["env", f"OLLAMA_HOST={os.environ.get('OLLAMA_URL', 'http://localhost:11434')}",
                      "ollama", "create", model_name, "-f", str(modelfile)])
    return {"command": f"Ollama API: create {model_name}", "cli_command": cli,
            "cli_note": "Equivalent Ollama CLI command; the web app used the Ollama API.",
            "returncode": 0, "stdout": "Model created.", "stderr": ""}


def export_zipto_package(run_dir: Path, run_name: str, embedding_model: str) -> dict:
    files = {
        "results.csv": run_dir / "results.csv",
        "database.db": run_dir / "verification" / "articles" / "database.db",
        "Modelfile": run_dir / f"Modelfile_{run_name}",
    }
    manifest = json.dumps({"format": "curalit-zipto", "version": 1, "embedding_model": embedding_model})
    if files["Modelfile"].stat().st_size > PACKAGE_MODELFILE_LIMIT:
        raise ValueError("The generated Modelfile exceeds the package size limit.")
    expanded_size = sum(path.stat().st_size for path in files.values()) + len(manifest.encode("utf-8"))
    package_path = run_dir / PACKAGE_NAME
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=run_dir, delete=False) as temp:
            temp_path = Path(temp.name)
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            archive.writestr("manifest.json", manifest)
            for name, path in files.items():
                archive.write(path, name)
        import_eligible = temp_path.stat().st_size <= PACKAGE_UPLOAD_LIMIT and expanded_size <= PACKAGE_EXPANDED_LIMIT
        os.replace(temp_path, package_path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    code = ("from pathlib import Path; import sys; from webui.app import export_zipto_package; "
            "export_zipto_package(Path(sys.argv[1]), sys.argv[2], sys.argv[3])")
    return {"command": "Create Zip-to package",
            "cli_command": shlex.join([sys.executable, "-c", code, str(run_dir), run_name, embedding_model]),
            "cli_note": "Equivalent Python command; run from the project directory.",
            "returncode": 0, "stdout": f"Saved {package_path}",
            "stderr": "", "import_eligible": import_eligible}


def import_zipto_package(package_path: Path, run_dir: Path, run_name: str) -> str:
    expected = {"manifest.json", "results.csv", "database.db", "Modelfile"}
    with zipfile.ZipFile(package_path) as archive:
        entries = archive.infolist()
        if len(entries) != len(expected) or {entry.filename for entry in entries} != expected:
            raise ValueError("The archive is not a valid Zip-to package.")
        if any(entry.flag_bits & 1 for entry in entries):
            raise ValueError("Encrypted Zip-to packages are not supported.")
        if any(entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for entry in entries):
            raise ValueError("The package uses an unsupported compression method.")
        if sum(entry.file_size for entry in entries) > PACKAGE_EXPANDED_LIMIT:
            raise ValueError("The package exceeds the 4 GiB uncompressed limit.")
        if archive.getinfo("Modelfile").file_size > PACKAGE_MODELFILE_LIMIT:
            raise ValueError("The package Modelfile is too large.")
        manifest_entry = archive.getinfo("manifest.json")
        if manifest_entry.file_size > 65536:
            raise ValueError("The package manifest is too large.")
        manifest = json.loads(archive.read(manifest_entry))
        if (not isinstance(manifest, dict) or manifest.get("format") != "curalit-zipto"
                or manifest.get("version") != 1):
            raise ValueError("Unsupported Zip-to package format or version.")
        embedding_model = manifest.get("embedding_model")
        if not isinstance(embedding_model, str) or not embedding_model.strip() or len(embedding_model) > 255:
            raise ValueError("The package has an invalid embedding model.")
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT_DIR, prefix=".zipto-import-") as staging:
            staging_dir = Path(staging)
            destinations = {
                "results.csv": staging_dir / "results.csv",
                "database.db": staging_dir / "verification" / "articles" / "database.db",
                "Modelfile": staging_dir / f"Modelfile_{run_name}",
            }
            for name, destination in destinations.items():
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, destination.open("wb") as target:
                    shutil.copyfileobj(source, target)
            with destinations["results.csv"].open(encoding="utf-8", newline="") as file:
                rows = csv.reader(file)
                if next(rows, None) is None or next(rows, None) is None:
                    raise ValueError("The package has no articles in its CSV.")
            with closing(sqlite3.connect(destinations["database.db"].as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("SELECT pmid, title, authors, abstract, journal, pub_date, doi, mesh_terms, keywords FROM articles LIMIT 0")
            if run_dir.exists():
                raise FileExistsError(f"Run directory already exists: {run_dir}")
            os.rename(staging_dir, run_dir)
    return embedding_model


def _zipto_worker(job_id: str, keywords: list[str], questions: list[str], data_dir: str,
                  logic: str, base_model: str, embedding_model: str, run_name: str,
                  make_package: bool = False, import_path: Path | None = None) -> None:
    job = _load_job(job_id)
    if job is None:
        app.logger.error("Zip-to job %s disappeared before it started", job_id)
        if import_path is not None:
            import_path.unlink(missing_ok=True)
        return
    run_dir = OUT_DIR / run_name
    checkpoint = run_dir / "results.csv"
    database = run_dir / "verification" / "articles" / "database.db"
    keyword_args = [item for keyword in keywords for item in ("-k", keyword)]
    completed = []
    steps = []

    def run_step(label: str, operation) -> bool:
        job["stage"] = label
        job["completed_stages"] = completed
        _save_job(job_id, job)
        result = operation()
        steps.append({"title": label, **result})
        if result["returncode"] != 0:
            return False
        completed.append(label)
        _save_job(job_id, job)
        return True

    try:
        if import_path is not None:
            def import_package():
                nonlocal embedding_model
                embedding_model = import_zipto_package(import_path, run_dir, run_name)
                code = ("from pathlib import Path; import sys; from webui.app import import_zipto_package; "
                        "import_zipto_package(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])")
                return {"command": "Import Zip-to package",
                        "cli_command": shlex.join([sys.executable, "-c", code, "PATH_TO_PACKAGE.zip", str(run_dir), run_name]),
                        "cli_note": "Equivalent Python command; replace PATH_TO_PACKAGE.zip with the archive path.",
                        "returncode": 0, "stdout": "Package imported.", "stderr": ""}

            actions = [
                ("Import package", import_package),
                ("Generate statistics", lambda: run_command(["stats", "-c", str(checkpoint)])),
                ("Generate visualizations", lambda: run_process([sys.executable, str(run_dir / "visualize.py")])),
            ]
        else:
            actions = [
                ("Search and statistics", lambda: run_command(
                    ["search", *keyword_args, "-d", data_dir, "-o", run_name, "-l", logic])),
                ("Generate visualizations", lambda: run_process([sys.executable, str(run_dir / "visualize.py")])),
                ("Build verification database", lambda: run_command(
                    ["db-build", *keyword_args, "-d", data_dir, "-l", logic,
                     "-o", str(run_dir / "verification"), "-n", "articles"])),
                ("Generate Ollama Modelfile", lambda: run_command(
                    ["generate", "-c", str(checkpoint), "-m", run_name, "-b", base_model])),
            ]
        actions.extend([
            ("Create Ollama model", lambda: create_ollama_model(run_name, run_dir / f"Modelfile_{run_name}")),
            ("Build RAG index", lambda: run_command(
                ["rag-build", "-c", str(checkpoint), "-e", embedding_model, "-n", run_name])),
        ])
        if make_package:
            actions.append(("Create distributable package", lambda: export_zipto_package(run_dir, run_name, embedding_model)))
        failed = False
        for label, operation in actions:
            if not run_step(label, operation):
                failed = True
                break
            if label in ("Search and statistics", "Import package"):
                with checkpoint.open(encoding="utf-8", newline="") as file:
                    rows = csv.reader(file)
                    next(rows, None)
                    if next(rows, None) is None:
                        raise ValueError("No articles matched the keywords; change the keywords or matching logic.")
        if not failed:
            for number, question in enumerate(questions, 1):
                if not run_step(f"Question {number}", lambda: run_command(
                    ["rag-generate", "-q", question, "-m", run_name, "-n", run_name,
                     "-e", embedding_model, "--use-db", str(database)]
                )):
                    failed = True
                    break
        error = ""
    except (OSError, ValueError, urllib.error.URLError, csv.Error, EOFError, sqlite3.Error,
            zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error) as exc:
        failed = True
        error = f"{job.get('stage', 'Zip-to')}: {exc}"
        if job.get("stage") and (not steps or steps[-1]["title"] != job["stage"]):
            steps.append({"title": job["stage"], "command": "# Command unavailable: step failed before recording.",
                          "returncode": -1, "stdout": "", "stderr": str(exc)})
        app.logger.exception("Zip-to job %s failed", job_id)
    if import_path is not None:
        try:
            import_path.unlink(missing_ok=True)
        except OSError as exc:
            failed = True
            error = f"{error}\nCould not remove the uploaded package: {exc}".strip()
            app.logger.exception("Could not remove Zip-to upload for job %s", job_id)

    package_path = run_dir / PACKAGE_NAME
    package_size = package_path.stat().st_size if "Create distributable package" in completed else None
    package_step = next((step for step in steps if step["title"] == "Create distributable package"), None)
    job["result"] = {
        "command": f"Zip-to run: {run_name}",
        "returncode": 1 if failed else 0,
        "stdout": "",
        "stderr": error,
        "steps": steps,
        "run_name": run_name,
        "rag_ready": "Build RAG index" in completed,
        "embedding_model": embedding_model,
        "package_size": package_size,
        "package_browser_limit": PACKAGE_BROWSER_LIMIT,
        "package_import_eligible": package_step.get("import_eligible") if package_step else None,
    }
    job["finished"] = time.time()
    _save_job(job_id, job)


@app.route("/")
def index():
    return render_template("index.html", reports=list_run_reports(), curalit_bin=CURALIT_BIN)


@app.route("/commands")
def commands_page():
    scope = request.args.get("scope", "manual")
    if scope not in ("manual", "zipto"):
        abort(400)
    return render_template("commands.html", scope=scope)


def native_zipto_command(step: dict) -> str:
    """Translate a recorded Zip-to step for a native installation."""
    command = step.get("cli_command", step["command"])
    if (command.startswith("#") or command in ("Create Zip-to package", "Import Zip-to package")
            or command.startswith("Ollama API:")):
        return "# Native command unavailable for this step."
    try:
        args = shlex.split(command)
    except ValueError:
        return "# Native command unavailable: recorded command could not be parsed."
    if not args:
        return "# Native command unavailable: recorded command is empty."

    def project_path(value: str) -> str:
        path = Path(value)
        if path.is_absolute() and path.is_relative_to(REPO_ROOT):
            return str(path.relative_to(REPO_ROOT))
        return value

    title = step["title"]
    cli_steps = {"Search and statistics": "search", "Build verification database": "db-build",
                 "Generate Ollama Modelfile": "generate", "Generate statistics": "stats",
                 "Build RAG index": "rag-build"}
    expected = "rag-generate" if re.fullmatch(r"Question \d+", title) else cli_steps.get(title)
    if expected:
        if len(args) < 2 or args[1] != expected or len(args) % 2:
            return "# Native command unavailable: unexpected recorded command."
        args[0] = "./target/release/curalit"
        path_options = {"-d", "-o"} if title == "Build verification database" else set()
        if title == "Search and statistics":
            path_options = {"-d"}
        elif title in {"Generate Ollama Modelfile", "Generate statistics", "Build RAG index"}:
            path_options = {"-c"}
        elif re.fullmatch(r"Question \d+", title):
            path_options = {"--use-db"}
        for index in range(2, len(args), 2):
            if args[index] in path_options:
                args[index + 1] = project_path(args[index + 1])
        return shlex.join(args)
    if title == "Generate visualizations" and len(args) == 2:
        return shlex.join(["uv", "run", "python", project_path(args[1])])
    if (title == "Create Ollama model" and len(args) == 7 and args[0] == "env"
            and args[2:4] == ["ollama", "create"] and args[5] == "-f"):
        return shlex.join(["ollama", "create", args[4], "-f", project_path(args[6])])
    if title in {"Import package", "Create distributable package"} and len(args) == 6 and args[1] == "-c":
        args[3] = project_path(args[3])
        if title == "Import package":
            args[4] = project_path(args[4])
        return shlex.join(["uv", "run", "python", *args[1:]])
    return "# Native command unavailable for this step."


@app.route("/api/job/<job_id>/commands")
def job_commands(job_id: str):
    job = _load_job(job_id)
    if job is None:
        abort(404)
    result = job["result"]
    if result is None:
        return jsonify({"title": job["title"], "done": False})
    steps = result.get("steps")
    if steps is None:
        steps = [{"title": job["title"], **result}]
    lines = []
    native_lines = []
    for step in steps:
        title = step["title"].replace("\r", " ").replace("\n", " ")
        lines.append(f"# {title}" + (" (failed)" if step["returncode"] else ""))
        if "run_name" in result:
            native_lines.append(f"# {title}" + (" (failed)" if step["returncode"] else ""))
            native_lines.append(native_zipto_command(step))
            native_lines.append("")
        if step.get("cli_note"):
            lines.append(f"# {step['cli_note']}")
        command = step.get("cli_command", step["command"])
        if command in ("Create Zip-to package", "Import Zip-to package") or command.startswith("Ollama API:"):
            lines.append("# No command-line equivalent was recorded for this older job.")
        else:
            lines.append(command)
        lines.append("")
    return jsonify({
        "title": job["title"],
        "done": True,
        "succeeded": result["returncode"] == 0,
        "script": "\n".join(lines).rstrip(),
        "native_script": "\n".join(native_lines).rstrip() if native_lines else None,
    })


@app.route("/zip-to", methods=["GET", "POST"])
def zip_to():
    if request.method == "GET":
        return render_template("zip_to.html")
    keywords = keywords_from_form(request.form, request.files)
    questions = [line.strip() for line in request.form.get("questions", "").splitlines() if line.strip()]
    data_dir = request.form.get("data_dir", "./data").strip()
    base_model = request.form.get("base_model", "llama3").strip()
    embedding_model = request.form.get("embedding_model", "nomic-embed-text").strip()
    logic = request.form.get("logic", "and")
    if not keywords or not questions or not data_dir or not base_model or not embedding_model or logic not in ("and", "or"):
        return render_template("zip_to.html", error="Enter keywords, at least one question, a data directory, and both model names."), 400
    run_name = f"zipto-{uuid.uuid4().hex}"
    job_id = create_job("Zip-to")
    threading.Thread(
        target=_zipto_worker,
        args=(job_id, keywords, questions, data_dir, logic, base_model, embedding_model, run_name,
              request.form.get("make_package") == "1"),
        daemon=True,
    ).start()
    return redirect(url_for("job_page", job_id=job_id))


@app.route("/zip-to/import", methods=["POST"])
def zip_to_import():
    request.max_content_length = PACKAGE_UPLOAD_LIMIT + 1024 * 1024
    try:
        questions = [line.strip() for line in request.form.get("questions", "").splitlines() if line.strip()]
        upload = request.files.get("package")
        if not questions or not upload or not upload.filename:
            return render_template("zip_to.html", import_error="Choose a Zip-to package and enter at least one question."), 400
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=JOBS_DIR, prefix="upload-", suffix=".zip", delete=False) as temp:
            path = Path(temp.name)
            try:
                with upload.stream as source:
                    shutil.copyfileobj(source, temp)
                if temp.tell() > PACKAGE_UPLOAD_LIMIT:
                    raise ValueError("The package exceeds the 1 GiB upload limit.")
            except (OSError, ValueError):
                path.unlink(missing_ok=True)
                raise
    except RequestEntityTooLarge:
        return render_template("zip_to.html", import_error="The package exceeds the 1 GiB upload limit.", form_data={}), 413
    except ValueError as exc:
        return render_template("zip_to.html", import_error=str(exc)), 413

    run_name = f"zipto-{uuid.uuid4().hex}"
    try:
        job_id = create_job("Zip-to package import")
        threading.Thread(
            target=_zipto_worker,
            args=(job_id, [], questions, "", "and", "", "", run_name, False, path),
            daemon=True,
        ).start()
    except (OSError, RuntimeError):
        path.unlink(missing_ok=True)
        raise
    return redirect(url_for("job_page", job_id=job_id))


@app.route("/zip-to/package/<job_id>")
def zip_to_package(job_id: str):
    job = _load_job(job_id)
    result = job.get("result") if job else None
    if not result or result.get("package_size") is None:
        abort(404)
    package_path = (OUT_DIR / result["run_name"] / PACKAGE_NAME).resolve()
    if not package_path.is_relative_to(OUT_DIR.resolve()) or not package_path.is_file():
        abort(404)
    return send_file(package_path, as_attachment=True, download_name=f"{result['run_name']}.zip")


def visualization_runs() -> list[dict]:
    runs = []
    if not OUT_DIR.is_dir():
        return runs
    root = OUT_DIR.resolve()
    for run in sorted(OUT_DIR.iterdir()):
        if not run.is_dir() or not run.resolve().is_relative_to(root):
            continue
        html_dir = run / "html"
        files = []
        if html_dir.is_dir() and html_dir.resolve().is_relative_to(root):
            files = [file.name for file in sorted(html_dir.glob("*.html"))
                     if file.is_file() and file.resolve().is_relative_to(html_dir.resolve())]
        script = run / "visualize.py"
        has_script = script.is_file() and script.resolve().is_relative_to(run.resolve())
        if files or has_script:
            runs.append({"name": run.name, "files": files, "has_script": has_script})
    return runs


@app.route("/visualizations")
def visualizations():
    return render_template("visualizations.html", runs=visualization_runs())


@app.route("/run/visualizations/<run_name>", methods=["POST"])
def run_visualizations(run_name: str):
    run_dir = OUT_DIR / run_name
    script = run_dir / "visualize.py"
    if (not run_dir.resolve().is_relative_to(OUT_DIR.resolve()) or
            not script.is_file() or not script.resolve().is_relative_to(run_dir.resolve())):
        abort(404)
    return start_job(f"Visualizations: {run_name}", [str(script)], executable=sys.executable)


@app.route("/visualizations/<run_name>/<filename>")
def visualization_view(run_name: str, filename: str):
    return render_template("visualization_view.html", run_name=run_name, filename=filename)


@app.route("/visualization-file/<run_name>/<filename>")
def visualization_file(run_name: str, filename: str):
    html_dir = (OUT_DIR / run_name / "html").resolve()
    file = (html_dir / filename).resolve()
    if (not html_dir.is_relative_to(OUT_DIR.resolve()) or not file.is_relative_to(html_dir)
            or file.suffix.lower() != ".html" or not file.is_file()):
        abort(404)
    response = send_file(file, mimetype="text/html")
    response.headers["Content-Security-Policy"] = "sandbox allow-scripts allow-popups"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.route("/run/search", methods=["POST"])
def run_search():
    keywords = keywords_from_form(request.form, request.files)
    keywords_file = save_keywords_file(request.files)

    args = ["search"]
    for kw in keywords:
        args += ["-k", kw]
    if keywords_file:
        args += ["-f", keywords_file]
    args += ["-d", request.form.get("data_dir", "./data")]
    args += ["-o", request.form.get("output", "results")]
    args += ["-l", request.form.get("logic", "and")]
    args += ["-t", request.form.get("threshold", "1000")]
    if request.form.get("resume"):
        args += ["-r"]

    return start_job("Search", args)


@app.route("/run/stats", methods=["POST"])
def run_stats():
    checkpoint = request.form.get("checkpoint_file", "")
    return start_job("Stats", ["stats", "-c", checkpoint])


@app.route("/run/generate", methods=["POST"])
def run_generate():
    args = [
        "generate",
        "-c", request.form.get("checkpoint_file", ""),
        "-m", request.form.get("model_name", ""),
        "-b", request.form.get("base_model", "llama3"),
    ]
    if request.form.get("package"):
        args += ["-p"]
    return start_job("Generate Model", args)


@app.route("/run/db-build", methods=["POST"])
def run_db_build():
    keywords = keywords_from_form(request.form, request.files)
    keywords_file = save_keywords_file(request.files)

    args = ["db-build"]
    for kw in keywords:
        args += ["-k", kw]
    if keywords_file:
        args += ["-f", keywords_file]
    args += ["-d", request.form.get("data_dir", "./data")]
    args += ["-n", request.form.get("db_name", "curalit")]
    args += ["-l", request.form.get("logic", "and")]

    return start_job("Database Build", args)


@app.route("/run/rag-build", methods=["POST"])
def run_rag_build():
    args = [
        "rag-build",
        "-c", request.form.get("checkpoint_file", ""),
        "-e", request.form.get("embedding_model", "nomic-embed-text"),
        "-n", request.form.get("collection_name", "curalit_articles"),
    ]
    return start_job("RAG Build", args)


@app.route("/run/rag-generate", methods=["POST"])
def run_rag_generate():
    args = [
        "rag-generate",
        "-q", request.form.get("query", ""),
        "-m", request.form.get("model", "llama3"),
        "-n", request.form.get("collection_name", "curalit_articles"),
        "-e", request.form.get("embedding_model", "nomic-embed-text"),
        "-k", request.form.get("top_k", "5"),
    ]
    use_db = request.form.get("use_db", "").strip()
    if use_db:
        args += ["--use-db", use_db]

    return start_job("Ask a Question (RAG Generate)", args)


@app.route("/job/<job_id>")
def job_page(job_id):
    status = job_status(job_id)
    if status["done"]:
        job = _load_job(job_id)
        result = job["result"] if job else None
        return render_template("result.html", title=status["title"], result=result, reports=list_run_reports(), job_id=job_id)
    return render_template("job.html", job_id=job_id, title=status["title"])


@app.route("/api/job/<job_id>")
def job_api(job_id):
    return jsonify(job_status(job_id))


@app.route("/api/browse")
def browse():
    raw = request.args.get("path", "")
    base = Path(raw).expanduser() if raw else REPO_ROOT
    if not base.is_absolute():
        base = REPO_ROOT / base
    path = base.resolve()
    if path.is_file():
        path = path.parent
    if not path.is_dir() or not _browse_allowed(path):
        return jsonify({"error": "Path not available"}), 400

    entries = []
    try:
        for child in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if child.name.startswith("."):
                continue
            entries.append({"name": child.name, "is_dir": child.is_dir(), "path": str(child)})
    except PermissionError:
        return jsonify({"error": "Permission denied"}), 403
    parent = path.parent if path.parent != path and _browse_allowed(path.parent) else None
    return jsonify({"path": str(path), "parent": str(parent) if parent else None, "entries": entries})


@app.route("/report")
def view_report():
    path = request.args.get("path", "")
    content = ""
    if path and Path(path).resolve().is_relative_to(REPO_ROOT) and Path(path).exists():
        content = Path(path).read_text()
    return render_template("report.html", content=content, path=path)


if __name__ == "__main__":
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app.run(
        host=os.environ.get("CURALIT_HOST", "127.0.0.1"),
        port=int(os.environ.get("CURALIT_PORT", "5050")),
        debug=os.environ.get("CURALIT_DEBUG", "1") == "1",
    )
