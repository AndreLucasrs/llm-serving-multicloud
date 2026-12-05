"""Servidor falso compatível com a API OpenAI (subconjunto usado pelo `vllm bench serve`).

Serve para testar o pipeline inteiro (cliente -> proxy -> servidor -> JSON -> análise)
sem GPU e sem custo. NÃO representa o desempenho de uma GPU real.

Simula um motor com lote contínuo e chunked prefill, no espírito do vLLM:
  * a cada passo, toda sequência em decode gera 1 token;
  * o que sobra do orçamento (--budget, como --max-num-batched-tokens) vai para o
    prefill dos pedidos na fila, em pedaços;
  * duração do passo = --step-base-ms + --per-token-us * (tokens no passo).
Com orçamento grande (C0), um passo com um prefill longo atrasa todos que estão em
decode (picos de ITL); com orçamento pequeno (C1), os picos somem e o TTFT cresce um
pouco. É o efeito descrito no Sarathi-Serve.

--rtt-ms simula a rede: metade na ida (antes de entrar na fila) e metade na volta
(cada token chega ao cliente rtt/2 depois de gerado). Assim o TTFT soma o RTT e o
ITL não muda.

Uso:
    python mock/fake_openai.py --port 9001 --budget 512 --rtt-ms 70
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse


def count_tokens(text: str) -> int:
    """Aproximação barata: ~1,3 token por palavra."""
    return max(1, int(len(text.split()) * 1.3))


@dataclass
class Seq:
    prompt_tokens: int
    max_tokens: int
    prefilled: int = 0
    generated: int = 0
    # cada item é o instante (time.monotonic) em que um token ficou pronto; None = fim
    out: asyncio.Queue = field(default_factory=asyncio.Queue)


class Engine:
    def __init__(self, budget: int, max_seqs: int, step_base_ms: float, per_token_us: float):
        self.budget = budget
        self.max_seqs = max_seqs
        self.step_base_s = step_base_ms / 1000
        self.per_token_s = per_token_us / 1e6
        self.waiting: deque[Seq] = deque()
        self.running: list[Seq] = []
        self.wakeup = asyncio.Event()
        self.steps = 0

    def submit(self, seq: Seq) -> None:
        self.waiting.append(seq)
        self.wakeup.set()

    async def run(self) -> None:
        while True:
            if not self.waiting and not self.running:
                self.wakeup.clear()
                await self.wakeup.wait()

            budget = self.budget
            decoding = [s for s in self.running if s.prefilled >= s.prompt_tokens]
            budget -= len(decoding)

            prefill: list[tuple[Seq, int]] = []
            # 1) termina prefills já começados; 2) admite novos pedidos da fila
            for s in self.running:
                if s.prefilled < s.prompt_tokens and budget > 0:
                    chunk = min(budget, s.prompt_tokens - s.prefilled)
                    prefill.append((s, chunk))
                    budget -= chunk
            while self.waiting and budget > 0 and len(self.running) < self.max_seqs:
                s = self.waiting.popleft()
                self.running.append(s)
                chunk = min(budget, s.prompt_tokens)
                prefill.append((s, chunk))
                budget -= chunk

            tokens = len(decoding) + sum(c for _, c in prefill)
            await asyncio.sleep(self.step_base_s + self.per_token_s * tokens)
            self.steps += 1
            now = time.monotonic()

            for s in decoding:
                s.generated += 1
                s.out.put_nowait(now)
            for s, chunk in prefill:
                s.prefilled += chunk
                if s.prefilled >= s.prompt_tokens:  # último pedaço do prefill gera o 1º token
                    s.generated += 1
                    s.out.put_nowait(now)

            for s in [s for s in self.running if s.generated >= s.max_tokens]:
                s.out.put_nowait(None)
                self.running.remove(s)


def build_app(args: argparse.Namespace) -> FastAPI:
    engine = Engine(args.budget, args.max_seqs, args.step_base_ms, args.per_token_us)
    half_rtt = args.rtt_ms / 2000

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        task = asyncio.get_running_loop().create_task(engine.run())
        yield
        task.cancel()

    app = FastAPI(lifespan=lifespan)

    def check_auth(request: Request) -> None:
        if args.api_key and request.headers.get("authorization") != f"Bearer {args.api_key}":
            raise HTTPException(status_code=401, detail="invalid api key")

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/v1/models")
    async def models(request: Request) -> dict:
        check_auth(request)
        return {"object": "list", "data": [{"id": args.model, "object": "model", "owned_by": "mock"}]}

    @app.get("/mock/stats")
    async def stats() -> dict:
        return {"steps": engine.steps, "waiting": len(engine.waiting), "running": len(engine.running),
                "budget": engine.budget, "name": args.name}

    async def handle(request: Request, chat: bool):
        check_auth(request)
        body = await request.json()
        if chat:
            prompt = " ".join(str(m.get("content", "")) for m in body.get("messages", []))
        else:
            prompt = body.get("prompt", "")
            if isinstance(prompt, list):
                prompt = " ".join(map(str, prompt))
        prompt_tokens = count_tokens(prompt)
        max_tokens = int(body.get("max_tokens") or body.get("max_completion_tokens") or 16)
        stream = bool(body.get("stream", False))
        include_usage = bool((body.get("stream_options") or {}).get("include_usage", False))
        req_id = f"{'chatcmpl' if chat else 'cmpl'}-{uuid.uuid4().hex[:16]}"
        created = int(time.time())

        await asyncio.sleep(half_rtt)  # ida
        seq = Seq(prompt_tokens=prompt_tokens, max_tokens=max_tokens)
        engine.submit(seq)

        def chunk(text: str, finish: str | None) -> dict:
            if chat:
                choice = {"index": 0, "delta": {"content": text}, "finish_reason": finish}
                return {"id": req_id, "object": "chat.completion.chunk", "created": created,
                        "model": args.model, "choices": [choice]}
            choice = {"index": 0, "text": text, "logprobs": None, "finish_reason": finish}
            return {"id": req_id, "object": "text_completion", "created": created,
                    "model": args.model, "choices": [choice]}

        usage = lambda n: {"prompt_tokens": prompt_tokens, "completion_tokens": n,  # noqa: E731
                           "total_tokens": prompt_tokens + n}

        async def tokens():
            n = 0
            while True:
                ready = await seq.out.get()
                if ready is None:
                    return
                delay = ready + half_rtt - time.monotonic()  # volta
                if delay > 0:
                    await asyncio.sleep(delay)
                n += 1
                yield n

        if not stream:
            n = 0
            async for n in tokens():
                pass
            text = " tok" * n
            if chat:
                payload = {"id": req_id, "object": "chat.completion", "created": created, "model": args.model,
                           "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                        "finish_reason": "length"}], "usage": usage(n)}
            else:
                payload = {"id": req_id, "object": "text_completion", "created": created, "model": args.model,
                           "choices": [{"index": 0, "text": text, "finish_reason": "length"}], "usage": usage(n)}
            return JSONResponse(payload, headers={"x-mock-replica": args.name})

        async def sse():
            n = 0
            async for n in tokens():
                finish = "length" if n >= max_tokens else None
                yield f"data: {json.dumps(chunk(' tok', finish))}\n\n"
            if include_usage:
                last = {"id": req_id, "object": "chat.completion.chunk" if chat else "text_completion",
                        "created": created, "model": args.model, "choices": [], "usage": usage(n)}
                yield f"data: {json.dumps(last)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(sse(), media_type="text/event-stream", headers={"x-mock-replica": args.name})

    @app.post("/v1/completions")
    async def completions(request: Request):
        return await handle(request, chat=False)

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        return await handle(request, chat=True)

    return app


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=9001)
    p.add_argument("--name", default="mock", help="nome da réplica (vai no header x-mock-replica)")
    p.add_argument("--model", default="Qwen/Qwen2.5-3B-Instruct")
    p.add_argument("--budget", type=int, default=512, help="tokens por passo (como --max-num-batched-tokens)")
    p.add_argument("--max-seqs", type=int, default=64, help="sequências simultâneas (como --max-num-seqs)")
    p.add_argument("--step-base-ms", type=float, default=8.0, help="custo fixo de um passo")
    p.add_argument("--per-token-us", type=float, default=20.0, help="custo por token processado no passo")
    p.add_argument("--rtt-ms", type=float, default=0.0, help="RTT de rede simulado")
    p.add_argument("--api-key", default=None)
    return p.parse_args(argv)


if __name__ == "__main__":
    a = parse_args()
    uvicorn.run(build_app(a), host=a.host, port=a.port, log_level="warning")
