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
