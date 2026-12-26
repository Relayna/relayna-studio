"""Run one uncontended Redis transaction against the in-memory test doubles."""

from typing import Any


class RedisTransactions:
    async def transaction(self, callback, *keys, value_from_callable=False):
        operations = []

        class Pipeline:
            queuing = False

            async def watch(self, *keys):
                pass

            def multi(self):
                self.queuing = True

            def __getattr__(pipe, name: str) -> Any:
                if not pipe.queuing:
                    return getattr(self, name)
                return lambda *args, **kwargs: operations.append((name, args, kwargs))

        result = await callback(Pipeline())
        # Registry commands live on the client. Event doubles implement list
        # writes and publication only on their existing pipelines.
        if all(hasattr(self, name) for name, _, _ in operations):
            replies = [await getattr(self, name)(*args, **kwargs) for name, args, kwargs in operations]
        else:
            pipe = self.pipeline()
            for name, args, kwargs in operations:
                getattr(pipe, name)(*args, **kwargs)
            replies = await pipe.execute()
        return result if value_from_callable else replies
