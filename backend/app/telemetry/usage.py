"""Token usage and errors of OpenAI requests made outside the voice agent (LiveKit reports the agent's own).

Recording must never turn a successful request into a failed one, so both helpers swallow whatever a provider object
does not have.
"""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from app.telemetry import metrics as tm


def record_usage(operation: str, usage: Any) -> None:
    with suppress(Exception):
        # Chat: prompt_tokens + completion_tokens. Embeddings: prompt_tokens only.
        for kind, field in (("input", "prompt_tokens"), ("output", "completion_tokens")):
            tokens = getattr(usage, field, None)
            if tokens:
                tm.openai_tokens.add(int(tokens), {"operation": operation, "kind": kind})


def record_error(operation: str, exc: Exception) -> None:
    """`kind` is the exception class (RateLimitError, APITimeoutError, JSONDecodeError, …): a small, fixed set."""
    with suppress(Exception):
        tm.openai_errors.add(1, {"operation": operation, "kind": type(exc).__name__})
