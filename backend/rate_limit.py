"""Small per-process guard for costly calls; use shared storage for multiple replicas."""
from collections import defaultdict, deque
from threading import Lock
from time import monotonic
from fastapi import HTTPException

_calls: dict[str, deque[float]] = defaultdict(deque)
_lock = Lock()

def check_ai_quota(user_id: str, max_calls: int = 10, window_seconds: int = 60) -> None:
    now = monotonic()
    with _lock:
        calls = _calls[user_id]
        while calls and calls[0] <= now - window_seconds: calls.popleft()
        if len(calls) >= max_calls:
            raise HTTPException(429, 'AI request limit reached; try again shortly')
        calls.append(now)
