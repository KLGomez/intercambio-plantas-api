"""Run once from the local scheduler to release expired reservations."""

import asyncio

from .calendar import expire
from .local import access

if __name__ == "__main__":
    asyncio.run(expire(access.db))
