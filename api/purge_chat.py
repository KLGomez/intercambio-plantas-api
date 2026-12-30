"""Local equivalent of the daily chat cleanup job."""

import asyncio

from .chat import purge
from .local import access

if __name__ == "__main__":
    print(asyncio.run(purge(access.db)))
