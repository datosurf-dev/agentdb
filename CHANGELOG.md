# Changelog

All notable changes to AgentDB are documented here. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/); versions follow the pre-1.0
policy in `RELEASING.md`.

## [0.11.0] — 2026-12-06

### Added
- **Atomic asset replacement — `db.assets.put(..., replace=True)`.**

  A neutral-path caller that re-observes the same condition could not replace its
  previous asset: `write()` appends, so a repeat write left two live rows under one
  key *and* created a `temporal` conflict row. The caller had to compensate from
  outside, which no other consumer can do correctly.

  `replace=True` archives any live record in the identity scope `(key, agent_id)`
  in the **same `BEGIN IMMEDIATE` transaction** as the insert, so exactly one live
  asset remains and a crash cannot leave the old row archived without its
  replacement. The superseded row is archived, never deleted, so its id — and
  therefore `source_record_ids`, `conflict_id` and explicit relations pointing at
  it — stays resolvable.

  **Conflict detection is skipped on this path.** A replacement is a deliberate
  supersession, not an unnoticed disagreement; interpreting it would be the
  caller's strategy, not the store's. Nothing else changes: authorization,
  provenance/trust derivation and the `memory_write` audit row are unchanged.

  `replace=False` is the default and is byte-identical to previous behaviour,
  including conflict detection, so no existing caller is affected.

  Implementation note (measured): `INSERT OR REPLACE` was evaluated and rejected.
  `memories.id` is the PRIMARY KEY and there is **no unique constraint on `key`**,
  so `INSERT OR REPLACE` replaces *by id*: with a fresh id it inserts another
  duplicate and dedupes nothing; with a reused id it silently overwrites the prior
  row and destroys the identity other records reference. The chosen path is an
  explicit `UPDATE ... WHERE key = ? AND agent_id = ? AND archived = 0` followed by
  `INSERT`, mirroring the existing `write_canonical_atomic` shape.

  Measured overhead: p50 1.059 ms vs 1.003 ms for an append (~0.6%); p95 1.273 ms
  vs 1.279 ms. Under an 8-thread simultaneous race: 1 live row, 8 retained, 0 errors.
### Fixed
- **`db.assets.find()` applied no read authorization.** It enumerated the whole
  store and filtered by author (`agent_id`), never consulting the permission
  router. Under a deny-by-default policy an agent could write a record it was
  forbidden to read and then read it back through `find()`, while `get()`
  denied the same key — and with no `agent_id` supplied it returned denied
  records to an unidentified caller.

  `find()` now authorizes each record with the same rule `get()`, `read()` and
  `select_unique()` already use, *before* any record is returned or `limit` is
  applied. A denied record is omitted rather than raised, so one unreadable
  record cannot hide the readable ones beside it, and a `limit` counts only
  results the caller may see. With a policy configured and no caller identity,
  `find()` returns an empty list.

- **`db.assets.related()` raised on an unreadable neighbour.** One endpoint the
  caller could not read raised `PermissionDenied` out of the whole call, so a
  readable asset appeared to have no relations at all. Unreadable endpoints are
  now omitted.

- **Relation rows disclosed unreadable endpoint keys.** A relation's key embeds
  both endpoints (`relation:<kind>:<from>-><to>`) and its value repeats them, so
  a row could expose a key the caller may not read even though the row sits in a
  readable namespace. A relation row is now returned only when both endpoints
  are readable.

- **`get()`, `find()` and `related()` now apply one endpoint rule.** `find()`
  checked relation endpoints but `get()` did not, so a relation to an unreadable
  asset was hidden from a listing and returned by a direct lookup of the same
  key. `get()` now applies the same check.

  The check also uses the **record-level** read rule for an existing endpoint,
  not just the key policy. A derived canonical whose own key is readable but
  whose sources are not is unreadable by that rule, so a relation *to* it is
  hidden as well — previously only the key was consulted and the relation leaked
  the existence and key of a record the caller could not read.

  The denial shapes are distinct and deliberate: a key the caller may not read
  raises `PermissionDenied` from `get()`, as before; a readable relation record
  with an unreadable endpoint returns `None`, matching the omission `find()` and
  `related()` apply to the same record.

### Notes
- `select_unique()` is unchanged and remains the guidance lookup: a key with
  multiple live records still selects nothing, and a denied record is not
  selected.
- `find()`'s `agent_id` is both the caller identity and the author filter, so a
  permitted caller cannot *list* another author's records, though it can still
  `get()` them by key. This is documented on the method; separating the two
  would be an API change.

  Retention is consumer-defined: superseded rows are archived, never decayed,
  deduplicated, consolidated or deleted by the library.

### Fixed
- **MCP server imports under `mcp` 2.x.** `mcp.server.fastmcp.FastMCP` was renamed
  to `mcp.server.mcpserver.MCPServer`. The import now falls back to the new name,
  so the optional `mcp` extra works on both majors without pinning either. All 12
  MCP tests pass on `mcp` 2.3.0 and the module still imports on 1.30.0.

## [0.10.0] — 2026-11-27

### Added
- **`AgentDBMiddleware(exclude_key_prefixes=[...])`** — exact key-prefix exclusion
  from injected context.

  `_INJECTION_EXCLUDED_KEY_PATTERNS` is matched as a *substring*, which cannot
  express "starts with". A caller that owns a key namespace could not exclude it
  precisely: `memory/guidance/` as a substring also matches a key that merely
  contains that text, and a shorter pattern such as `/guidance/` drops ordinary keys
  like `memory/team/guidance/migration`.

  The new option matches with `key.startswith(prefix)` and drops the whole record
  before its value is rendered, so no fragment of a multi-line value can leak. The
  existing substring list is unchanged and still applies.

  `middleware.excluded_key_prefixes()` reports the configured prefixes;
  `AgentDBMiddleware.is_excluded_by_prefix(key, prefixes)` is the matching rule.

## [0.9.0] — 2026-11-27

### Added
- **`AgentDB.select_unique(key, agent_id=...)`** — returns the single live,
  readable record for a key, or `None`.

  A repeat `write()` on an existing key stores a sibling and leaves the original
  live, so one key can have several live records and `read()` returns whichever it
  encounters first, with no indication a choice was made. A caller that treats a
  key as a configured pointer — "the guidance record for this repository" — cannot
  rely on that.

  Uniqueness and the returned record come from **one** database read, so a
  concurrent write cannot land between "how many?" and "which one?", and a
  sibling write or withdrawal committed by another connection is observed on the
  next lookup. In isolation mode the record must also be readable by the caller;
  a denied read yields `None`, never an unauthorized result.

  `read()` and `write()` behaviour is unchanged.

### Documentation
- Maintainer-managed guidance: one governed record, selected by a
  maintainer-configured key, with repository, task and caller resolved by the host
  and the read authorized by AgentDB. Publishing lifecycle, automatic synthesis,
  embeddings and query discovery remain deferred (`README.md`,
  `docs/context/mechanisms.md`, `docs/integrations/model-and-runtime-wiring.md`).


### Added
- **Records are written with a `repository_id`.** `write()` accepted the field
  from the start, but nothing ever passed it, so every record was stored
  unscoped. `retrieve(scope={"repository_id": ...})` excludes a record only on an
  *explicit* mismatch — a missing identity is "unknown", not a mismatch — so an
  unscoped record was an immortal candidate: it could never be filtered out,
  whatever the session was working on, and a host had no way to stop one
  session's memory reaching another.
  `AgentDBMiddleware` now derives it from the session's working dirs at every
  write path (`finalize_turn`, the session-summary line, `end_session`) through
  one helper, so no path can be missed. `write_compaction_summary()` accepts it
  too, so summaries are scoped the same way. An absent identity stays absent — it
  is never invented as a placeholder, because that would turn "unknown" into a
  false claim about the session.

## [0.8.0] — 2026-11-25

**Breaking:** `AgentDB.checkpoint()` was removed. Hosts calling it directly must
delete the call; hosts that called it immediately before
`write_compaction_summary()` lose nothing. Removing a public method is a
MINOR bump under this project's pre-1.0 policy.

### Removed
- **`AgentDB.checkpoint()`.** It wrote `memory/compaction/checkpoint/<session_id>`
  whose entire value was `{"session_id": ..., "type": "checkpoint"}`. Nothing in
  the package ever read it — the only references were the writer itself and a
  string in the session-summary line naming a key that was never queried. Its one
  observable effect was reaching the model: `_build_memory_context()` renders
  every eligible record, and the exclude list only covered
  `/directory_tracking/`, so a content-free tombstone appeared as a line of
  injection noise on sessions that had compacted. The compaction **summary**,
  written at the same moment, carries the actual handover content and remains.

### Fixed
- **`end_session(working_dirs=...)` was silently dropped.** `write_session_summary`
  read only the dirs remembered by `prepare_turn`, so a caller passing explicit
  workspace dirs got `[]` in the session-summary line. It now accepts and
  resolves them, which is what the removed checkpoint record used to carry.

## [0.7.0] — 2026-11-21

Consolidation/distillation quality, workspace scoping, and a simpler permission
model. Backward compatible by default except where noted (directory tracking is
now opt-in).

### Fixed — consolidation auto-trigger
- `AgentDBMiddleware.prepare_turn` and the Hermes adapter now include `agent_id`
  in the `conversation_started` dispatch. Previously only `session_id` was
  passed, so `_handle_conversation_started_metadata` saw `agent_id=None`, skipped
  `_increment_session_count`, and the per-agent session counter in
  `consolidation_state` never advanced — automatic consolidation could never
  fire. Per-agent scoping is unchanged (the counter still keys on `agent_id`).

> **Integrators patching around this bug:** `_increment_session_count` is a blind
> `+1` with no idempotency guard. If you manually incremented the session counter
> to compensate, remove that workaround (and version-gate it if you must support
> both) or the counter will advance twice per session once you upgrade.

### Added — consolidation synthesis helper
- `agentdb.providers.consolidation.build_llm_fn(model, *, base_url, api_key,
  max_tokens, temperature, timeout)` builds the `llm_fn(prompt)->str` callable
  `consolidate()` expects, so integrators supply only a model + connection params.
  Requires the new `[llm]` extra (`openai`).

### Fixed — workspace (`working_dirs`) population
- `AgentDB.checkpoint()` and `write_compaction_summary()` now accept a
  `working_dirs` argument and forward it to the record (previously always empty),
  so compaction checkpoints/summaries carry the session's workspace scope.
- `AgentDBMiddleware.finalize_turn` / `finalize_turn_async` / `end_session`
  accept an explicit `working_dirs`; a new `_resolve_working_dirs()` prefers the
  explicit list (and remembers it for the session) and falls back to the dirs
  captured by `prepare_turn`. `end_session` forwards dirs to the checkpoint.
  This restores the workspace linkage that retrieval ranking (`weight_workspace`)
  and consolidation scoping depend on.

### Changed — lazy workspace directory creation
- `AgentDB.__init__` now creates only `config/` and `database/` eagerly; the
  optional `conversations/`, `embeddings/`, `reconciliation/`, `logs/` dirs are
  created on first use by their writers. Opt back into eager creation with
  `workspace.eager_dirs: true` (memory.yaml) or `AGENTDB_WORKSPACE_EAGER_DIRS=true`.
  Reduces empty-dir clutter in every integrator's memory dir; existing
  workspaces are unaffected.

### Added — configurable consolidation thresholds
- New `profile.consolidation` section in `memory.yaml`: `enabled` (default true),
  `min_sessions` (10), `days` (7), `min_cluster_size` (2), `since_hours` (24).
  Previously these were hardcoded defaults; defaults are unchanged, so behavior
  is identical unless overridden. `enabled: false` disables auto-consolidation.

### Changed — directory tracking is now opt-in (default OFF)
- Per-turn `directory_tracking` snapshot capture (write-only, never read by
  retrieval/ranking/consolidation) now requires `capture.track_directories: true`
  in `memory.yaml`. The default is OFF, so integrators no longer accumulate
  snapshot rows or the semantic conflicts they caused. Explicit
  `directory_snapshots` passed to `finalize_turn` are still honoured.

### Changed — distillation produces scoped know-how (structured synthesis)
- With `llm_fn`, consolidation now prompts for a structured JSON object
  (`know_how`, `workspace_id`, `repository_id`, `task_type`, `environment`,
  `confidence`) so canonicals are reusable, workspace-scoped know-how rather than
  a session narrative. The canonical carries those metadata fields for scoped
  retrieval (falling back to the top source's scope when omitted); plain-text
  answers still work. Distilled canonicals are returned in place of their
  archived raw sources by default.

### Changed — all bots registered by default (`default_agent_scope`)
- New top-level `default_agent_scope:` in `permissions.yaml`: any `agent_id` not
  listed under `agents:` is granted that scope, so a new bot identity works
  without a manual per-bot entry. Disable a specific bot with
  `agents: <id>: { disabled: true }`. Omit `default_agent_scope` to keep strict
  deny-by-default. Backward compatible — existing strict configs are unchanged.

## [0.6.0] — 2026-11-21

Contextual correctness and final hardening: trustworthy, relevant, efficiently
distilled context across tasks/workspaces, with verifiable authority boundaries,
safe consolidation, and concurrent consistency. All schema changes are additive
and idempotent; legacy records remain readable.

### Added — context applicability & identity
- Optional `scope=` on `retrieve()`/`retrieve_by_entities()`: `workspace_id`,
  `repository_id`, `environment`, `task_type`, `as_of`. Explicit identity/scope
  mismatch is inapplicable; missing scope is unknown (not a match); exact scope
  is a deterministic tie-break that does **not** change ranking weights.
- Host-supplied `workspace_id` / `repository_id` (independent, never credentials)
  plus `write()` kwargs `environment`, `task_type`, `observed_at`,
  `effective_from`, `effective_until`. Legacy `working_dirs` retained; basename is
  only a soft hint that never overrides explicit identity.
- Explicit temporal applicability: `scope={"as_of": t}` excludes records outside
  their `effective_from`/`effective_until`/`expiry_time` window. `created_at` is
  never substituted for `effective_from`.
- `render_context(result)`: concise canonical rendering with optional Scope/
  Evidence qualifiers and an explicit "Unresolved disagreement" block for
  material conflicts.

### Added — consolidation hardening (OD-1 / Workstream C)
- Only **equivalent** or **compatible-complementary** values merge. Negation
  ("required" vs "not required"), mutually-exclusive values (PostgreSQL 15 vs
  16), and explicit scope conflicts never merge; unknown compatibility → no merge.
- `validate_canonicals(agent_id)`: non-destructive maintenance reporting invalid
  canonicals (source revised/missing, no lineage, now-incompatible source set).
  Invalid canonicals are excluded from retrieval; sources remain reachable.

### Fixed — concurrent consolidation (OD-6)
- `consolidate()` is now transactional and idempotent: a stable canonical
  fingerprint + a single `BEGIN IMMEDIATE` transaction + partial unique index
  prevent duplicate active canonicals under concurrency. A failure rolls back, so
  sources are never archived without a valid replacement canonical. The former
  OD-6 expected-failure test now passes.

### Fixed — retrieval determinism
- `MultiSignalRanker` breaks equal-score ties by record `id` (was candidate-
  arrival order). Ranking weights unchanged — secondary sort key only.

### Changed — verified human authority (OD-2 / Workstream B) — SECURITY
- A bare `origin="human_approved"` is now **asserted**, not verified, authority.
  **Verified** authority requires a host-configured `authority_verifier` and an
  affirmative decision via `approve_authority()`; it is bound to a versioned
  content/scope fingerprint (edits invalidate it). `revoke_authority()` removes
  it with an audit trail. `write(approval=...)` stores unverified metadata only.
  Without a verifier, verified-authority requests fail closed.
- Legacy `human_approved` records (and old value-digest approvals) are preserved
  as **asserted**; never silently promoted. Promotion requires re-verification.

### Changed — read authorization (OD-3) — SECURITY
- With `permissions_path` (isolation mode), `read()`, `retrieve()`, and
  `retrieve_by_entities()` enforce `can_read`; reads without identity fail
  closed; a canonical is disclosed only if all its sources are readable. Default
  trusted mode (no `permissions_path`) is unchanged.

### Changed — final skill-coupling removal
- `LifecycleManager.consolidate()` drops the dead skill-specific
  `skill_candidate_threshold` parameter; `AgentDB.consolidate()` still accepts it
  with a `DeprecationWarning` (ignored) for backward compatibility.

### Schema (additive, idempotent)
- New nullable/defaulted `memories` columns: `environment`, `task_type`,
  `workspace_id`, `repository_id`, `observed_at`, `effective_from`,
  `effective_until`, `canonical_fingerprint`, `approval`. Best-effort partial
  unique index `ux_memories_canonical_fp` (skipped if legacy duplicates exist).

### Tests
- New deterministic, offline suites: adversarial retrieval/canonical (D1–D10),
  OD-1 consolidation, OD-2 authority, OD-3 read isolation, OD-6 concurrency,
  context relevance/rendering, temporal applicability, workspace identity,
  30-scenario golden retrieval (Recall@5 = 1.0, mean nDCG@5 ≈ 0.87), and a
  lineage-authorization benchmark. Full run: **614 passed, 4 skipped, 0 xfailed**.

### Notes
- No new runtime dependencies (SQLite + stdlib only). No knowledge graph, skills,
  orchestration, or autonomous-memory framework introduced.

## [0.5.0] — 2026-11-20

### Changed — core product alignment
- **Provenance fix (ADB-03):** `write_compaction_summary()` / `checkpoint()` now
  default to `origin="agent_inferred"`; machine summaries no longer acquire
  `human_approved` implicitly. Pass `origin="human_approved"` only for a
  verified human action.
- **Hybrid retrieval (ADB-05/08/09/10):** lexical ∪ semantic candidate union
  (semantic-only records now reachable), shared eligibility filters across both
  branches, budget packing that skips oversized records instead of stopping,
  `retrieve_by_entities` parity (now ranked via the multi-signal ranker), and an
  optional `trace=` diagnostic. Reuses the existing multi-signal ranker;
  deterministic lexical fallback. New config flag `embeddings.semantic_candidates`
  (default `true`) forces lexical-only retrieval when set `false`.
- **Distilled knowledge (ADB-06/07):** consolidation now creates a new
  `derived_canonical` record with immutable source lineage (sources are never
  overwritten), a conservative merge gate (no false merges), source-revision
  invalidation, and canonical/source dedup at retrieval. When a canonical's
  value omits a query-critical detail an archived source carries, that source is
  re-injected (`unique_detail`, surfaced in `trace.unique_detail_ids`).
- **Reliability (ADB-12):** `AgentDB(path=":memory:")` uses a working in-memory
  DB (no bogus `./:memory:` file).
- **Schema:** additive, idempotent columns `kind`, `producer`, `derivation` on
  `memories`; legacy rows unaffected.

### Changed — BREAKING
- **Skill management removed from AgentDB core.** Skill registration, versioning,
  health/staleness tracking, proposals/approval, evolution bridges, skill-specific
  notifications and **all skill-text injection** are gone. AgentDB is now a
  memory-only library.
  - Removed public API: `db.skills`, `db.skills_api` (`SkillsAPI`), and the
    `SkillConflict` / `Skill` exports.
  - Removed gateway skill proposals: `db.gateway.propose/approve/reject/list_proposals`
    and `auto_propose_from_cluster`.
  - Removed `RunnerCapabilities.inject_skills`; adapter async context and the
    Hermes `system_prompt_block()` no longer emit any skill content.
  - Removed skill notification events (`skill_stale`, `skill_review_needed`,
    `untracked_skill_candidate`); the only default notification event is now
    `conflict_detected`.
  - Removed `total_skills` / `stale_skill_count` from `db.system.agentdb_stats()`.
  - Removed optional extras `wikiskill`, `skillopt`, `evolution`.
  - Removed the `src/agentdb/skills/` package (archived in a separate skill package).
- Skill data is **not deleted**: existing `skills.sqlite` files are left intact.
  Use the standalone exporter to export and restore into a future skill package.
  Skill records are never converted to memories.

### Unchanged
- Memory ranking, retrieval, consolidation (minus skill-candidate dispatch),
  provenance/trust, permissions, audit and lifecycle are preserved. `428 passed,
  4 skipped` at extraction.

### Notes
- Released as **MINOR** (`0.4.1` → `0.5.0`) per the pre-1.0 "breaking changes
  bump MINOR" policy.
- Deferred / out of scope: no Skill Governance implementation or AgentDB↔skill
  integration contract was added.
