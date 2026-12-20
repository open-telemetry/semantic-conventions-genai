# CI & Workflow Schema

## Fork Workflows Overview

This fork (`kurosiniso/semantic-conventions-genai`) maintains PR #700 (Ollama
semantic conventions) against upstream `open-telemetry/semantic-conventions-genai`.

### Workflows on `main` branch

| Workflow | File | Trigger | Purpose |
|----------|------|---------|---------|
| **Ollama sync** | `ollama-sync.yml` | `workflow_dispatch` | Merge upstream + regen in one step |
| **Auto-sync** | `auto-sync.yml` | Daily 03:00 UTC + dispatch | Merge upstream into fork branches |
| **Ollama regen** | `ollama-regen.yml` | `workflow_dispatch` | Regenerate docs/data/reports |
| **Vibe-info update** | `vibe-info-update.yml` | Daily 04:00 UTC + dispatch | Update knowledge.md + repo-report.md |
| **CI** | `ci.yml` | Push to `main`, PR to `main` | Full CI validation |
| **CodeQL** | `codeql.yml` | Push, PR, schedule | Security analysis |
| **Zizmor** | `zizmor.yml` | Push, PR | Workflow security linting |
| **OSSF Scorecard** | `scorecard.yml` | Push, schedule | Security scorecard |

### Workflows on `feat/ollama-v3` branch (PR branch)

Only upstream workflows are present. Fork-specific workflows are removed to
avoid spurious runs on push.

| Workflow | File |
|----------|------|
| CI | `ci.yml` |
| CodeQL | `codeql.yml` |
| Zizmor | `zizmor.yml` |
| Scorecard | `scorecard.yml` |
| Auto-update generated | `auto-update-generated-files.yml` |
| Issue management | `issue-management-*.yml` |
| Release | `prepare-release.yml`, `release.yml` |

## Workflow Details

### `ollama-sync.yml` — Merge + Regen (One Step)

**Trigger:** Manual `workflow_dispatch`

**Steps:**
1. Checkout `feat/ollama-v3`
2. Merge `upstream/main` (resolve conflicts in reference/README.md, reports)
3. Commit merge
4. Install weaver + uv + reference tooling
5. `make generate-all` (regenerate docs)
6. `run-scenario ollama` (regenerate data.json)
7. `update-reports` (regenerate reports)
8. Commit + push to `feat/ollama-v3`

**Use when:** Upstream has advanced and you want to sync + regen in one go.

### `auto-sync.yml` — Merge Only (Daily)

**Trigger:** Daily 03:00 UTC + `workflow_dispatch`

**Steps:**
1. Checkout fork
2. Merge `upstream/main` into `main`
3. Push to `origin/main`
4. Merge `upstream/main` into `feat/ollama-v3` (if exists)
5. Push to `origin/feat/ollama-v3`

**Use when:** You want automatic daily syncing without regeneration.

### `ollama-regen.yml` — Regenerate Only

**Trigger:** Manual `workflow_dispatch`

**Inputs:**
- `lock` (bool): Regenerate `uv.lock`
- `scenario` (bool, default true): Run scenario + regenerate `data.json`
- `reports` (bool, default true): Regenerate reports
- `docs` (bool, default true): Regenerate generated docs

**Steps:**
1. Checkout `feat/ollama-v3`
2. Optional: `uv lock`
3. Optional: `make generate-all`
4. Optional: `run-scenario ollama`
5. Optional: `update-reports`
6. Commit + push

**Use when:** You changed model files and need to regenerate outputs.

### `vibe-info-update.yml` — Knowledge Base Update

**Trigger:** Daily 04:00 UTC + `workflow_dispatch` (requires `summary` input)

**Steps:**
1. Checkout `vibe-info` branch
2. Append summary to `knowledge.md`
3. Generate `repo-report.md`
4. Commit + push to `vibe-info`

**Use when:** You want to update the knowledge base automatically.

## CI Trigger Matrix

### Fork CI (`ci.yml` on fork)

| Event | Branch | Triggers? |
|-------|--------|-----------|
| `push` | `main` | ✅ Yes |
| `push` | `feat/ollama-v3` | ❌ No |
| `pull_request` | → `main` (non-draft, mergeable) | ✅ Yes |
| `pull_request` | → `main` (draft) | ❌ No |
| `pull_request` | → `main` (conflicted) | ❌ No |
| `merge_group` | any | ✅ Yes |
| `workflow_call` | any | ✅ Yes |

### Upstream CI (on PR #700)

| Event | Triggers? |
|-------|-----------|
| `pull_request` (fork → upstream) | ✅ Yes (after maintainer approval) |
| `push` to `feat/ollama-v3` | ❌ No (upstream CI only on PR) |

## Fork Validation PR #1

PR #1 on the fork (`feat/ollama-v3` → `main`) mirrors upstream PR #700.
It triggers fork CI when:
1. PR is **not** a draft
2. PR is **mergeable** (no conflicts)
3. PR is **open**

**To trigger fork CI:**
1. Push to `feat/ollama-v3`
2. Ensure PR #1 is non-draft and mergeable
3. CI runs automatically

## Connector Guide

| Connector | Works on upstream? | Works on fork? |
|-----------|-------------------|----------------|
| GitHub App (`connector_github_app`) | ❌ No workflow dispatch, ❌ No PR comments | ✅ Git ops, ✅ PR reads |
| Copilot (`connector_githubcopilot_3241`) | ✅ PR comments, ✅ Workflow dispatch | ✅ All |

## Key Gotchas

1. **Draft PRs don't trigger CI** — Mark PR #1 as "ready for review"
2. **Conflicting PRs don't trigger CI** — Merge `main` into the PR branch
3. **Fork workflows on PR branch cause spurious runs** — Remove them
4. **Weaver pin warning is benign** — Conformance runner internal pin mismatch
5. **Policies check fails upstream too** — Hardware metrics deprecation (upstream issue)
6. **Commit signing** — Use `git -c commit.gpgsign=false` for all commits
