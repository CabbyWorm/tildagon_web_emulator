import asyncio


class ThreadSafeEvent(asyncio.Event):
    def set(self):
        super().set()

    async def wait(self):
        await super().wait()
