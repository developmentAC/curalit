# CuraLit Web UI - Path Configuration Fix

## Problem Description

The CuraLit web app at `localhost:5050` was giving "Not Found" errors when accessed after running `start_curalit.sh`. This was a path configuration issue affecting both template/static file serving and job status page access.

## Root Causes

### Issue 1: Inconsistent Flask Path Configuration
Flask was initializing with relative `template_folder` and absolute `static_folder` paths:
- `template_folder` = `templates` (relative path)
- `static_folder` = `/app/webui/static` (absolute path)

This inconsistency, combined with gunicorn's `--chdir webui` command, could cause path resolution failures.

### Issue 2: Multi-Worker Job State Loss
Gunicorn runs with 2 worker processes, each with its own Python process space. Job state was stored in an in-memory dictionary (`JOBS`):
- POST `/run/search` → stores job in Worker A's memory
- GET `/job/<id>` → hits Worker B, which doesn't have the job → 404 error

## Solution Applied

### Fix 1: Explicit Flask Path Configuration
Modified `webui/app.py` to explicitly configure Flask with absolute paths:

```python
WEBUI_ROOT = Path(__file__).resolve().parent

app = Flask(
    __name__,
    template_folder=str(WEBUI_ROOT / "templates"),
    static_folder=str(WEBUI_ROOT / "static"),
    static_url_path="/static",
)
```

**Benefits:**
- Consistent absolute paths for both template and static folders
- Flask can reliably find resources regardless of working directory
- No dependency on gunicorn's `--chdir` behavior

### Fix 2: File-Based Job State Persistence
Replaced in-memory job storage with file-based persistence:

```python
JOBS_DIR = OUT_DIR / ".webui_jobs"

def _save_job(job_id: str, job: dict) -> None:
    """Save job state to file."""
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    _get_job_file(job_id).write_text(json.dumps(job, default=str))

def _load_job(job_id: str) -> dict | None:
    """Load job state from file."""
    job_file = _get_job_file(job_id)
    if not job_file.exists():
        return None
    return json.loads(job_file.read_text())
```

**Benefits:**
- Job state persists across worker processes
- Each worker can read the same job files
- POST and GET requests can hit different workers without 404 errors
- Job tracking survives worker restarts

## Files Modified

- `webui/app.py` - Flask initialization and job state management

## Verification

All routes now work correctly:
- ✅ GET `/` - Home page loads
- ✅ GET `/static/style.css` - CSS files served
- ✅ GET `/static/browser.js` - JavaScript files served  
- ✅ POST `/run/search` - Form submission works
- ✅ GET `/job/<id>` - Job status pages load (now works across workers!)
- ✅ GET `/api/browse` - API endpoints functional

## How to Use

After applying this fix, simply run:

```bash
./start_curalit.sh
```

Or, if you prefer to run the containers manually:

```bash
# Option 1: Use local build (includes the fix)
docker compose build
docker compose up -d

# Option 2: Use pre-built image (from main branch after merge)
docker compose up -d
```

## Technical Details

### Why This Works with Multiple Workers

```
Before fix:
├─ Worker 1 (PID 7): POST /run/search → saves to Worker 1's JOBS dict
└─ Worker 2 (PID 8): GET /job/<id> → 404 (not in Worker 2's dict)

After fix:
├─ Worker 1 (PID 7): POST /run/search → saves to 0_out/.webui_jobs/<id>.json
└─ Worker 2 (PID 8): GET /job/<id> → reads from 0_out/.webui_jobs/<id>.json ✓
```

### Storage Location

Job state files are stored in: `0_out/.webui_jobs/`

Each job gets a file: `<job_id>.json` containing:
```json
{
  "title": "Search",
  "started": 1701552000.0,
  "finished": null,
  "result": null,
  "estimate": 15.5
}
```

## Backward Compatibility

- ✅ All existing Flask routes work unchanged
- ✅ User data and results unaffected
- ✅ Command-line interface unaffected
- ✅ No breaking changes to the API

## Deployment Notes

The Docker image has been rebuilt with these fixes. When you run `start_curalit.sh`, it will use:
1. Local build first (if `docker compose build` has been run)
2. Fall back to pulling the latest image from Docker Hub

To ensure you get the fixed version, run:
```bash
docker compose build
docker compose up -d
```
