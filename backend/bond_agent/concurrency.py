"""Small ordered batches with prompt sibling cancellation on failure."""
import asyncio


async def bounded_map(fn, values, *, limit=3):
    items = list(values)
    results = [None] * len(items)
    cursor = 0
    async def worker():
        nonlocal cursor
        while cursor < len(items):
            position = cursor; cursor += 1
            results[position] = await fn(items[position])
    workers = [asyncio.create_task(worker()) for _ in range(min(limit, len(items)))]
    try:
        await asyncio.gather(*workers)
    except BaseException:
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        raise
    return results


async def market_batches(gateway, identifiers):
    batches = [identifiers[start:start + 40] for start in range(0, len(identifiers), 40)]
    async def fetch(batch):
        return await gateway.call("invest_get_market_values", {"instrumentId": batch})
    return await bounded_map(fetch, batches)
