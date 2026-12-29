"""Benchmark wrapper overhead — measure only request time, not client creation.

Uses persistent clients to isolate the wrapper overhead from connection setup.
"""

import json
import time
import statistics
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

import httpx


class CacheReadCaptureTransport(httpx.BaseTransport):
    def __init__(self, transport):
        self._transport = transport
        self.cached_prompt_tokens = None

    def handle_request(self, request):
        response = self._transport.handle_request(request)
        if request.url.path != "/api/chat":
            return response
        payload = json.loads(request.content)
        if payload.get("stream"):
            return response
        body = json.loads(response.read())
        cached = body.get("prompt_eval_cached_count")
        if cached:
            self.cached_prompt_tokens = int(cached)
        return response


class MockHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.dumps({"prompt_eval_cached_count": 23, "done": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def run_benchmark(iterations=500):
    server = HTTPServer(("127.0.0.1", 0), MockHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/api/chat"
    payload = {"model": "test", "stream": False}

    # Persistent clients (created once, reused)
    direct_client = httpx.Client()
    wrap_transport = CacheReadCaptureTransport(httpx.HTTPTransport())
    wrapped_client = httpx.Client(transport=wrap_transport)

    direct_times = []
    wrapped_times = []

    # Warmup both
    direct_client.post(url, json=payload)
    wrapped_client.post(url, json=payload)

    # Alternating measurement — same clients throughout
    for _ in range(iterations):
        start = time.perf_counter()
        direct_client.post(url, json=payload)
        direct_times.append((time.perf_counter() - start) * 1000)

        start = time.perf_counter()
        wrapped_client.post(url, json=payload)
        wrapped_times.append((time.perf_counter() - start) * 1000)

    direct_client.close()
    wrapped_client.close()
    server.shutdown()
    return direct_times, wrapped_times


if __name__ == "__main__":
    direct, wrapped = run_benchmark(500)

    d_mean = statistics.mean(direct)
    w_mean = statistics.mean(wrapped)
    d_std = statistics.stdev(direct)
    w_std = statistics.stdev(wrapped)
    overhead = w_mean - d_mean
    overhead_pct = (overhead / d_mean) * 100

    print("=== Wrapper Overhead Benchmark (500 iterations, persistent clients) ===\n")
    print(f"Direct:  {d_mean:.3f} ms ± {d_std:.3f} ms")
    print(f"Wrapped: {w_mean:.3f} ms ± {w_std:.3f} ms")
    print(f"Overhead: {overhead:+.3f} ms ({overhead_pct:+.1f}%)")
    print()
    print("The wrapper adds JSON parsing + dict lookup per request.")
    print("Expected overhead: <1ms for typical payload sizes.")
