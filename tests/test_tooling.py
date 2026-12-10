import asyncio


async def test_asyncio_runs_tests() -> None:
    assert asyncio.get_running_loop().is_running()
