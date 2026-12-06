# agentdatabase 0.11.0 — pre-release verification

**Release commit:** `b84b9cd` · **Tag:** `v0.11.0` (annotated) · **Publish status:** NOT PUBLISHED
**Verification date:** 2026-12-06 · All checks read-only except building a wheel from the tag tree.

## 1. Tag and tree

| Check | Result |
|---|---|
| Annotated tag `v0.11.0` exists | **yes** |
| Tag resolves to | `b84b9cd1ad86c15353f54226ffab6e30098daed7` |
| Working tree == tag tree | **yes** (no diff) |
| `pyproject.toml` version at tag | `0.11.0` |

## 2. Package contents (built from the tag tree via `git archive v0.11.0`)

Wheel: `agentdatabase-0.11.0-py3-none-any.whl`
sha256 `384b03cbc6e0dd4dc4d944789cf7d750d4044fc6e45174a4b6b18f77225e9f07`

> **Wheel hashes are not reproducible** — an earlier build of identical source produced
> `41a4e5c0…`. The hash identifies *this build*, not the release. The durable pin is the commit +
> tag. Content verification below is what actually matters.

| Content check | Result |
|---|---|
| `MemoryStore.write_replacing` present | **PASS** |
| `BEGIN IMMEDIATE` transaction in that method | **PASS** |
| `AgentDB.write(replace=)` parameter | **PASS** |
| Conflict detector bypassed only on that path | **PASS** |
| `AssetAPI.put(replace=)` | **PASS** |
| `assets.put` forwards `replace` to `write` | **PASS** |
| MCP `FastMCP` → `MCPServer` fallback | **PASS** |
| No learned-claims surface | **PASS** |
| `Name: agentdatabase`, `Version: 0.11.0`, `License: AGPL-3.0` | **PASS** |

**Both intended changes are in the artifact.**

## 3. Changelog

`## [0.11.0] — 2026-12-06` documents: the feature, the `INSERT OR REPLACE` rejection rationale,
the conflict-skip rationale, measured overhead, the race result, consumer-defined retention, and
the MCP fix. Identical at tag and in the working tree.

## 4. Clean installation

Fresh venv, wheel only:

```
installed: 0.11.0
atomic replace: 3 writes -> live = 1
legacy append preserved: 2 rows
legacy conflict detection preserved: conflicts detected
```

`db.assets` is an **instance** attribute (`self.assets = AssetAPI(self)`), so `hasattr(AgentDB,
"assets")` on the class is correctly `False`; `hasattr(db, "assets")` on an instance is `True`.

## 5. Backward compatibility — measured, not asserted

Same call sequence run against the **0.10.0 tree** (`9e35279`) and against 0.11.0:

| | 0.10.0 | 0.11.0 |
|---|---|---|
| rows written | 4 | 4 |
| conflict rows | 2 | 2 |

Identical. An apparent discrepancy during verification (2 conflicts where 1 was expected) was
traced to the test sequence itself — a legacy `assets.put` append legitimately creates its own
conflict. **Not a regression.**

## 6. Test suite at the tag

`724 passed, 4 skipped`.

The 12 previously-failing MCP tests now pass on `mcp` 2.3.0, and the module also imports on
`mcp` 1.30.0 (verified in a separate clean venv).

## 7. Upstream PR — required

The release is **4 commits ahead of `main` on `feat/neutral-asset-api`**:

```
b84b9cd release: 0.11.0
bbeca8a feat(assets): atomic replacement
9e35279 feat(assets): neutral asset API
4faba34 chore: bump version to 0.10.0
```

`main` contains nothing absent from the branch, and the merge-base is `3202d56`, so the PR is a
**fast-forward**. Diff vs `main`: 8 files, +938/−6, restricted to the asset API, the replacement
contract, the MCP fix, two test files and release metadata. No unrelated surface.

PR body drafted at `/tmp/PR_BODY.md` (not submitted).

## 8. Awaiting owner approval

Not done, pending explicit authorization:
- `git push` the branch or tag to `origin`
- opening the PR or merging to `main`
- publishing to PyPI
- any deployment

## Recommended release sequence (on approval)

1. Push `feat/neutral-asset-api`; open the PR (fast-forward into `main`).
2. Merge; verify `v0.11.0` points at the merged commit on `main`.
3. Publish from the tag; confirm the published wheel's content checks (§2) after upload.
4. Notify the AgentGate side to bump `agentdatabase>=0.11.0` (already prepared).

## Open risk

The earlier `41a4e5c0…` wheel was built from the same commit but with different bytes. Anything
downstream that pinned **that hash** must re-pin to the commit/tag, not the hash.
