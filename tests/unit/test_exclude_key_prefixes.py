"""Exact key-prefix exclusion from injected context.

`_INJECTION_EXCLUDED_KEY_PATTERNS` is matched with `pat in record.key`, which cannot
express "starts with". A prefix such as `memory/guidance/` would, as a substring,
also drop an unrelated key exactly named that way elsewhere; a shorter pattern such
as `/guidance/` drops ordinary keys like `memory/team/guidance/migration`.

`exclude_key_prefixes` is a separate, exact option. It drops the whole record before
its value is rendered, so no fragment of a multi-line value can reach the prompt.
"""

import pytest

from agentdb import AgentDB
from agentdb.adapters.middleware import AgentDBMiddleware
from agentdb.adapters.capabilities import SERVERLESS_CAPABILITIES


def _db(tmp_path):
    return AgentDB(memory_dir=str(tmp_path / "db"))


def _write(db, key, value, **kw):
    return db.write(
        key=key, value=value, origin=kw.pop("origin", "agent_inferred"),
        agent_id=kw.pop("agent_id", "a"), session_id="s-1", **kw,
    )


def _rendered(middleware, query, session_id="s-1", tmp_path=None):
    messages, _ = middleware.prepare_turn(
        user_query=query, session_id=session_id,
        working_dirs=[str(tmp_path)] if tmp_path else None,
    )
    return "\n".join(m.get("content", "") for m in messages)


# ---------------------------------------------------------------------------
# The option exists and is exact
# ---------------------------------------------------------------------------

def test_no_prefixes_by_default(tmp_path):
    mw = AgentDBMiddleware(db=_db(tmp_path), agent_id="a",
                           capabilities=SERVERLESS_CAPABILITIES)
    assert mw.excluded_key_prefixes() == ()


def test_prefixes_are_recorded(tmp_path):
    mw = AgentDBMiddleware(db=_db(tmp_path), agent_id="a",
                           capabilities=SERVERLESS_CAPABILITIES,
                           exclude_key_prefixes=("memory/guidance/",))
    assert mw.excluded_key_prefixes() == ("memory/guidance/",)


@pytest.mark.parametrize("key,excluded", [
    ("memory/guidance/komper/bug-fix", True),
    ("memory/guidance/a", True),
    ("memory/guidance", False),                  # no trailing slash
    ("memory/guidance-notes/x", False),          # different namespace
    ("memory/team/guidance/migration", False),   # ordinary key
    ("xmemory/guidance/y", False),               # prefix not at the start
    ("memory/notes/guidance/z", False),
])
def test_prefix_matching_is_exact(tmp_path, key, excluded):
    assert AgentDBMiddleware.is_excluded_by_prefix(key, ("memory/guidance/",)) is excluded


# ---------------------------------------------------------------------------
# Effect on rendering
# ---------------------------------------------------------------------------

def test_an_excluded_prefix_never_reaches_the_context(tmp_path):
    db = _db(tmp_path)
    _write(db, "memory/guidance/komper/bug-fix", "Verify the upgrade path.")
    _write(db, "memory/note/komper", "deploy checklist covers index usage")

    mw = AgentDBMiddleware(db=db, agent_id="a",
                           capabilities=SERVERLESS_CAPABILITIES,
                           exclude_key_prefixes=("memory/guidance/",))
    rendered = _rendered(mw, "verify upgrade deploy checklist index", tmp_path=tmp_path)
    assert "Verify the upgrade path" not in rendered

    assert "Verify the upgrade path" not in rendered
    assert "deploy checklist covers index usage" in rendered


def test_an_ordinary_key_containing_the_word_guidance_survives(tmp_path):
    """The reason a substring pattern was not good enough."""
    db = _db(tmp_path)
    _write(db, "memory/team/guidance/migration", "team migration checklist covers index usage")
    _write(db, "memory/guidance/komper/bug-fix", "Verify the upgrade path.")

    mw = AgentDBMiddleware(db=db, agent_id="a",
                           capabilities=SERVERLESS_CAPABILITIES,
                           exclude_key_prefixes=("memory/guidance/",))
    rendered = _rendered(mw, "team migration verify upgrade checklist", tmp_path=tmp_path)

    assert "team migration checklist covers index usage" in rendered
    assert "Verify the upgrade path" not in rendered


def test_a_multiline_value_is_excluded_whole(tmp_path):
    """Dropped before rendering, so bullets inside a value cannot leak."""
    db = _db(tmp_path)
    _write(db, "memory/guidance/komper/bug-fix",
           "Verify the upgrade path.\nSteps:\n- Rollback: revert the migration")
    _write(db, "memory/team/guidance/migration", "team migration checklist")

    mw = AgentDBMiddleware(db=db, agent_id="a",
                           capabilities=SERVERLESS_CAPABILITIES,
                           exclude_key_prefixes=("memory/guidance/",))
    rendered = _rendered(mw, "verify upgrade rollback team migration", tmp_path=tmp_path)

    assert "Rollback: revert the migration" not in rendered
    assert "team migration checklist" in rendered


def test_an_unmatched_record_is_unaffected(tmp_path):
    db = _db(tmp_path)
    _write(db, "memory/note/komper", "deploy checklist covers index usage")

    plain = AgentDBMiddleware(db=db, agent_id="a", capabilities=SERVERLESS_CAPABILITIES)
    filtered = AgentDBMiddleware(db=db, agent_id="a",
                                 capabilities=SERVERLESS_CAPABILITIES,
                                 exclude_key_prefixes=("memory/guidance/",))
    query = "deploy checklist index"
    assert _rendered(plain, query, tmp_path=tmp_path) == _rendered(filtered, query, tmp_path=tmp_path)


def test_the_new_option_is_additive(tmp_path):
    """Both exclusions are consulted; the old list and the new option coexist."""
    db = _db(tmp_path)
    _write(db, "memory/guidance/x", "SENTINEL-MANAGED-GUIDANCE")
    _write(db, "memory/note/x", "ordinary memory about the deploy checklist")

    mw = AgentDBMiddleware(db=db, agent_id="a", capabilities=SERVERLESS_CAPABILITIES,
                           exclude_key_prefixes=("memory/guidance/",))
    # The operational pattern is still in place alongside the new one.
    assert "/directory_tracking/" in mw._INJECTION_EXCLUDED_KEY_PATTERNS
    assert mw.excluded_key_prefixes() == ("memory/guidance/",)

    rendered = _rendered(mw, "sentinel managed guidance deploy checklist", tmp_path=tmp_path)
    assert "SENTINEL-MANAGED-GUIDANCE" not in rendered
    assert "ordinary memory about the deploy checklist" in rendered
