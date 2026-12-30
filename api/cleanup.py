"""Remove expired uploads and retry local photo deletions."""

import asyncio

from .access import Database
from .photos import Photos


async def cleanup(db: Database, store: Photos):
    await db.query(
        "DELETE FROM photo_slots WHERE item_id IS NULL AND expires_at<=unixepoch()"
    )
    rows = await db.query(
        "SELECT asset_id FROM media_cleanup WHERE retry_at<=unixepoch() ORDER BY retry_at LIMIT 100"
    )
    for row in rows:
        key = row["asset_id"]
        try:
            await asyncio.to_thread(store.remove, key)
        except OSError as error:
            await db.query(
                """UPDATE media_cleanup SET attempts=attempts+1,retry_at=unixepoch()+300,
                last_error=? WHERE asset_id=?""",
                type(error).__name__,
                key,
            )
        else:
            await db.query("DELETE FROM media_cleanup WHERE asset_id=?", key)


if __name__ == "__main__":
    from .local import access, app

    asyncio.run(cleanup(access.db, app.state.photos))
