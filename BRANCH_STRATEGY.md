# Branch Strategy

## Branches

| Branch | Purpose |
|--------|---------|
| `main` | Production-ready code. Protected — no direct commits. All merges require passing CI. |
| `develop` | Integration branch. Features merge here first for integration testing. |
| `feature/<epic>-<description>` | Feature work. Branch from `develop`, merge back via PR. |
| `fix/<description>` | Bug fixes. Branch from `develop` (or `main` for hotfixes). |
| `hotfix/<description>` | Production hotfixes only. Branch from `main`, merge to both `main` and `develop`. |

## Workflow

1. Branch from `develop`: `git checkout -b feature/0.2-docker-setup`
2. Commit with clear messages referencing epic/task.
3. Push and open PR into `develop`.
4. CI must pass before merge.
5. Delete branch after merge.
6. Periodically merge `develop` → `main` after integration testing passes.

## Commit Message Convention

```
<type>(<scope>): <short summary>

<optional body>

Co-Authored-By: Claude Sonnet 4.6 <noreply@anthropic.com>
```

Types: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `perf`
Scopes: epic numbers or module names (e.g., `0.1`, `market-data`, `risk`)

## Release Tags

Format: `v<major>.<minor>.<patch>` (e.g., `v0.1.0`)
Tag at each phase completion (Phase 0 complete → `v0.1.0`, Phase 1 → `v0.2.0`, etc.)
