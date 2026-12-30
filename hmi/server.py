"""Local HTTP server for the operator interface (standard library only).

Runs inside the control loop's asyncio process (decision D-009): no extra
service, no extra dependency, nothing on the Internet. By default it listens on
127.0.0.1 only (Section 4.4: no ports exposed to external networks).

  GET  /                   the HMI page (hmi/static/index.html)
  GET  /static/<file>      page assets (CSS, JS, logo)
  GET  /api/state          static description + history + journal (page load)
  GET  /api/stream         one row per control cycle (server-sent events)
  POST /api/command        operator command (JSON), queued for the control loop
  GET  /api/eow            End-of-Well summary + CSV integrity of the current run
  GET  /api/eow.md         the same, as the Markdown report
  GET  /api/explain        Explain-This-Event (?event=KICK&time=...), grounded to the CSV
  GET  /api/csv            the run CSV
  GET  /api/health         liveness

The page loads nothing from outside: a Content-Security-Policy restricts every
resource to this server.
"""
from __future__ import annotations

import asyncio
import json
import mimetypes
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from hmi.hub import CommandError, HmiHub

STATIC = Path(__file__).parent / "static"
MAX_HEADER = 16 * 1024
MAX_BODY = 16 * 1024
SSE_PING_S = 15.0
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
}
REASONS = {200: "OK", 204: "No Content", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
           405: "Method Not Allowed", 409: "Conflict", 413: "Payload Too Large", 415: "Unsupported Media Type",
           500: "Internal Server Error"}


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class HmiServer:
    def __init__(self, hub: HmiHub, host: str = "127.0.0.1", port: int = 8080):
        self.hub = hub
        self.host = host
        self.port = port
        self._server: asyncio.base_events.Server | None = None
        self._tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, self.host, self.port)
        sock = self._server.sockets[0].getsockname()
        self.port = sock[1]                                   # port 0 -> the one the OS picked

    @property
    def url(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        return f"http://{host}:{self.port}/"

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            for t in list(self._tasks):
                t.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            await self._server.wait_closed()
            self._server = None

    # ---------- connection ----------
    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._tasks.add(task)
        try:
            method, target, headers, body = await self._read_request(reader)
            await self._route(method, target, headers, body, writer)
        except HttpError as e:
            await self._send_json(writer, e.status, {"ok": False, "error": e.message})
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.CancelledError):
            pass
        except Exception as e:                                # never let a page request reach the loop
            try:
                await self._send_json(writer, 500, {"ok": False, "error": f"{type(e).__name__}: {e}"})
            except ConnectionError:
                pass
        finally:
            self._tasks.discard(task)
            try:
                writer.close()
                await writer.wait_closed()
            except (ConnectionError, asyncio.CancelledError):
                pass

    async def _read_request(self, reader: asyncio.StreamReader):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except asyncio.LimitOverrunError as e:
            raise HttpError(413, "headers too large") from e
        if len(head) > MAX_HEADER:
            raise HttpError(413, "headers too large")
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, _ = lines[0].split(" ", 2)
        except ValueError as e:
            raise HttpError(400, "bad request line") from e
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        length = int(headers.get("content-length", "0") or 0)
        if length > MAX_BODY:
            raise HttpError(413, "body too large")
        body = await reader.readexactly(length) if length else b""
        return method.upper(), target, headers, body

    # ---------- routing ----------
    async def _route(self, method: str, target: str, headers: dict, body: bytes, writer) -> None:
        url = urlsplit(target)
        path, query = url.path, parse_qs(url.query)
        if path == "/api/command":
            if method != "POST":
                raise HttpError(405, "use POST")
            self._check_same_origin(headers)
            if not headers.get("content-type", "").startswith("application/json"):
                raise HttpError(415, "Content-Type must be application/json")
            try:
                payload = json.loads(body.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                raise HttpError(400, "body is not valid JSON") from e
            try:
                c = self.hub.submit(payload)
            except CommandError as e:
                raise HttpError(403 if self.hub.read_only else 400, str(e)) from e
            return await self._send_json(writer, 200, {"ok": True, "cmd": c.cmd, "args": c.args})
        if method != "GET":
            raise HttpError(405, "use GET")
        if path in ("/", "/index.html"):
            return await self._send_file(writer, STATIC / "index.html")
        if path.startswith("/static/"):
            return await self._send_file(writer, self._static(path[len("/static/"):]))
        if path == "/favicon.ico":
            return await self._send_file(writer, STATIC / "fiuba-logo.png")
        if path == "/api/health":
            return await self._send_json(writer, 200, {"ok": True, "rows": len(self.hub.history)})
        if path == "/api/state":
            return await self._send_json(writer, 200, self.hub.snapshot())
        if path == "/api/stream":
            return await self._stream(writer)
        if path in ("/api/eow", "/api/eow.md"):
            return await self._eow(writer, markdown=path.endswith(".md"))
        if path == "/api/explain":
            return await self._explain(writer, query)
        if path == "/api/csv":
            csv = self._csv()
            return await self._send(writer, 200, csv.read_bytes(), "text/csv; charset=utf-8",
                                    {"Content-Disposition": f'attachment; filename="{csv.name}"'})
        raise HttpError(404, f"no route {path}")

    def _check_same_origin(self, headers: dict) -> None:
        """Commands only from the HMI page itself (a page on another site cannot drive the rig)."""
        origin = headers.get("origin")
        if origin and urlsplit(origin).netloc != headers.get("host", ""):
            raise HttpError(403, "cross-origin command refused")

    @staticmethod
    def _static(name: str) -> Path:
        p = (STATIC / name).resolve()
        if STATIC.resolve() not in p.parents or not p.is_file():
            raise HttpError(404, "not found")
        return p

    def _csv(self) -> Path:
        if not self.hub.csv_path or not Path(self.hub.csv_path).is_file():
            raise HttpError(409, "no run CSV yet")
        return Path(self.hub.csv_path)

    # ---------- reports (run in a thread: never block the control loop) ----------
    async def _eow(self, writer, markdown: bool) -> None:
        from reporting import eow
        csv = self._csv()

        def build():
            rows = eow.load_rows(csv)
            summary, integrity = eow.summarize(rows, self.hub.cfg), eow.check_integrity(rows)
            return eow.render_markdown(summary, integrity) if markdown else {"summary": summary, "integrity": integrity}
        try:
            out = await asyncio.to_thread(build)
        except ValueError as e:
            raise HttpError(409, str(e)) from e
        if markdown:
            return await self._send(writer, 200, out.encode("utf-8"), "text/markdown; charset=utf-8",
                                    {"Content-Disposition": 'attachment; filename="eow_report.md"'})
        await self._send_json(writer, 200, out)

    async def _explain(self, writer, query: dict) -> None:
        from edge_ai import explain as ex
        event = (query.get("event") or [""])[0]
        time_utc = (query.get("time") or [""])[0]
        if not event:
            raise HttpError(400, "missing ?event=")
        csv = self._csv()

        def build():
            rows = ex.load_rows(csv)
            idx = [i for i, r in enumerate(rows) if event in (r.get("event") or "").split("|")
                   and (not time_utc or r.get("time_utc") == time_utc)]
            if not idx:
                raise HttpError(404, f"{event} not found in the run CSV")
            doc = ex.explain_event(rows, idx[0], event, self.hub.cfg, 30.0, csv.name)
            ex.validate(doc)
            problems = ex.verify_grounding(doc, rows)
            return {"doc": doc, "grounded": not problems, "problems": problems}
        await self._send_json(writer, 200, await asyncio.to_thread(build))

    # ---------- server-sent events ----------
    async def _stream(self, writer) -> None:
        q = self.hub.subscribe()
        try:
            head = ["HTTP/1.1 200 OK", "Content-Type: text/event-stream", "Cache-Control: no-store",
                    "Connection: keep-alive", *[f"{k}: {v}" for k, v in SECURITY_HEADERS.items()], "", ""]
            writer.write("\r\n".join(head).encode() + b"retry: 2000\n\n")
            await writer.drain()
            while True:
                try:
                    data = await asyncio.wait_for(q.get(), SSE_PING_S)
                    writer.write(f"data: {data}\n\n".encode())
                except asyncio.TimeoutError:
                    writer.write(b": ping\n\n")
                await writer.drain()
        finally:
            self.hub.unsubscribe(q)

    # ---------- responses ----------
    async def _send_file(self, writer, path: Path) -> None:
        if not path.is_file():
            raise HttpError(404, "not found")
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        await self._send(writer, 200, path.read_bytes(), ctype, {"Cache-Control": "no-cache"})

    async def _send_json(self, writer, status: int, obj) -> None:
        body = json.dumps(obj, default=str, ensure_ascii=False).encode("utf-8")
        await self._send(writer, status, body, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    @staticmethod
    async def _send(writer, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        headers = {"Content-Type": ctype, "Content-Length": str(len(body)), "Connection": "close",
                   **SECURITY_HEADERS, **(extra or {})}
        head = f"HTTP/1.1 {status} {REASONS.get(status, '')}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        writer.write(head.encode("latin-1") + b"\r\n" + body)
        await writer.drain()
