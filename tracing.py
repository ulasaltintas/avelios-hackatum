"""Trace every LLM call: tokens, estimated cost and latency -> logs/traces.jsonl.

We have a $30 OpenAI budget, so every call is traced. The VIP server's own OpenAI client
(vip/openai_api.py) writes here by itself: patient turns, voice (speech and transcription),
feedback, patient generation and case extraction, with the session and case they belong to.

With the OpenAI Python package, `traced_chat` does the same:

    from tracing import traced_chat, new_session_id
    reply = traced_chat(client, model=model, messages=messages,
                        session_id=sid, tags={"case": "asthma_daniel"},
                        on_token=lambda t: print(t, end="", flush=True))

Run `python3 tracing.py` for a spend / latency summary.
VIP_TRACE_PATH changes where traces go (the tests send them to a throwaway file).
"""
import json
import os
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

LOG_PATH = Path(__file__).parent / "logs" / "traces.jsonl"
BUDGET_USD = 30.0

# USD per 1M tokens: (input, cached input, output). Check https://openai.com/api/pricing
# when adding models. Unknown models get cost = null in the log.
PRICES = {
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "gpt-4o": (2.50, 1.25, 10.00),
    "gpt-4.1-mini": (0.40, 0.10, 1.60),
    "gpt-4.1-nano": (0.10, 0.025, 0.40),
    "gpt-4.1": (2.00, 0.50, 8.00),
}


def new_session_id() -> str:
    return uuid.uuid4().hex[:12]


def estimate_cost(model: str, input_tokens: int, cached_tokens: int, output_tokens: int) -> float | None:
    # Match the longest known prefix so dated snapshots ("gpt-4o-mini-2024-07-18") resolve.
    key = max((k for k in PRICES if model.startswith(k)), key=len, default=None)
    if key is None:
        return None
    p_in, p_cached, p_out = PRICES[key]
    uncached = input_tokens - cached_tokens
    return (uncached * p_in + cached_tokens * p_cached + output_tokens * p_out) / 1_000_000


def traced_chat(client, *, model, messages, session_id=None, tags=None, on_token=None, **kwargs) -> str:
    """Call chat.completions, log a trace and return the reply text.

    If `on_token` is given the call streams and `on_token(piece)` is called for each chunk.
    """
    stream = on_token is not None
    start = time.perf_counter()
    first_token_s = None
    reply, usage, error = "", None, None

    try:
        if stream:
            response = client.chat.completions.create(
                model=model, messages=messages, stream=True,
                stream_options={"include_usage": True}, **kwargs,
            )
            for chunk in response:
                if chunk.usage:
                    usage = chunk.usage
                if chunk.choices and chunk.choices[0].delta.content:
                    if first_token_s is None:
                        first_token_s = time.perf_counter() - start
                    piece = chunk.choices[0].delta.content
                    reply += piece
                    on_token(piece)
        else:
            response = client.chat.completions.create(model=model, messages=messages, **kwargs)
            first_token_s = time.perf_counter() - start
            reply = response.choices[0].message.content or ""
            usage = response.usage
        return reply
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
        raise
    finally:
        total_s = time.perf_counter() - start
        input_tokens = getattr(usage, "prompt_tokens", 0) or 0
        output_tokens = getattr(usage, "completion_tokens", 0) or 0
        details = getattr(usage, "prompt_tokens_details", None)
        cached_tokens = getattr(details, "cached_tokens", 0) or 0
        _write({
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "session_id": session_id,
            "model": model,
            "tags": tags or {},
            "input_tokens": input_tokens,
            "cached_tokens": cached_tokens,
            "output_tokens": output_tokens,
            "cost_usd": estimate_cost(model, input_tokens, cached_tokens, output_tokens) if usage else None,
            "first_token_s": round(first_token_s, 3) if first_token_s is not None else None,
            "total_s": round(total_s, 3),
            "messages": messages,
            "reply": reply,
            "error": error,
        })


_local = threading.local()


@contextmanager
def trace_context(session_id=None, **tags):
    """Calls made inside this block (in this thread) are logged with this session id and tags."""
    previous = getattr(_local, "context", None)
    _local.context = {"session_id": session_id, "tags": tags}
    try:
        yield
    finally:
        _local.context = previous


def record(*, kind: str, model: str, start: float, messages=None, reply: str = "", usage: dict | None = None,
           cost_usd: float | None = None, first_token_s: float | None = None, error: str | None = None,
           tags: dict | None = None):
    """Log one call made without the OpenAI package (the VIP server's own client).

    kind: chat, speech or transcription. usage: the API's usage dict (chat). cost_usd: given by the
    caller, or estimated from usage for chat. start: time.perf_counter() when the call began.
    """
    context = getattr(_local, "context", None) or {}
    usage = usage or {}
    input_tokens = usage.get("prompt_tokens", 0) or 0
    output_tokens = usage.get("completion_tokens", 0) or 0
    cached_tokens = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
    if cost_usd is None and usage:
        cost_usd = estimate_cost(model, input_tokens, cached_tokens, output_tokens)
    _write({
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "session_id": context.get("session_id"),
        "model": model,
        "kind": kind,
        "via": "vip",  # scripts/spend.py: already counted in the VIP logs, so not added twice
        "tags": {**context.get("tags", {}), **(tags or {})},
        "input_tokens": input_tokens,
        "cached_tokens": cached_tokens,
        "output_tokens": output_tokens,
        "cost_usd": round(cost_usd, 6) if cost_usd is not None else None,
        "first_token_s": round(first_token_s, 3) if first_token_s is not None else None,
        "total_s": round(time.perf_counter() - start, 3),
        "messages": messages,
        "reply": reply,
        "error": error,
    })


_write_lock = threading.Lock()  # parallel calls (e.g. extract_cases --workers) must not interleave lines


def _path() -> Path:
    return Path(os.environ.get("VIP_TRACE_PATH") or LOG_PATH)


def _write(record: dict):
    try:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _write_lock, path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as e:  # never let logging break the conversation
        print(f"[tracing] could not write trace: {e}", file=sys.stderr)


def _percentile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else None


def summary(path: Path = LOG_PATH):
    if not path.exists():
        print(f"No traces yet ({path}).")
        return
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    total = sum(r["cost_usd"] or 0 for r in records)
    unpriced = sum(1 for r in records if r["cost_usd"] is None and not r.get("error"))

    print(f"Calls:    {len(records)}  ({sum(1 for r in records if r.get('error'))} errors)")
    print(f"Sessions: {len({r['session_id'] for r in records})}")
    print(f"Spend:    ${total:.4f} of ${BUDGET_USD:.0f}  ({total / BUDGET_USD:.2%})  "
          "(scripts/spend.py also counts the calls made before tracing was added)")
    if unpriced:
        print(f"          ({unpriced} calls on models without a price in PRICES - not counted)")

    by_model = {}
    for r in records:
        m = by_model.setdefault(r["model"], [0, 0.0, 0, 0])
        m[0] += 1
        m[1] += r["cost_usd"] or 0
        m[2] += r["input_tokens"]
        m[3] += r["output_tokens"]
    by_kind = {}
    for r in records:
        k = by_kind.setdefault(r.get("kind", "chat"), [0, 0.0])
        k[0] += 1
        k[1] += r["cost_usd"] or 0
    print("\nBy kind:")
    for kind, (n, cost) in sorted(by_kind.items(), key=lambda kv: -kv[1][1]):
        print(f"  {kind:<24} {n:>5} calls  ${cost:.4f}")

    print("\nBy model:")
    for model, (n, cost, tin, tout) in sorted(by_model.items(), key=lambda kv: -kv[1][1]):
        print(f"  {model:<24} {n:>5} calls  ${cost:.4f}  in {tin:,} / out {tout:,} tokens")

    ttft = [r["first_token_s"] for r in records if r["first_token_s"] is not None]
    totals = [r["total_s"] for r in records if not r.get("error")]
    if ttft:
        print("\nLatency (s):")
        print(f"  first token  avg {sum(ttft) / len(ttft):.2f}  p95 {_percentile(ttft, 0.95):.2f}")
        print(f"  full call    avg {sum(totals) / len(totals):.2f}  p95 {_percentile(totals, 0.95):.2f}")


if __name__ == "__main__":
    summary(Path(sys.argv[1]) if len(sys.argv) > 1 else _path())
