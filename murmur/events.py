"""The server-sent event bus that open tabs listen on (`GET /api/events`).

Subscribers are asyncio queues owned by the event loop that serves the stream.
`broadcast` is called from request handlers *and* from thread-pool threads (a plain
`def` route such as the OCR clipboard runs in one), and asyncio queues are not
thread-safe: a `put_nowait` from another thread may not wake the waiting stream
until its next timeout. So each subscriber remembers its loop, and a message from
any other thread is handed over with `call_soon_threadsafe`.
"""
from __future__ import annotations

import asyncio
import threading

_lock = threading.Lock()
_subscribers: dict[asyncio.Queue, asyncio.AbstractEventLoop] = {}


def subscribe() -> asyncio.Queue:
    """A new queue for the calling coroutine's event loop."""
    queue: asyncio.Queue = asyncio.Queue()
    loop = asyncio.get_running_loop()
    with _lock:
        _subscribers[queue] = loop
    return queue


def unsubscribe(queue: asyncio.Queue) -> None:
    with _lock:
        _subscribers.pop(queue, None)


def broadcast(message: dict) -> bool:
    """Push a message to every open tab. Returns whether any tab got it."""
    try:
        current = asyncio.get_running_loop()
    except RuntimeError:
        current = None
    with _lock:
        targets = list(_subscribers.items())
    delivered = False
    for queue, loop in targets:
        if loop.is_closed():
            unsubscribe(queue)
            continue
        if loop is current:
            queue.put_nowait(message)
        else:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, message)
            except RuntimeError:  # the loop closed between the check and the call
                unsubscribe(queue)
                continue
        delivered = True
    return delivered
