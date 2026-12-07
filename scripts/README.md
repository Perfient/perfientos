# PerfientOS Utility Scripts

Cross-platform helper scripts for configuring, launching, packaging, and maintaining PerfientOS across Windows, macOS, and Linux.

## Script Summary

| Script | Purpose | Platforms |
| :--- | :--- | :--- |
| `setup.py` | Runs system requirements pre-flight checks (CPU, RAM, disk, Docker CLI, Docker Compose v2, Docker Daemon), then runs an interactive or `--defaults` setup wizard to choose an open-source agent runtime (`perfient`, `gaia`, `hermes`, `openhands`) and inference engine, auto-generate optional service secrets, and update `.env`. | Windows, macOS, Linux |
| `bootstrap-env.py` | Non-interactive secret generator that creates `.env` from `.env.example` (if missing) and ensures `SEARXNG_SECRET` is populated (plus `GAIA_API_KEY` / `HERMES_API_KEY` only when matching `AGENT_RUNTIME` is set). | Windows, macOS, Linux |
| `start-stack.sh` | Runs `bootstrap-env.py` and starts the Docker Compose stack (`docker compose up -d --build`, or passes custom Compose args including `-f data/inference/<engine>/docker-compose.yml`). | macOS, Linux, Windows (Git Bash / WSL) |
| `repack_all_apps.py` | Rebuilds installable `.zip` archives in `data/apps/packages/` for every App Hub app under `data/apps/` containing a `perfient.yaml`. | Windows, macOS, Linux |
| `update_app_knowledge_base.py` | Introspects app models, AST scanner rules, and extension APIs to regenerate `docs/CREATE_APP_KNOWLEDGE_BASE.md` (`--check` / `--watch`). | Windows, macOS, Linux |
| `sync_repo.py` | Mirrors a local PerfientOS source directory (`--source` / `PERFIENT_SOURCE_DIR`) and the Git repository (`--git-repo` / `PERFIENT_GIT_DIR`) while respecting `.gitignore` and secret exclusions, optionally repacks apps, runs tests, and merges/pushes updates to GitHub. | Windows, macOS, Linux |

---

## Usage Examples

### 1. Configure `.env` (`setup.py`)

**Interactive wizard (Windows PowerShell / macOS / Linux):**
```powershell
python scripts/setup.py
```

**Non-interactive defaults (auto-generates secrets, preserves existing `.env` values):**
```powershell
python scripts/setup.py --defaults
```

**Linux Perfient Box appliance pre-configuration:**
```bash
python3 scripts/setup.py --appliance
```

**Pre-flight check options:**
```powershell
# Run system & Docker pre-flight checks only without modifying .env
python scripts/setup.py --precheck-only

# Generate .env on a host where Docker daemon is not running yet
python scripts/setup.py --defaults --skip-precheck
```

*(For secret-only generation without prompts, `python scripts/bootstrap-env.py` also remains supported.)*

### 2. One-Command Startup (`start-stack.sh`)

```bash
# Portable desktop stack (Windows Git Bash / macOS / Linux)
sh scripts/start-stack.sh

# Linux Perfient Box hardware appliance overlay
sh scripts/start-stack.sh -f docker-compose.yml -f docker-compose.appliance.yml up -d --build
```

### 3. Repack App Hub `.zip` Packages (`repack_all_apps.py`)

Run after editing any app inside `data/apps/<app-id>/`:

```bash
python scripts/repack_all_apps.py
```

### 4. Regenerate or Verify Developer Docs (`update_app_knowledge_base.py`)

```bash
# Regenerate docs/CREATE_APP_KNOWLEDGE_BASE.md
python scripts/update_app_knowledge_base.py

# Check whether docs/CREATE_APP_KNOWLEDGE_BASE.md is up to date (CI check)
python scripts/update_app_knowledge_base.py --check
```

### 5. Sync Source & Push to GitHub (`sync_repo.py`)

```powershell
# Optional: set PERFIENT_SOURCE_DIR once instead of passing --source every time
$env:PERFIENT_SOURCE_DIR = "<path-to-sourcecode>"

# Preview changes between your source directory and the Git repository
python scripts/sync_repo.py --source <path-to-sourcecode> --dry-run

# Sync source -> git, repack changed App Hub zips, run tests, commit, merge, and push to GitHub
python scripts/sync_repo.py --source <path-to-sourcecode> --repack --test --push -m "Sync latest PerfientOS updates"

# Pull latest GitHub commits and mirror git -> source
python scripts/sync_repo.py --source <path-to-sourcecode> --direction git-to-source --pull
```
