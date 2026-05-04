import asyncio
from threadsafe import ThreadSafeQueue


class Job:
    def __init__(self, func, args, kwargs):
        self.kwargs = kwargs
        self.args = args
        self.func = func
        self.rval = None
        self.done = asyncio.Event()


class Context:
    def __init__(self, qsize=10):
        self.q = ThreadSafeQueue(qsize)

    async def assign(self, func, *args, **kwargs):
        job = Job(func, args, kwargs)
        await self.q.put(job)
        job.rval = job.func(*job.args, **job.kwargs)
        job.done.set()
        return job.rval
