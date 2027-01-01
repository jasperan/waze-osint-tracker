# Waze OSINT Tracker

[![PyPI version](https://img.shields.io/pypi/v/waze-logs?style=for-the-badge)](https://pypi.org/project/waze-logs/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg?style=for-the-badge)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](https://opensource.org/licenses/MIT)

A worldwide data collection tool for Waze traffic events. Demonstrates location privacy risks in crowdsourced traffic applications.

![Web UI Main View](img/web-dashboard-live.png)

![User Intelligence Workbench](img/web-intel-dashboard.png)

![Subject Investigation Drawer](img/web-risk-drawer.png)

> Screenshots were captured with the deterministic demo dataset (`waze demo`).

## What It Does

Captures Waze traffic reports (police, jams, hazards, accidents, road closures) from **5 continents** including username, GPS coordinates, and timestamps. By collecting this data over time, it's possible to build movement profiles of individual users - demonstrating privacy implications of Waze's crowdsourced model.

**Based on research by [Covert Labs](https://x.com/harrris0n/status/2014197314571952167)**

## Install

<!-- one-command-install -->
> **One-command install** — clone, configure, and run in a single step:
>
> ```bash
> curl -fsSL https://raw.githubusercontent.com/jasperan/waze-osint-tracker/main/install.sh | bash
> ```
>
> <details><summary>Advanced options</summary>
>
> Override install location:
> ```bash
> PROJECT_DIR=/opt/myapp curl -fsSL https://raw.githubusercontent.com/jasperan/waze-osint-tracker/main/install.sh | bash
> ```
>
> Or install manually:
> ```bash
> git clone https://github.com/jasperan/waze-osint-tracker.git
> cd waze-osint-tracker
> # See below for setup instructions
> ```
> </details>


```bash
# From PyPI
uv add waze-logs
# or
pip install waze-logs
```

## Quick Start

```bash
# Clone and sync dependencies
uv sync

# Diagnose local setup first (recommended)
uv run waze doctor

# Run the bounded README-style smoke walkthrough
uv run waze smoke --auto-port

# Run the CLI
uv run waze start -b

# Open http://localhost:5000
```

That's it. The web UI shows a live map with events streaming in from around the world.

### Try it offline: `waze demo`

The Waze live-map API rate-limits and sometimes blocks datacenter IPs. `waze demo` seeds a reproducible, realistic dataset (same `--seed` and date ⇒ identical events) — 27 cities on 5 continents, ~14 days of commuters, night-owl reporters, travellers and carpooling pairs — and launches the dashboard:

```bash
# Seed demo data and open http://localhost:5000
uv run waze demo --auto-port

# Just seed the databases (no web server)
uv run waze demo --no-web --days 14 --seed 1337

# Remove the demo databases when you are done
uv run waze demo --clear
```

The dashboard shows a `DEMO DATA` badge whenever the active dataset is synthetic. If `data/` already holds collected events, `waze demo` refuses to overwrite them unless you pass `--force`.

Both `waze web` and `waze demo` bind to `127.0.0.1` by default. The dashboard has no authentication and displays tracked usernames and coordinates, so pass `--host 0.0.0.0` only when you intentionally want LAN access.

If `:5000` is already in use on your machine, use the auto-port mode:

```bash
uv run waze start -b --auto-port
```

## Development

```bash
# Sync all dependencies (including dev group)
uv sync

# Run tests
uv run pytest

# Lint code
uv run ruff check .

# Format code
uv run ruff format .

# Type check
uv run ty check .

# Build package artifacts
uv build

# Go TUI checks
cd tui && go test ./...

# Add a new dependency
uv add <package>

# Add a dev dependency
uv add --dev <package>
```

CI runs the same core gates on every pull request and `main` push: Ruff, `ty`, pytest, package build, and Go TUI tests.

## Terminal UI (TUI)

A full-screen terminal dashboard built with Go and [Bubble Tea](https://github.com/charmbracelet/bubbletea). Same Waze gold palette as the web UI, with semantic event-type colors.

![TUI Splash Screen](img/tui/tui-splash.png)

**Requires:** Go 1.24+

```bash
# Build
cd tui && make build

# Run (connects to Flask API on localhost:5000)
./waze-tui

# Run against a custom API URL
./waze-tui --api http://your-host:5000
```

### Screens

**Region Picker** — select continents to scan, then launch collection with `Enter`.

![Region Picker](img/tui/tui-regions.png)

**Live Dashboard** — real-time event feed, per-region status panels, throughput sparkline. Toggle between focus and grid layouts with `Tab`.

![Live Dashboard](img/tui/tui-dashboard.png)

**Investigation Workbench** — 3-panel layout for user research. Left panel: sortable user list. Right: profile summary. Bottom: switchable views (trips, privacy score, intel dossier, location grid, co-occurrence network).

![Investigation](img/tui/tui-investigation.png)

**History** — browse recent events across all regions.

![History](img/tui/tui-history.png)

### Key Bindings

| Key | Action |
|-----|--------|
| `1`-`5` | Jump to screen |
| `?` / `F1` | Help overlay |
| `Tab` | Toggle layout (dashboard) or cycle panels (investigation) |
| `c` `v` `d` `l` `n` | Switch investigation bottom view (trips, privacy, intel, location, network) |
| `/` | Filter users or events |
| `q` | Quit (from splash) or navigate back |
| `Ctrl+C` | Force quit |

The TUI can auto-launch the Flask server and collector from the Region Picker screen (press `Enter` after selecting regions).

## Intelligence Visualization

The dashboard ships with 4 intelligence fusion layers that wire 12+ backend analysis modules into interactive visualizations. Zero new dependencies; all frontend via CDN.

> View the full feature showcase: open [`frontend-slides.html`](frontend-slides.html) in a browser.

### Social Network Graph

D3.js force-directed graph showing user relationships inferred from co-occurrence data. Nodes colored by community, edges by relationship type (CONVOY, SAME_PERSON, SIMILAR_ROUTINE). Click any node to zoom into its ego network.

![User Intelligence Dashboard](img/web-intel-dashboard.png)

### Real-time Anomaly Feed

SSE-streamed anomaly detection with severity coloring (green/amber/red). Micro-batch adapter runs anomaly scoring every 2 seconds during collection, cross-references geofence zones.

![Live Dashboard with Anomaly Feed](img/web-dashboard-live.png)

### Encounter Prediction Map

Leaflet heatmap overlay showing where and when users are predicted to meet. Day-of-week selector and hour slider filter the 168-bin prediction space.

### OSINT Dossier Export

Self-contained HTML intelligence report fusing all modules: privacy score (6 sub-scores), trip history, social connections, temporal fingerprint (7x24 heatmap), anomaly history, and AI narrative. Export via CLI or web API.

```bash
# Generate a complete intelligence dossier
waze dossier <username> --output report.html

# Or via API
# GET http://localhost:5000/api/report/<username>
# GET http://localhost:5000/api/report/<username>?format=json
```

The AI narrative is optional: if the endpoint is unreachable or returns no final answer, the dossier still renders and marks the narrative unavailable.

The default narrative model is `qwen3.5:35b-a3b` through Ollama. Muse-Glimmer is available as a preconfigured, non-default option. It is text-only, needs no API key, and needs its own OpenAI-compatible server (ExLlamaV3 through TabbyAPI, about 8.7 GB of free GPU memory); it is not an Ollama model. Start that server on `127.0.0.1` with `--served-model-name muse-glimmer --port 8020 --disable-auth true --max-seq-len 32768` (the model page's sample command leaves login on and uses another port and model name, which returns 401). See the [model page](https://huggingface.co/oracomputing/Muse-Glimmer-1.5-30B-Ora-1.9bpw-OR). The option defaults to `http://127.0.0.1:8020/v1`, model `muse-glimmer`, a 600 s timeout, `max_tokens` 4096 and `reasoning_effort: "low"`.

```bash
# Use Muse-Glimmer for the dossier narrative
waze dossier <username> --narrative-provider muse-glimmer --output report.html

# Point it at another OpenAI-compatible URL or model
waze dossier <username> --narrative-provider muse-glimmer \
  --narrative-url http://127.0.0.1:8020/v1 --narrative-model muse-glimmer

# Or via API
# GET http://localhost:5000/api/report/<username>?narrative_provider=muse-glimmer
```

![OSINT Dossier Report](img/web-dossier-report.png)

### New API Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /api/social-graph?limit=5000` | Full social network (nodes + edges + communities) |
| `GET /api/social-graph/<user>` | Ego network for a specific user |
| `GET /api/encounters/schedule?day=0&hour=8` | Encounter predictions by day/hour |
| `GET /api/anomalies?limit=100` | Anomaly alerts (live feed, or on-demand scan of stored events) |
| `GET /api/privacy-score/<user>` | Full privacy score breakdown for one user |
| `GET /api/privacy-score/leaderboard?limit=20` | Highest-exposure users (computed on demand if needed) |
| `GET /api/fingerprint/<user>` | 168-bin weekly activity fingerprint |
| `GET /api/status` | Collector status, demo flag and per-region counts |
| `GET /api/report/<user>` | Full OSINT dossier (HTML or JSON) |

## Additional Commands

```bash
waze --help      # See all available commands
waze demo        # Seed synthetic demo data and open the dashboard
waze doctor      # Diagnose config, ports, fallback mode, and API reachability
waze briefing    # Generate a cross-region intelligence summary
waze dossier     # Generate OSINT dossier for a user
waze smoke       # Run a README-style local CLI/API/TUI walkthrough
waze stop        # Stop the collector
waze logs        # Watch live output
```

## Operator Workflow

```bash
# Diagnose the local environment before launching
uv run waze doctor

# Machine-readable diagnostics for scripts or CI
uv run waze doctor --format json

# Generate a cross-region summary of what matters now
uv run waze briefing --format markdown --hours 24 --top-users 5

# Dogfood the documented local workflow and save a machine-readable report
uv run waze smoke --auto-port --format json --output dogfood-output/readme-smoke.json

# Start the web UI on the next free port if :5000 is already occupied
uv run waze web --auto-port
```

## Privacy & Ethics

This tool is for **security research and education** - demonstrating privacy risks in Waze's design.

**Do not use for:**
- Stalking or tracking individuals
- Publishing identifiable data
- Any illegal surveillance

## License

MIT

---

## Annex: Sample Data

### Collected Events

Here's what the raw collected data looks like - real events captured from the Waze network:

| Username | Type | Coordinates | Timestamp | Region |
|----------|------|-------------|-----------|--------|
| `user_a1b2c3d4` | POLICE | 40.4168, -3.7038 | 2026-01-24 14:32:15 | Europe |
| `driver_x7y8z9` | HAZARD | 48.8566, 2.3522 | 2026-01-24 14:31:02 | Europe |
| `waze_usr_123` | JAM | 34.0522, -118.2437 | 2026-01-24 06:28:44 | Americas |
| `report_456` | ACCIDENT | -33.8688, 151.2093 | 2026-01-25 01:15:33 | Oceania |
| `user_tokyo_99` | ROAD_CLOSED | 35.6762, 139.6503 | 2026-01-24 23:45:18 | Asia |

### Event Types Breakdown

From a sample collection of ~365,000 events:

```
HAZARD       158,860  (43.5%)  - Road hazards, objects, weather
JAM           82,102  (22.5%)  - Traffic congestion reports
POLICE        60,615  (16.6%)  - Police sightings
ROAD_CLOSED   53,134  (14.6%)  - Road closures, construction
ACCIDENT       9,358   (2.6%)  - Crash reports
CHIT_CHAT        885   (0.2%)  - Community messages
```

### API Response Example

The `/api/events` endpoint returns data like this:

```json
[
  {
    "id": "europe_12345",
    "username": "driver_abc123",
    "latitude": 52.3676,
    "longitude": 4.9041,
    "timestamp": "2026-01-24T10:30:00+00:00",
    "type": "POLICE",
    "subtype": "POLICE_HIDING",
    "region": "europe"
  }
]
```

### Coverage Statistics

The collector scans **8,656 grid cells** across 5 continents:

| Region | Cities (P1) | Coverage (P3) | Total Cells |
|--------|-------------|---------------|-------------|
| Europe | 477 | 1,748 | 2,225 |
| Americas | 693 | 1,692 | 2,385 |
| Asia | 684 | 1,517 | 2,201 |
| Oceania | 216 | 481 | 697 |
| Africa | 315 | 833 | 1,148 |
| **Total** | **2,385** | **6,271** | **8,656** |

### CLI Output Sample

```
$ waze start -b
Collector started in background
Web UI available at http://localhost:5000
Use 'waze logs' to watch output or 'waze stop' to stop

$ waze logs
[14:32:15] + POLICE       @  40.41680,   -3.70380 - user_a1b2c3d4
[14:32:17] + JAM          @  48.85660,    2.35220 (JAM_HEAVY_TRAFFIC) - driver_x7y8z9
[14:32:19] + HAZARD       @  51.50740,   -0.12780 (HAZARD_ON_ROAD) - london_user_42
```

---

<div align="center">

[![GitHub](https://img.shields.io/badge/GitHub-jasperan-181717?style=for-the-badge&logo=github&logoColor=white)](https://github.com/jasperan)&nbsp;
[![LinkedIn](https://img.shields.io/badge/LinkedIn-jasperan-0077B5?style=for-the-badge&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/jasperan/)

</div>

---

## Frontend Design

The dashboard uses a **Dark Map Intelligence** aesthetic with amber/gold accents on deep blue backgrounds. Open [`frontend-slides.html`](frontend-slides.html) for a full visual showcase of all features.

### UI Screenshots

#### Live Collection (Anomaly Feed + Map)
![Live Dashboard](img/web-dashboard-live.png)

#### User Intelligence (Social Graph + Encounter Predictions)
![Intel Dashboard](img/web-intel-dashboard.png)

#### Traffic Analytics (Type Breakdown + Detail Map)
![Analytics Dashboard](img/web-analytics.png)

#### Subject Investigation Drawer
![Subject Drawer](img/web-risk-drawer.png)

#### OSINT Dossier Report
![Dossier](img/web-dossier-report.png)

#### TUI Screens
| Splash | Dashboard | Investigation | Regions |
|--------|-----------|---------------|---------|
| ![Splash](img/tui/tui-splash.png) | ![Dashboard](img/tui/tui-dashboard.png) | ![Investigation](img/tui/tui-investigation.png) | ![Regions](img/tui/tui-regions.png) |

### Design System

| Component | Description |
|-----------|-------------|
| **Color Palette** | Amber/gold (#E8A817) on deep navy (#0A0C10) |
| **Typography** | Instrument Sans for UI, IBM Plex Mono for data |
| **Layout** | GridStack widget system with draggable/resizable panels |
| **Map Style** | Dark-themed Leaflet with heatmap + marker layers |
| **Visualization** | D3.js force graphs, Leaflet heatmaps, SSE feeds |
| **TUI** | Go Bubble Tea with matching gold palette |

### Key UI Components

1. **Interactive Map** - Leaflet-based map with custom event markers
2. **Event Cards** - Glass-morphism cards showing alert details
3. **Filter Bar** - Toggle switches for event types (Police, Jam, Hazard, etc.)
4. **Stats Widgets** - Real-time counters with animated updates
5. **User List** - Scrollable list of tracked Waze users
6. **Time Filter** - Date range selector for historical data

> **Note**: Screenshots are stored in `img/`. Run `waze demo --auto-port` to reproduce the dataset shown, then capture them from the live dashboard.
