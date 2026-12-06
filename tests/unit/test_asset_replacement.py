"""Atomic asset replacement through the neutral ``db.assets`` API.

Covers SPEC-007 §A3: explicit replacement, transactionality, scope, identity,
provenance, relationships, authorization, restart, and the absence of implicit
conflict detection on the neutral path.

Every test runs against a real SQLite store in ``tmp_path``; nothing is mocked.
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from agentdb import AgentDB


@pytest.fixture
def db(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "database").mkdir()
    (tmp_path / "config" / "memory.yaml").write_text("profile:\n  name: budget_optimized\n")
    (tmp_path / "permissions.yaml").write_text("default_policy: allow\n")
    return AgentDB(memory_dir=str(tmp_path), permissions_path=str(tmp_path / "permissions.yaml"))


def _rows(db):
    path = db.memory_dir / "database" / "agentdb.sqlite"
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("select * from memories")]
    finally:
        conn.close()


def _live(db, key, agent_id="a"):
    return [r for r in _rows(db) if r["key"] == key and r["agent_id"] == agent_id and not r["archived"]]


def _put(db, key="k", value=None, agent_id="a", **kw):
    return db.assets.put(key, value if value is not None else {"v": 1},
                         agent_id=agent_id, replace=True, **kw)


# --- the core contract ---------------------------------------------------

def test_replacement_leaves_exactly_one_live_asset(db):
    _put(db, value={"v": 1})
    _put(db, value={"v": 2})
    _put(db, value={"v": 3})
    live = _live(db, "k")
    assert len(live) == 1
    assert '"v": 3' in live[0]["value"] or "3" in live[0]["value"]


def test_replacement_archives_rather_than_deletes(db):
    _put(db, value={"v": 1})
    _put(db, value={"v": 2})
    rows = [r for r in _rows(db) if r["key"] == "k"]
    assert len(rows) == 2, "the superseded row must be retained"
    assert sum(1 for r in rows if r["archived"]) == 1


def test_no_conflict_row_is_created_on_the_neutral_path(db):
    _put(db, value={"v": 1})
    _put(db, value={"v": 2})
    conn = sqlite3.connect(str(db.memory_dir / "database" / "agentdb.sqlite"))
    try:
        assert conn.execute("select count(*) from conflicts").fetchone()[0] == 0
    finally:
        conn.close()


def test_audit_records_every_write_but_no_conflict_event(db):
    _put(db, value={"v": 1})
    _put(db, value={"v": 2})
    events = [r["event_type"] for r in _rows_of(db, "audit_log")]
    assert events.count("memory_write") == 2
    assert "conflict_detected" not in events


def _rows_of(db, table):
    conn = sqlite3.connect(str(db.memory_dir / "database" / "agentdb.sqlite"))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(f"select * from {table}")]
    finally:
        conn.close()


# --- identity, provenance, relationships --------------------------------

def test_replacement_preserves_prior_identity(db):
    """The superseded row keeps its id, so anything pointing at it still resolves."""
    first = _put(db, value={"v": 1})
    _put(db, value={"v": 2})
    rows = {r["id"]: r for r in _rows(db) if r["key"] == "k"}
    assert first.id in rows
    assert rows[first.id]["archived"] == 1


def test_provenance_survives_replacement(db):
    _put(db, value={"v": 1}, origin="agent_inferred")
    _put(db, value={"v": 2}, origin="agent_inferred")
    live = _live(db, "k")[0]
    assert live["origin"] == "agent_inferred"
    assert live["agent_id"] == "a"


def test_explicit_relationships_survive_replacement(db):
    target = _put(db, key="target", value={"t": 1})
    holder = _put(db, key="holder", value={"h": 1})
    db.assets.relate(holder.key, target.key, "depends_on", agent_id="a")
    before = len(db.assets.find(prefix="relation:"))
    _put(db, key="holder", value={"h": 2})
    assert len(db.assets.find(prefix="relation:")) == before
    assert db.assets.related(holder.key, agent_id="a")


# --- scope isolation -----------------------------------------------------

def test_replacement_is_scoped_to_agent_id(db):
    _put(db, key="k", value={"v": 1}, agent_id="a")
    _put(db, key="k", value={"v": 2}, agent_id="b")
    assert len(_live(db, "k", "a")) == 1
    assert len(_live(db, "k", "b")) == 1
    assert _live(db, "k", "a")[0]["value"] != _live(db, "k", "b")[0]["value"]


def test_replacement_does_not_touch_other_keys(db):
    _put(db, key="k1", value={"v": 1})
    _put(db, key="k2", value={"v": 1})
    _put(db, key="k1", value={"v": 2})
    assert len(_live(db, "k1")) == 1
    assert len(_live(db, "k2")) == 1


# --- authorization -------------------------------------------------------

def test_append_only_store_rows_are_untouched_by_a_scoped_replacement(db):
    """A replacement must only archive within its own identity scope."""
    _put(db, key="k", value={"v": 1}, agent_id="a")
    _put(db, key="k", value={"v": 2}, agent_id="b")
    a_rows = [r for r in _rows(db) if r["key"] == "k" and r["agent_id"] == "a"]
    assert len(a_rows) == 1 and a_rows[0]["archived"] == 0


def test_permission_denied_still_raises_with_replace(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "database").mkdir()
    (tmp_path / "config" / "memory.yaml").write_text("profile:\n  name: budget_optimized\n")
    (tmp_path / "permissions.yaml").write_text(
        "default_policy: deny\nagents:\n  stranger:\n    can_write: []\n"
    )
    db = AgentDB(memory_dir=str(tmp_path), permissions_path=str(tmp_path / "permissions.yaml"))
    with pytest.raises(Exception):
        _put(db, agent_id="stranger")
    assert _live(db, "k", "stranger") == []


# --- rollback ------------------------------------------------------------

def test_failed_insert_rolls_back_the_archive(db, monkeypatch):
    """If the insert fails, the previous live row must NOT stay archived."""
    first = _put(db, value={"v": 1})
    from agentdb.core import store as store_mod

    class Boom(Exception):
        pass

    def explode(self, record):
        raise Boom("insert failed")

    monkeypatch.setattr(store_mod.MemoryStore, "_record_params", explode)
    with pytest.raises(Boom):
        _put(db, value={"v": 2})
    monkeypatch.undo()

    rows = {r["id"]: r for r in _rows(db) if r["key"] == "k"}
    assert rows[first.id]["archived"] == 0, "rollback must restore the live row"
    assert len(_live(db, "k")) == 1


# --- concurrency ---------------------------------------------------------

def test_concurrent_replacements_leave_exactly_one_live(tmp_path):
    """Two writers racing on one key must not leave two live assets."""
    (tmp_path / "config").mkdir()
    (tmp_path / "database").mkdir()
    (tmp_path / "config" / "memory.yaml").write_text("profile:\n  name: budget_optimized\n")
    (tmp_path / "permissions.yaml").write_text("default_policy: allow\n")
    path = tmp_path / "permissions.yaml"
    errors = []

    def writer(n: int):
        try:
            db = AgentDB(memory_dir=str(tmp_path), permissions_path=str(path))
            db.assets.put("race", {"v": n}, agent_id="a", replace=True)
        except Exception as e:  # surfaced below
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"writers raised: {errors}"
    conn = sqlite3.connect(str(tmp_path / "database" / "agentdb.sqlite"))
    try:
        live = conn.execute(
            "select count(*) from memories where key='race' and archived=0"
        ).fetchone()[0]
    finally:
        conn.close()
    assert live == 1, f"expected one live asset after a race, got {live}"


# --- idempotency and restart --------------------------------------------

def test_repeated_identical_write_is_idempotent_for_readers(db):
    for _ in range(3):
        _put(db, value={"v": 1})
    assert len(_live(db, "k")) == 1
    # Caller identity is required: `find()` applies the same endpoint
    # authorization as `get()` (fix/asset-read-authorization).
    assert len([a for a in db.assets.find(prefix="k", agent_id="a")]) == 1


def test_single_live_asset_survives_restart(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "database").mkdir()
    (tmp_path / "config" / "memory.yaml").write_text("profile:\n  name: budget_optimized\n")
    (tmp_path / "permissions.yaml").write_text("default_policy: allow\n")
    perms = str(tmp_path / "permissions.yaml")
    db = AgentDB(memory_dir=str(tmp_path), permissions_path=perms)
    _put(db, value={"v": 1})
    _put(db, value={"v": 2})

    reopened = AgentDB(memory_dir=str(tmp_path), permissions_path=perms)
    assert len(_live(reopened, "k")) == 1
    assert reopened._store.get_by_key("k") is not None
    assert reopened.assets.get("k", agent_id="a") is not None


# --- legacy behaviour is untouched --------------------------------------

def test_default_write_still_appends_and_still_detects_conflicts(db):
    db.write(key="legacy", value={"v": 1}, origin="agent_inferred", agent_id="a")
    db.write(key="legacy", value={"v": 2}, origin="agent_inferred", agent_id="a")
    rows = [r for r in _rows(db) if r["key"] == "legacy"]
    assert len(rows) == 2, "legacy write must still append"
    assert all(not r["archived"] for r in rows)
    conn = sqlite3.connect(str(db.memory_dir / "database" / "agentdb.sqlite"))
    try:
        assert conn.execute("select count(*) from conflicts").fetchone()[0] == 1
    finally:
        conn.close()


def test_default_assets_put_still_appends(db):
    db.assets.put("plain", {"v": 1}, agent_id="a")
    db.assets.put("plain", {"v": 2}, agent_id="a")
    assert len(_live(db, "plain")) == 2


# --- no strategy on the neutral path ------------------------------------

def test_replacement_does_not_change_confidence_or_retrieval_count(db):
    first = _put(db, value={"v": 1})
    _put(db, value={"v": 2})
    live = _live(db, "k")[0]
    assert float(live["confidence"]) == 1.0
    assert int(live["retrieval_count"]) == 0
