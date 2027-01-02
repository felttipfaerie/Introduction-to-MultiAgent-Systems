"""Local-only HTTP interface. The approved plan is frozen before launching a worker."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import socket
import threading
import webbrowser
import subprocess
from pathlib import Path
from urllib.request import urlopen

import credentials
import dashboard
import sources
from agents import Plan, Planner
from providers import LOCAL_MODEL, Providers, ROOT, TOPIC

OUTPUT = ROOT / "reports"
TOKEN = secrets.token_urlsafe(24)
jobs = {}
lock = threading.Lock()


def approved(data):
    topic = data["topic"].strip()
    questions = tuple(q.strip() for q in data["questions"])
    limit = int(data["limit"])
    if not topic or len(topic) > 500 or not questions or any(not q or len(q) > 600 for q in questions):
        raise ValueError("Provide a topic and at least one complete question.")
    if not data["demo"] and len(questions) != 3:
        raise ValueError("Approve three research questions.")
    if limit != data["limit"] or not 1 <= limit <= 100:
        raise ValueError("Check the per-source limit.")
    if data["demo"] and topic != TOPIC:
        raise ValueError("Use the fixed demo topic.")
    selected = tuple(data.get("sources", []))
    if not data["demo"] and "sources" in data and (
        not selected or len(selected) != len(set(selected)) or not set(selected) <= set(Providers.live_sources)
    ):
        raise ValueError("Choose at least one available search source.")
    return Plan(topic, questions, limit, data["demo"], selected)


def assess(job, data):
    report = dashboard.open_report(OUTPUT, data["run_id"])
    rows = {r["id"]: r for q in report["questions"] for r in q["records"]}
    valid = {p["id"] for p in report["dashboard"]["papers"]}
    ids = list(dict.fromkeys(data["ids"]))
    if not ids or not set(ids) <= valid:
        raise ValueError("Choose papers from this report.")
    model = Providers(False, selected=())
    findings = {}
    for index, pid in enumerate(ids, 1):
        job["events"].append(f"Reviewing abstract {index} of {len(ids)}")
        try:
            findings[pid] = model.finding(data["claim"], rows[pid], job["events"].append)
        except sources.InvalidReply as error:
            findings[pid] = {"error": str(error)}
        except RuntimeError as error:
            return {"findings": findings, "error": str(error)}
    return {"findings": findings}


def worker(job, data):
    try:
        if data["action"] == "assess":
            result = assess(job, data)
        elif data["action"] == "plan":
            providers = Providers(data["demo"], selected=())
            result = providers.plan(data["topic"], job["events"].append)
        else:
            plan = approved(data)
            providers = Providers(plan.demo, selected=plan.sources or None,
                                  scholar_key=data.get("scholar_key", ""),
                                  openalex_key=data.get("openalex_key", ""))
            result = Planner(providers, OUTPUT).run(plan, job["events"].append)
        job.update(result=result, done=True)
    except (RuntimeError, ValueError, OSError) as exc:
        job.update(error=str(exc), done=True)
    except Exception as exc:
        job.update(error=f"Could not finish the run ({type(exc).__name__}).", done=True)


class Handler(BaseHTTPRequestHandler):
    def send(self, content, mime="application/json", status=200, filename=None):
        if isinstance(content, dict):
            content = json.dumps(content, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(content)

    def valid_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.valid_host():
            return self.send_error(403)
        if self.path == "/":
            page = (ROOT / "index.html").read_text(encoding="utf-8").replace("SESSION_TOKEN", TOKEN)
            return self.send(page.encode(), "text/html")
        if self.path == "/favicon.ico":
            return self.send(b"", status=204)
        if self.path in ("/app.js", "/dashboard.js", "/style.css"):
            mime = "text/javascript" if self.path.endswith(".js") else "text/css"
            return self.send((ROOT / self.path[1:]).read_bytes(), mime)
        if self.path == "/config":
            return self.send({"topic": TOPIC, "app": "chatgptsol", "scholar_key_supported": True,
                              "questions_only": True, "local_model": LOCAL_MODEL,
                              "saved_keys": True, "dashboard": True, "scatter": True, "sources": list(Providers.live_sources)})
        parts = self.path.split("/")
        allowed = {"report.md": "text/plain", "report.json": "application/json"}
        if len(parts) == 4 and parts[1] == "reports" and parts[3] in allowed:
            run_id, filename = parts[2:]
            if len(run_id) == 12 and all(c in "0123456789abcdef" for c in run_id):
                file = OUTPUT / run_id / filename
                if file.is_file():
                    return self.send(file.read_bytes(), allowed[filename], filename=filename)
        self.send_error(404)

    def do_POST(self):
        if not self.valid_host() or self.headers.get("X-Session") != TOKEN:
            return self.send_error(403)
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length < 65536:
                raise ValueError()
            data = json.loads(self.rfile.read(length))
            if self.path == "/library":
                return self.send({"reports": dashboard.library(OUTPUT)})
            if self.path == "/open":
                return self.send(dashboard.open_report(OUTPUT, data["run_id"]))
            if self.path == "/keys":
                return self.manage_keys(data)
            if self.path == "/status":
                job = jobs.get(data["id"])
                if job is None:
                    return self.send({"error": "This run is unavailable in the current session. Reload the page and start a new plan."}, status=404)
                return self.send(job.copy())
            if self.path not in ("/plan", "/approve", "/assess"):
                return self.send_error(404)
            if self.path == "/assess":
                if not isinstance(data["ids"], list) or not 1 <= len(data["claim"].strip()) <= 600:
                    raise ValueError("Enter a claim of up to 600 characters and select papers.")
            elif not isinstance(data["demo"], bool) or not data["topic"].strip():
                raise ValueError()
            data["action"] = self.path[1:]
            if self.path == "/approve":
                if data.get("approved") is not True:
                    return self.send({"error": "Approval required."}, status=400)
                approved(data)
            with lock:
                if any(not item["done"] for item in jobs.values()):
                    return self.send({"error": "Another run is active. Wait for it to finish."}, status=409)
                job_id = secrets.token_hex(16)
                job = jobs[job_id] = {"events": [], "done": False}
                threading.Thread(target=worker, args=(job, data), daemon=True).start()
            self.send({"id": job_id})
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send({"error": "The request was unreadable. Reload the page and try again."}, status=400)
        except ValueError as exc:
            self.send({"error": str(exc) or "Check the topic, questions and limit."}, status=400)
        except (KeyError, TypeError, AttributeError):
            self.send({"error": "The request was incomplete. Reload the page and try again."}, status=400)

    def manage_keys(self, data):
        action = data["action"]
        if action == "status":
            return self.send({name: credentials.status(name) for name in credentials.SERVICES})
        service = data["service"]
        if service not in credentials.SERVICES or action not in ("save", "forget"):
            return self.send({"error": "Choose a search service and a valid key action."}, status=400)
        try:
            if action == "save":
                credentials.save(service, data["key"])
            else:
                credentials.forget(service)
        except OSError:
            return self.send({"error": "Windows Credential Manager could not update this key. "
                                       "Check your Windows account or enter a key for one search."}, status=503)
        self.send({service: credentials.status(service)})


def open_window(url):
    print(f"Open the research assistant at {url}", flush=True)
    edge = Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
    if edge.is_file():
        try:
            subprocess.Popen([str(edge), "--app=" + url])
            return
        except OSError:
            pass
    if not webbrowser.open(url, new=1):
        print("Copy the address above into your browser.", flush=True)


class LocalServer(ThreadingHTTPServer):
    """Make an occupied port detectable before trying to reuse an existing app."""
    allow_reuse_address = False
    allow_reuse_port = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    address = ("127.0.0.1", 8765)
    url = "http://127.0.0.1:8765/"
    try:
        server = LocalServer(address, Handler)
    except OSError:
        try:
            with urlopen(url + "config", timeout=2) as response:
                config = json.load(response)
        except (OSError, ValueError):
            config = {}
        if isinstance(config, dict) and config.get("app") == "chatgptsol":
            if (config.get("questions_only") is True and config.get("local_model") == LOCAL_MODEL
                    and config.get("saved_keys") is True and config.get("dashboard") is True
                    and config.get("scatter") is True
                    and config.get("sources") == list(Providers.live_sources)):
                open_window(url)
                return
            print("An older server is still running. Opening the updated app at a new address.", flush=True)
        server = LocalServer(("127.0.0.1", 0), Handler)
        url = f"http://127.0.0.1:{server.server_port}/"
    with server:
        print("Keep this window open while you work. Close it to stop the server.", flush=True)
        open_window(url)
        server.serve_forever()


if __name__ == "__main__":
    main()
