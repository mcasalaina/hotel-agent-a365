"""Operate the Hotel workspace through Databricks REST using the Azure CLI login."""

import base64
import json
import re
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from build_notebook import PORTS, ROOT, build_aggregate_refresh, build_initial_load, build_port

AZURE_DATABRICKS = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d"
FOLDER = "/Shared/Hotel"
SQL_PATH = "/api/2.0/sql/statements"


class APIError(RuntimeError):
    def __init__(self, method: str, path: str, status: int, details: str):
        self.status = status
        super().__init__(f"{method} {path}: HTTP {status}: {details}")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Workspace:
    def __init__(self, host: str, subscription: str):
        parsed = urlsplit(host)
        if (
            parsed.scheme != "https"
            or not re.fullmatch(r"adb-[0-9]+\.[0-9]+\.azuredatabricks\.net", parsed.netloc)
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Use the Azure workspace HTTPS host returned by ARM.")
        self.host = f"https://{parsed.netloc}"
        self.subscription = subscription
        self.opener = build_opener(NoRedirect())
        self.expires = 0
        self.token = ""

    def request(self, method: str, path: str, payload=None):
        if not path.startswith("/api/"):
            raise ValueError("Expected a Databricks API path.")
        if time.time() >= self.expires:
            token = json.loads(subprocess.check_output([
                "az", "account", "get-access-token", "--subscription", self.subscription,
                "--resource", AZURE_DATABRICKS, "-o", "json",
            ], text=True))
            self.token = token["accessToken"]
            # The CLI can return a cached token close to expiry; refresh five minutes early.
            self.expires = int(token["expires_on"]) - 300
        headers = {"Authorization": f"Bearer {self.token}"}
        body = None
        if isinstance(payload, bytes):
            body = payload
            headers["Content-Type"] = "application/octet-stream"
        elif payload is not None:
            body = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        try:
            with self.opener.open(Request(self.host + path, body, headers, method=method), timeout=180) as result:
                data = result.read()
                return json.loads(data) if data else None
        except HTTPError as exc:
            detail = exc.read(2048).decode(errors="replace")
            if not exc.headers.get("Content-Type", "").startswith("application/json"):
                detail = exc.reason
            raise APIError(method, path, exc.code, detail) from exc

    def sql(self, warehouse: str, catalog: str, statement: str):
        result = self.request("POST", SQL_PATH, {
            "warehouse_id": warehouse,
            "catalog": catalog,
            "statement": statement,
            "wait_timeout": "10s",
        })
        deadline = time.monotonic() + 300
        while result["status"]["state"] in {"PENDING", "RUNNING"}:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"SQL statement still running: {result['statement_id']}")
            time.sleep(3)
            result = self.request("GET", f"{SQL_PATH}/{result['statement_id']}")
        if result["status"]["state"] != "SUCCEEDED":
            raise RuntimeError(f"SQL statement {result['statement_id']}: {result['status']}")
        return result

    def create_warehouse(self):
        spec = json.loads((ROOT / "databricks/warehouse.json").read_text(encoding="utf-8"))
        listed = self.request("GET", "/api/2.0/sql/warehouses")
        matches = [item for item in listed.get("warehouses", []) if item["name"] == spec["name"]]
        if len(matches) > 1:
            raise ValueError("Multiple warehouses have the Hotel warehouse name.")
        if matches:
            existing = self.request("GET", f"/api/2.0/sql/warehouses/{matches[0]['id']}")
            if any(existing.get(key) != value for key, value in spec.items()):
                raise ValueError("The existing Hotel warehouse does not match the reviewed cost settings.")
            return existing["id"]
        return self.request("POST", "/api/2.0/sql/warehouses", spec)["id"]

    def stage(self, catalog: str, source: Path):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", catalog):
            raise ValueError("Invalid Unity Catalog identifier.")
        manifest_path = source / "manifest.json"
        counts = json.loads(manifest_path.read_text(encoding="utf-8"))["counts"]
        topology = json.loads((ROOT / "fabric/topology.json").read_text(encoding="utf-8"))
        allowed = {table for house in topology["lakehouses"] for table in house["authoritativeTables"]}
        if not counts or set(counts) - allowed:
            raise ValueError("Unexpected table in the source manifest.")
        path = f"/Volumes/{catalog}/hotel_operations/staging/hotel-data"
        self.request("PUT", "/api/2.0/fs/directories" + path)
        inputs = [
            *(source / f"{table}.csv" for table in sorted(counts)),
            ROOT / "data/fixtures/business_scenarios.json",
            ROOT / "fabric/data-agent/schema-descriptions.json",
            manifest_path,
        ]
        for item in inputs:
            self.request("PUT", "/api/2.0/fs/files" + path + "/" + quote(item.name) + "?overwrite=true",
                         item.read_bytes())
        # The ported Fabric notebooks read the fixture manifest from a sibling fixtures folder.
        fixtures = f"/Volumes/{catalog}/hotel_operations/staging/fixtures"
        self.request("PUT", "/api/2.0/fs/directories" + fixtures)
        self.request("PUT", "/api/2.0/fs/files" + fixtures + "/business_scenarios.json?overwrite=true",
                     (ROOT / "data/fixtures/business_scenarios.json").read_bytes())

    def import_notebook(self, title: str, code: str) -> str:
        path = f"{FOLDER}/{title}"
        self.request("POST", "/api/2.0/workspace/mkdirs", {"path": FOLDER})
        self.request("POST", "/api/2.0/workspace/import", {
            "path": path, "format": "SOURCE", "language": "PYTHON", "overwrite": True,
            "content": base64.b64encode(code.encode()).decode(),
        })
        return path

    def notebook_job(self, notebook: str, catalog: str):
        if notebook in PORTS:
            title, code = PORTS[notebook], build_port(notebook)
            defaults = dict(re.findall(r"dbutils\.widgets\.text\('([a-z_]+)', '([^']*)'\)", code))
            defaults["workspace_id"] = catalog
            parameters = [{"name": key, "default": value} for key, value in defaults.items()]
            base = {}
        else:
            title, build = {
                "initial_load": ("HotelInitialLoad", build_initial_load),
                "aggregate_refresh": ("HotelAggregateRefresh", build_aggregate_refresh),
            }[notebook]
            code, parameters = build(), []
            base = {"catalog": catalog, "correlation_id": str(uuid4())}
        path = self.import_notebook(title, code)
        existing = [job for job in self.request("GET", f"/api/2.2/jobs/list?name={quote(title)}").get("jobs", [])]
        settings = {
            "name": title,
            "max_concurrent_runs": 1,
            # Agents call the action jobs interactively, so they need fast serverless startup.
            "performance_target": "PERFORMANCE_OPTIMIZED" if notebook.endswith("_action") else "STANDARD",
            "tasks": [{
                "task_key": notebook,
                "timeout_seconds": 3600,
                "notebook_task": {"notebook_path": path, **({"base_parameters": base} if base else {})},
            }],
            **({"parameters": parameters} if parameters else {}),
        }
        if existing:
            self.request("POST", "/api/2.2/jobs/reset", {"job_id": existing[0]["job_id"], "new_settings": settings})
            return existing[0]["job_id"]
        return self.request("POST", "/api/2.2/jobs/create", settings)["job_id"]
