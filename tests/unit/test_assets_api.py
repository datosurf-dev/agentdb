"""Neutral asset API: mechanisms only, no mandated strategy.

The point of these tests is to pin what AgentDB is *not* allowed to decide on
this path: no ranking, no scoring, no inference, no automatic decay or
consolidation, no LLM calls.
"""
from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from agentdb import AgentDB, PermissionDenied


@pytest.fixture
def db(tmp_path: Path) -> AgentDB:
    return AgentDB(memory_dir=tmp_path)


def _past() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)


class TestDirectRetrieval:
    def test_put_and_get_round_trip(self, db):
        db.assets.put("k", {"a": 1}, agent_id="demo")
        asset = db.assets.get("k", agent_id="demo")
        assert asset.value == {"a": 1}
        assert asset.agent_id == "demo"

    def test_a_missing_key_is_none_not_an_error(self, db):
        assert db.assets.get("absent", agent_id="demo") is None

    def test_find_returns_insertion_order_not_relevance(self, db):
        for key in ("c", "a", "b"):
            db.assets.put(key, 1, agent_id="demo")
        assert [a.key for a in db.assets.find(agent_id="demo")] == ["c", "a", "b"]

    def test_find_filters_by_type(self, db):
        db.assets.put("n1", 1, agent_id="demo", type="note")
        db.assets.put("s1", 1, agent_id="demo", type="service")
        assert [a.key for a in db.assets.find(agent_id="demo", type="note")] == ["n1"]

    def test_find_filters_by_prefix(self, db):
        db.assets.put("svc.a", 1, agent_id="demo")
        db.assets.put("doc.b", 1, agent_id="demo")
        assert [a.key for a in db.assets.find(agent_id="demo", prefix="svc.")] == ["svc.a"]

    def test_find_scopes_by_agent(self, db):
        db.assets.put("shared", 1, agent_id="alpha")
        db.assets.put("shared", 1, agent_id="beta")
        assert [a.agent_id for a in db.assets.find(agent_id="alpha")] == ["alpha"]

    def test_find_can_exclude_expired_assets(self, db):
        db.assets.put("fresh", 1, agent_id="demo")
        db.assets.put("stale", 1, agent_id="demo", expires_at=_past())
        live = db.assets.find(agent_id="demo", include_expired=False)
        assert [a.key for a in live] == ["fresh"]

    def test_find_does_not_drop_expired_by_default(self, db):
        """Expiry is reported, not enforced: sweeping is a strategy."""
        db.assets.put("stale", 1, agent_id="demo", expires_at=_past())
        assert [a.key for a in db.assets.find(agent_id="demo")] == ["stale"]


class TestNoRankingIsMandated:
    def test_find_does_not_sort_by_any_score(self, db):
        db.assets.put("z", "many matches matches matches", agent_id="demo")
        db.assets.put("a", "one", agent_id="demo")
        # A ranking store would float "z" first. Insertion order must win.
        assert [x.key for x in db.assets.find(agent_id="demo")] == ["z", "a"]

    def test_ranking_is_caller_supplied(self, db):
        db.assets.put("z", "x" * 100, agent_id="demo")
        db.assets.put("a", "x", agent_id="demo")
        ranked = db.assets.rank_by(db.assets.find(agent_id="demo"),
                                   lambda a: len(str(a.value)))
        assert [x.key for x in ranked] == ["z", "a"]

    def test_no_score_field_leaks_onto_the_asset(self, db):
        db.assets.put("k", 1, agent_id="demo")
        asset = db.assets.get("k", agent_id="demo")
        for forbidden in ("score", "composite_score", "relevance", "rank"):
            assert not hasattr(asset, forbidden), forbidden


class TestExplicitRelationships:
    def test_relate_and_traverse(self, db):
        db.assets.put("a", 1, agent_id="demo")
        db.assets.put("b", 1, agent_id="demo")
        db.assets.relate("a", "b", "depends_on", agent_id="demo")
        assert [x.key for x in db.assets.related("a", agent_id="demo")] == ["b"]

    def test_relations_are_directional(self, db):
        db.assets.put("a", 1, agent_id="demo")
        db.assets.put("b", 1, agent_id="demo")
        db.assets.relate("a", "b", "depends_on", agent_id="demo")
        assert db.assets.related("b", agent_id="demo") == []

    def test_relation_kind_filters(self, db):
        db.assets.put("a", 1, agent_id="demo")
        db.assets.put("b", 1, agent_id="demo")
        db.assets.relate("a", "b", "depends_on", agent_id="demo")
        assert db.assets.related("a", agent_id="demo", kind="sibling") == []

    def test_no_semantic_expansion(self, db):
        """A shared word is not a relationship."""
        db.assets.put("a", "deploy the service", agent_id="demo")
        db.assets.put("b", "deploy the service", agent_id="demo")
        assert db.assets.related("a", agent_id="demo") == []


class TestExplicitLifecycle:
    def test_expire_archives(self, db):
        db.assets.put("k", 1, agent_id="demo")
        assert db.assets.expire("k", agent_id="demo") is True
        assert [a.key for a in db.assets.find(agent_id="demo")] == []

    def test_expiry_is_not_automatic(self, db):
        """A past expiry_time marks the asset; nothing sweeps it."""
        db.assets.put("k", 1, agent_id="demo", expires_at=_past())
        assert db.assets.get("k", agent_id="demo").expired is True
        assert [a.key for a in db.assets.find(agent_id="demo")] == ["k"]

    def test_delete_removes(self, db):
        db.assets.put("k", 1, agent_id="demo")
        assert db.assets.delete("k", agent_id="demo") is True
        assert db.assets.get("k", agent_id="demo") is None

    def test_delete_of_absent_key_is_false(self, db):
        assert db.assets.delete("nope", agent_id="demo") is False

    def test_no_reinforcement_or_decay_on_read(self, db):
        """Reading must not mutate confidence, counters or timestamps."""
        db.assets.put("k", 1, agent_id="demo")
        before = db._store.get_by_key("k")
        db.assets.get("k", agent_id="demo")
        after = db._store.get_by_key("k")
        assert before.retrieval_count == after.retrieval_count
        assert before.confidence == after.confidence
        assert before.last_retrieved == after.last_retrieved


class TestProvenanceIsRecordedNotJudged:
    def test_origin_is_stored(self, db):
        db.assets.put("k", 1, agent_id="demo", origin="human_approved")
        assert db.assets.get("k", agent_id="demo").origin == "human_approved"

    def test_metadata_survives(self, db):
        db.assets.put("k", 1, agent_id="demo",
                      metadata={"workspace_id": "ws1", "repository_id": "r1"})
        asset = db.assets.get("k", agent_id="demo")
        assert asset.metadata["workspace_id"] == "ws1"
        assert asset.metadata["repository_id"] == "r1"

    def test_no_trust_score_is_exposed(self, db):
        db.assets.put("k", 1, agent_id="demo")
        asset = db.assets.get("k", agent_id="demo")
        assert not hasattr(asset, "trust_level")
        assert not hasattr(asset, "confidence")


class TestGovernanceIsPreserved:
    def test_write_permission_is_enforced(self, tmp_path):
        policy = tmp_path / "permissions.yaml"
        policy.write_text(
            "default_policy: deny\n"
            "agents:\n"
            "  locked:\n"
            "    can_read: ['*']\n"
            "    can_write: ['public/*']\n"
        )
        db = AgentDB(memory_dir=tmp_path, permissions_path=policy)
        with pytest.raises(PermissionDenied):
            db.assets.put("secret/key", 1, agent_id="locked")

    def test_read_permission_is_enforced(self, tmp_path):
        policy = tmp_path / "permissions.yaml"
        policy.write_text(
            "default_policy: deny\n"
            "agents:\n"
            "  locked:\n"
            "    can_read: ['public/*']\n"
            "  admin:\n"
            "    can_read: ['*']\n"
            "    can_write: ['*']\n"
        )
        db = AgentDB(memory_dir=tmp_path, permissions_path=policy)
        db.assets.put("secret/key", 1, agent_id="admin")
        with pytest.raises(PermissionDenied):
            db.assets.get("secret/key", agent_id="locked")


class TestReadAuthorizationOnBulkReads:
    """Authorization applies to every record a bulk read returns.

    Regression: ``find()`` filtered by author only, so an agent could write a
    record it was forbidden to read and then read it back through ``find()``
    while ``get()`` denied the same key. Authorization now runs before records
    are returned or a limit is applied.
    """

    # An agent that may WRITE memory/provider/ but only READ memory/working/.
    # Writes are permitted so the forbidden record can exist at all.
    POLICY = (
        "default_policy: deny\n"
        "agents:\n"
        "  reader:\n"
        "    can_write: ['memory/working/', 'memory/provider/', 'relation:*']\n"
        "    can_read: ['memory/working/']\n"
        "  writer:\n"
        "    can_write: ['memory/working/']\n"
        "    can_read: ['memory/working/']\n"
    )

    @pytest.fixture
    def db(self, tmp_path: Path) -> AgentDB:
        policy = tmp_path / "permissions.yaml"
        policy.write_text(self.POLICY)
        return AgentDB(memory_dir=tmp_path, permissions_path=policy)

    def _seed(self, db: AgentDB) -> None:
        db.assets.put("memory/provider/secret", {"api": "internal"}, agent_id="reader")
        db.assets.put("memory/working/task", "visible", agent_id="reader")

    def test_get_denies_the_unwritable_record(self, db):
        """The baseline the gap was measured against: get() denies."""
        self._seed(db)
        with pytest.raises(PermissionDenied):
            db.assets.get("memory/provider/secret", agent_id="reader")

    def test_find_does_not_return_a_denied_record(self, db):
        """Regression: find() returned the record get() refused."""
        self._seed(db)
        keys = [a.key for a in db.assets.find(agent_id="reader")]
        assert "memory/provider/secret" not in keys
        assert "memory/working/task" in keys

    def test_find_returns_readable_records_only(self, db):
        """Readable records still appear — the fix hides, it does not empty."""
        self._seed(db)
        found = db.assets.find(agent_id="reader")
        assert [a.key for a in found] == ["memory/working/task"]
        assert found[0].value == "visible"

    @pytest.mark.parametrize("limit", [1, 2, 5, 100])
    def test_limit_counts_only_readable_records(self, db, limit):
        """A limit is applied after authorization, never before."""
        self._seed(db)
        keys = [a.key for a in db.assets.find(agent_id="reader", limit=limit)]
        assert "memory/provider/secret" not in keys
        assert keys == ["memory/working/task"][:limit]

    def test_limit_of_one_never_pulls_in_a_denied_record(self, db):
        """The denied record sorts first, so a naive limit would return it."""
        db.assets.put("memory/provider/a_first", "denied", agent_id="reader")
        db.assets.put("memory/working/b_later", "visible", agent_id="reader")
        keys = [a.key for a in db.assets.find(agent_id="reader", limit=1)]
        assert keys == ["memory/working/b_later"]

    def test_find_without_identity_under_a_policy_returns_nothing(self, db):
        """A configured policy with no caller identity is unreadable, not open."""
        self._seed(db)
        assert db.assets.find() == []

    def test_find_without_identity_does_not_raise(self, db):
        """An unauthenticated bulk read abstains; it does not error out."""
        self._seed(db)
        assert db.assets.find(limit=10) == []

    def test_trusted_mode_still_returns_everything(self, tmp_path):
        """With no policy configured, behaviour is unchanged."""
        db = AgentDB(memory_dir=tmp_path)
        db.assets.put("memory/anything/a", 1, agent_id="bot_a")
        db.assets.put("memory/anything/b", 2, agent_id="bot_b")
        assert len(db.assets.find()) == 2

    def test_agent_id_is_an_author_filter_not_an_access_switch(self, db):
        """Documented limitation: find() cannot list another author's records.

        ``agent_id`` is both the caller identity (authorization) and the author
        filter, so a permitted caller sees nothing written by someone else. The
        readable record is still reachable by key through ``get()``.
        """
        # ``writer`` may read this namespace but cannot list ``reader``'s record,
        # because find() filters by author as well as authorizing.
        db.assets.put("memory/working/task", "visible", agent_id="reader")
        assert db.assets.find(agent_id="writer") == []
        # The record is still readable by key, so this is a listing limit only.
        assert db.assets.get("memory/working/task", agent_id="writer").key == "memory/working/task"

    def test_prefix_filter_cannot_be_used_to_probe_denied_keys(self, db):
        """filtering by prefix does not bypass authorization."""
        self._seed(db)
        assert db.assets.find(agent_id="reader", prefix="memory/provider/") == []

class TestRelationshipEndpointAuthorizationIsUniform:
    """``get``, ``find`` and ``related`` apply the same endpoint rule.

    Regression: ``find()`` checked relation endpoints but ``get()`` did not, so
    a relation to an unreadable asset was hidden from a listing and returned by
    a direct lookup. This class also pins the rule to the *record-level* read
    check, so a derived canonical whose sources are unreadable is not an
    acceptable endpoint even though its own key is readable.
    """

    # ``reader`` may read the relation namespace and memory/working/, but not
    # memory/provider/. Reads of the relation namespace are granted so the
    # endpoint check — not the key policy — is what must hide the relation.
    POLICY = (
        "default_policy: deny\n"
        "agents:\n"
        "  reader:\n"
        "    can_write: ['memory/working/', 'memory/provider/',\n"
        "                 'memory/canonical/', 'relation:*']\n"
        "    can_read: ['memory/working/', 'memory/canonical/', 'relation:*']\n"
    )

    @pytest.fixture
    def db(self, tmp_path: Path) -> AgentDB:
        policy = tmp_path / "permissions.yaml"
        policy.write_text(self.POLICY)
        return AgentDB(memory_dir=tmp_path, permissions_path=policy)

    @staticmethod
    def _relation_key(from_key: str, to_key: str, kind: str = "references") -> str:
        return f"relation:{kind}:{from_key}->{to_key}"

    def _seed_hidden_endpoint(self, db: AgentDB) -> str:
        db.assets.put("memory/working/task", "visible", agent_id="reader")
        db.assets.put("memory/provider/hidden", {"ep": "internal"}, agent_id="reader")
        db.assets.relate(
            "memory/working/task", "memory/provider/hidden", "references",
            agent_id="reader",
        )
        return self._relation_key("memory/working/task", "memory/provider/hidden")

    # --- direct lookup: denial follows the get() contract -----------------

    def test_get_hides_a_relation_to_an_unreadable_endpoint(self, db):
        """Regression: get() returned the relation find() refused to list."""
        rel_key = self._seed_hidden_endpoint(db)
        assert db.assets.get(rel_key, agent_id="reader") is None

    def test_get_denies_rather_than_disclosing_the_endpoint_key(self, db):
        """The denial must not reveal which endpoint was unreadable."""
        rel_key = self._seed_hidden_endpoint(db)
        asset = db.assets.get(rel_key, agent_id="reader")
        assert asset is None

    def test_get_of_a_denied_relation_mirrors_a_denied_key(self, db):
        """The two denial shapes, stated explicitly.

        A plain denied key keeps the existing ``get()`` contract and raises. A
        relation whose *endpoint* is denied returns ``None``, because the
        relation record itself is readable and only its contents are not — and
        ``find()``/``related()`` omit the same record. Neither shape discloses
        the endpoint.
        """
        rel_key = self._seed_hidden_endpoint(db)
        with pytest.raises(PermissionDenied):
            db.assets.get("memory/provider/hidden", agent_id="reader")
        assert db.assets.get(rel_key, agent_id="reader") is None

    def test_get_still_returns_a_fully_readable_relation(self, db):
        db.assets.put("memory/working/alpha", "a", agent_id="reader")
        db.assets.put("memory/working/beta", "b", agent_id="reader")
        db.assets.relate("memory/working/alpha", "memory/working/beta", "references",
                         agent_id="reader")
        rel_key = self._relation_key("memory/working/alpha", "memory/working/beta")
        asset = db.assets.get(rel_key, agent_id="reader")
        assert asset is not None and asset.key == rel_key

    def test_get_of_a_plain_unreadable_key_still_raises(self, db):
        """Non-relation denials keep raising, as before."""
        db.assets.put("memory/provider/hidden", "x", agent_id="reader")
        with pytest.raises(PermissionDenied):
            db.assets.get("memory/provider/hidden", agent_id="reader")

    # --- list / traversal: omit and keep readable neighbours ---------------

    def test_find_omits_the_denied_relation_and_keeps_readable_neighbours(self, db):
        self._seed_hidden_endpoint(db)
        db.assets.put("memory/working/alpha", "a", agent_id="reader")
        db.assets.put("memory/working/beta", "b", agent_id="reader")
        db.assets.relate("memory/working/alpha", "memory/working/beta", "references",
                         agent_id="reader")
        keys = [a.key for a in db.assets.find(agent_id="reader")]
        denied = self._relation_key("memory/working/task", "memory/provider/hidden")
        readable = self._relation_key("memory/working/alpha", "memory/working/beta")
        assert denied not in keys
        assert readable in keys

    def test_related_omits_the_denied_endpoint_and_keeps_readable_ones(self, db):
        db.assets.put("memory/working/task", "visible", agent_id="reader")
        db.assets.put("memory/provider/hidden", {"ep": "internal"}, agent_id="reader")
        db.assets.put("memory/working/beta", "b", agent_id="reader")
        db.assets.relate("memory/working/task", "memory/provider/hidden", "references",
                         agent_id="reader")
        db.assets.relate("memory/working/task", "memory/working/beta", "references",
                         agent_id="reader")
        related = db.assets.related("memory/working/task", agent_id="reader")
        assert [a.key for a in related] == ["memory/working/beta"]

    # --- the endpoint rule is the record-level rule, not the key rule -----

    def _seed_canonical_with_unreadable_source(self, db: AgentDB) -> str:
        """A readable-key canonical derived from an unreadable source."""
        source = db.assets.put("memory/provider/source", "secret", agent_id="reader")
        canonical = db.assets.put("memory/canonical/c1", "derived", agent_id="reader")
        record = db._store.get_by_id(canonical.id)
        record.kind = "derived_canonical"
        record.source_record_ids = [source.id]
        return canonical.key

    def test_a_canonical_with_unreadable_sources_is_not_a_valid_endpoint(self, db):
        """Lineage matters: its key is readable, its sources are not."""
        canonical_key = self._seed_canonical_with_unreadable_source(db)
        assert db._can_read_record(db._store.get_by_key(canonical_key), "reader") is False
        # The canonical itself is hidden from a listing...
        assert canonical_key not in [a.key for a in db.assets.find(agent_id="reader")]
        # ...so a relation *to* it must be hidden too.
        db.assets.put("memory/working/task", "visible", agent_id="reader")
        db.assets.relate("memory/working/task", canonical_key, "references",
                         agent_id="reader")
        rel_key = self._relation_key("memory/working/task", canonical_key)
        assert rel_key not in [a.key for a in db.assets.find(agent_id="reader")]
        assert db.assets.get(rel_key, agent_id="reader") is None
        assert db.assets.related("memory/working/task", agent_id="reader") == []


class TestRelationshipReadAuthorization:
    """Relations must not disclose an endpoint the caller cannot read."""

    # The caller may read the relation namespace itself; the endpoint check
    # is therefore what hides a relation to an unreadable asset.
    POLICY = (
        "default_policy: deny\n"
        "agents:\n"
        "  reader:\n"
        "    can_write: ['memory/working/', 'memory/provider/', 'relation:*']\n"
        "    can_read: ['memory/working/', 'relation:*']\n"
    )

    @pytest.fixture
    def db(self, tmp_path: Path) -> AgentDB:
        policy = tmp_path / "permissions.yaml"
        policy.write_text(self.POLICY)
        return AgentDB(memory_dir=tmp_path, permissions_path=policy)

    def _seed(self, db: AgentDB) -> None:
        db.assets.put("memory/working/task", "visible", agent_id="reader")
        db.assets.put("memory/provider/hidden", {"ep": "internal"}, agent_id="reader")
        db.assets.relate(
            "memory/working/task", "memory/provider/hidden", "references",
            agent_id="reader",
        )

    def test_related_omits_an_unreadable_endpoint(self, db):
        """Regression: one denied neighbour raised and broke the whole listing."""
        self._seed(db)
        assert db.assets.related("memory/working/task", agent_id="reader") == []

    def test_related_does_not_raise_on_a_denied_endpoint(self, db):
        """A denied neighbour is omitted, not raised."""
        self._seed(db)
        db.assets.related("memory/working/task", agent_id="reader")  # must not raise

    def test_relation_rows_hide_unreadable_endpoint_keys(self, db):
        """The relation row embeds the endpoint key in its key and value."""
        self._seed(db)
        for asset in db.assets.find(agent_id="reader", type="relation"):
            assert "memory/provider/hidden" not in asset.key
            assert "memory/provider/hidden" not in str(asset.value)

    def test_related_returns_readable_endpoints(self, db):
        """A relation between two readable assets still resolves."""
        db.assets.put("memory/working/alpha", "a", agent_id="reader")
        db.assets.put("memory/working/beta", "b", agent_id="reader")
        db.assets.relate("memory/working/alpha", "memory/working/beta", "references",
                         agent_id="reader")
        related = db.assets.related("memory/working/alpha", agent_id="reader")
        assert [a.key for a in related] == ["memory/working/beta"]

class TestSelectUniqueForGuidance:
    """``select_unique()`` stays the guidance lookup; ambiguity is not resolved."""

    POLICY = (
        "default_policy: deny\n"
        "agents:\n"
        "  reader:\n"
        "    can_write: ['memory/working/', 'memory/provider/']\n"
        "    can_read: ['memory/working/']\n"
    )

    @pytest.fixture
    def db(self, tmp_path: Path) -> AgentDB:
        policy = tmp_path / "permissions.yaml"
        policy.write_text(self.POLICY)
        return AgentDB(memory_dir=tmp_path, permissions_path=policy)

    def test_one_live_record_is_selected(self, db):
        db.assets.put("memory/working/guidance", "do the thing", agent_id="reader")
        record = db.select_unique("memory/working/guidance", agent_id="reader")
        assert record is not None and record.value == "do the thing"

    def test_two_live_records_select_nothing(self, db):
        """A key with multiple live records must yield no selected guidance."""
        db.assets.put("memory/working/guidance", "first", agent_id="reader")
        db.assets.put("memory/working/guidance", "second", agent_id="reader")
        assert db.select_unique("memory/working/guidance", agent_id="reader") is None

    def test_a_denied_record_selects_nothing(self, db):
        db.assets.put("memory/provider/guidance", "secret", agent_id="reader")
        assert db.select_unique("memory/provider/guidance", agent_id="reader") is None

    def test_select_unique_is_unaffected_by_the_find_fix(self, db):
        """The bulk-read fix must not change the guidance lookup's contract."""
        for i in range(3):
            db.assets.put("memory/working/g", f"v{i}", agent_id="reader")
        assert db.select_unique("memory/working/g", agent_id="reader") is None
        # find() can still show the readable siblings, which is how a caller
        # inspects why selection abstained.
        assert len(db.assets.find(agent_id="reader", prefix="memory/working/g")) == 3


class TestLegacyBehaviourUnchanged:
    def test_retrieve_still_ranks(self, db):
        """The rich API keeps its composite scoring; only the new path is neutral."""
        db.write("k1", {"text": "deploy service"}, origin="agent_inferred",
                 agent_id="demo")
        result = db.retrieve("deploy", agent_id="demo")
        assert result is not None

    def test_assets_api_is_additive(self, db):
        assert hasattr(db, "assets")
        assert hasattr(db, "retrieve")
        assert hasattr(db, "write")
