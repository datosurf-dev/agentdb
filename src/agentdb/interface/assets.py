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
        replace: bool = False,
    ) -> Asset:
        """Store or replace an asset. Returns the stored view.

        Authorization, provenance and versioning are the existing ones: this
        delegates to ``AgentDB.write`` so permission checks, trust assignment
        and the write audit trail behave exactly as they always did.

        ``replace=True`` makes the write *atomic replacement* within the identity
        scope ``(key, agent_id)``: any live asset in that scope is archived in
        the same transaction as the insert, so exactly one live asset remains
        and a repeat observation of the same condition cannot accumulate
        duplicates. Conflict detection is skipped on that path (a replacement is
        a supersession, not a disagreement).

        The default is ``False``, so every existing caller keeps the previous
        append behaviour byte for byte.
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
            replace=replace,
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
        """Fetch one asset by key, honouring read authorization.

        A key this caller may not read raises :class:`PermissionDenied`, exactly
        as :meth:`AgentDB.read` does.

        A *relation* carries endpoint keys in both its key and its value, so it
        is subject to one extra check that a plain record is not: it is returned
        only when **both endpoints** are readable. When an endpoint is not, the
        lookup returns ``None`` rather than raising, matching what ``find()``
        and ``related()`` do with the same record — a caller that may not see an
        endpoint should not be able to confirm the relation exists by probing
        its key, and the three methods must agree about what is readable.
        """
        record = self._db.read(key, agent_id=agent_id)
        if record is None:
            return None
        if not self._relation_endpoints_readable(record, agent_id):
            return None
        return Asset.from_record(record)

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

        **Read authorization applies to every returned record.** A caller sees
        only records ``get()`` would let it read; anything else is omitted
        rather than raised, so one unreadable record cannot hide the readable
        ones beside it. Authorization runs *before* ``limit``, so a limit is a
        limit on results the caller is allowed to see — it can never be used to
        pull a denied record into a short page. When a permissions policy is
        configured and no ``agent_id`` is supplied, the caller is unidentified
        and nothing is readable: ``find()`` returns an empty list.

        ``agent_id`` keeps its existing meaning as an *author* filter on top of
        that: passing it returns only records that caller wrote. The two are
        distinct — authorship is not access — and this method does not separate
        them. A caller that may read another author's record can still fetch it
        with ``get()``, but has no way to list it here, because there is no
        separate "caller identity" argument. Widening ``agent_id`` to mean both
        would be an API change; until then, use ``get()`` for a known key.

        This is a *read* operation. It never raises for a denied record; denial
        shows up as omission. Use ``get()`` when a denial should be an error.
        """
        records = self._store.list_all()
        assets = []
        for record in records:
            if not include_archived and record.archived:
                continue
            if type is not None and (getattr(record, "kind", "source") or "source") != type:
                continue
            if prefix is not None and not record.key.startswith(prefix):
                continue
            # Authorization before any caller-visible filtering that follows.
            if not self._readable(record, agent_id):
                continue
            # Relation rows carry endpoint keys in both their key and their
            # body; hide the row unless both endpoints are readable.
            if not self._relation_endpoints_readable(record, agent_id):
                continue
            if agent_id is not None and record.agent_id != agent_id:
                continue
            asset = Asset.from_record(record)
            if not include_expired and asset.expired:
                continue
            assets.append(asset)

        assets.sort(key=lambda a: (a.created_at, a.id))
        return assets[:limit] if limit is not None else assets

    # --- authorization --------------------------------------------------
    def _readable(self, record: MemoryRecord, agent_id: Optional[str]) -> bool:
        """Whether ``agent_id`` may read ``record`` under the configured policy.

        Reuses ``AgentDB``'s own rule — the same one ``get()``, ``read()`` and
        ``select_unique()`` apply — so one API cannot disagree with another
        about who may see what.
        """
        return self._db._can_read_record(record, agent_id)

    def _relation_endpoints_readable(
        self, record: MemoryRecord, agent_id: Optional[str]
    ) -> bool:
        """Hide a relation row when either endpoint is unreadable.

        A relation's key embeds both endpoints (``relation:<kind>:<from>-><to>``)
        and its value repeats them, so returning the row would disclose a key
        the caller may not read even though the row itself sits in a readable
        namespace. Non-relation records are unaffected.
        """
        if (getattr(record, "kind", "source") or "source") != "relation":
            return True
        body = record.value if isinstance(record.value, dict) else {}
        for endpoint in (body.get("from"), body.get("to")):
            if not endpoint:
                continue
            if not self._key_readable(endpoint, agent_id):
                return False
        return True

    def _key_readable(self, key: str, agent_id: Optional[str]) -> bool:
        """Whether ``key`` is readable, without raising for an absent record.

        Uses the **record-level** rule when a record exists, so a derived
        canonical whose sources are unreadable is not readable here even though
        its own key is allowed by the policy. That is the same rule ``get()``
        and ``find()`` apply to a record directly, and the reason a relation
        must not treat such a canonical as an acceptable endpoint. An absent
        record falls back to the key policy, so a relation to a key that has
        never been written is still checked against the policy rather than
        waved through.
        """
        if self._db._permissions is None:
            return True
        if not agent_id:
            return False
        record = self._store.get_by_key(key)
        if record is not None:
            return self._db._can_read_record(record, agent_id)
        return self._db._can_read_key_simple(key, agent_id)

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
        """Assets explicitly related to ``key``. Never a semantic expansion.

        Only readable endpoints are returned. A relation to a record this caller
        may not read is omitted, not raised: one unreadable neighbour must not
        make an otherwise readable asset appear unrelated. The relation row
        itself is subject to the same read authorization as any other record,
        including the endpoint check in ``find()``.
        """
        prefix = f"{Relation.RELATION_PREFIX}{kind}:" if kind else Relation.RELATION_PREFIX
        found = []
        for relation in self.find(prefix=prefix, agent_id=agent_id, type="relation"):
            body = relation.value if isinstance(relation.value, dict) else {}
            if body.get("from") != key:
                continue
            target = body.get("to")
            if not target:
                continue
            # ``find()`` has already confirmed both endpoints are readable, so
            # this cannot raise; the guard documents the invariant.
            asset = self.get(target, agent_id=agent_id) if self._key_readable(target, agent_id) else None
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
