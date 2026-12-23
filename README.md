<img src="assets/icon.svg" width="64" height="64" alt="">

# strecken-info-data

GitHub Actions + HuggingFace Hub Parquet archiver for DB InfraGO's [`strecken-info.de`](https://strecken-info.de/) rail disruption and construction API, modeled after [`piebro/deutsche-bahn-data`](https://github.com/piebro/deutsche-bahn-data).

Unplanned disruptions (`stoerungen`) on `strecken-info.de` are ephemeral and have no public historical archive. This repository polls the live endpoints on a schedule, deduplicates unchanged snapshots while tracking every state transition, and stores compact monthly ZSTD Parquet files in a HuggingFace dataset repository:

- `monthly_processed_data/stoerungen-YYYY-MM.parquet` (polled every 30 minutes)
- `monthly_processed_data/baustellen-YYYY-MM.parquet` (polled daily)
- `monthly_processed_data/streckenruhen-YYYY-MM.parquet` (optional)

## Licensing & Attribution Notice

> **Important:** Data served by `strecken-info.de` is provided by **DB InfraGO AG** as *"unverbindliche Information"* and carries **no open-data license grant**.
>
> - By default, this archiver creates and uploads to a **private** HuggingFace dataset repository (`HF_PRIVATE=true`).
> - Do **not** republish archived data publicly without verifying terms of use or obtaining permission from DB InfraGO AG.
> - Source attribution: DB InfraGO AG — [strecken-info.de](https://strecken-info.de/).

## How It Works

1. **Live revision handshake**: Opens `wss://strecken-info.de/api/websocket`, sends `{"type": "HANDSHAKE", "revision": null}`, reads the current integer `revision` (plus `stoerungenDatenstand` / `baustellenDatenstand`), and closes the socket.
2. **Endpoint fetch with retry**: Sends `POST /api/{stoerungen,baustellen,streckenruhen}` with the live `revision` and full-network `filter` (all 7 `regionalbereiche`: `MITTE`, `NORD`, `OST`, `SUED`, `SUEDOST`, `SUEDWEST`, `WEST`). If the server returns HTTP 400 (`Ungültige Revision`), the client refreshes the revision once and retries.
3. **Normalization & state-change deduplication**:
   - Converts Web Mercator (`EPSG:3857`) coordinates to WGS84 (`lat`/`lon`) while preserving raw coordinate JSON.
   - Extracts VzG line numbers (`vzg_streckennummern`), `ril100` endpoints/stations, effect/cause/category fields, and affected traffic sectors (`SPFV`, `SPNV`, `SGV`, plus boolean flags `affects_spfv`, `affects_spnv`, `affects_sgv`).
   - Computes a deterministic `state_hash` over non-volatile fields (ignoring `referenzZeitpunktFuerAblauf`).
   - Each row represents a unique `(id, state_hash)` version: re-observing an unchanged disruption updates `last_seen_at` in place without duplicating rows; any content change appends a new row preserving `first_seen_at` and recording `state_changed_at`.
4. **Incremental HuggingFace sync**: Downloads the current month's Parquet from HuggingFace Hub (if present), merges the new snapshot locally, writes ZSTD-compressed (level 9) Parquet, and uploads it back.

## Parquet Schemas

### `stoerungen-YYYY-MM.parquet`

| Column | Type | Description |
| --- | --- | --- |
| `id` | `string` | Disruption key (e.g. `BZI_10290`) |
| `snapshot_at`, `first_seen_at`, `last_seen_at`, `state_changed_at` | `timestamp[us, tz=UTC]` | Lifecycle timestamps |
| `revision` | `int64` | Live API revision integer |
| `datenstand` | `string` (nullable) | Upstream `stoerungenDatenstand` |
| `state_hash` | `string` | SHA-256 digest of normalized content |
| `cause`, `subcause`, `text`, `gleis_einschraenkung`, `tageszeit` | `string` (nullable) | Cause, detail text, severity (`KEINE`/`LEICHT`/`SCHWER`) |
| `sammelmeldung`, `geschlossen`, `abgelaufen` | `bool` | Disruption status flags |
| `beginn`, `ende` | `string` (nullable) | Local ISO timestamps from `zeitraum` |
| `vzg_streckennummern` | `list<int32>` | Unique VzG line numbers from `abschnitte` |
| `ril100_von`, `ril100_bis`, `ril100_betriebsstellen` | `list<string>` | Affected Ril100 station/endpoint codes |
| `regionalbereiche`, `regionen` | `list<string>` | DB InfraGO regional areas and sub-regions |
| `wirkungen`, `verkehrsarten` | `list<string>` | Effects and affected traffic sectors |
| `affects_spfv`, `affects_spnv`, `affects_sgv` | `bool` | Traffic-sector convenience flags |
| `lat`, `lon` | `float64` (nullable) | Representative WGS84 centroid |
| `koordinaten_json`, `abschnitte_json`, `wirkungen_json`, `leidis_incidents_json` | `string` | Full nested JSON preserved losslessly |

### `baustellen-YYYY-MM.parquet`

Includes the same lifecycle envelope (`id` from `baustellenID`, `snapshot_at`, `revision`, `datenstand`, `first_seen_at`, `last_seen_at`, `state_changed_at`, `state_hash`) plus `arbeiten`, `wirkung`, `gleis_einschraenkung`, `richtung`, `beginn`, `ende`, `vzg_streckennummern`, `ril100_von`, `langname_von`, `ril100_bis`, `langname_bis`, `regionen`, `von_lat`, `von_lon`, `bis_lat`, `bis_lon`, `gueltigkeiten_json`, and `koordinaten_json`.

## Local Development

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

```bash
# Install runtime and dev dependencies
uv sync --locked --all-groups

# Run a local dry-run fetch (no HuggingFace credentials required)
uv run strecken-info-data fetch --dataset stoerungen --dry-run
uv run strecken-info-data fetch --dataset baustellen --rolling-hours 48 --dry-run

# Re-compact a monthly Parquet file locally
uv run strecken-info-data compact --dataset stoerungen --month 2026-12

# Run lint, formatting, type-check, and tests
uv run --locked --no-sync ruff check .
uv run --locked --no-sync ruff format --check .
uv run --locked --no-sync ty check
uv run --locked --no-sync pytest
```

## GitHub Actions & HuggingFace Setup

### 1. Create the GitHub repository and push

```bash
gh repo create strecken-info-data --private --source=. --remote=origin --push
```

### 2. Create a private HuggingFace dataset repository & token

1. On [huggingface.co/new-dataset](https://huggingface.co/new-dataset), create a **Private** dataset repository (e.g. `<your-username>/strecken-info-data`).
2. Under **Settings → Access Tokens**, create a fine-grained token with **Write** permission scoped to that dataset repository.

### 3. Configure GitHub Actions secrets and variables

In your GitHub repository under **Settings → Secrets and variables → Actions**:

- **Secret** `HF_TOKEN`: your HuggingFace write token (`hf_...`).
- **Variable** (or Secret) `HF_REPO_ID`: `<your-username>/strecken-info-data`.
- *(Optional)* **Variable** `HF_PRIVATE`: defaults to `true`. Keep this `true`.

### 4. Workflows included

- [`.github/workflows/archive-stoerungen.yml`](.github/workflows/archive-stoerungen.yml): runs every 30 minutes (`7,37 * * * *`) with 3× retry, concurrency locking, and failure step summaries.
- [`.github/workflows/archive-baustellen.yml`](.github/workflows/archive-baustellen.yml): runs daily at `03:19 UTC` (`--rolling-hours 48`), with optional `workflow_dispatch` flag to also archive `streckenruhen`.
- [`.github/workflows/monthly-compact.yml`](.github/workflows/monthly-compact.yml): runs on the 2nd of each month at `04:23 UTC` to re-compact the previous month's Parquet files.
- [`.github/workflows/ci.yml`](.github/workflows/ci.yml): runs `ruff`, `ty`, and `pytest` on every push and pull request.
