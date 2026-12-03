"""Async SQLite storage for PRISM Data Capsules and Living Pulse Feeds."""

from __future__ import annotations

import os
from pathlib import Path

import aiosqlite

from app.prism.schemas import (
    AgentMode,
    CapsuleListItem,
    DataCapsule,
    LivingFeed,
    SurfaceType,
)


class PrismStore:
    """Async SQLite store for saving, listing, and updating Data Capsules & Living Feeds."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._initialized = False
        self._mem_capsules: dict[str, DataCapsule] = {}
        self._mem_feeds: dict[str, LivingFeed] = {}

    @property
    def _is_memory(self) -> bool:
        return self._db_path == ":memory:"

    async def init(self) -> None:
        if self._initialized:
            return
        if self._is_memory:
            self._initialized = True
            return
        parent = Path(self._db_path).parent
        if str(parent) and str(parent) != ".":
            os.makedirs(parent, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS prism_capsules (
                    capsule_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    intent TEXT NOT NULL,
                    agent_mode TEXT NOT NULL,
                    recommended_surface TEXT NOT NULL,
                    title TEXT NOT NULL,
                    tldr TEXT NOT NULL,
                    source_count INTEGER NOT NULL,
                    total_latency_ms INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_prism_capsules_updated ON prism_capsules (updated_at DESC)"
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS prism_feeds (
                    feed_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    name TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            await db.commit()
        self._initialized = True

    async def save_capsule(self, capsule: DataCapsule) -> None:
        await self.init()
        if self._is_memory:
            self._mem_capsules[capsule.capsule_id] = capsule
            return
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO prism_capsules (
                    capsule_id, created_at, updated_at, intent, agent_mode,
                    recommended_surface, title, tldr, source_count, total_latency_ms,
                    payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    capsule.capsule_id,
                    capsule.created_at.isoformat(),
                    capsule.updated_at.isoformat(),
                    capsule.intent,
                    capsule.agent_mode.value,
                    capsule.recommended_surface.value,
                    capsule.title,
                    capsule.tldr,
                    len(capsule.sources),
                    capsule.telemetry.total_latency_ms,
                    capsule.model_dump_json(),
                ),
            )
            await db.commit()

    async def get_capsule(self, capsule_id: str) -> DataCapsule | None:
        await self.init()
        if self._is_memory:
            return self._mem_capsules.get(capsule_id)
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM prism_capsules WHERE capsule_id = ?", (capsule_id,)
            ) as cursor,
        ):
            row = await cursor.fetchone()
            if not row:
                return None
            return DataCapsule.model_validate_json(row[0])

    async def list_capsules(self, *, limit: int = 25, offset: int = 0) -> list[CapsuleListItem]:
        await self.init()
        if self._is_memory:
            ordered = sorted(self._mem_capsules.values(), key=lambda c: c.updated_at, reverse=True)
            return [
                CapsuleListItem(
                    capsule_id=c.capsule_id,
                    created_at=c.created_at,
                    intent=c.intent,
                    agent_mode=c.agent_mode,
                    recommended_surface=c.recommended_surface,
                    title=c.title,
                    tldr=c.tldr,
                    source_count=len(c.sources),
                    total_latency_ms=c.telemetry.total_latency_ms,
                )
                for c in ordered[offset : offset + limit]
            ]
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                """
                SELECT capsule_id, created_at, intent, agent_mode, recommended_surface,
                       title, tldr, source_count, total_latency_ms
                FROM prism_capsules
                ORDER BY updated_at DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ) as cursor,
        ):
            rows = await cursor.fetchall()

        return [
            CapsuleListItem(
                capsule_id=row[0],
                created_at=row[1],
                intent=row[2],
                agent_mode=AgentMode(row[3]),
                recommended_surface=SurfaceType(row[4]),
                title=row[5],
                tldr=row[6],
                source_count=row[7],
                total_latency_ms=row[8],
            )
            for row in rows
        ]

    async def delete_capsule(self, capsule_id: str) -> bool:
        await self.init()
        if self._is_memory:
            return self._mem_capsules.pop(capsule_id, None) is not None
        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute(
                "DELETE FROM prism_capsules WHERE capsule_id = ?", (capsule_id,)
            )
            await db.commit()
            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Living Feeds (Pulse Agent)
    # ------------------------------------------------------------------

    async def save_feed(self, feed: LivingFeed) -> None:
        await self.init()
        if self._is_memory:
            self._mem_feeds[feed.feed_id] = feed
            return
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO prism_feeds (
                    feed_id, created_at, name, payload_json
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    feed.feed_id,
                    feed.created_at.isoformat(),
                    feed.name,
                    feed.model_dump_json(),
                ),
            )
            await db.commit()

    async def get_feed(self, feed_id: str) -> LivingFeed | None:
        await self.init()
        if self._is_memory:
            return self._mem_feeds.get(feed_id)
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM prism_feeds WHERE feed_id = ?", (feed_id,)
            ) as cursor,
        ):
            row = await cursor.fetchone()
            if not row:
                return None
            return LivingFeed.model_validate_json(row[0])

    async def list_feeds(self) -> list[LivingFeed]:
        await self.init()
        if self._is_memory:
            return sorted(self._mem_feeds.values(), key=lambda f: f.created_at, reverse=True)
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM prism_feeds ORDER BY created_at DESC"
            ) as cursor,
        ):
            rows = await cursor.fetchall()
        return [LivingFeed.model_validate_json(row[0]) for row in rows]

    async def delete_feed(self, feed_id: str) -> bool:
        await self.init()
        if self._is_memory:
            return self._mem_feeds.pop(feed_id, None) is not None
        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute("DELETE FROM prism_feeds WHERE feed_id = ?", (feed_id,))
            await db.commit()
            return cursor.rowcount > 0
