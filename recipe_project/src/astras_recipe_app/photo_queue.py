"""
The waiting line for reading photos, which takes most of a small server's memory.

One recipe's photos are read at a time and up to MAX_WAITING wait their turn. A person may
have one recipe in the line. Nobody waits longer than MAX_WAIT_SECONDS, so that waiting and
reading together end before Cloudflare gives up on the request (about 100 seconds).

The line is kept in memory, so the app must run as a single process (as the request limits
in rate_limits.py also need). Use it only from async code, on the app's one event loop: that
is what makes checking and taking a place one step.
"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

MAX_WAITING = 3
MAX_WAIT_SECONDS = 60.0


class LineFullError(Exception):
    """Too many photos are waiting, or the wait was too long."""


class AlreadyInLineError(Exception):
    """This person already has a photo being read or waiting."""


class PhotoQueue:
    """One turn at a time, with a short line."""

    def __init__(self, max_waiting: int = MAX_WAITING, max_wait: float = MAX_WAIT_SECONDS) -> None:
        """Start with nobody in the line."""
        self._places = max_waiting + 1  # those waiting, and the one being read
        self._max_wait = max_wait
        self._people: set[int] = set()
        self._turn = asyncio.Lock()  # first come, first served

    @asynccontextmanager
    async def turn(self, user_id: int, longer_reading: float = 0.0) -> AsyncGenerator[None]:
        """Wait for this person's turn, and hold it until the block ends.

        Args:
            user_id: The person.
            longer_reading: How many seconds longer than one photo theirs may take to read,
                such as for a second page. They wait that much less, so the total is the same.

        Raises:
            AlreadyInLineError: They already have a photo in the line.
            LineFullError: The line is full, or their turn didn't come in time.
        """
        if user_id in self._people:
            raise AlreadyInLineError
        if len(self._people) >= self._places:
            raise LineFullError
        self._people.add(user_id)
        try:
            if self._turn.locked():  # someone is ahead
                wait = self._max_wait - longer_reading
                try:
                    await asyncio.wait_for(self._turn.acquire(), max(wait, 0.0))
                except TimeoutError as error:
                    raise LineFullError from error
            else:
                await self._turn.acquire()  # free: taken at once, without waiting
            try:
                yield
            finally:
                self._turn.release()
        finally:
            self._people.discard(user_id)
