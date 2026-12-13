"""Live interface.  python3 code/serve.py  then open http://127.0.0.1:8000"""
import json
import mimetypes
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from agent import view
from agent.data import Store

CODE = Path(__file__).resolve().parent
store = Store()
requests = {r["case_id"]: r for r in store.requests()}
MEDIA = (store.data / "media").resolve()


def index():
    return [{"id": c, "brand": brand(r), "budget": float(r["budget_usd"]), "asof": r["as_of"],
             "q": r["question"]} for c, r in requests.items()]


def brand(req):
    for s in store.scopes_by_case.get(req["case_id"], []):
        for d in store.deliveries_by_scope.get(s["scope_id"], []):
            return store.ads[d["ad_id"]]["brand"]
    return req["campaign_id"]


def page(data):
    body = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    return (CODE / "ui" / "app.html").read_text(encoding="utf-8").replace("__DATA__", body)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, kind="application/json", status=200):
        raw = body if isinstance(body, bytes) else body.encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        url = urlparse(self.path)
        args = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path == "/":
                traps = CODE / "evaluation" / "traps.json"
                self.send(page({"live": True, "index": index(), "media": store.media, "cases": {},
                                "traps": json.loads(traps.read_text()) if traps.exists() else []}),
                          "text/html; charset=utf-8")
            elif url.path == "/api/run":
                req = dict(requests[args["case"]])
                if "asof" in args:
                    req["as_of"] = date.fromisoformat(args["asof"]).isoformat()
                self.send(json.dumps(view.run(store, req)))
            elif url.path == "/api/all":
                self.stream()
            elif url.path.startswith("/media/"):
                target = (store.data / unquote(url.path[1:])).resolve()
                if MEDIA not in target.parents or not target.is_file():
                    return self.send("not found", "text/plain", 404)
                self.send(target.read_bytes(), mimetypes.guess_type(target.name)[0] or "application/octet-stream")
            else:
                self.send("not found", "text/plain", 404)
        except (KeyError, ValueError):
            self.send("bad request", "text/plain", 400)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def stream(self):
        """Run every request now, sending each result as it is computed."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        for cid, req in requests.items():
            r = view.run(store, req)
            event = {"id": cid, "funded": len(r["alloc"]), "spent": r["budget"] - r["left"], "left": r["left"]}
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
            self.wfile.flush()
        self.wfile.write(b"data: {\"done\":true}\n\n")


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print(f"Campaign Compiler live at http://127.0.0.1:{port}  (Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
