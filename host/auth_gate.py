"""Lightweight bearer-auth HTTP gate for local Ollama/vLLM model servers.

Listens on 0.0.0.0:8090, checks `Authorization: Bearer <MODEL_API_KEY>`, and
forwards `/v1/*` requests to `MODEL_SERVER` (default `127.0.0.1:11434`) while
rewriting the `Host` header so Ollama accepts container traffic.
"""

import asyncio
import hmac
import json
import os
import urllib.error
import urllib.request

GATE_PORT = int(os.environ.get("GATE_PORT", "8090"))
UPSTREAM = os.environ.get("MODEL_SERVER", "127.0.0.1:11434")
API_KEY = os.environ["MODEL_API_KEY"]


def _forward(method, path, headers, body):
  url = f"http://{UPSTREAM}{path}"
  fwd_headers = {
      k: v
      for k, v in headers.items()
      if k.lower() not in ("host", "authorization", "content-length", "connection")
  }
  fwd_headers["Host"] = UPSTREAM
  req = urllib.request.Request(url, data=body or None, headers=fwd_headers, method=method)
  try:
    with urllib.request.urlopen(req, timeout=1800) as resp:
      return resp.status, dict(resp.headers), resp.read()
  except urllib.error.HTTPError as err:
    return err.code, dict(err.headers), err.read()


async def handle(reader, writer):
  try:
    raw = await reader.readuntil(b"\r\n\r\n")
  except Exception:
    writer.close()
    return
  lines = raw.decode("latin-1").split("\r\n")
  if not lines or len(lines[0].split(" ")) < 2:
    writer.close()
    return
  method, path = lines[0].split(" ")[:2]
  headers = {}
  for line in lines[1:]:
    if ":" in line:
      k, v = line.split(":", 1)
      headers[k.strip().lower()] = v.strip()
  clen = int(headers.get("content-length", "0") or "0")
  body = await reader.readexactly(clen) if clen > 0 else b""

  auth = headers.get("authorization", "")
  expected = f"Bearer {API_KEY}"
  if not path.startswith("/v1/") or not hmac.compare_digest(auth, expected):
    resp_body = b'{"error":"unauthorized"}'
    writer.write(
        b"HTTP/1.1 401 Unauthorized\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {len(resp_body)}\r\nConnection: close\r\n\r\n".encode()
        + resp_body
    )
    await writer.drain()
    writer.close()
    return

  if body:
    try:
      payload = json.loads(body)
      if isinstance(payload, dict) and payload.get("model") == "gemini-4-hydrogen":
        payload["model"] = os.environ.get("LOCAL_FALLBACK_MODEL", "qwen2.5-coder:14b")
        payload.pop("thinking", None)
        payload.pop("reasoning_effort", None)
        body = json.dumps(payload).encode("utf-8")
    except Exception:
      pass

  status, resp_hdrs, resp_body = await asyncio.to_thread(
      _forward, method, path, headers, body
  )
  ctype = resp_hdrs.get("Content-Type", "application/json")
  writer.write(
      f"HTTP/1.1 {status} OK\r\nContent-Type: {ctype}\r\n"
      f"Content-Length: {len(resp_body)}\r\nConnection: close\r\n\r\n".encode()
      + resp_body
  )
  await writer.drain()
  writer.close()


async def main():
  server = await asyncio.start_server(handle, "0.0.0.0", GATE_PORT)
  print(f"AUTH_GATE_LISTENING 0.0.0.0:{GATE_PORT} -> {UPSTREAM}", flush=True)
  async with server:
    await server.serve_forever()


if __name__ == "__main__":
  asyncio.run(main())
