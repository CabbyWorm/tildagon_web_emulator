import asyncio


class ThreadSafeQueue:
    def __init__(self, buf):
        self._q = [0 for _ in range(buf)] if isinstance(buf, int) else buf
        self._size = len(self._q)
        self._wi = 0
        self._ri = 0
        self._evput = asyncio.Event()
        self._evget = asyncio.Event()

    def full(self):
        return ((self._wi + 1) % self._size) == self._ri

    def empty(self):
        return self._ri == self._wi

    def qsize(self):
        return (self._wi - self._ri) % self._size

    def get_sync(self, block=False):
        if not block and self.empty():
            raise IndexError
        while self.empty():
            pass
        r = self._q[self._ri]
        self._ri = (self._ri + 1) % self._size
        self._evget.set()
        self._evget.clear()
        return r

    def put_sync(self, v, block=False):
        self._q[self._wi] = v
        self._evput.set()
        self._evput.clear()
        if not block and self.full():
            raise IndexError
        while self.full():
            pass
        self._wi = (self._wi + 1) % self._size

    async def put(self, val):
        while self.full():
            await self._evget.wait()
        self.put_sync(val)

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.get()

    async def get(self):
        while self.empty():
            await self._evput.wait()
        r = self._q[self._ri]
        self._ri = (self._ri + 1) % self._size
        self._evget.set()
        self._evget.clear()
        return r
