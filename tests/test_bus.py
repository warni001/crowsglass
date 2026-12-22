import asyncio
from bus import Bus

def test_fanout_and_drop_oldest():
    async def run():
        b = Bus(); q1, q2 = b.subscribe("state"), b.subscribe("state")
        b.publish("state", {"n": 1})
        assert (await q1.get())["n"] == 1 and (await q2.get())["n"] == 1
        for i in range(250):
            b.publish("state", {"n": i})
        assert q1.qsize() == 200
        b.unsubscribe("state", q1); b.publish("state", {"n": 999})
        assert q1.qsize() == 200
    asyncio.run(run())
