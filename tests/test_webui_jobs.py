import importlib.util
import io
import json
import os
import shlex
import sqlite3
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch


APP_PATH = Path(__file__).resolve().parents[1] / "webui" / "app.py"


def load_worker(name):
    spec = importlib.util.spec_from_file_location(name, APP_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {APP_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class JobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.worker_a = load_worker("webui_worker_a")
        self.worker_b = load_worker("webui_worker_b")
        for worker in (self.worker_a, self.worker_b):
            setattr(worker, "JOBS_DIR", Path(self.temp.name) / "jobs")
            setattr(worker, "DURATIONS_FILE", Path(self.temp.name) / "durations.json")
            worker.app.config["TESTING"] = True

    def test_search_progress_and_result_are_visible_to_another_worker(self):
        with patch.object(self.worker_a.threading.Thread, "start"):
            response = self.worker_a.app.test_client().post(
                "/run/search", data={"keywords": "protein", "output": "test"}
            )
        self.assertEqual(response.status_code, 302)
        job_url = response.headers["Location"]
        job_id = job_url.rsplit("/", 1)[-1]
        client = self.worker_b.app.test_client()

        page = client.get(job_url)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Search in progress", page.data)
        self.assertFalse(client.get(f"/api/job/{job_id}").json["done"])

        result = {"command": "curalit search", "returncode": 0, "stdout": "Finished", "stderr": ""}
        with patch.object(self.worker_a, "run_command", return_value=result):
            self.worker_a._job_worker(job_id, ["search"])

        self.assertTrue(client.get(f"/api/job/{job_id}").json["done"])
        self.assertIn(b"Finished", client.get(job_url).data)
        self.assertEqual(client.get("/job/missing").status_code, 404)

    def test_update_does_not_expose_partial_json(self):
        worker = self.worker_a
        worker._save_job("test", {"result": None})
        original_replace = os.replace

        def verify_before_replace(source, destination):
            self.assertEqual(self.worker_b._load_job("test"), {"result": None})
            self.assertEqual(json.loads(Path(source).read_text()), {"result": "finished"})
            original_replace(source, destination)

        with patch.object(worker.os, "replace", side_effect=verify_before_replace):
            worker._save_job("test", {"result": "finished"})
        self.assertEqual(self.worker_b._load_job("test"), {"result": "finished"})
        self.assertEqual(len(list(worker.JOBS_DIR.iterdir())), 1)

    def test_storage_errors_are_not_reported_as_missing_jobs(self):
        worker = self.worker_a
        with patch.object(worker.tempfile, "NamedTemporaryFile", side_effect=PermissionError("read-only")):
            with self.assertRaises(PermissionError):
                worker.app.test_client().post("/run/search", data={"keywords": "protein"})

        worker.JOBS_DIR.mkdir(parents=True, exist_ok=True)
        (worker.JOBS_DIR / "bad.json").write_text("{")
        with self.assertRaises(json.JSONDecodeError):
            worker.app.test_client().get("/job/bad")

    def test_completed_manual_command_preserves_shell_quoting(self):
        worker = self.worker_a
        client = worker.app.test_client()
        with patch.object(worker.threading.Thread, "start"):
            response = client.post("/run/search", data={
                "keywords": "a 'quoted' term, x; echo unsafe",
                "data_dir": "/data with spaces",
            })
        job_id = response.headers["Location"].rsplit("/", 1)[-1]
        self.assertFalse(client.get(f"/api/job/{job_id}/commands").json["done"])
        args = ["search", "-k", "a 'quoted' term", "-k", "x; echo unsafe",
                "-d", "/data with spaces", "-o", "results", "-l", "and", "-t", "1000"]
        result = {"command": shlex.join([worker.CURALIT_BIN, *args]), "returncode": 0, "stdout": "", "stderr": ""}
        with patch.object(worker, "run_command", return_value=result):
            worker._job_worker(job_id, args)
        history = client.get(f"/api/job/{job_id}/commands").json
        self.assertTrue(history["done"])
        command = history["script"].splitlines()[-1]
        self.assertEqual(shlex.split(command), [worker.CURALIT_BIN, *args])
        self.assertEqual(client.get("/api/job/unknown/commands").status_code, 404)


class ZipToTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.worker = load_worker("webui_zipto_test")
        out_dir = Path(self.temp.name) / "0_out"
        setattr(self.worker, "OUT_DIR", out_dir)
        setattr(self.worker, "JOBS_DIR", out_dir / ".webui_jobs")
        setattr(self.worker, "DURATIONS_FILE", out_dir / ".webui_durations.json")
        self.worker.app.config["TESTING"] = True
        self.client = self.worker.app.test_client()

    def create_database(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE articles (pmid TEXT, title TEXT, authors TEXT, abstract TEXT, "
                       "journal TEXT, pub_date TEXT, doi TEXT, mesh_terms TEXT, keywords TEXT)")
            db.commit()

    def test_submit_requires_keywords_and_questions(self):
        response = self.client.post("/zip-to", data={"keywords": "cancer"})
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"at least one question", response.data)
        self.assertFalse(self.worker.JOBS_DIR.exists())

    def test_workflow_connects_outputs_and_answers_each_question(self):
        worker = self.worker
        run = "zipto-test"
        run_dir = worker.OUT_DIR / run
        job_id = worker.create_job("Zip-to")
        calls = []

        def command(args):
            calls.append(args)
            if args[0] == "search":
                run_dir.mkdir()
                (run_dir / "results.csv").write_text("PMID,Title\n1,Article\n")
            return {"command": args[0], "returncode": 0, "stdout": args[0] + " output", "stderr": ""}

        ok = {"command": "external", "returncode": 0, "stdout": "", "stderr": ""}
        with patch.object(worker, "run_command", side_effect=command), \
             patch.object(worker, "run_process", return_value=ok) as plots, \
             patch.object(worker, "create_ollama_model", return_value=ok) as model:
            worker._zipto_worker(job_id, ["cancer", "therapy"], ["First?", "Second?"],
                                 "./data", "or", "llama3", "nomic-embed-text", run)
        self.assertEqual([call[0] for call in calls],
                         ["search", "db-build", "generate", "rag-build", "rag-generate", "rag-generate"])
        self.assertEqual(calls[0][1:5], ["-k", "cancer", "-k", "therapy"])
        self.assertEqual(calls[1][1:5], ["-k", "cancer", "-k", "therapy"])
        self.assertIn(str(run_dir / "results.csv"), calls[2])
        self.assertIn(str(run_dir / "results.csv"), calls[3])
        for call, question in zip(calls[4:], ("First?", "Second?")):
            self.assertIn(question, call)
            self.assertEqual(call[call.index("-m") + 1], run)
            self.assertEqual(call[call.index("-n") + 1], run)
            self.assertEqual(call[call.index("--use-db") + 1],
                             str(run_dir / "verification" / "articles" / "database.db"))
        plots.assert_called_once_with([worker.sys.executable, str(run_dir / "visualize.py")])
        model.assert_called_once_with(run, run_dir / f"Modelfile_{run}")
        result = worker._load_job(job_id)["result"]
        self.assertEqual(result["returncode"], 0)
        self.assertEqual(len(result["steps"]), 8)
        page = self.client.get(f"/job/{job_id}").data
        self.assertIn(b"Question 2", page)
        self.assertIn(b"Ask another question about this run", page)
        follow_up = self.client.get(
            "/?model=zipto-test&collection=zipto-test&embedding=custom&database=0_out%2Fzipto-test%2Fverification%2Farticles%2Fdatabase.db"
        ).data
        self.assertIn(b'name="model" value="zipto-test"', follow_up)
        self.assertIn(b'name="collection_name" value="zipto-test"', follow_up)
        self.assertIn(b'name="embedding_model" value="custom"', follow_up)
        self.assertIn(b'value="0_out/zipto-test/verification/articles/database.db"', follow_up)

    def test_failed_step_stops_workflow_and_shows_error(self):
        worker = self.worker
        job_id = worker.create_job("Zip-to")
        failure = {"command": "search", "returncode": 1, "stdout": "", "stderr": "bad data"}
        with patch.object(worker, "run_command", return_value=failure) as command, \
             patch.object(worker, "run_process") as plots:
            worker._zipto_worker(job_id, ["cancer"], ["Why?"], "./data", "and",
                                 "llama3", "nomic-embed-text", "zipto-test")
        self.assertEqual(command.call_count, 1)
        plots.assert_not_called()
        self.assertEqual(worker._load_job(job_id)["result"]["returncode"], 1)
        self.assertIn(b"bad data", self.client.get(f"/job/{job_id}").data)

    def test_model_creation_uses_generated_modelfile(self):
        modelfile = Path(self.temp.name) / "Modelfile"
        modelfile.write_text('FROM llama3\nSYSTEM """A system prompt"""\n'
                             'PARAMETER temperature 0.7\nPARAMETER top_k 40\n'
                             'TEMPLATE """{{ .System }} {{ .Prompt }}"""\n')
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"status":"success"}'
        with patch.object(self.worker.urllib.request, "urlopen", return_value=response) as urlopen:
            result = self.worker.create_ollama_model("zipto-test", modelfile)
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload["from"], "llama3")
        self.assertEqual(payload["model"], "zipto-test")
        self.assertEqual(payload["system"], "A system prompt")
        self.assertEqual(payload["template"], "{{ .System }} {{ .Prompt }}")
        self.assertEqual(payload["parameters"], {"temperature": 0.7, "top_k": 40})
        command = shlex.split(result["cli_command"])
        self.assertEqual(command[-5:], ["ollama", "create", "zipto-test", "-f", str(modelfile)])
        self.assertIn("OLLAMA_HOST=", command[1])

    def test_model_creation_reports_ollama_errors(self):
        worker = self.worker
        modelfile = Path(self.temp.name) / "Modelfile"
        modelfile.write_text('FROM missing\nSYSTEM """prompt"""\nTEMPLATE """template"""\n')
        error = worker.urllib.error.HTTPError(
            "http://localhost/api/create", 404, "Not Found", {}, io.BytesIO(b"model not found")
        )
        with patch.object(worker.urllib.request, "urlopen", side_effect=error):
            with self.assertRaisesRegex(ValueError, "model not found"):
                worker.create_ollama_model("zipto-test", modelfile)

    def test_empty_search_stops_before_downstream_steps(self):
        worker = self.worker
        job_id = worker.create_job("Zip-to")
        run_dir = worker.OUT_DIR / "zipto-test"
        run_dir.mkdir()
        (run_dir / "results.csv").write_text("PMID,Title\n")
        ok = {"command": "search", "returncode": 0, "stdout": "", "stderr": ""}
        with patch.object(worker, "run_command", return_value=ok) as command, \
             patch.object(worker, "run_process") as plots:
            worker._zipto_worker(job_id, ["missing"], ["Why?"], "./data", "and",
                                 "llama3", "nomic-embed-text", "zipto-test")
        self.assertEqual(command.call_count, 1)
        plots.assert_not_called()
        self.assertIn("No articles matched", worker._load_job(job_id)["result"]["stderr"])

    def test_visualizations_are_discovered_and_served_in_sandbox(self):
        run = self.worker.OUT_DIR / "example"
        html = run / "html"
        html.mkdir(parents=True)
        (run / "visualize.py").write_text("print('visualize')")
        (html / "dashboard.html").write_text("<html>plot</html>")
        outside = Path(self.temp.name) / "outside.html"
        outside.write_text("outside")
        (html / "escape.html").symlink_to(outside)

        listing = self.client.get("/visualizations")
        self.assertIn(b"dashboard.html", listing.data)
        self.assertNotIn(b"escape.html", listing.data)
        chart = self.client.get("/visualization-file/example/dashboard.html")
        self.assertEqual(chart.status_code, 200)
        self.assertEqual(chart.headers["Content-Security-Policy"], "sandbox allow-scripts allow-popups")
        chart.close()
        self.assertEqual(self.client.get("/visualization-file/example/escape.html").status_code, 404)
        viewer = self.client.get("/visualizations/example/dashboard.html")
        self.assertIn(b'sandbox="allow-scripts allow-popups"', viewer.data)
        with patch.object(self.worker.threading.Thread, "start"):
            self.assertEqual(self.client.post("/run/visualizations/example").status_code, 302)

    def test_package_round_trip_and_download(self):
        worker = self.worker
        run = worker.OUT_DIR / "zipto-original"
        database = run / "verification/articles/database.db"
        self.create_database(database)
        (run / "results.csv").write_text("PMID,Title\n1,Article\n")
        (run / "Modelfile_zipto-original").write_text(
            'FROM llama3\nSYSTEM """prompt"""\nTEMPLATE """template"""\n'
        )
        with patch.object(worker, "PACKAGE_UPLOAD_LIMIT", 1):
            exported = worker.export_zipto_package(run, "zipto-original", "embedding-model")
        self.assertFalse(exported["import_eligible"])
        package_command = shlex.split(exported["cli_command"])
        self.assertEqual(package_command[-3:], [str(run), "zipto-original", "embedding-model"])
        self.assertIn("export_zipto_package", package_command[2])
        package = run / worker.PACKAGE_NAME
        package.unlink()
        subprocess.run(package_command, cwd=APP_PATH.parents[1], check=True, capture_output=True, text=True)
        self.assertTrue(package.is_file())
        imported = worker.OUT_DIR / "zipto-new"
        self.assertEqual(worker.import_zipto_package(package, imported, "zipto-new"), "embedding-model")
        self.assertEqual((imported / "results.csv").read_bytes(), (run / "results.csv").read_bytes())
        self.assertEqual((imported / "verification/articles/database.db").read_bytes(), database.read_bytes())
        self.assertTrue((imported / "Modelfile_zipto-new").is_file())

        job_id = worker.create_job("Zip-to")
        job = worker._load_job(job_id)
        job["result"] = {"command": "Zip-to", "returncode": 0, "stdout": "", "stderr": "",
                         "run_name": "zipto-original", "package_size": package.stat().st_size,
                         "package_browser_limit": worker.PACKAGE_BROWSER_LIMIT}
        worker._save_job(job_id, job)
        self.assertIn(b"Download package", self.client.get(f"/job/{job_id}").data)
        response = self.client.get(f"/zip-to/package/{job_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, package.read_bytes())
        response.close()
        job["result"]["package_size"] = 50 * 1024 * 1024
        worker._save_job(job_id, job)
        self.assertIn(b"Download package", self.client.get(f"/job/{job_id}").data)
        job["result"]["package_size"] += 1
        worker._save_job(job_id, job)
        page = self.client.get(f"/job/{job_id}").data
        self.assertNotIn(b"Download package", page)
        self.assertIn(b"wget", page)
        self.assertIn(b"scp", page)
        self.assertEqual(self.client.get("/zip-to/package/missing").status_code, 404)

    def test_import_uses_new_model_and_collection(self):
        worker = self.worker
        source = worker.OUT_DIR / "original"
        self.create_database(source / "verification/articles/database.db")
        (source / "results.csv").write_text("PMID,Title\n1,Article\n")
        (source / "Modelfile_original").write_text(
            'FROM llama3\nSYSTEM """prompt"""\nTEMPLATE """template"""\n'
        )
        worker.export_zipto_package(source, "original", "custom-embedding")
        data = {"questions": "First?\nSecond?", "package": (io.BytesIO(
            (source / worker.PACKAGE_NAME).read_bytes()), "package.zip")}
        with patch.object(worker.threading, "Thread") as thread:
            response = self.client.post("/zip-to/import", data=data)
        self.assertEqual(response.status_code, 302)
        args = thread.call_args.kwargs["args"]
        upload_path = args[-1]
        run_name = args[7]
        calls = []

        def command(args):
            calls.append(args)
            return {"command": args[0], "returncode": 0, "stdout": "answer", "stderr": ""}

        ok = {"command": "external", "returncode": 0, "stdout": "", "stderr": ""}
        with patch.object(worker, "run_command", side_effect=command), \
             patch.object(worker, "run_process", return_value=ok), \
             patch.object(worker, "create_ollama_model", return_value=ok) as model:
            worker._zipto_worker(*args)
        self.assertFalse(upload_path.exists())
        self.assertEqual([call[0] for call in calls], ["stats", "rag-build", "rag-generate", "rag-generate"])
        self.assertIn("custom-embedding", calls[1])
        self.assertIn(run_name, calls[1])
        for call in calls[2:]:
            self.assertEqual(call[call.index("-m") + 1], run_name)
            self.assertEqual(call[call.index("-n") + 1], run_name)
            self.assertIn(str(worker.OUT_DIR / run_name / "verification/articles/database.db"), call)
        model.assert_called_once_with(run_name, worker.OUT_DIR / run_name / f"Modelfile_{run_name}")
        job = worker._load_job(response.headers["Location"].rsplit("/", 1)[-1])
        self.assertEqual(job["result"]["returncode"], 0)
        self.assertEqual(job["result"]["embedding_model"], "custom-embedding")

    def test_rejects_unsafe_or_oversized_packages(self):
        worker = self.worker
        archive_path = Path(self.temp.name) / "malicious.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("../outside", "bad")
        with self.assertRaisesRegex(ValueError, "valid Zip-to package"):
            worker.import_zipto_package(archive_path, worker.OUT_DIR / "run", "run")
        self.assertFalse((Path(self.temp.name) / "outside").exists())

        with patch.object(worker, "PACKAGE_UPLOAD_LIMIT", 4):
            response = self.client.post("/zip-to/import", data={
                "questions": "Why?", "package": (io.BytesIO(b"12345"), "package.zip")
            })
        self.assertEqual(response.status_code, 413)
        self.assertIn(b"upload limit", response.data)
        with patch.object(worker, "PACKAGE_UPLOAD_LIMIT", 4):
            response = self.client.post("/zip-to/import", data={
                "questions": "Why?", "package": (io.BytesIO(b"x" * (2 * 1024 * 1024)), "package.zip")
            })
        self.assertEqual(response.status_code, 413)
        self.assertIn(b"upload limit", response.data)
        response.request.environ["wsgi.input"].close()

        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("manifest.json", json.dumps({
                "format": "curalit-zipto", "version": 1, "embedding_model": "e"
            }))
            archive.writestr("results.csv", "PMID,Title\n1,Article\n")
            archive.writestr("database.db", "not a database")
            archive.writestr("Modelfile", "data")
        with patch.object(worker, "PACKAGE_EXPANDED_LIMIT", 1):
            with self.assertRaisesRegex(ValueError, "uncompressed limit"):
                worker.import_zipto_package(archive_path, worker.OUT_DIR / "run", "run")
        with self.assertRaises(sqlite3.DatabaseError):
            worker.import_zipto_package(archive_path, worker.OUT_DIR / "run", "run")
        self.assertFalse((worker.OUT_DIR / "run").exists())

    def test_import_upload_can_exceed_keyword_upload_limit(self):
        worker = self.worker
        data = {"questions": "Why?", "package": (io.BytesIO(b"x" * (11 * 1024 * 1024)), "package.zip")}
        with patch.object(worker.threading, "Thread") as thread:
            response = self.client.post("/zip-to/import", data=data)
        self.assertEqual(response.status_code, 302)
        upload_path = thread.call_args.kwargs["args"][-1]
        self.assertEqual(upload_path.stat().st_size, 11 * 1024 * 1024)
        upload_path.unlink()
        response.request.environ["wsgi.input"].close()

    def test_package_failure_stops_workflow_and_is_visible(self):
        worker = self.worker
        job_id = worker.create_job("Zip-to")
        run_dir = worker.OUT_DIR / "zipto-test"
        run_dir.mkdir()
        (run_dir / "results.csv").write_text("PMID,Title\n1,Article\n")
        ok = {"command": "step", "returncode": 0, "stdout": "", "stderr": ""}
        with patch.object(worker, "run_command", return_value=ok) as command, \
             patch.object(worker, "run_process", return_value=ok), \
             patch.object(worker, "create_ollama_model", return_value=ok), \
             patch.object(worker, "export_zipto_package", side_effect=OSError("disk full")):
            worker._zipto_worker(job_id, ["cancer"], ["Why?"], "./data", "and",
                                 "llama3", "nomic-embed-text", "zipto-test", True)
        self.assertEqual([call.args[0][0] for call in command.call_args_list],
                         ["search", "db-build", "generate", "rag-build"])
        self.assertIn(b"disk full", self.client.get(f"/job/{job_id}").data)

    def test_zipto_command_history_includes_questions_and_equivalents(self):
        worker = self.worker
        job_id = worker.create_job("Zip-to")
        question = "What does O'Brien say about $therapy?"
        command = shlex.join(["curalit", "rag-generate", "-q", question])
        job = worker._load_job(job_id)
        job["result"] = {
            "returncode": 0,
            "steps": [
                {"title": "Create model", "returncode": 0, "command": "Ollama API: create model",
                 "cli_command": "ollama create model -f Modelfile", "cli_note": "Equivalent Ollama CLI command."},
                {"title": "Question 1", "returncode": 0, "command": command},
                {"title": "Create distributable package", "returncode": 0, "command": "Create Zip-to package"},
            ],
        }
        worker._save_job(job_id, job)
        history = self.client.get(f"/api/job/{job_id}/commands").json
        self.assertTrue(history["succeeded"])
        self.assertIn("ollama create model -f Modelfile", history["script"])
        self.assertIn("Equivalent Ollama CLI command.", history["script"])
        self.assertIn(command, history["script"])
        self.assertIn("# No command-line equivalent was recorded for this older job.", history["script"])
        self.assertNotIn("\nCreate Zip-to package\n", history["script"])

    def test_native_zipto_commands_translate_paths_and_preserve_arguments(self):
        worker = self.worker
        job_id = worker.create_job("Zip-to")
        question = "What does O'Brien say about $therapy?"
        run = "/app/0_out/zipto-test"

        def step(title, args):
            return {"title": title, "returncode": 0, "command": shlex.join(args)}

        steps = [
            step("Search and statistics", ["/usr/local/bin/curalit", "search", "-k", "a 'quoted' term",
                                          "-d", "/app/data", "-o", "zipto-test", "-l", "and"]),
            step("Generate visualizations", ["/app/.venv/bin/python", f"{run}/visualize.py"]),
            step("Build verification database", ["/usr/local/bin/curalit", "db-build", "-k", "a 'quoted' term",
                                                  "-d", "/external/pubmed", "-o", f"{run}/verification",
                                                  "-n", "articles"]),
            step("Generate Ollama Modelfile", ["/usr/local/bin/curalit", "generate", "-c", f"{run}/results.csv",
                                               "-m", "zipto-test", "-b", "llama3"]),
            {"title": "Create Ollama model", "returncode": 0, "command": "Ollama API: create zipto-test",
             "cli_command": shlex.join(["env", "OLLAMA_HOST=http://ollama:11434", "ollama", "create",
                                         "zipto-test", "-f", f"{run}/Modelfile_zipto-test"])},
            step("Build RAG index", ["/usr/local/bin/curalit", "rag-build", "-c", f"{run}/results.csv",
                                      "-e", "nomic-embed-text", "-n", "zipto-test"]),
            step("Create distributable package", ["/app/.venv/bin/python", "-c", "export code",
                                                  run, "zipto-test", "nomic-embed-text"]),
            step("Question 1", ["/usr/local/bin/curalit", "rag-generate", "-q", question,
                                "-m", "zipto-test", "-n", "zipto-test", "-e", "nomic-embed-text",
                                "--use-db", f"{run}/verification/articles/database.db"]),
        ]
        job = worker._load_job(job_id)
        job["result"] = {"returncode": 0, "run_name": "zipto-test", "steps": steps}
        worker._save_job(job_id, job)
        with patch.object(worker, "REPO_ROOT", Path("/app")):
            history = self.client.get(f"/api/job/{job_id}/commands").json
        commands = [shlex.split(line) for line in history["native_script"].splitlines()
                    if line and not line.startswith("#")]
        self.assertEqual(len(commands), 8)
        self.assertEqual(commands[0], ["./target/release/curalit", "search", "-k", "a 'quoted' term",
                                       "-d", "data", "-o", "zipto-test", "-l", "and"])
        self.assertEqual(commands[1], ["uv", "run", "python", "0_out/zipto-test/visualize.py"])
        self.assertIn("/external/pubmed", commands[2])
        self.assertIn("0_out/zipto-test/verification", commands[2])
        self.assertEqual(commands[4], ["ollama", "create", "zipto-test", "-f",
                                       "0_out/zipto-test/Modelfile_zipto-test"])
        self.assertEqual(commands[6][-3:], ["0_out/zipto-test", "zipto-test", "nomic-embed-text"])
        self.assertIn(question, commands[7])
        self.assertEqual(commands[7][-1], "0_out/zipto-test/verification/articles/database.db")
        self.assertIn("OLLAMA_HOST=http://ollama:11434", history["script"])

    def test_native_import_and_unrecorded_step(self):
        worker = self.worker
        import_step = {"title": "Import package", "command": "Import Zip-to package",
                       "cli_command": shlex.join(["/app/.venv/bin/python", "-c", "import code",
                                                   "PATH_TO_PACKAGE.zip", "/app/0_out/run", "run"]),
                       "returncode": 0}
        with patch.object(worker, "REPO_ROOT", Path("/app")):
            command = worker.native_zipto_command(import_step)
            self.assertEqual(shlex.split(command), ["uv", "run", "python", "-c", "import code",
                                                    "PATH_TO_PACKAGE.zip", "0_out/run", "run"])
            self.assertIn("unavailable", worker.native_zipto_command(
                {"title": "Create Ollama model", "command": "Ollama API: create run", "returncode": 0}))


if __name__ == "__main__":
    unittest.main()
