"""Neutral memory-asset operations: mechanisms, not strategies.

This module exists to give callers a way to manage memory *assets* without
inheriting AgentDB's opinions about how memory should be managed. It adds no
schema, no tables and no new abstractions over the existing store: every call
delegates to the same ``MemoryStore`` and the same permission router that the
richer ``AgentDB`` client uses.

The split it draws
------------------
AgentDB owns **mechanisms**: storing an asset, finding it, relating it to
another, expiring it, recording who produced it.

The caller owns **strategies**: what matters, how much to trust it, whether to
decay or reinforce it, when to consolidate, what to inject and in which order.

Nothing here scores, ranks, classifies, infers, decays, reinforces or
consolidates. ``find`` returns records in insertion order and never sorts by
relevance. A caller who wants ranking supplies a callable and calls
``rank_by``; a caller who wants AgentDB's historical composite score keeps
using ``AgentDB.retrieve``, whose behaviour is untouched.

What is deliberately absent
---------------------------
* No ``RankingStrategy`` class hierarchy — a plain callable is enough.
* No new lifecycle package — expiration is a stored field plus an explicit call.
* No ontology, graph, or inference: a relation is a row the caller asked for.
* No LLM calls of any kind on this path.

Compatibility
-------------
This is additive. ``AgentDB`` is unchanged; existing consumers see no
difference. ``AssetAPI`` is reachable as ``db.assets``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional, Sequence

from ..core.models import MemoryRecord, Origin, TrustLevel

#: Default origin for an asset written through this API. The caller may override
#: it, but *something* must be recorded: provenance is evidence the store holds,
#: not a judgement it makes.
DEFAULT_ORIGIN = Origin.AGENT_INFERRED.value


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Asset:
    """A memory asset as the caller sees it.

    A thin, read-mostly view over ``MemoryRecord``. It deliberately exposes no
    score, no rank and no trust interpretation — only what was stored.
    """

    id: str
    key: str
    value: Any
    type: str
    agent_id: str
    origin: str
    created_at: datetime
    version: int
    archived: bool = False
    expires_at: Optional[datetime] = None
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_record(cls, record: MemoryRecord) -> "Asset":
        """Project a stored record onto the neutral view."""
        # ``kind`` is AgentDB's nearest existing notion of an asset type; the
        # record's remaining strategy columns are not surfaced as truth.
        metadata = {
            "producer": getattr(record, "producer", None),
            "derivation": getattr(record, "derivation", None),
            "observed_at": getattr(record, "observed_at", None),
            "session_id": record.session_id,
            "workspace_id": getattr(record, "workspace_id", None),
            "repository_id": getattr(record, "repository_id", None),
        }
        return cls(
            id=record.id,
            key=record.key,
            value=record.value,
            type=getattr(record, "kind", "source") or "source",
            agent_id=record.agent_id,
            origin=str(record.origin),
            created_at=record.created_at,
            version=record.version,
            archived=record.archived,
            expires_at=record.expiry_time,
            metadata={k: v for k, v in metadata.items() if v is not None},
        )

    @property
    def expired(self) -> bool:
        """Whether ``expires_at`` has passed. Never sweeps; only reports."""
        return self.expires_at is not None and self.expires_at <= _utcnow()


@dataclass
class Relation:
    """An explicit association between two assets.

    Not an inferred semantic edge: the caller states it. Relations are stored
    as ordinary records under a reserved key namespace so no schema change is
    required.
    """

    from_key: str
    to_key: str
    kind: str
    metadata: dict = field(default_factory=dict)

    RELATION_PREFIX = "relation:"

    @classmethod
    def record_key(cls, from_key: str, to_key: str, kind: str) -> str:
        return f"{cls.RELATION_PREFIX}{kind}:{from_key}->{to_key}"


class AssetAPI:
    """Neutral asset management over an existing AgentDB instance.

    Obtain via ``db.assets``. Every method is synchronous, matching the store.
    """

    def __init__(self, db) -> None:
        self._db = db
        self._store = db._store

    # --- write ---------------------------------------------------------
    def put(
        self,
        key: str,
        value: Any,
        *,
        agent_id: str,
        type: str = "asset",
        origin: Optional[str] = None,
        metadata: Optional[dict] = None,
        expires_at: Optional[datetime] = None,
        session_id: Optional[str] = None,
    ) -> Asset:
        """Store or replace an asset. Returns the stored view.

        Authorization, provenance and versioning are the existing ones: this
        delegates to ``AgentDB.write`` so permission checks, trust assignment
        and the write audit trail behave exactly as they always did.
        """
        metadata = dict(metadata or {})
        record = self._db.write(
            key=key,
            value=value,
            origin=origin or DEFAULT_ORIGIN,
            agent_id=agent_id,
            session_id=session_id,
            expiry_time=expires_at,
            kind=type,
            **{k: v for k, v in metadata.items()
               if k in ("observed_at", "workspace_id", "repository_id",
                        "environment", "task_type", "effective_from",
                        "effective_until")},
        )
        return Asset.from_record(record)

    def delete(self, key: str, *, agent_id: Optional[str] = None) -> bool:
        """Delete an asset by key. Returns whether anything was removed.

        Read authorization is applied first, so a caller who may not see an
        asset may not delete it either.
        """
        if self._db.read(key, agent_id=agent_id) is None:
            return False
        self._store.delete_by_key(key)
        return True

    # --- read ----------------------------------------------------------
    def get(self, key: str, *, agent_id: Optional[str] = None) -> Optional[Asset]:
        """Fetch one asset by key, honouring read authorization."""
        record = self._db.read(key, agent_id=agent_id)
        return Asset.from_record(record) if record is not None else None

    def find(
        self,
        *,
        agent_id: Optional[str] = None,
        type: Optional[str] = None,
        prefix: Optional[str] = None,
        include_archived: bool = False,
        include_expired: bool = True,
        limit: Optional[int] = None,
    ) -> list:
        """Return assets matching the filters, in insertion order.

        **No ranking.** Results are ordered by creation time, oldest first, so a
        caller can apply whatever relevance model it holds. This is the central
        difference from ``AgentDB.retrieve``.
        """
        # ``list_all`` already excludes archived records; unarchiving is not a
        # supported operation, so ``include_archived`` only ever widens to what
        # the store will return.
        records = self._store.list_all()
        assets = []
        for record in records:
            if not include_archived and record.archived:
                continue
            if agent_id is not None and record.agent_id != agent_id:
                continue
            if type is not None and (getattr(record, "kind", "source") or "source") != type:
                continue
            if prefix is not None and not record.key.startswith(prefix):
                continue
            asset = Asset.from_record(record)
            if not include_expired and asset.expired:
                continue
            assets.append(asset)

        assets.sort(key=lambda a: (a.created_at, a.id))
        return assets[:limit] if limit is not None else assets

    # --- relationships -------------------------------------------------
    def relate(
        self,
        from_key: str,
        to_key: str,
        kind: str,
        *,
        agent_id: str,
        metadata: Optional[dict] = None,
    ) -> Relation:
        """Record an explicit association. Nothing is inferred from content."""
        relation = Relation(from_key, to_key, kind, dict(metadata or {}))
        self.put(
            Relation.record_key(from_key, to_key, kind),
            {"from": from_key, "to": to_key, "kind": kind,
             "metadata": dict(metadata or {})},
            agent_id=agent_id,
            type="relation",
        )
        return relation

    def related(
        self,
        key: str,
        *,
        agent_id: Optional[str] = None,
        kind: Optional[str] = None,
    ) -> list:
        """Assets explicitly related to ``key``. Never a semantic expansion."""
        prefix = f"{Relation.RELATION_PREFIX}{kind}:" if kind else Relation.RELATION_PREFIX
        found = []
        for relation in self.find(prefix=prefix, agent_id=agent_id, type="relation"):
            body = relation.value if isinstance(relation.value, dict) else {}
            if body.get("from") != key:
                continue
            target = body.get("to")
            asset = self.get(target, agent_id=agent_id) if target else None
            if asset is not None:
                found.append(asset)
        return found

    # --- lifecycle (explicit only) -------------------------------------
    def expire(self, key: str, *, agent_id: Optional[str] = None) -> bool:
        """Mark an asset archived. An explicit call; nothing sweeps on its own.

        This is the deliberate opposite of a retention strategy: AgentDB does
        not decide when memory is no longer wanted, it only provides the
        operation.
        """
        asset = self.get(key, agent_id=agent_id)
        if asset is None:
            return False
        self._store.archive_record(asset.id)
        return True

    # --- optional ranking ----------------------------------------------
    def rank_by(
        self,
        assets: Sequence[Asset],
        scorer: Callable[[Asset], float],
        *,
        reverse: bool = True,
    ) -> list:
        """Order assets by a caller-supplied score.

        The whole of "optional ranked retrieval": one function, no framework.
        AgentDB has no opinion about what the number means.
        """
        return sorted(assets, key=scorer, reverse=reverse)
