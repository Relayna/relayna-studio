from unittest.mock import Mock


class FakeTransactions:
    """Run a single uncontended transaction against the in-memory test pipelines."""

    async def transaction(self, callback, *keys, value_from_callable=False):
        pipe = self.pipeline()
        pipe.mget = self.mget
        pipe.lrange = self.lrange
        pipe.multi = Mock()
        result = await callback(pipe)
        replies = await pipe.execute() if pipe.multi.called else []
        return result if value_from_callable else replies
