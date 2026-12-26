"""Transaction adapter for the synchronous-in-memory Redis doubles used in unit tests."""

from typing import Any


class RedisTransactions:
    async def transaction(self, callback, *keys):
        operations = []

        class Pipeline:
            async def watch(self, key):
                pass

            def multi(self):
                pass

            def __getattr__(_, name: str) -> Any:
                if name == "get":
                    return self.get
                return lambda *args, **kwargs: operations.append((name, args, kwargs))

        await callback(Pipeline())
        for name, args, kwargs in operations:
            await getattr(self, name)(*args, **kwargs)
