"""Stands in for llama-server in tests: same pages, no model."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from socketserver import TCPServer
import sys

args = sys.argv[1:]
value = lambda name: args[args.index(name) + 1]
print("fake", " ".join(args), flush=True)
if "too-old" in value("--model"):
    print("error loading model: unknown model architecture: 'new'", flush=True)
    sys.exit(1)
if "too-big" in value("--model") and int(value("--ctx-size")) > 32768:
    print("ggml_vulkan: Device memory allocation failed: ErrorOutOfDeviceMemory", flush=True)
    sys.exit(1)
if "wrong" in (value("--mmproj") if "--mmproj" in args else ""):
    print("clip_init: failed to load model: unknown projector type: minicpmo5", flush=True)
    sys.exit(1)
waits = [1, 1]
sent = []


class Page(BaseHTTPRequestHandler):
    def log_message(self, *_): pass

    def give(self, code, body, kind="application/json"):
        raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        if self.headers.get("authorization") == "Bearer " + os.environ["LLAMA_API_KEY"]:
            return True
        self.give(401, {"error": {"message": "Invalid API Key"}})

    def do_GET(self):
        if self.path == "/health":
            return self.give(503, {"error": {"message": "Loading model"}}) if waits and waits.pop() else self.give(200, {"status": "ok"})
        if not self.allowed():
            return
        if self.path == "/props":
            return self.give(200, {"default_generation_settings": {"n_ctx": int(value("--ctx-size"))}, "chat_template": "{% if tools %}<think>{% endif %}",
                                   "modalities": {"vision": "--mmproj" in args}})
        if self.path == "/v1/models":
            return self.give(200, {"data": [{"id": value("--alias")}]})
        if self.path == "/sent":
            return self.give(200, {"sent": sent, "env": sorted(os.environ)})
        self.give(404, {"error": {}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if not self.allowed():
            return
        sent.append([self.path, body])
        if self.path.endswith("/input_tokens"):
            return self.give(200, {"object": "response.input_tokens", "input_tokens": 100 * len(body["messages"]) + 7 * len(body.get("tools", ()))})
        done = {"choices": [{"index": 0, "delta": {"content": "Hello from the file."}, "finish_reason": "stop"}]}
        if body.get("stream"):
            return self.give(200, f"data: {json.dumps(done)}\n\ndata: [DONE]\n\n", "text/event-stream")
        self.give(200, {"choices": [{"message": {"content": "A greeting in a test"}}]})


class Server(ThreadingHTTPServer):
    def server_bind(self):
        # The original also looks up the name of this computer, which takes very long on some Macs.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


Server(("127.0.0.1", int(value("--port"))), Page).serve_forever()
