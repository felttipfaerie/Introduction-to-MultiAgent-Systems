import json
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from agents import Planner, Storage, plan, TOPIC
from providers import LanguageModel

plans = {}


class Handler(BaseHTTPRequestHandler):
    def send(self, body, mime="application/json", status=200):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/":
            self.send(Path(__file__).with_name("index.html").read_bytes(), "text/html")
        else:
            self.send_error(404)

    def do_POST(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if (self.headers.get("Host") != host or self.headers.get("Origin") != "http://" + host
                or self.headers.get("Content-Type") != "application/json"):
            return self.send_error(403)
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 20000:
                return self.send_error(400)
            data = json.loads(self.rfile.read(size))
            if self.path == "/plan":
                mode = data["mode"]
                topic = TOPIC if mode == "demo" else data["topic"].strip()
                if not topic or mode not in ("demo", "live", "local"):
                    return self.send_error(400)
                log = []
                model = None if mode == "demo" else LanguageModel(mode, data["key"], log)
                questions = plan(topic, model)
                token = secrets.token_hex(18)
                if len(plans) >= 20:
                    plans.pop(next(iter(plans)))
                plans[token] = (topic, questions, mode, log)
                return self.send(dict(token=token, questions=questions, log=log))
            if self.path != "/run" or data.get("token") not in plans or data.get("approved") is not True:
                return self.send(dict(error="Create and approve a plan first."), status=400)
            topic, original, mode, log = plans[data["token"]]
            model = None if mode == "demo" else LanguageModel(mode, data["key"], log)
            report = Planner().run(topic, data["questions"], data["approved"], float(data["threshold"]),
                                   model, log, original)
            folder = Storage().save(report)
            plans.pop(data["token"], None)
            self.send(dict(report=report, folder=str(folder), markdown=(folder/"report.md").read_text(encoding="utf8")))
        except Exception as error:
            print("Request failed", type(error).__name__)
            hint = "Check your Groq key, connection or local Ollama model." if self.path == "/plan" else (
                "Check the approved questions, MiniLM installation, network and report folder.")
            self.send(dict(error=f"{type(error).__name__}. {hint}", log=locals().get("log", [])), status=400)


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print("Research desk", url, "  Ctrl+C to stop", flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

