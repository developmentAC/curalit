import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


APP_PATH = Path(__file__).resolve().parents[1] / "webui" / "app.py"


def load_worker(name):
    spec = importlib.util.spec_from_file_location(name, APP_PATH)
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
            worker.JOBS_DIR = Path(self.temp.name) / "jobs"
            worker.DURATIONS_FILE = Path(self.temp.name) / "durations.json"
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


if __name__ == "__main__":
    unittest.main()
