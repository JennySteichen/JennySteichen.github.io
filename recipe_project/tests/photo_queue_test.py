"""Tests for the waiting line for reading photos (photo_queue.py)."""

import asyncio

import pytest

from astras_recipe_app.photo_queue import AlreadyInLineError, LineFullError, PhotoQueue


async def read(queue, user_id, done, finish):
    """Take a turn, note it in `done`, and hold it until `finish` is set."""
    async with queue.turn(user_id):
        done.append(user_id)
        await finish.wait()


async def let_others_run():
    for _ in range(10):
        await asyncio.sleep(0)


def test_one_is_read_while_three_wait_and_the_next_is_turned_away():
    async def scenario():
        queue, done, finish = PhotoQueue(), [], asyncio.Event()
        line = [asyncio.create_task(read(queue, user, done, finish)) for user in (1, 2, 3, 4)]
        await let_others_run()
        assert done == [1]

        with pytest.raises(LineFullError):
            await read(queue, 5, done, finish)

        finish.set()
        await asyncio.gather(*line)
        await read(queue, 5, done, finish)  # there is room again
        assert done == [1, 2, 3, 4, 5]

    asyncio.run(scenario())


@pytest.mark.parametrize("user_id", [1, 2])  # the one being read, and one waiting
def test_a_person_can_have_only_one_photo_in_the_line(user_id):
    async def scenario():
        queue, done, finish = PhotoQueue(), [], asyncio.Event()
        line = [asyncio.create_task(read(queue, user, done, finish)) for user in (1, 2)]
        await let_others_run()

        with pytest.raises(AlreadyInLineError):
            await read(queue, user_id, done, finish)

        finish.set()
        await asyncio.gather(*line)
        await read(queue, user_id, done, finish)

    asyncio.run(scenario())


def test_someone_who_waits_too_long_gives_up_their_place():
    async def scenario():
        queue, done, finish = PhotoQueue(max_waiting=1, max_wait=0.01), [], asyncio.Event()
        first = asyncio.create_task(read(queue, 1, done, finish))
        await let_others_run()

        for _ in range(2):  # the second time shows the place was given back
            with pytest.raises(LineFullError):
                await read(queue, 2, done, finish)

        finish.set()
        await first
        assert done == [1]

    asyncio.run(scenario())


def test_a_failed_reading_lets_the_next_one_start():
    async def scenario():
        queue, done, finish = PhotoQueue(), [], asyncio.Event()
        finish.set()
        with pytest.raises(ValueError, match="bad photo"):
            async with queue.turn(1):
                raise ValueError("bad photo")
        await read(queue, 1, done, finish)
        assert done == [1]

    asyncio.run(scenario())


def test_a_second_page_takes_its_reading_time_out_of_the_wait():
    async def scenario():
        queue, done, finish = PhotoQueue(max_wait=0.05), [], asyncio.Event()
        first = asyncio.create_task(read(queue, 1, done, finish))
        await let_others_run()

        async def two_pages():
            async with queue.turn(2, longer_reading=0.05):
                done.append(2)

        with pytest.raises(LineFullError):
            await two_pages()  # no time left to wait at all

        finish.set()
        await first
        await two_pages()  # nobody ahead: no waiting needed
        assert done == [1, 2]

    asyncio.run(scenario())
