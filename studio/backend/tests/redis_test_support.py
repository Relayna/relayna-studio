"""Shared commands for the per-suite Redis fakes, independent of their pipelines."""

from typing import Protocol


class Keyspace(Protocol):
    values: dict[str, str]
    sets: dict[str, set[str]]


async def delete(self: Keyspace, *keys: str) -> int:
    deleted = 0
    for key in keys:
        if key in self.values:
            del self.values[key]
            deleted += 1
    return deleted


async def sadd(self: Keyspace, key: str, *members: str) -> int:
    bucket = self.sets.setdefault(key, set())
    before = len(bucket)
    bucket.update(members)
    return len(bucket) - before


async def srem(self: Keyspace, key: str, *members: str) -> int:
    bucket = self.sets.setdefault(key, set())
    before = len(bucket)
    for member in members:
        bucket.discard(member)
    return before - len(bucket)


async def smembers(self: Keyspace, key: str) -> set[str]:
    return set(self.sets.get(key, set()))
