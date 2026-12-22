"""Event bus: asyncio queues, topic fan-out. Interface hides impl;
ZeroMQ adapter can replace this module if distribution becomes real."""
import asyncio

class Bus:
    def __init__(self):
        self._subs = {}  # topic -> set[Queue]
    def subscribe(self, topic):
        q = asyncio.Queue(maxsize=200)
        self._subs.setdefault(topic, set()).add(q)
        return q
    def unsubscribe(self, topic, q):
        self._subs.get(topic, set()).discard(q)
    def publish(self, topic, event):
        for q in list(self._subs.get(topic, ())):
            if q.full():
                q.get_nowait()  # drop oldest; viewer wants latest
            q.put_nowait(event)
