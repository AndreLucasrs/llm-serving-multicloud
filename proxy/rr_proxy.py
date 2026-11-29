"""Proxy round-robin com streaming que registra em qual réplica cada pedido caiu.

Fica na VM do cliente (C1b, C2, C3). Cada POST de geração vai para a próxima réplica da
lista; GETs (ex.: /v1/models) vão sempre para a primeira e não entram no rodízio.

Para cada pedido grava uma linha JSON em --log:
    {"seq": 17, "replica": "remote", "t_start": 1764340000.12, "ttft_ms": 182.4,
     "e2e_ms": 3021.9, "status": 200, "bytes": 5120, "error": null}
O TTFT aqui é medido no proxy (chegada do primeiro pedaço do corpo). Como o proxy
roda na mesma máquina do cliente, ele é quase igual ao TTFT do cliente, e permite
separar réplica local e remota dentro do mesmo cenário.

Uso:
    python proxy/rr_proxy.py --port 9000 --log results/proxy.jsonl \
        --upstream local=http://10.0.0.5:8000 --upstream remote=http://34.1.2.3:8000
"""

from __future__ import annotations

import argparse
import contextlib
import itertools
import json
import time

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
              "trailers", "transfer-encoding", "upgrade", "host", "content-length"}


def parse_upstreams(values: list[str]) -> list[tuple[str, str]]:
    out = []
    for i, v in enumerate(values):
        name, _, url = v.partition("=") if "=" in v else (f"r{i}", "", v)
        out.append((name, url.rstrip("/")))
    return out


class RoundRobin:
    def __init__(self, upstreams: list[tuple[str, str]]):
        self.upstreams = upstreams
        self._cycle = itertools.cycle(upstreams)
        self.seq = 0

    def next(self) -> tuple[int, str, str]:
        self.seq += 1
        name, url = next(self._cycle)
        return self.seq, name, url


def build_app(upstreams: list[tuple[str, str]], log_path: str) -> Starlette:
    rr = RoundRobin(upstreams)
    client = httpx.AsyncClient(timeout=httpx.Timeout(None),
                               limits=httpx.Limits(max_connections=2000, max_keepalive_connections=500))
    log_file = open(log_path, "a", buffering=1)  # line-buffered

    def write_log(rec: dict) -> None:
        log_file.write(json.dumps(rec) + "\n")

    async def stats(_: Request) -> JSONResponse:
        return JSONResponse({"requests": rr.seq, "upstreams": [n for n, _ in upstreams]})

    async def forward(request: Request) -> Response:
        path = request.url.path
        query = request.url.query
        body = await request.body()
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}

        if request.method != "POST":
            name, url = upstreams[0]
            r = await client.request(request.method, f"{url}{path}", params=query, headers=headers, content=body)
            return Response(r.content, status_code=r.status_code,
                            headers={k: v for k, v in r.headers.items() if k.lower() not in HOP_BY_HOP})

        seq, name, url = rr.next()
        t0 = time.time()
        rec = {"seq": seq, "replica": name, "path": path, "t_start": t0, "ttft_ms": None,
               "e2e_ms": None, "status": None, "bytes": 0, "error": None}
        try:
            upstream_req = client.build_request("POST", f"{url}{path}", params=query, headers=headers, content=body)
            upstream = await client.send(upstream_req, stream=True)
        except httpx.HTTPError as e:
            rec.update(status=502, error=repr(e), e2e_ms=(time.time() - t0) * 1000)
            write_log(rec)
            return JSONResponse({"error": f"upstream {name} failed: {e!r}"}, status_code=502)

        rec["status"] = upstream.status_code

        async def body_iter():
            try:
                async for chunk in upstream.aiter_raw():
                    if rec["ttft_ms"] is None and chunk:
                        rec["ttft_ms"] = (time.time() - t0) * 1000
                    rec["bytes"] += len(chunk)
                    yield chunk
            except httpx.HTTPError as e:
                rec["error"] = repr(e)
                raise
            finally:
                rec["e2e_ms"] = (time.time() - t0) * 1000

        async def finish():
            await upstream.aclose()
            write_log(rec)

        resp_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_BY_HOP}
        resp_headers["x-rr-replica"] = name
        return StreamingResponse(body_iter(), status_code=upstream.status_code, headers=resp_headers,
                                 background=BackgroundTask(finish))

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        yield
        await client.aclose()
        log_file.close()

    routes = [Route("/proxy/stats", stats, methods=["GET"]),
              Route("/{path:path}", forward, methods=["GET", "POST"])]
    return Starlette(routes=routes, lifespan=lifespan)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=9000)
    p.add_argument("--upstream", action="append", required=True, help="nome=url (repetir por réplica)")
    p.add_argument("--log", default="proxy.jsonl")
    a = p.parse_args()
    uvicorn.run(build_app(parse_upstreams(a.upstream), a.log), host=a.host, port=a.port, log_level="warning")
