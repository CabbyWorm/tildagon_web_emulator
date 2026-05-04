import asyncio


class Message(asyncio.Event):
    def __init__(self):
        super().__init__()
        self._data = None

    def clear(self):
        super().clear()

    def __iter__(self):
        yield from self.wait()
        return self._data

    async def wait(self):
        await super().wait()
        return self._data

    def set(self, data=None):
        self._data = data
        super().set()

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.wait()

    def value(self):
        return self._data
