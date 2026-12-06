# agentdatabase 0.11.0 — release record

**Published:** 2026-12-06 · **Merge commit / release SHA:** `c4e4a6b` · **Tag:** `v0.11.0`

## Merge

| Item | Value |
|---|---|
| PR | https://github.com/datosurf-dev/agentdb/pull/26 (**MERGED**) |
| Merged into | `main` |
| Merge SHA | `c4e4a6bfee1772b319c4cccb12f86ad538376816` |
| Validated candidate | `13d464a` |
| `main` moved before merge | **no** — still `eb020d1` at merge time |
| Merged tree hash | `b139c1d07129f239ac5d7ac1d14859326476ff22` |
| Candidate tree hash | `b139c1d07129f239ac5d7ac1d14859326476ff22` |
| **Result** | **identical** — the merged release tree is byte-for-byte the validated candidate |
| Conflict markers in merged tree | none |
| Version at merged `main` | `0.11.0` |
| Suite at the tagged merge commit | **753 passed, 4 skipped** |

The tag was moved from the side-branch commit (`13d464a`) to the merge commit (`c4e4a6b`) so it
sits on `main`; the trees are identical, so the validated content is unchanged.

## Publication

| Item | Value |
|---|---|
| Release page | https://github.com/datosurf-dev/agentdb/releases/tag/v0.11.0 |
| Tag on remote | `v0.11.0` → `c4e4a6b` (`a7454de` annotated) |
| PyPI | https://pypi.org/project/agentdatabase/0.11.0/ |
| Publish workflow | run `47681810778` — success (trusted publishing on tag push) |

### Published artifact hashes (from PyPI)

| File | sha256 | Size |
|---|---|---|
| `agentdatabase-0.11.0-py3-none-any.whl` | `926675e9ef7819b7299cac51543557a467830a4a94e18e025d1e43914fe9d84f` | 123 233 B |
| `agentdatabase-0.11.0.tar.gz` | `07f4388f25ff69abfbed0fbef97df442a7a462966c843cc7668e54b968f11c0a` | 109 165 B |

Local rebuild hashes differ (`5c59a475…`, `93c40c30…`) because wheels and sdists are not
reproducible byte-for-byte. **The PyPI hashes above are authoritative for what users install**;
the commit + tag identify the source.

## Installation verification (clean venv, `pip install agentdatabase==0.11.0`)

| Requirement | Result |
|---|---|
| **Atomic replacement** | 4 replacements → total 4 rows, **1 live**, **0 conflicts** |
| **Legacy compatibility** | legacy `assets.put` appends (4 rows / 4 live) and legacy `write` still detects conflicts (2) — **exact 0.10.0 parity** |
| **Authorization** | denied write raised `PermissionDenied`, 0 rows written; anonymous `find()` → 0; identified `find()` → 1 |
| **MCP imports** | `mcp` 1.30.0 → `FastMCP`; `mcp` 2.3.0 → `MCPServer` (fallback); tools `memory_write`, `memory_retrieve`, `memory_stats` registered in both |

## Known limitation found during release verification

**The `[mcp]` extra still pins `mcp<2.0`** (`pyproject.toml:35`), so
`pip install 'agentdatabase[mcp]==0.11.0'` on a machine that also requests `mcp>=2` fails with
`ResolutionImpossible`. The **code** is 2.x-ready — installing `agentdatabase==0.11.0` plus
`mcp>=2` directly imports cleanly via the `MCPServer` fallback — but the optional-dependency
metadata prevents consumers from reaching it through the extra.

The fix is a one-line metadata change (`mcp = ["mcp>=1.0"]`) pending a patch release. It was
**not** made here: this release was published from an approved commit, and changing dependency
metadata would have required a new candidate and re-validation.
