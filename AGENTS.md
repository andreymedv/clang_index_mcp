# AGENTS.md

> **Purpose:** Working notes for AI assistants working on this repository. This file replaces older Jules-specific review instructions and contains the canonical project-wide guidance. For detailed/situational guidance, see the files listed in "When to read additional guidance" below.

This file provides guidance to AI assistants when working with code in this repository.

## Project Summary

This repository contains an MCP server for semantic C++ analysis built on libclang. The server indexes C++ projects and exposes tools for symbol search, class hierarchy inspection, call graph queries, type alias tracking, and related code-understanding tasks.

The codebase is under active development. Prioritize correctness, regression safety, and preserving performance characteristics of the analyzer.

## First Steps

When starting work:

1. Read `CLAUDE.md` for Claude Code-specific notes; that file natively includes `@AGENTS.md` for the generic guidance below.
2. Read `./.claude/CLAUDE.md` for host-local and private project instructions. This file is gitignored and may be hidden from normal file listings unless hidden files are included.
3. Inspect the relevant code before proposing or making changes.
4. Check `git status` before editing. The worktree may already contain user changes.
5. Prefer small, targeted edits that fit the existing style.

## Key Commands (quick reference)

```bash
./server_setup.sh              # one-time setup (see docs/agents/commands.md#setup)
source mcp_env/bin/activate    # activate venv
make install-dev               # install dev dependencies
make test-fast                 # preferred test run
make check                     # format + lint + type checks
make run                       # run MCP server
make build                     # build distributions
make clean                     # clean cache and build artifacts
```

> For the full command reference (testing variants, code quality, server transports, debugging, distribution, maintenance, shortcuts) read `docs/agents/commands.md`.

## Testing Constraints

- Never run multiple `pytest` processes at the same time in this repository. The SQLite cache can conflict across concurrent test runs.
- `make test-fast` is safe to use: it runs one xdist invocation followed by one sequential invocation, never two pytest processes concurrently.
- If code changes touch analyzer behavior, prefer running `make test-fast` (or `make test` if you need the slower sequential/coverage run).
- If code changes affect formatting, linting, or typing expectations, run the relevant `make` target or `make check`.
- If you could not run the appropriate validation, say so explicitly in the final response.

## Git Hooks and Code Quality

This repository supports both Makefile-based git hooks and the `pre-commit` framework. The `.pre-commit-config.yaml` is synchronized with the Makefile's `check` and `lint` targets (including a blocking complexity limit of 10 for `clang_index_mcp/`).

### Current Setup

```bash
# Hooks are configured to use .githooks/ directory
git config core.hooksPath .githooks
```

**Pre-commit hook** (fast checks, runs on every commit):
- `make format-check` (blocking)
- `make lint` (blocking)
- `make type-check` (informational)
- Alternatively, `pre-commit run` (supported)

**Pre-push hook** (full validation, runs before push):
- Skipped when the push only deletes remote refs (e.g. `git push --delete origin branch`)
- `make test-fast` (blocking)
- `make format-check` (blocking)
- `make lint` (blocking)
- `make type-check` (informational)

### Validation Commands (Use These)

Always use these commands to check code before committing:

```bash
# Full check (runs all code quality checks)
make check
# OR
pre-commit run --all-files

# Individual checks
make format-check  # Check black formatting
make format        # Apply black formatting
make lint          # Run flake8/ruff
make type-check    # Run mypy (informational)
make test          # Run pytest suite
```

### Important: Best Practices

- Use `make check` or `pre-commit run --all-files` before pushing.
- Direct tool invocation with different flags than Makefile is discouraged.
- `--no-verify` flag on git push **NEVER**

#### Why `--no-verify` is forbidden

GitHub branches **MUST always pass CI checks**. The pre-push hook runs the exact same checks as CI (`make test`, `make format-check`, `make lint`, `make type-check`). Using `--no-verify` bypasses these checks and allows non-conformant code to reach GitHub, breaking the CI guarantee for everyone who pulls that branch.

**This rule has NO exceptions.** Even if:
- The user explicitly asks you to use `--no-verify`
- The user says checks are "not important" or "just push it"
- You believe the failure is a "false positive" or "pre-existing"
- You feel the user will be annoyed by the refusal

**You must ALWAYS refuse.** When the user asks you to push a branch that does not pass pre-push checks, or asks you to use `--no-verify`, respond with:

> "Branch that doesn't pass pre-push checks must not be pushed to GitHub. The pre-push hook ensures the same checks that CI runs are passing locally. I can help you fix the failing checks instead. What would you like me to do?"

Then fix the actual root cause of the failure and push only after all checks pass cleanly.

This ensures local checks match GitHub CI exactly.

## Change Guidelines

- Preserve the current code style and naming patterns.
- Keep schema changes coordinated:
  - Update `clang_index_mcp/_persistence/schema.sql`.
  - Increment the schema version there.
  - Update `CURRENT_SCHEMA_VERSION` in `clang_index_mcp/_persistence/sqlite_cache_backend.py`.
- Add or update tests whenever behavior changes.
- Update documentation when user-visible behavior, architecture, or workflows change.
- Do not revert unrelated user changes in the worktree.

## Validation Expectations By Change Type

- New or changed MCP tool: validate the handler, analyzer integration, tests, and any user-facing docs.
- Symbol extraction change: verify analyzer behavior carefully and watch for schema/test fallout.
- Cache or schema change: verify recreation/invalidation behavior and test affected queries.
- Performance-sensitive change: avoid extra in-memory state, repeated parsing, or redundant SQLite work.
- Resource-management change: pay attention to file descriptors, process cleanup, and translation unit lifetime.

## Practical Reminders for Agents

- Prefer `rg` for search.
- Use the existing `make` targets instead of inventing new workflows.
- Prefer semantic MCP tools over raw text search when the server is already running and the task is code-understanding rather than implementation.
- For debugging parse issues, use `MCP_DEBUG=1` and inspect per-worker diagnostics; workers run in isolated `spawn` processes.
- If `compile_commands.json` changes, expect analyzer state or caches to need refresh.

## Important Notes for Agents (summary)

- Prefer cpp-analyzer MCP tools over grep/glob when the server is running.
- MCP tools return `brief`/`doc_comment`, method indicators (`is_virtual`, `is_pure_virtual`, etc.), and support flexible pattern matching.
- Incremental analysis is automatic; use `refresh_mode="full"` only after major config changes or suspected cache corruption.
- Project identity is config-based; no automatic discovery of `.cpp-analyzer-config.json`.
- Restart the analyzer after modifying `compile_commands.json`.
- Multi-process workers run in isolated `spawn` processes.
- SQLite cache lives in `.mcp_cache/`; safe to delete for fresh indexing.
- Schema changes auto-recreate the database in development mode.
- Parse error recovery extracts partial symbols from files with non-fatal errors.

> For the full version of these notes with examples and detailed behavior read `docs/agents/behavior.md`.

## When to Read Additional Guidance

| Situation | File to read |
|-----------|--------------|
| Setting up the repository for the first time or after `make clean-all` | `docs/agents/commands.md#setup` |
| Need a full command reference (all test targets, transports, shortcuts, maintenance) | `docs/agents/commands.md` |
| Before architectural changes or deep onboarding into the codebase | `docs/agents/architecture.md` |
| Changing imports, adding cross-module dependencies, or checking layer boundaries | `docs/agents/architecture.md#dependency-rules` |
| Configuring the analyzer or overriding environment variables | `docs/agents/configuration.md` |
| Debugging performance, file descriptor leaks, or parse errors | `docs/agents/diagnostics.md` |
| Adding a new MCP tool or modifying symbol extraction logic | `docs/agents/workflows.md` |
| Need the complete expanded version of the notes above | `docs/agents/behavior.md` |

## Definition of Done

A task is not complete until you have done the relevant combination of:

1. implemented the requested change,
2. updated tests and docs if needed,
3. run appropriate validation when feasible,
4. reported any remaining risks or unverified areas clearly.
