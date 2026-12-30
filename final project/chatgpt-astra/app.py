import json
import secrets
import os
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
        self.send_header("Content-Type", mime if mime.startswith("font/") else mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        assets = {"/": ("index.html", "text/html"), "/folio.css": ("folio.css", "text/css"),
                  "/montserrat.woff2": ("montserrat.woff2", "font/woff2")}
        if self.path in assets:
            name, mime = assets[self.path]
            self.send(Path(__file__).with_name(name).read_bytes(), mime)
        else:
            self.send_error(404)

    def do_POST(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if (self.headers.get("Host") != host or self.headers.get("Origin") != "http://" + host
                or self.headers.get("Content-Type") != "application/json"):
            return self.send(dict(error="Open the address printed by Start.cmd."), status=403)
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 20000:
                return self.send(dict(error="Check the topic and request size."), status=400)
            data = json.loads(self.rfile.read(size))
            if self.path == "/plan":
                mode = data["mode"]
                topic = TOPIC if mode == "demo" else data["topic"].strip()
                if not topic or mode not in ("demo", "live", "local"):
                    return self.send(dict(error="Check the topic and request size."), status=400)
                log = []
                model = None if mode == "demo" else LanguageModel(mode, data["key"], log)
                token = data.get("draft_id") or secrets.token_hex(18)
                if token in plans:
                    _, questions, _, log = plans[token]
                    return self.send(dict(token=token, questions=questions, log=log))
                questions = plan(topic, model)
                if len(plans) >= 20:
                    plans.pop(next(iter(plans)))
                plans[token] = (topic, questions, mode, log)
                return self.send(dict(token=token, questions=questions, log=log))
            if self.path != "/run" or data.get("token") not in plans or data.get("approved") is not True:
                return self.send(dict(error="Create and approve a plan first."), status=400)
            topic, original, mode, history = plans[data["token"]]
            log = list(history)
            model = None if mode == "demo" else LanguageModel(mode, data["key"], log)
            report = Planner().run(topic, data["questions"], data["approved"], float(data["threshold"]),
                                   model, log, original, scholar_key=data.get("scholar_key", "").strip() or
                                   os.getenv("SEMANTIC_SCHOLAR_API_KEY", "").strip())
            folder = Storage().save(report)
            plans.pop(data["token"], None)
            self.send(dict(report=report, folder=str(folder), markdown=(folder/"report.md").read_text(encoding="utf8")))
        except Exception as error:
            print("Request failed", type(error).__name__)
            hint = "Check your Groq key, connection or local Ollama model." if self.path == "/plan" else (
                "Check the approved questions, MiniLM installation, network and report folder.")
            if self.path == "/plan" and "model" in locals() and model:
                failures = [e["error"] for e in log if e.get("service") == "Groq" and "error" in e]
                if failures:
                    reason = failures[-1]
                    hint = {
                        401: "Groq rejected the API key. Check the key and draft again.",
                        403: "Groq denied access. Check your account and model permissions.",
                        404: "Groq could not find the requested models or endpoint. Check model availability in Groq Console.",
                        429: "Groq rate limit reached. Wait before drafting again.",
                        "invalid reply": "Groq returned incomplete or invalid data. Try drafting again."
                    }.get(reason, f"Groq request failed ({reason}). Check your connection and try again.")
                    hint += " The Ollama fallback also failed. " + " → ".join(e["failure"] for e in log if "failure" in e)
                elif mode == "live" and not model.key:
                    hint = "Enter a Groq API key or start a local Ollama model."
                elif mode == "local":
                    hint = "Check that Ollama is running and the configured model is installed."
                else:
                    hint = "The model did not return usable questions. Try drafting again."
                return self.send(dict(error=hint), status=502)
            self.send(dict(error=f"{type(error).__name__}. {hint}"), status=400)


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print("Research desk", url, "  Ctrl+C to stop", flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

