# cli.py
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import click
import yaml
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.theme import Theme
from tabulate import tabulate

# Rich console with custom theme for event types
WAZE_THEME = Theme(
    {
        "police": "bold blue",
        "hazard": "bold yellow",
        "jam": "bold orange1",
        "accident": "bold red",
        "road_closed": "bold magenta",
        "chit_chat": "bold cyan",
        "info": "dim white",
        "success": "bold green",
        "error": "bold red",
        "region.europe": "blue",
        "region.americas": "green",
        "region.asia": "yellow",
        "region.oceania": "cyan",
        "region.africa": "magenta",
    }
)

console = Console(theme=WAZE_THEME)

# Color map for event types
EVENT_COLORS = {
    "POLICE": "police",
    "HAZARD": "hazard",
    "JAM": "jam",
    "ACCIDENT": "accident",
    "ROAD_CLOSED": "road_closed",
    "CHIT_CHAT": "chit_chat",
}

REGION_COLORS = {
    "europe": "region.europe",
    "americas": "region.americas",
    "asia": "region.asia",
    "oceania": "region.oceania",
    "africa": "region.africa",
}


@click.group()
def cli():
    """Waze Worldwide Logger - Global traffic event collection and analysis."""
    pass


from utils import DEFAULT_WEB_HOST, load_config  # noqa: E402


def get_db(region=None):
    """Get database connection for a specific region or default.

    If config specifies ``database_type: oracle``, returns an OracleDatabase
    instance (single connection for all regions).  Otherwise falls back to
    per-region SQLite files.
    """
    config = load_config()
    if config.get("database_type") == "oracle":
        try:
            from database_oracle import Database as OracleDatabase

            return OracleDatabase(config["oracle_dsn"], config.get("oracle_schema", "waze"))
        except Exception as exc:
            if not config.get("sqlite_fallback", False):
                raise
            click.echo(f"Oracle unavailable ({exc}), falling back to SQLite", err=True)

    from database import Database

    if region:
        db_path = f"./data/waze_{region}.db"
        if os.path.exists(db_path):
            return Database(db_path)
    return Database(config["database_path"])


def get_all_dbs():
    """Get connections to all existing databases.

    With Oracle, returns a single ``("all", db)`` pair since all regions live
    in one partitioned table.  With SQLite, returns one pair per region file.
    """
    config = load_config()
    if config.get("database_type") == "oracle":
        try:
            from database_oracle import Database as OracleDatabase

            db = OracleDatabase(config["oracle_dsn"], config.get("oracle_schema", "waze"))
            return [("all", db)]
        except Exception as exc:
            if not config.get("sqlite_fallback", False):
                raise
            click.echo(f"Oracle unavailable ({exc}), falling back to SQLite", err=True)

    from database import Database

    db_paths = {
        "madrid": "./data/waze_madrid.db",
        "europe": "./data/waze_europe.db",
        "americas": "./data/waze_americas.db",
        "asia": "./data/waze_asia.db",
        "oceania": "./data/waze_oceania.db",
        "africa": "./data/waze_africa.db",
    }
    dbs = []
    for region, path in db_paths.items():
        if os.path.exists(path):
            try:
                dbs.append((region, Database(path)))
            except Exception:
                pass
    return dbs


def close_dbs(dbs) -> None:
    """Best-effort close for a list of ``(region, db)`` pairs."""
    for _, db in dbs:
        try:
            db.close()
        except Exception:
            pass


def resolve_user_match(username: str):
    """Resolve a username against all available databases."""
    from user_lookup import find_user_match

    dbs = get_all_dbs()
    return find_user_match(username, dbs), dbs


def _pid_is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _read_pid_command(pid: int) -> str:
    """Return a best-effort command line for *pid*."""
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    try:
        raw = proc_cmdline.read_bytes()
        if raw:
            return raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip()
    except OSError:
        pass

    result = subprocess.run(
        ["ps", "-p", str(pid), "-o", "command="],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def _pid_matches_expected(
    pid: int,
    *,
    all_markers: list[str] | tuple[str, ...] = (),
    any_markers: list[str] | tuple[str, ...] = (),
) -> bool:
    """Return True when *pid* appears to belong to the expected collector process."""
    command = _read_pid_command(pid)
    if not command:
        return False

    normalized = command.lower()
    if any(marker.lower() not in normalized for marker in all_markers):
        return False
    if any_markers and not any(marker.lower() in normalized for marker in any_markers):
        return False
    return True


def _remove_pid_file(pid_file: str | None) -> None:
    if not pid_file:
        return
    try:
        if os.path.exists(pid_file):
            os.remove(pid_file)
    except OSError:
        pass


def _stop_pid(pid: int, label: str, pid_file: str | None = None) -> None:
    """Stop a collector process, escalating if SIGTERM does not finish it."""
    click.echo(f"Stopping {label} (PID {pid})...")

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        _remove_pid_file(pid_file)
        click.echo("Process already exited")
        return

    deadline = time.time() + 10
    while time.time() < deadline:
        if not _pid_is_running(pid):
            _remove_pid_file(pid_file)
            click.echo("Stopped cleanly")
            return
        time.sleep(0.25)

    click.echo("Process did not exit after SIGTERM; sending SIGKILL...")
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        _remove_pid_file(pid_file)
        click.echo("Process already exited")
        return

    deadline = time.time() + 5
    while time.time() < deadline:
        if not _pid_is_running(pid):
            _remove_pid_file(pid_file)
            click.echo("Stopped after SIGKILL")
            return
        time.sleep(0.25)

    click.echo("Process is still running after SIGKILL", err=True)


def _stop_worldwide_pid(pid: int) -> None:
    repo_root = str(Path(__file__).resolve().parent)
    if not _pid_matches_expected(
        pid,
        all_markers=[repo_root],
        any_markers=[" start", " collect"],
    ):
        _remove_pid_file(PID_FILE)
        click.echo(
            "Refusing to signal the PID from collector_cli.pid because it does not look like a "
            "worldwide collector process.",
            err=True,
        )
        return
    _stop_pid(pid, "worldwide collector", PID_FILE)


def _stop_script_pid(pid: int, label: str, pid_file: str, script_name: str) -> None:
    script_path = str(Path(__file__).with_name(script_name).resolve())
    if not _pid_matches_expected(pid, all_markers=[script_path]):
        _remove_pid_file(pid_file)
        click.echo(
            f"Refusing to signal the PID from {pid_file} because it does not look like the "
            f"expected {label} process.",
            err=True,
        )
        return
    _stop_pid(pid, label, pid_file)


# === Worldwide Collection System ===

# Status/checkpoint file paths
STATUS_FILE = "./data/collector_status.json"
CHECKPOINT_FILE = "./data/collector_checkpoint.json"
PID_FILE = "./collector_cli.pid"

status_lock = threading.Lock()
checkpoint_lock = threading.Lock()


def write_status(
    region: str,
    cell_name: str,
    country: str,
    cell_idx: int,
    total_cells: int,
    alerts_count: int,
    new_count: int,
    event_types: list[str] | None = None,
):
    """Write current collector status to file for UI consumption (thread-safe)."""
    try:
        status = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "region": region,
            "cell_name": cell_name,
            "country": country,
            "cell_idx": cell_idx,
            "total_cells": total_cells,
            "alerts_found": alerts_count,
            "new_events": new_count,
            "event_types": event_types or [],
            "status": "scanning",
        }
        with status_lock:
            with open(STATUS_FILE, "w") as f:
                json.dump(status, f)
    except Exception:
        pass


def load_checkpoint():
    """Load checkpoint from file."""
    try:
        if os.path.exists(CHECKPOINT_FILE):
            with open(CHECKPOINT_FILE, "r") as f:
                return json.load(f)
    except Exception:
        pass
    return {"cycle": 0, "scanned": {}}


def save_checkpoint(cycle: int, scanned: dict):
    """Save checkpoint to file (thread-safe)."""
    try:
        checkpoint = {
            "cycle": cycle,
            "scanned": scanned,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        with checkpoint_lock:
            with open(CHECKPOINT_FILE, "w") as f:
                json.dump(checkpoint, f)
    except Exception:
        pass


def resolve_web_port(port: int, auto_port: bool) -> int:
    """Return the requested port or the next available local port."""
    if not auto_port:
        return port

    from ops_diagnostics import find_available_port

    return find_available_port(port)


from utils import generate_event_hash  # noqa: E402


def process_alert(alert: dict, grid_cell: str) -> dict:
    """Process a Waze alert into event format."""
    username = alert.get("reportBy", "anonymous")
    latitude = alert.get("latitude", 0.0)
    longitude = alert.get("longitude", 0.0)
    timestamp_ms = alert.get("pubMillis", int(time.time() * 1000))
    report_type = alert.get("type", "UNKNOWN")
    subtype = alert.get("subtype")

    timestamp_utc = datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).isoformat()

    return {
        "event_hash": generate_event_hash(username, latitude, longitude, timestamp_ms, report_type),
        "username": username,
        "latitude": latitude,
        "longitude": longitude,
        "timestamp_utc": timestamp_utc,
        "timestamp_ms": timestamp_ms,
        "report_type": report_type,
        "subtype": subtype,
        "raw_json": json.dumps(alert),
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "grid_cell": grid_cell,
    }


class RegionScanner:
    """Scanner for a specific region."""

    def __init__(
        self, name: str, config_path: str, db, client, logger, threads_per_region: int = 1
    ):
        self.name = name
        self.config_path = config_path
        self.db = db
        self.client = client
        self.logger = logger
        self.threads_per_region = threads_per_region
        self.cells_by_priority = {}
        self._load_cells()

    def _load_cells(self):
        with open(self.config_path) as f:
            config = yaml.safe_load(f)

        for cell in config.get("grid_cells", []):
            p = cell.get("priority", 2)
            if p not in self.cells_by_priority:
                self.cells_by_priority[p] = []
            self.cells_by_priority[p].append(cell)

    def get_cell_counts(self) -> dict:
        return {p: len(cells) for p, cells in self.cells_by_priority.items()}

    def scan(
        self,
        priority: int,
        running_flag: Callable[[], bool],
        already_scanned: set[str] | None = None,
        on_cell_scanned: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Scan cells of given priority, skipping already-scanned cells."""
        cells = self.cells_by_priority.get(priority, [])
        stats = {"requests": 0, "errors": 0, "events": 0, "cells": len(cells), "scanned_cells": []}
        total_cells = len(cells)
        already_scanned = already_scanned or set()

        # Filter out already-scanned cells
        remaining_cells = [
            (idx, cell) for idx, cell in enumerate(cells, 1) if cell["name"] not in already_scanned
        ]

        if len(remaining_cells) < len(cells):
            skipped = len(cells) - len(remaining_cells)
            console.print(
                f"  [dim]Resuming: skipping {skipped} cells, {len(remaining_cells)} remaining[/dim]"
            )

        # Use parallel scanning if threads_per_region > 1
        if self.threads_per_region > 1:
            return self._scan_parallel(
                remaining_cells, total_cells, running_flag, on_cell_scanned, stats
            )
        else:
            return self._scan_sequential(
                remaining_cells, total_cells, running_flag, on_cell_scanned, stats
            )

    def _scan_cell(self, idx: int, cell: dict[str, Any], total_cells: int) -> dict[str, Any]:
        """Scan a single cell and return results."""
        cell_name = cell["name"]
        country = cell.get("country", "??")
        result = {
            "requests": 1,
            "errors": 0,
            "events": 0,
            "cell_name": cell_name,
            "new_events": [],
            "alerts_count": 0,
        }

        try:
            alerts, _ = self.client.get_traffic_notifications(
                lat_top=cell["lat_top"],
                lat_bottom=cell["lat_bottom"],
                lon_left=cell["lon_left"],
                lon_right=cell["lon_right"],
            )
            result["alerts_count"] = len(alerts)

            for alert in alerts:
                event = process_alert(alert, cell_name)
                event["region"] = self.name
                if self.db.insert_event(event):
                    result["events"] += 1
                    result["new_events"].append(event)
                    self.db.upsert_tracked_user(event["username"], event["timestamp_utc"])

            result["idx"] = idx
            result["total_cells"] = total_cells
            result["country"] = country

        except Exception as e:
            result["errors"] = 1
            result["error_msg"] = str(e)
            result["idx"] = idx
            result["total_cells"] = total_cells

        return result

    def _process_cell_result(
        self, result: dict[str, Any], on_cell_scanned: Callable[[str], None] | None
    ) -> None:
        """Process and log cell scan result."""
        cell_name = result["cell_name"]

        if on_cell_scanned:
            on_cell_scanned(cell_name)

        if result["errors"] > 0:
            idx = result["idx"]
            tot = result["total_cells"]
            err = result.get("error_msg", "Unknown")
            console.print(f"  [bold red]ERROR[/bold red] [{idx:3}/{tot}] {cell_name:25} -> {err}")
            self.logger.error(f"ERROR [{idx:3}/{tot}] {cell_name:25} -> {err}")
            return

        # Log each new event individually
        for event in result["new_events"]:
            lat = event["latitude"]
            lon = event["longitude"]
            etype = event["report_type"]
            subtype = event.get("subtype") or ""
            user = event["username"][:20]

            style = EVENT_COLORS.get(etype, "info")
            subtype_str = f" ({subtype})" if subtype else ""

            line = Text()
            line.append("  + ", style="success")
            line.append(f"{etype:12}", style=style)
            line.append(" @ ", style="dim")
            line.append(f"{lat:9.5f}, {lon:10.5f}", style="cyan")
            line.append(subtype_str, style="dim")
            line.append(f" - {user}", style="dim white")
            console.print(line)
            self.logger.info(f"  + {etype:12} @ {lat:9.5f}, {lon:10.5f}{subtype_str} - {user}")

        # Write status for UI
        if result["events"] > 0:
            event_types = [e["report_type"] for e in result["new_events"]]
            write_status(
                region=self.name,
                cell_name=cell_name,
                country=result.get("country", "??"),
                cell_idx=result["idx"],
                total_cells=result["total_cells"],
                alerts_count=result["alerts_count"],
                new_count=result["events"],
                event_types=event_types,
            )

    def _scan_sequential(
        self,
        remaining_cells: list,
        total_cells: int,
        running_flag: Callable[[], bool],
        on_cell_scanned: Callable[[str], None] | None,
        stats: dict[str, Any],
    ) -> dict[str, Any]:
        """Scan cells sequentially."""
        for idx, cell in remaining_cells:
            if not running_flag():
                break

            result = self._scan_cell(idx, cell, total_cells)
            stats["requests"] += result["requests"]
            stats["errors"] += result["errors"]
            stats["events"] += result["events"]
            stats["scanned_cells"].append(result["cell_name"])

            self._process_cell_result(result, on_cell_scanned)

        return stats

    def _scan_parallel(
        self,
        remaining_cells: list,
        total_cells: int,
        running_flag: Callable[[], bool],
        on_cell_scanned: Callable[[str], None] | None,
        stats: dict[str, Any],
    ) -> dict[str, Any]:
        """Scan cells in parallel using ThreadPoolExecutor."""
        import threading

        stats_lock = threading.Lock()

        with ThreadPoolExecutor(max_workers=self.threads_per_region) as executor:
            futures = {}
            for idx, cell in remaining_cells:
                if not running_flag():
                    break
                future = executor.submit(self._scan_cell, idx, cell, total_cells)
                futures[future] = (idx, cell)

            for future in as_completed(futures):
                if not running_flag():
                    # Cancel remaining futures
                    for f in futures:
                        f.cancel()
                    break

                try:
                    result = future.result()
                    with stats_lock:
                        stats["requests"] += result["requests"]
                        stats["errors"] += result["errors"]
                        stats["events"] += result["events"]
                        stats["scanned_cells"].append(result["cell_name"])

                    self._process_cell_result(result, on_cell_scanned)
                except Exception as e:
                    idx, cell = futures[future]
                    with stats_lock:
                        stats["errors"] += 1
                        stats["scanned_cells"].append(cell["name"])
                    console.print(f"  [bold red]THREAD ERROR[/bold red] {cell['name']} -> {e}")

        return stats


class CLIWorldwideCollector:
    """Multi-threaded worldwide Waze data collector for CLI."""

    REGIONS = [
        ("europe", "config_europe.yaml", "./data/waze_europe.db"),
        ("americas", "config_americas.yaml", "./data/waze_americas.db"),
        ("asia", "config_asia.yaml", "./data/waze_asia.db"),
        ("oceania", "config_oceania.yaml", "./data/waze_oceania.db"),
        ("africa", "config_africa.yaml", "./data/waze_africa.db"),
    ]

    def __init__(self, web_port=None, regions=None, threads_per_region=1):
        self.running = False
        self.web_port = web_port
        self.selected_regions = regions  # None = all regions
        self.threads_per_region = threads_per_region
        self.scanners = {}
        self.databases = {}
        self.clients = {}
        self.logger: logging.Logger | None = None

    def _setup_logging(self):
        """Set up logging for the collector."""
        Path("logs").mkdir(exist_ok=True)

        # Create a dedicated logger (don't rely on basicConfig which only works once)
        self.logger = logging.getLogger("cli_collector")
        self.logger.setLevel(logging.INFO)

        # Clear any existing handlers
        self.logger.handlers.clear()

        # File handler - always write to log file
        file_handler = logging.FileHandler("logs/cli_collector.log")
        file_handler.setFormatter(
            logging.Formatter(
                "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
            )
        )
        self.logger.addHandler(file_handler)

        # Console handler - for interactive mode
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(
            logging.Formatter(
                "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
            )
        )
        self.logger.addHandler(console_handler)

        # Prevent propagation to root logger
        self.logger.propagate = False

    def log(self, msg, level="info"):
        """Log message to both file and console."""
        if self.logger is None:
            return
        if level == "info":
            self.logger.info(msg)
        elif level == "error":
            self.logger.error(msg)
        elif level == "warning":
            self.logger.warning(msg)

    def _generate_configs(self):
        """Generate regional configs if they don't exist."""
        config_generators = [
            ("europe", "europe_grid", "save_europe_config"),
            ("americas", "americas_grid", "save_americas_config"),
            ("asia", "asia_grid", "save_asia_config"),
            ("oceania", "oceania_grid", "save_oceania_config"),
            ("africa", "africa_grid", "save_africa_config"),
        ]

        for region_name, module_name, func_name in config_generators:
            config_file = f"config_{region_name}.yaml"
            if not os.path.exists(config_file):
                console.print(f"[dim]Generating {config_file}...[/dim]")
                try:
                    module = __import__(module_name)
                    getattr(module, func_name)()
                except ImportError:
                    console.print(
                        f"[yellow]Could not import {module_name}, skipping {region_name}[/yellow]"
                    )

    def _save_pid(self):
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))

    def _remove_pid(self):
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)

    @staticmethod
    def get_pid():
        if os.path.exists(PID_FILE):
            try:
                with open(PID_FILE) as f:
                    pid = int(f.read().strip())
                os.kill(pid, 0)
                return pid
            except (OSError, ValueError):
                return None
        return None

    def _start_web_server(self):
        """Start Flask web server in a background thread."""

        def run_flask():
            # Suppress Flask's default logging
            import logging as flask_logging

            flask_log = flask_logging.getLogger("werkzeug")
            flask_log.setLevel(flask_logging.WARNING)

            # Add project root to path for web module import
            project_root = os.path.dirname(os.path.abspath(__file__))
            if project_root not in sys.path:
                sys.path.insert(0, project_root)
            from web.app import app

            app.run(
                host=DEFAULT_WEB_HOST,
                port=self.web_port,
                debug=False,
                threaded=True,
                use_reloader=False,
            )

        web_thread = threading.Thread(target=run_flask, daemon=True)
        web_thread.start()
        url = f"http://localhost:{self.web_port}"
        console.print(
            f"[bold green]Web UI started at[/bold green]"
            f" [bold underline blue]{url}[/bold underline blue]"
        )
        return web_thread

    def run(self):
        """Main worldwide collection loop."""
        from database import Database
        from waze_client import WazeClient

        self._setup_logging()

        # Create directories
        Path("data").mkdir(exist_ok=True)
        Path("logs").mkdir(exist_ok=True)

        # Generate configs
        self._generate_configs()

        # Start web server if requested
        if self.web_port:
            self._start_web_server()

        # Filter regions if specified
        regions_to_scan = self.REGIONS
        if self.selected_regions:
            regions_to_scan = [r for r in self.REGIONS if r[0] in self.selected_regions]

        # Initialize scanners - Rich banner
        console.print()
        console.print(
            Panel.fit(
                "[bold white]WAZE WORLDWIDE COLLECTOR[/bold white]",
                border_style="blue",
                padding=(0, 2),
            )
        )
        console.print()

        total_p1 = 0
        total_p3 = 0

        for region_name, config_path, db_path in regions_to_scan:
            if not os.path.exists(config_path):
                console.print(
                    f"[yellow]Config not found: {config_path}, skipping {region_name}[/yellow]"
                )
                continue

            db = Database(db_path, check_same_thread=False)
            client = WazeClient()

            scanner = RegionScanner(
                region_name, config_path, db, client, self.logger, self.threads_per_region
            )
            self.scanners[region_name] = scanner
            self.databases[region_name] = db
            self.clients[region_name] = client

            counts = scanner.get_cell_counts()
            p1 = counts.get(1, 0)
            p3 = counts.get(3, 0)
            total_p1 += p1
            total_p3 += p3

        # Create Rich table for regions
        region_table = Table(box=box.ROUNDED, show_header=True, header_style="bold")
        region_table.add_column("Region", style="bold")
        region_table.add_column("P1 (Cities)", justify="right", style="cyan")
        region_table.add_column("P3 (Coverage)", justify="right", style="yellow")
        region_table.add_column("Total", justify="right", style="green")

        for region_name in self.scanners:
            counts = self.scanners[region_name].get_cell_counts()
            p1 = counts.get(1, 0)
            p3 = counts.get(3, 0)
            region_style = REGION_COLORS.get(region_name, "white")
            region_table.add_row(
                Text(region_name.upper(), style=region_style), str(p1), str(p3), str(p1 + p3)
            )

        region_table.add_row("", "", "", "", style="dim")
        region_table.add_row(
            Text("TOTAL", style="bold white"),
            Text(str(total_p1), style="bold cyan"),
            Text(str(total_p3), style="bold yellow"),
            Text(str(total_p1 + total_p3), style="bold green"),
        )
        console.print(region_table)
        console.print()

        # Strategy info
        strategy_text = Text()
        strategy_text.append("Collection Strategy ", style="bold")
        strategy_text.append("(MULTITHREADED)\n", style="bold cyan")
        strategy_text.append(
            "  • All regions scanned in PARALLEL for P1 (city) scans\n", style="dim"
        )
        strategy_text.append(
            "  • Full P3 (coverage) scan every 10 cycles (parallel)\n", style="dim"
        )
        strategy_text.append("  • 10 second pause between cycles\n", style="dim")
        if self.web_port:
            strategy_text.append("  • Web UI at ", style="dim")
            strategy_text.append(f"http://localhost:{self.web_port}", style="bold underline blue")
        console.print(strategy_text)
        console.print()

        self.running = True
        self._save_pid()

        # Log startup
        self.log(f"Worldwide collector started (PID {os.getpid()})")

        def handle_signal(_signum, _frame):
            console.print("\n[bold yellow]Shutdown signal received...[/bold yellow]")
            self.log("Shutdown signal received...")
            self.running = False

        signal.signal(signal.SIGINT, handle_signal)
        signal.signal(signal.SIGTERM, handle_signal)

        region_names = list(self.scanners.keys())

        if not region_names:
            console.print(
                "[bold red]Error:[/bold red] No regions configured."
                " Add regions using 'waze region add <name>'"
            )
            self.log("Fatal error: no regions configured")
            return

        # Log startup info after confirming we have regions
        self.log(f"Scanning {len(region_names)} regions: {', '.join(region_names)}")
        if self.web_port:
            self.log(f"Web UI at http://localhost:{self.web_port}")

        # Load checkpoint
        checkpoint = load_checkpoint()
        cycle = checkpoint.get("cycle", 0)
        scanned_cells = checkpoint.get("scanned", {})

        if cycle > 0:
            console.print(f"[bold yellow]Resuming from checkpoint:[/bold yellow] cycle {cycle}")

        def scan_region(
            region_name: str, priority: int, today: str, already_scanned: set, checkpoint_key: str
        ) -> dict:
            """Scan a single region (runs in thread)."""
            scanner = self.scanners[region_name]
            db = self.databases[region_name]

            p_count = scanner.get_cell_counts().get(priority, 0)
            if p_count == 0:
                return {
                    "region": region_name,
                    "events": 0,
                    "errors": 0,
                    "requests": 0,
                    "cells": 0,
                    "scanned_cells": [],
                }

            def on_cell_scanned(cell_name):
                with checkpoint_lock:
                    if checkpoint_key not in scanned_cells:
                        scanned_cells[checkpoint_key] = []
                    scanned_cells[checkpoint_key].append(cell_name)
                save_checkpoint(cycle, scanned_cells)

            stats = scanner.scan(priority, lambda: self.running, already_scanned, on_cell_scanned)

            db.update_daily_stats(
                date=today,
                events=stats["events"],
                requests=stats["requests"],
                errors=stats["errors"],
                cells=stats["cells"],
            )

            return {"region": region_name, **stats}

        try:
            while self.running:
                cycle += 1
                today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

                console.print()
                console.rule(f"[bold]CYCLE {cycle}[/bold] [dim](PARALLEL MODE)[/dim]", style="blue")

                # Parallel P1 scan
                n_regions = len(region_names)
                console.print(
                    f"[dim]Starting parallel P1 scan across[/dim]"
                    f" [bold cyan]{n_regions}[/bold cyan]"
                    f" [dim]regions...[/dim]"
                )
                total_events = 0
                total_errors = 0
                cycle_complete = True

                with ThreadPoolExecutor(max_workers=len(region_names)) as executor:
                    futures = {}
                    for region in region_names:
                        key = f"{region}_p1"
                        already_scanned = set(scanned_cells.get(key, []))
                        futures[
                            executor.submit(scan_region, region, 1, today, already_scanned, key)
                        ] = (region, key)

                    for future in as_completed(futures):
                        region, key = futures[future]
                        try:
                            result = future.result()
                            total_events += result["events"]
                            total_errors += result["errors"]

                            if result["events"] > 0 or result["errors"] > 0:
                                region_style = REGION_COLORS.get(region, "white")
                                line = Text()
                                line.append("  [", style="dim")
                                line.append(region.upper(), style=region_style)
                                line.append("] ", style="dim")
                                line.append(
                                    f"+{result['events']}",
                                    style="bold green" if result["events"] > 0 else "dim",
                                )
                                line.append(" events", style="dim")
                                if result["errors"] > 0:
                                    line.append(f", {result['errors']} errors", style="bold red")
                                console.print(line)
                        except Exception as e:
                            console.print(
                                f"  [bold red][{region.upper()}] Thread error: {e}[/bold red]"
                            )
                            cycle_complete = False

                summary_line = Text()
                summary_line.append("P1 cycle complete: ", style="bold")
                summary_line.append(f"+{total_events}", style="bold green")
                summary_line.append(" total events", style="dim")
                if total_errors > 0:
                    summary_line.append(f", {total_errors} errors", style="bold red")
                console.print(summary_line)
                self.log(
                    f"Cycle {cycle} P1 complete: +{total_events} events, {total_errors} errors"
                )

                if cycle_complete:
                    for region in region_names:
                        scanned_cells.pop(f"{region}_p1", None)
                    save_checkpoint(cycle, scanned_cells)

                # Full coverage scan every 10 cycles
                if cycle % 10 == 0 and self.running:
                    console.print()
                    console.rule(
                        "[bold yellow]FULL COVERAGE SCAN[/bold yellow] [dim](PARALLEL)[/dim]",
                        style="yellow",
                    )
                    total_p3_events = 0

                    with ThreadPoolExecutor(max_workers=len(region_names)) as executor:
                        futures = {}
                        for region in region_names:
                            key = f"{region}_p3"
                            already_scanned = set(scanned_cells.get(key, []))
                            futures[
                                executor.submit(scan_region, region, 3, today, already_scanned, key)
                            ] = (region, key)

                        for future in as_completed(futures):
                            region, key = futures[future]
                            try:
                                result = future.result()
                                total_p3_events += result["events"]

                                if result["events"] > 0:
                                    region_style = REGION_COLORS.get(region, "white")
                                    line = Text()
                                    line.append("  [", style="dim")
                                    line.append(region.upper(), style=region_style)
                                    line.append("] ", style="dim")
                                    line.append(f"+{result['events']}", style="bold green")
                                    line.append(" events", style="dim")
                                    console.print(line)
                            except Exception as e:
                                console.print(
                                    f"  [bold red][{region.upper()}] Thread error: {e}[/bold red]"
                                )

                    p3_summary = Text()
                    p3_summary.append("P3 coverage complete: ", style="bold")
                    p3_summary.append(f"+{total_p3_events}", style="bold green")
                    p3_summary.append(" total events", style="dim")
                    console.print(p3_summary)

                    for region in region_names:
                        scanned_cells.pop(f"{region}_p3", None)
                    save_checkpoint(cycle, scanned_cells)

                # Print summary every 5 cycles
                if cycle % 5 == 0:
                    console.print()
                    console.rule("[bold]DATABASE SUMMARY[/bold]", style="green")

                    summary_table = Table(box=box.SIMPLE, show_header=True, header_style="bold dim")
                    summary_table.add_column("Region", style="bold")
                    summary_table.add_column("Events", justify="right", style="green")
                    summary_table.add_column("Users", justify="right", style="cyan")

                    for region_name, db in self.databases.items():
                        result = db.execute(
                            "SELECT COUNT(*) as events,"
                            " COUNT(DISTINCT username) as users"
                            " FROM events"
                        ).fetchone()
                        region_style = REGION_COLORS.get(region_name, "white")
                        summary_table.add_row(
                            Text(region_name.upper(), style=region_style),
                            f"{result[0]:,}",
                            f"{result[1]:,}",
                        )
                    console.print(summary_table)

                if self.running:
                    time.sleep(10)

        except Exception as e:
            console.print(f"[bold red]Fatal error: {e}[/bold red]")
            if self.logger is not None:
                self.logger.error(f"Fatal error: {e}", exc_info=True)
            raise
        finally:
            self._remove_pid()
            for db in self.databases.values():
                db.close()
            console.print("[bold green]Collector stopped.[/bold green]")


# === Collection Commands ===


@cli.command()
@click.option("--web", "-w", is_flag=True, help="Also start the web UI")
@click.option("--port", "-p", default=5000, help="Web UI port (default: 5000)")
@click.option("--auto-port", is_flag=True, help="Find a free port starting at --port")
@click.option("--region", "-r", multiple=True, help="Specific regions to scan (can be repeated)")
def collect(web, port, auto_port, region):
    """Start worldwide multi-threaded data collection.

    This runs the full worldwide collector which scans all continents
    in parallel. Use --web to also start the visualization UI.

    Examples:
        waze collect                    # Collect from all regions
        waze collect --web              # Collect + web UI on port 5000
        waze collect --web --port 8080  # Web UI on port 8080
        waze collect -r europe -r asia  # Only Europe and Asia
    """
    pid = CLIWorldwideCollector.get_pid()
    if pid:
        click.echo(f"Collector already running (PID {pid})")
        click.echo("Use 'waze logs' to watch live output")
        click.echo("Use 'waze stop --worldwide' to stop it")
        return

    resolved_port = resolve_web_port(port, auto_port) if web else port
    web_port = resolved_port if web else None
    selected_regions = list(region) if region else None

    click.echo("Starting worldwide collector...")
    if web_port:
        if auto_port and resolved_port != port:
            click.echo(f"Port {port} is busy, using {resolved_port} instead")
        click.echo(f"Web UI will be available at http://localhost:{web_port}")

    collector = CLIWorldwideCollector(web_port=web_port, regions=selected_regions)
    collector.run()


@cli.command()
@click.option("-n", "--lines", default=50, help="Number of lines to show initially")
@click.option(
    "-f/-F", "--follow/--no-follow", default=True, help="Follow log output (default: follow)"
)
def logs(lines, follow):
    """Watch live collector logs.

    Connect to a running collector and watch its output in real-time.

    Examples:
        waze logs              # Follow live logs
        waze logs -n 100       # Show last 100 lines, then follow
        waze logs -F           # Show recent logs and exit (no follow)
    """
    import subprocess

    from collector import Collector

    # Check for running collectors and determine log file
    worldwide_pid = CLIWorldwideCollector.get_pid()
    simple_pid = Collector.get_pid()

    log_file = None
    pid = None
    collector_type = None

    if worldwide_pid:
        pid = worldwide_pid
        log_file = "logs/cli_collector.log"
        collector_type = "worldwide"
    elif simple_pid:
        pid = simple_pid
        log_file = "logs/collector.log"
        collector_type = "madrid"

    if not pid:
        click.echo("No collector is running.")
        click.echo("Start one with: waze start")

        # Try to find any existing log file (prefer worldwide first)
        for lf in ["logs/cli_collector.log", "logs/collector.log"]:
            if os.path.exists(lf):
                log_file = lf
                click.echo(f"\nShowing last {lines} lines from previous run ({lf}):\n")
                click.echo("-" * 60)
                break
        else:
            return
    else:
        click.echo(f"Connected to {collector_type} collector (PID {pid})")
        click.echo(f"Log file: {log_file}")
        click.echo("-" * 60)

    if not log_file or not os.path.exists(log_file):
        click.echo(f"Log file not found: {log_file}")
        return

    def colorize_log_line(line):
        """Colorize a log line using Rich."""
        import re

        line = line.rstrip()
        if not line:
            return

        # Parse event types and colorize
        text = Text()

        # Check for event line pattern: "  + TYPE @ coords - user"
        event_match = re.match(
            r"^(.*\[INFO\])\s+(\+)\s+(\w+)\s+(@)\s+([\d.-]+,\s*[\d.-]+)(.*)$", line
        )
        if event_match:
            prefix, plus, etype, at, coords, rest = event_match.groups()
            text.append(prefix + " ", style="dim")
            text.append(plus + " ", style="bold green")
            style = EVENT_COLORS.get(etype, "info")
            text.append(f"{etype:12}", style=style)
            text.append(f" {at} ", style="dim")
            text.append(coords, style="cyan")
            text.append(rest, style="dim")
            console.print(text)
            return

        # Check for cycle complete
        if "cycle complete" in line.lower() or "Cycle" in line:
            text.append(line, style="bold green")
            console.print(text)
            return

        # Check for errors
        if "[ERROR]" in line or "error" in line.lower():
            text.append(line, style="bold red")
            console.print(text)
            return

        # Check for startup/shutdown
        if "started" in line.lower() or "Scanning" in line or "Web UI" in line:
            text.append(line, style="bold cyan")
            console.print(text)
            return

        if "shutdown" in line.lower() or "stopped" in line.lower():
            text.append(line, style="bold yellow")
            console.print(text)
            return

        # Default
        console.print(line, style="dim")

    try:
        if follow:
            # Use tail -f to follow the log
            cmd = ["tail", "-n", str(lines), "-f", log_file]
            process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            )

            try:
                if process.stdout is not None:
                    for line in process.stdout:
                        colorize_log_line(line)
            except KeyboardInterrupt:
                process.terminate()
                console.print("\n[bold yellow]Disconnected from logs.[/bold yellow]")
        else:
            # Just show last N lines
            cmd = ["tail", "-n", str(lines), log_file]
            result = subprocess.run(cmd, capture_output=True, text=True)
            for line in result.stdout.split("\n"):
                colorize_log_line(line)

    except Exception as e:
        console.print(f"[bold red]Error reading logs: {e}[/bold red]")


@cli.command()
@click.option("--madrid", "-m", is_flag=True, help="Start Madrid-only collector (legacy)")
@click.option("--europe", is_flag=True, help="Start Europe-wide collector (legacy)")
@click.option("--web", "-w", is_flag=True, default=True, help="Start the web UI (default: enabled)")
@click.option("--no-web", is_flag=True, help="Disable web UI")
@click.option("--port", "-p", default=5000, help="Web UI port (default: 5000)")
@click.option("--auto-port", is_flag=True, help="Find a free port starting at --port")
@click.option("--background", "-b", is_flag=True, help="Run in background (daemonize)")
@click.option("--region", "-r", multiple=True, help="Specific regions to scan (can be repeated)")
@click.option(
    "--threads", "-t", default=4, help="Threads per region for parallel cell scanning (default: 4)"
)
def start(madrid, europe, web, no_web, port, auto_port, background, region, threads):
    """Start the worldwide collector daemon.

    By default starts the worldwide multi-threaded collector with web UI.

    Examples:
        waze start                    # Start worldwide collector + web UI
        waze start --background       # Run in background
        waze start -b                 # Shorthand for background
        waze start --no-web           # Without web UI
        waze start -r europe -r asia  # Only specific regions
        waze start --madrid           # Legacy: Madrid-only collector
    """
    # Resolve web flag
    enable_web = web and not no_web
    resolved_port = resolve_web_port(port, auto_port) if enable_web else port
    web_port = resolved_port if enable_web else None

    if background:
        import subprocess

        cmd = [sys.executable, __file__, "start"]
        if madrid:
            cmd.append("--madrid")
        elif europe:
            cmd.append("--europe")
        if enable_web:
            cmd.extend(["--web", "--port", str(resolved_port)])
        else:
            cmd.append("--no-web")
        for r in region:
            cmd.extend(["--region", r])
        cmd.extend(["--threads", str(threads)])
        # Launch detached process
        Path("logs").mkdir(exist_ok=True)
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        click.echo("Collector started in background")
        if enable_web:
            if auto_port and resolved_port != port:
                click.echo(f"Port {port} is busy, using {resolved_port} instead")
            click.echo(f"Web UI available at http://localhost:{resolved_port}")
        click.echo("Use 'waze logs' to watch output or 'waze stop' to stop")
        return

    if madrid:
        # Legacy Madrid-only collector
        from collector import Collector

        pid = Collector.get_pid()
        if pid:
            click.echo(f"Madrid collector already running (PID {pid})")
            return
        click.echo("Starting Madrid collector...")
        collector = Collector(web_port=web_port)
        if enable_web:
            if auto_port and resolved_port != port:
                click.echo(f"Port {port} is busy, using {resolved_port} instead")
            click.echo(f"Web UI will be available at http://localhost:{resolved_port}")
        collector.run()
    elif europe:
        # Legacy Europe collector
        from collector_europe import EuropeCollector

        pid = EuropeCollector.get_pid()
        if pid:
            click.echo(f"Europe collector already running (PID {pid})")
            return
        click.echo("Starting Europe collector...")
        collector = EuropeCollector()
        collector.run()
    else:
        # Default: Worldwide collector
        pid = CLIWorldwideCollector.get_pid()
        if pid:
            click.echo(f"Worldwide collector already running (PID {pid})")
            click.echo("Use 'waze logs' to watch live output")
            click.echo("Use 'waze stop' to stop it")
            return

        selected_regions = list(region) if region else None
        click.echo(f"Starting worldwide collector with {threads} threads per region...")
        if enable_web:
            if auto_port and resolved_port != port:
                click.echo(f"Port {port} is busy, using {resolved_port} instead")
            click.echo(f"Web UI will be available at http://localhost:{resolved_port}")
        collector = CLIWorldwideCollector(
            web_port=web_port, regions=selected_regions, threads_per_region=threads
        )
        collector.run()


@cli.command()
@click.option("--madrid", "-m", is_flag=True, help="Stop Madrid-only collector")
@click.option("--europe", is_flag=True, help="Stop Europe-wide collector")
def stop(madrid, europe):
    """Stop the collector daemon.

    By default stops any running collector (worldwide first, then madrid).
    """
    from collector import Collector

    if madrid:
        pid = Collector.get_pid()
        if not pid:
            click.echo("Madrid collector is not running")
            return
        _stop_script_pid(pid, "Madrid collector", "collector.pid", "collector.py")
    elif europe:
        from collector_europe import EuropeCollector

        pid = EuropeCollector.get_pid()
        if not pid:
            click.echo("Europe collector is not running")
            return
        _stop_script_pid(pid, "Europe collector", "collector_europe.pid", "collector_europe.py")
    else:
        # Default: stop worldwide first, then madrid if no worldwide running
        worldwide_pid = CLIWorldwideCollector.get_pid()
        madrid_pid = Collector.get_pid()

        if worldwide_pid:
            _stop_worldwide_pid(worldwide_pid)
        elif madrid_pid:
            _stop_script_pid(madrid_pid, "Madrid collector", "collector.pid", "collector.py")
        else:
            click.echo("No collector is running")


@cli.command()
@click.option("--all", "-a", "show_all", is_flag=True, help="Show all regional databases")
def status(show_all):
    """Show collector status and database summary."""
    from collector import Collector

    # Check all collector types
    worldwide_pid = CLIWorldwideCollector.get_pid()
    madrid_pid = Collector.get_pid()

    click.echo("=== Collector Status ===")
    click.echo(
        f"Worldwide: {'Running (PID ' + str(worldwide_pid) + ')' if worldwide_pid else 'Stopped'}"
    )
    click.echo(f"Madrid:    {'Running (PID ' + str(madrid_pid) + ')' if madrid_pid else 'Stopped'}")

    # Check for Europe collector
    try:
        from collector_europe import EuropeCollector

        europe_pid = EuropeCollector.get_pid()
        click.echo(
            f"Europe:    {'Running (PID ' + str(europe_pid) + ')' if europe_pid else 'Stopped'}"
        )
    except ImportError:
        pass

    click.echo()

    if show_all:
        # Show all regional databases
        click.echo("=== Regional Database Summary ===")
        total_events = 0
        all_users = set()
        first_event = None
        last_event = None
        all_types = {}

        dbs = get_all_dbs()
        if not dbs:
            click.echo("No regional databases found")
            return

        table = []
        for region, db in dbs:
            try:
                row = db.execute("""
                    SELECT COUNT(*) as count,
                           COUNT(DISTINCT username) as users,
                           MIN(timestamp_utc) as first_event,
                           MAX(timestamp_utc) as last_event
                    FROM events
                """).fetchone()

                events = row["count"] or 0
                users = row["users"] or 0
                total_events += events

                # Get unique users
                user_rows = db.execute("SELECT DISTINCT username FROM events").fetchall()
                for u in user_rows:
                    all_users.add(u["username"])

                # Get event types
                type_rows = db.execute("""
                    SELECT report_type, COUNT(*) as count FROM events GROUP BY report_type
                """).fetchall()
                for tr in type_rows:
                    t = tr["report_type"]
                    all_types[t] = all_types.get(t, 0) + tr["count"]

                if row["first_event"]:
                    if first_event is None or row["first_event"] < first_event:
                        first_event = row["first_event"]
                if row["last_event"]:
                    if last_event is None or row["last_event"] > last_event:
                        last_event = row["last_event"]

                table.append(
                    [
                        region.upper(),
                        f"{events:,}",
                        f"{users:,}",
                        row["first_event"][:10] if row["first_event"] else "N/A",
                        row["last_event"][:10] if row["last_event"] else "N/A",
                    ]
                )

                db.close()
            except Exception as e:
                table.append([region.upper(), "Error", str(e)[:30], "", ""])

        click.echo(tabulate(table, headers=["Region", "Events", "Users", "First", "Last"]))

        click.echo("\n=== Totals ===")
        click.echo(f"Total events: {total_events:,}")
        click.echo(f"Unique users: {len(all_users):,}")
        if first_event and last_event:
            click.echo(f"Time range: {first_event[:19]} -> {last_event[:19]}")

        if all_types:
            click.echo("\nBy type (all regions):")
            for t, count in sorted(all_types.items(), key=lambda x: -x[1])[:10]:
                pct = count / total_events * 100 if total_events else 0
                click.echo(f"  {t:12} {count:>8,} ({pct:.1f}%)")
    else:
        # Show default Madrid database (legacy behavior)
        config = load_config()
        click.echo(f"Database: {config['database_path']}")
        click.echo(f"Polling interval: {config.get('polling_interval_seconds', 300)}s")
        click.echo()

        if os.path.exists(config["database_path"]):
            from analysis import get_stats

            db = get_db()
            stats = get_stats(db)

            click.echo(f"Total events: {stats['total_events']:,}")
            click.echo(f"Unique users: {stats['unique_users']:,}")

            if stats["first_event"]:
                click.echo(f"Time range: {stats['first_event'][:19]} -> {stats['last_event'][:19]}")

            if stats["by_type"]:
                click.echo("\nBy type:")
                for t, count in sorted(stats["by_type"].items(), key=lambda x: -x[1]):
                    pct = count / stats["total_events"] * 100 if stats["total_events"] else 0
                    click.echo(f"  {t:12} {count:>6,} ({pct:.1f}%)")

            db.close()
        else:
            click.echo("No data collected yet")

        click.echo("\nTip: Use 'waze status --all' to see all regional databases")


@cli.command()
@click.option("--port", "-p", default=5000, help="Port to inspect for local web UI availability")
@click.option(
    "--api-url",
    default=None,
    help="Explicit API base URL to probe (e.g. http://localhost:5001)",
)
@click.option(
    "--live-check/--no-live-check",
    default=True,
    help="Probe the local API as part of diagnostics",
)
@click.option("--json", "json_output", is_flag=True, help="Shortcut for --format json")
@click.option("--format", "fmt", type=click.Choice(["text", "json"]), default="text")
def doctor(port, api_url, live_check, json_output, fmt):
    """Diagnose local runtime readiness and recommend next steps."""
    from ops_diagnostics import build_doctor_report, render_doctor_report

    if json_output:
        fmt = "json"

    report = build_doctor_report(port=port, api_url=api_url, live_check=live_check)

    if fmt == "json":
        click.echo(json.dumps(report, indent=2))
        return

    click.echo(render_doctor_report(report))


@cli.command()
@click.option(
    "--port",
    "-p",
    default=5000,
    help="Port to use when launching the local web UI",
)
@click.option(
    "--auto-port/--no-auto-port",
    default=True,
    help="Find a free port starting at --port before launching the web UI",
)
@click.option(
    "--check-tui/--no-check-tui",
    default=False,
    help="Also build and launch-check the TUI",
)
@click.option(
    "--output",
    type=click.Path(),
    default=None,
    help="Optional file path for the report",
)
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["text", "json", "markdown"]),
    default="text",
)
def smoke(port, auto_port, check_tui, output, fmt):
    """Run a bounded README-style smoke walkthrough."""
    from smoke_test import (
        build_smoke_report,
        render_smoke_report,
        render_smoke_report_markdown,
        save_smoke_report,
    )

    report = build_smoke_report(
        project_root=Path(__file__).resolve().parent,
        port=port,
        auto_port=auto_port,
        include_tui=check_tui,
    )

    if output:
        save_smoke_report(report, output, fmt)

    if fmt == "json":
        click.echo(json.dumps(report, indent=2))
    elif fmt == "markdown":
        click.echo(render_smoke_report_markdown(report))
    else:
        click.echo(render_smoke_report(report))

    if not report["ok"]:
        raise click.ClickException("Smoke walkthrough reported failures.")


# === Data Exploration Commands ===


@cli.command()
def stats():
    """Show summary statistics."""
    from analysis import get_stats

    db = get_db()
    s = get_stats(db)

    click.echo(f"Total events: {s['total_events']:,}")
    click.echo(f"Unique users: {s['unique_users']:,}")

    if s["first_event"]:
        click.echo(f"First event: {s['first_event'][:19]}")
        click.echo(f"Last event: {s['last_event'][:19]}")

    if s["by_type"]:
        click.echo("\nBy type:")
        for t, count in sorted(s["by_type"].items(), key=lambda x: -x[1]):
            pct = count / s["total_events"] * 100 if s["total_events"] else 0
            click.echo(f"  {t:12} {count:>6,} ({pct:.1f}%)")

    db.close()


@cli.command()
@click.option("-n", "--limit", default=20, help="Number of events to show")
def recent(limit):
    """Show recent events."""
    from analysis import get_recent_events

    db = get_db()
    events = get_recent_events(db, limit)

    if not events:
        click.echo("No events found")
        return

    table = []
    for e in events:
        table.append(
            [
                e["timestamp_utc"][:19],
                e["username"][:20],
                e["report_type"],
                f"{e['latitude']:.4f}",
                f"{e['longitude']:.4f}",
            ]
        )

    click.echo(tabulate(table, headers=["Time", "User", "Type", "Lat", "Lon"]))
    db.close()


@cli.command()
@click.option("-u", "--username", help="Filter by username")
@click.option("-t", "--type", "report_type", help="Filter by report type")
@click.option("--since", help="Time filter (e.g., '2h', '1d')")
@click.option("-n", "--limit", default=50, help="Max results")
def search(username, report_type, since, limit):
    """Search events with filters."""
    db = get_db()

    query = "SELECT * FROM events WHERE 1=1"
    params = []

    if username:
        query += " AND username = ?"
        params.append(username)

    if report_type:
        query += " AND report_type = ?"
        params.append(report_type.upper())

    if since:
        # Parse time filter
        unit = since[-1]
        value = int(since[:-1])
        if unit == "h":
            delta = timedelta(hours=value)
        elif unit == "d":
            delta = timedelta(days=value)
        elif unit == "m":
            delta = timedelta(minutes=value)
        else:
            click.echo(f"Unknown time unit: {unit}")
            return

        cutoff = datetime.now(timezone.utc) - delta
        query += " AND timestamp_utc >= ?"
        params.append(cutoff.isoformat())

    query += " ORDER BY timestamp_ms DESC LIMIT ?"
    params.append(limit)

    rows = db.execute(query, tuple(params)).fetchall()

    if not rows:
        click.echo("No events found")
        return

    table = []
    for r in rows:
        table.append(
            [
                r["timestamp_utc"][:19],
                r["username"][:20],
                r["report_type"],
                f"{r['latitude']:.4f}",
                f"{r['longitude']:.4f}",
            ]
        )

    click.echo(tabulate(table, headers=["Time", "User", "Type", "Lat", "Lon"]))
    click.echo(f"\n{len(rows)} events found")
    db.close()


# === User Analysis Commands ===


@cli.command()
@click.option("-n", "--limit", default=50, help="Number of users to show")
def users(limit):
    """List users with event counts."""
    from analysis import get_users_summary

    db = get_db()
    user_list = get_users_summary(db, limit)

    if not user_list:
        click.echo("No users found")
        return

    table = []
    for u in user_list:
        table.append(
            [u["username"][:25], u["event_count"], u["first_seen"][:10], u["last_seen"][:10]]
        )

    click.echo(tabulate(table, headers=["Username", "Events", "First Seen", "Last Seen"]))
    db.close()


@cli.command()
@click.argument("username")
def profile(username):
    """Show detailed profile for a user."""
    from analysis import get_user_profile

    match, dbs = resolve_user_match(username)
    try:
        if not match:
            click.echo(f"User '{username}' not found")
            return

        p = get_user_profile(match["db"], username)
        if not p:
            click.echo(f"User '{username}' not found")
            return

        click.echo(f"User: {p['username']}")
        click.echo(f"Region: {match['region']}")
        click.echo(f"Events: {p['event_count']}")
        click.echo(f"First seen: {p['first_seen'][:19]}")
        click.echo(f"Last seen: {p['last_seen'][:19]}")
        click.echo(
            f"Center location: {p['center_location']['lat']:.4f}, {p['center_location']['lon']:.4f}"
        )

        click.echo("\nReport types:")
        for t, count in sorted(p["type_breakdown"].items(), key=lambda x: -x[1]):
            click.echo(f"  {t}: {count}")

        click.echo("\nRecent events:")
        table = []
        for e in p["events"][-10:]:
            table.append(
                [
                    e["timestamp_utc"][:19],
                    e["report_type"],
                    f"{e['latitude']:.4f}, {e['longitude']:.4f}",
                ]
            )
        click.echo(tabulate(table, headers=["Time", "Type", "Location"]))
    finally:
        close_dbs(dbs)


# === Export Commands ===


@cli.command()
@click.option("--format", "fmt", type=click.Choice(["csv", "geojson"]), default="csv")
@click.option("-o", "--output", help="Output file path")
def export(fmt, output):
    """Export events to CSV or GeoJSON."""
    import csv
    import json

    db = get_db()
    rows = db.execute("SELECT * FROM events ORDER BY timestamp_ms").fetchall()

    if not rows:
        click.echo("No events to export")
        return

    if not output:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output = f"exports/events_{timestamp}.{fmt}"

    os.makedirs(os.path.dirname(output) or ".", exist_ok=True)

    if fmt == "csv":
        with open(output, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(rows[0].keys())
            for row in rows:
                writer.writerow(tuple(row))

    elif fmt == "geojson":
        features = []
        for row in rows:
            features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [row["longitude"], row["latitude"]],
                    },
                    "properties": {
                        "username": row["username"],
                        "timestamp": row["timestamp_utc"],
                        "type": row["report_type"],
                        "subtype": row["subtype"],
                    },
                }
            )

        geojson = {"type": "FeatureCollection", "features": features}
        with open(output, "w") as f:
            json.dump(geojson, f)

    click.echo(f"Exported {len(rows)} events to {output}")
    db.close()


# === Report Command ===


@cli.command()
@click.argument("username")
@click.option("--format", "fmt", type=click.Choice(["html", "json"]), default="html")
@click.option("-o", "--output", type=click.Path(), default=None, help="Output file path")
def report(username, fmt, output):
    """Generate an OSINT intelligence report for a user."""
    from report_generator import generate_user_report, render_report_html

    match, dbs = resolve_user_match(username)
    fallback_db = None
    try:
        db = match["db"] if match else get_db()
        if match is None:
            fallback_db = db

        report_data = generate_user_report(username, db)
        if match:
            report_data.setdefault("region", match["region"])

        if fmt == "json":
            import json

            content = json.dumps(report_data, indent=2)
        else:
            content = render_report_html(report_data)

        if output:
            os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
            with open(output, "w") as f:
                f.write(content)
            click.echo(f"Report saved to {output}")
        else:
            click.echo(content)
    finally:
        close_dbs(dbs)
        if fallback_db is not None:
            try:
                fallback_db.close()
            except Exception:
                pass


# === Config Commands ===


@cli.command()
@click.option("--interval", type=int, help="Set polling interval in seconds")
def config(interval):
    """Show or modify configuration."""
    cfg = load_config()

    if interval:
        cfg["polling_interval_seconds"] = interval
        with open("config.yaml", "w") as f:
            yaml.dump(cfg, f, default_flow_style=False)
        click.echo(f"Polling interval set to {interval} seconds")
    else:
        click.echo(yaml.dump(cfg, default_flow_style=False))


# === Collection Stats Commands ===


@cli.command()
@click.option("-n", "--days", default=7, help="Number of days to show")
@click.option("--all", "-a", "show_all", is_flag=True, help="Show all regional databases")
def daily(days, show_all):
    """Show daily collection statistics."""
    if show_all:
        # Aggregate from all databases
        daily_stats = {}

        for region, db in get_all_dbs():
            try:
                stats = db.get_daily_stats(days)
                for s in stats:
                    date = s["date"]
                    if date not in daily_stats:
                        daily_stats[date] = {
                            "events": 0,
                            "users": set(),
                            "requests": 0,
                            "errors": 0,
                        }
                    daily_stats[date]["events"] += s.get("events_collected", 0)
                    daily_stats[date]["requests"] += s.get("api_requests", 0)
                    daily_stats[date]["errors"] += s.get("api_errors", 0)

                # Get unique users per day
                for date in daily_stats.keys():
                    user_rows = db.execute(
                        """
                        SELECT DISTINCT username FROM events
                        WHERE DATE(timestamp_utc) = ?
                    """,
                        (date,),
                    ).fetchall()
                    for u in user_rows:
                        daily_stats[date]["users"].add(u["username"])

                db.close()
            except Exception:
                pass

        if not daily_stats:
            click.echo("No daily stats recorded yet")
            return

        table = []
        for date in sorted(daily_stats.keys(), reverse=True):
            s = daily_stats[date]
            table.append(
                [
                    date,
                    f"{s['events']:,}",
                    f"{len(s['users']):,}",
                    f"{s['requests']:,}",
                    f"{s['errors']:,}",
                ]
            )

        click.echo("=== Worldwide Daily Statistics ===")
        click.echo(tabulate(table, headers=["Date", "Events", "Users", "Requests", "Errors"]))
    else:
        db = get_db()
        stats = db.get_daily_stats(days)

        if not stats:
            click.echo("No daily stats recorded yet")
            click.echo("Tip: Use 'waze daily --all' to see all regional databases")
            return

        table = []
        for s in stats:
            table.append(
                [
                    s["date"],
                    f"{s['events_collected']:,}",
                    f"{s['unique_users']:,}",
                    f"{s['api_requests']:,}",
                    f"{s['api_errors']:,}",
                ]
            )

        click.echo(tabulate(table, headers=["Date", "Events", "Users", "Requests", "Errors"]))
        db.close()


@cli.command()
@click.option("--port", "-p", default=5000, help="Port to run the web UI on (default: 5000)")
@click.option("--auto-port", is_flag=True, help="Find a free port starting at --port")
@click.option(
    "--host",
    default=DEFAULT_WEB_HOST,
    show_default=True,
    help="Interface to bind (use 0.0.0.0 to expose the dashboard on your network)",
)
def web(port, auto_port, host):
    """Start the web visualization UI only (no collection).

    Use this to view collected data without running the collector.
    Binds to localhost by default; pass --host 0.0.0.0 to expose it.
    """
    resolved_port = resolve_web_port(port, auto_port)
    if auto_port and resolved_port != port:
        click.echo(f"Port {port} is busy, using {resolved_port} instead")
    click.echo(f"Starting web UI at http://{host}:{resolved_port}")
    click.echo("Press Ctrl+C to stop")

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "web"))
    from web.app import app

    app.run(host=host, port=resolved_port, debug=False, threaded=True)


@cli.command()
@click.option("--days", default=14, show_default=True, help="Days of history to generate")
@click.option("--seed", default=1337, show_default=True, help="Seed for reproducible data")
@click.option("--port", "-p", default=5000, help="Port to run the web UI on")
@click.option("--auto-port", is_flag=True, help="Find a free port starting at --port")
@click.option("--no-web", is_flag=True, help="Only seed the databases, do not start the web UI")
@click.option("--clear", is_flag=True, help="Remove the demo databases and exit")
@click.option("--force", is_flag=True, help="Overwrite existing collected data in data/")
@click.option("--host", default=DEFAULT_WEB_HOST, show_default=True, help="Interface to bind")
def demo(days, seed, port, auto_port, no_web, clear, force, host):
    """Seed a realistic synthetic dataset and launch the dashboard.

    Works offline when the Waze API is rate-limited or blocked. Generates
    commuters, night-owl reporters, travellers and carpooling pairs across
    27 cities on five continents so every analysis module has real signal.
    """
    from demo_data import clear_demo_databases, is_demo_dataset, seed_demo_databases

    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

    if clear:
        if not is_demo_dataset(data_dir) and not force:
            click.echo(
                "Refusing to delete data/ because it does not look like a demo dataset. "
                "Use --force to delete it anyway."
            )
            raise SystemExit(1)
        removed = clear_demo_databases(data_dir)
        click.echo(f"Removed {len(removed)} demo data file(s).")
        return

    has_existing = any(
        os.path.exists(os.path.join(data_dir, name))
        for name in (
            "waze_europe.db",
            "waze_americas.db",
            "waze_asia.db",
            "waze_oceania.db",
            "waze_africa.db",
        )
    )
    if has_existing and not is_demo_dataset(data_dir) and not force:
        click.echo(
            "Refusing to overwrite collected data in data/. "
            "Use --force to replace it with a demo dataset."
        )
        raise SystemExit(1)

    summary = seed_demo_databases(data_dir, seed=seed, days=days, reset=True)
    click.echo(
        f"Seeded {summary['total_events']:,} events from {summary['total_users']} users "
        f"over {days} days (seed {seed}) into {data_dir}"
    )
    for region, stats in summary["regions"].items():
        click.echo(f"  {region.upper():10} {stats['events']:>7,} events  {stats['users']:>4} users")
    by_type = ", ".join(f"{t} {c:,}" for t, c in summary["by_type"].items())
    click.echo(f"  Types: {by_type}")

    if no_web:
        click.echo("Run 'waze web' to open the dashboard.")
        return

    resolved_port = resolve_web_port(port, auto_port)
    if auto_port and resolved_port != port:
        click.echo(f"Port {port} is busy, using {resolved_port} instead")
    click.echo(f"Starting web UI at http://{host}:{resolved_port}")
    click.echo("Press Ctrl+C to stop")

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "web"))
    from web.app import app

    app.run(host=host, port=resolved_port, debug=False, threaded=True)


@cli.command()
def summary():
    """Show overall collection summary (all regions)."""
    total_events = 0
    all_users = set()
    days_collected = set()
    grid_cells = set()
    first_event = None
    last_event = None

    dbs = get_all_dbs()
    if not dbs:
        click.echo("No data collected yet")
        return

    region_stats = []

    for region, db in dbs:
        try:
            s = db.get_collection_summary()
            if s and s.get("total_events"):
                total_events += s["total_events"]

                # Get unique users
                user_rows = db.execute("SELECT DISTINCT username FROM events").fetchall()
                for u in user_rows:
                    all_users.add(u["username"])

                # Track dates
                date_rows = db.execute("""
                    SELECT DISTINCT DATE(timestamp_utc) as dt FROM events
                """).fetchall()
                for d in date_rows:
                    if d["dt"]:
                        days_collected.add(d["dt"])

                # Track grid cells
                cell_rows = db.execute("""
                    SELECT DISTINCT grid_cell FROM events WHERE grid_cell IS NOT NULL
                """).fetchall()
                for c in cell_rows:
                    grid_cells.add(c["grid_cell"])

                if s["first_event"]:
                    if first_event is None or s["first_event"] < first_event:
                        first_event = s["first_event"]
                if s["last_event"]:
                    if last_event is None or s["last_event"] > last_event:
                        last_event = s["last_event"]

                region_stats.append((region, s["total_events"], s["unique_users"]))

            db.close()
        except Exception as e:
            click.echo(f"Error reading {region}: {e}")

    if total_events == 0:
        click.echo("No data collected yet")
        return

    click.echo("=== Worldwide Collection Summary ===")
    click.echo(f"Total events:    {total_events:,}")
    click.echo(f"Unique users:    {len(all_users):,}")
    click.echo(f"Days collected:  {len(days_collected)}")
    click.echo(f"Grid cells used: {len(grid_cells)}")
    click.echo(f"First event:     {first_event[:19] if first_event else 'N/A'}")
    click.echo(f"Last event:      {last_event[:19] if last_event else 'N/A'}")

    if len(days_collected) > 0:
        avg = total_events / len(days_collected)
        click.echo(f"Avg events/day:  {avg:.1f}")

    click.echo("\n=== By Region ===")
    for region, events, users in sorted(region_stats, key=lambda x: -x[1]):
        pct = events / total_events * 100 if total_events else 0
        click.echo(f"  {region.upper():10} {events:>10,} events  {users:>8,} users  ({pct:.1f}%)")


@cli.command()
@click.option("--hours", default=24, help="Recent activity window in hours")
@click.option("--top-users", default=5, help="Number of users to highlight")
@click.option("--top-events", default=5, help="Number of event types / freshest events to show")
@click.option("--format", "fmt", type=click.Choice(["text", "json", "markdown"]), default="text")
def briefing(hours, top_users, top_events, fmt):
    """Generate a cross-region intelligence briefing."""
    from briefing import (
        build_briefing,
        open_briefing_dbs,
        render_briefing_markdown,
        render_briefing_text,
    )

    dbs = open_briefing_dbs(Path(__file__).resolve().parent, load_config())
    try:
        briefing_data = build_briefing(
            dbs,
            status_file=STATUS_FILE,
            recent_hours=max(hours, 1),
            top_users=max(top_users, 1),
            top_events=max(top_events, 1),
        )
    finally:
        close_dbs(dbs)

    if fmt == "json":
        click.echo(json.dumps(briefing_data, indent=2))
        return
    if fmt == "markdown":
        click.echo(render_briefing_markdown(briefing_data))
        return

    click.echo(render_briefing_text(briefing_data))


@cli.command()
@click.option("-n", "--limit", default=20, help="Number of users to show")
def tracked(limit):
    """Show tracked users with most events."""
    db = get_db()
    users = db.get_tracked_users(limit)

    if not users:
        click.echo("No tracked users yet")
        return

    table = []
    for u in users:
        table.append(
            [
                u["username"][:25],
                f"{u['event_count']:,}",
                u["first_seen"][:10],
                u["last_seen"][:10],
            ]
        )

    click.echo(tabulate(table, headers=["Username", "Events", "First Seen", "Last Seen"]))
    db.close()


# === Intelligence Commands ===


@cli.group()
def intel():
    """Behavioral intelligence analysis commands."""
    pass


@intel.command("profile")
@click.argument("username")
def intel_profile(username):
    """Generate intelligence dossier for a user."""
    from database_oracle import Database as OracleDatabase

    config = load_config()
    if config.get("database_type") != "oracle":
        console.print("[error]Intel commands require Oracle database backend[/error]")
        return

    db = OracleDatabase(config["oracle_dsn"])
    from intel_pipeline import IntelligencePipeline

    pipeline = IntelligencePipeline(db)

    console.print(f"[info]Generating dossier for {username}...[/info]")
    dossier = pipeline.generate_user_dossier(username)
    if dossier:
        console.print(
            Panel(dossier, title=f"Intelligence Dossier: {username}", border_style="bold yellow")
        )
    else:
        console.print(f"[error]No data found for user {username}[/error]")
    db.close()


@intel.command()
@click.option("--top", "-n", default=20, help="Number of top correlation pairs")
def correlations(top):
    """Show top identity correlation pairs."""
    from database_oracle import Database as OracleDatabase

    config = load_config()
    if config.get("database_type") != "oracle":
        console.print("[error]Intel commands require Oracle database backend[/error]")
        return

    db = OracleDatabase(config["oracle_dsn"])

    cursor = db.execute(
        """
        SELECT user_a, user_b, vector_similarity, graph_score,
               combined_score, correlation_type
        FROM identity_correlations
        ORDER BY combined_score DESC
        FETCH FIRST :1 ROWS ONLY
    """,
        (top,),
    )

    table = Table(title="Identity Correlations", box=box.ROUNDED)
    table.add_column("User A", style="cyan")
    table.add_column("User B", style="cyan")
    table.add_column("Vector Sim", justify="right")
    table.add_column("Graph", justify="right")
    table.add_column("Combined", justify="right")
    table.add_column("Type", style="bold")

    for row in cursor.fetchall():
        table.add_row(row[0], row[1], f"{row[2]:.3f}", f"{row[3]:.3f}", f"{row[4]:.3f}", row[5])

    console.print(table)
    db.close()


@intel.command()
@click.option("--min-count", default=5, help="Minimum co-occurrence count")
def convoys(min_count):
    """Show detected convoy groups."""
    from database_oracle import Database as OracleDatabase

    config = load_config()
    if config.get("database_type") != "oracle":
        console.print("[error]Intel commands require Oracle database backend[/error]")
        return

    db = OracleDatabase(config["oracle_dsn"])

    cursor = db.execute(
        """
        SELECT user_a, user_b, co_count, avg_distance_m, avg_time_gap_s
        FROM user_co_occurrences
        WHERE co_count >= :1
        ORDER BY co_count DESC
        FETCH FIRST 50 ROWS ONLY
    """,
        (min_count,),
    )

    table = Table(title=f"Convoy Pairs (>= {min_count} co-occurrences)", box=box.ROUNDED)
    table.add_column("User A", style="cyan")
    table.add_column("User B", style="cyan")
    table.add_column("Count", justify="right", style="bold yellow")
    table.add_column("Avg Dist (m)", justify="right")
    table.add_column("Avg Gap (s)", justify="right")

    for row in cursor.fetchall():
        table.add_row(row[0], row[1], str(row[2]), f"{row[3]:.0f}", f"{row[4]:.0f}")

    console.print(table)
    db.close()


@intel.command()
@click.argument("username")
@click.argument("day", type=int)
@click.argument("hour", type=int)
def predict(username, day, hour):
    """Predict user presence at a given day (0=Mon) and hour (0-23)."""
    from database_oracle import Database as OracleDatabase

    config = load_config()
    if config.get("database_type") != "oracle":
        console.print("[error]Intel commands require Oracle database backend[/error]")
        return

    db = OracleDatabase(config["oracle_dsn"])

    cursor = db.execute(
        "SELECT latitude, longitude, timestamp_ms, report_type FROM events WHERE username = :1",
        (username,),
    )
    cols = [c[0].lower() for c in cursor.description]
    events = [dict(zip(cols, r)) for r in cursor.fetchall()]

    if not events:
        console.print(f"[error]No events found for {username}[/error]")
        db.close()
        return

    from intel_prediction import predict_presence

    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    result = predict_presence(events, target_dow=day, target_hour=hour)

    if result and result["confidence"] > 0.05:
        console.print(
            Panel(
                f"[bold]Location:[/bold] ({result['latitude']:.4f}, {result['longitude']:.4f})\n"
                f"[bold]Confidence:[/bold] {result['confidence']:.1%}\n"
                f"[bold]Radius:[/bold] {result['radius_km']:.1f} km\n"
                f"[bold]Evidence:[/bold] {result['evidence_count']} historical events",
                title=f"Predicted Presence: {username} on {days[day]} at {hour}:00",
                border_style="bold green",
            )
        )
    else:
        msg = f"Insufficient data to predict {username}'s location"
        msg += f" at {days[day]} {hour}:00"
        console.print(f"[dim]{msg}[/dim]")

    db.close()


@intel.command()
@click.option("--min-events", default=20, help="Minimum events per user")
def build(min_events):
    """Run full intelligence pipeline: vectors, routines, co-occurrence, correlations."""
    from database_oracle import Database as OracleDatabase

    config = load_config()
    if config.get("database_type") != "oracle":
        console.print("[error]Intel commands require Oracle database backend[/error]")
        return

    db = OracleDatabase(config["oracle_dsn"])
    from intel_pipeline import IntelligencePipeline

    pipeline = IntelligencePipeline(db)

    console.print("[bold]Step 1/3:[/bold] Building behavioral vectors...")
    n_vectors = pipeline.build_user_vectors(min_events=min_events)
    console.print(f"  [success]Built {n_vectors} user vectors[/success]")

    console.print("[bold]Step 2/3:[/bold] Running routine inference...")
    n_routines = pipeline.run_routine_inference(min_events=min_events)
    console.print(f"  [success]Inferred routines for {n_routines} users[/success]")

    console.print("[bold]Step 3/3:[/bold] Building co-occurrence graph...")
    n_edges = pipeline.build_cooccurrence_graph()
    console.print(f"  [success]Built {n_edges} co-occurrence edges[/success]")

    console.print("\n[bold green]Intelligence pipeline complete![/bold green]")
    db.close()


# === Database Management Commands ===


@cli.group()
def db():
    """Oracle 26ai database management commands."""
    pass


@db.command("up")
@click.option("--wait/--no-wait", default=True, help="Wait for Oracle to be healthy")
@click.option("--timeout", default=180, help="Max seconds to wait for Oracle")
def db_up(wait, timeout):
    """Start Oracle 26ai container via docker compose."""
    import subprocess

    project_root = os.path.dirname(os.path.abspath(__file__))
    compose_file = os.path.join(project_root, "docker-compose.yml")

    if not os.path.exists(compose_file):
        console.print("[error]docker-compose.yml not found[/error]")
        return

    console.print("[info]Starting Oracle 26ai Free container...[/info]")
    result = subprocess.run(
        ["docker", "compose", "-f", compose_file, "up", "-d"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        console.print(f"[error]Failed to start container: {result.stderr}[/error]")
        return

    console.print("[success]Container started[/success]")

    if wait:
        console.print(f"[info]Waiting for Oracle to be healthy (timeout: {timeout}s)...[/info]")
        import time as _time

        start = _time.time()
        while _time.time() - start < timeout:
            check = subprocess.run(
                ["docker", "compose", "-f", compose_file, "ps", "--format", "json"],
                capture_output=True,
                text=True,
            )
            if "healthy" in check.stdout.lower():
                console.print("[success]Oracle 26ai is healthy and ready[/success]")
                return
            _time.sleep(5)
            elapsed = int(_time.time() - start)
            console.print(f"[info]  ... {elapsed}s elapsed[/info]")

        console.print("[error]Timeout waiting for Oracle to become healthy[/error]")


@db.command("status")
def db_status():
    """Check Oracle database connectivity and schema state."""
    from database_factory import check_oracle_connection

    ok, msg = check_oracle_connection()
    if ok:
        console.print(f"[success]Oracle: {msg}[/success]")
    else:
        console.print(f"[error]Oracle: {msg}[/error]")


@db.command("init")
@click.option("--wait/--no-wait", default=True, help="Wait for Oracle to be ready first")
def db_init(wait):
    """Initialize Oracle schema (creates tables if they don't exist)."""
    import subprocess

    config = load_config()
    if config.get("database_type") == "sqlite":
        console.print("[info]Using SQLite — no initialization needed[/info]")
        return

    if wait:
        from database_factory import check_oracle_connection

        console.print("[info]Checking Oracle connectivity...[/info]")
        for attempt in range(30):
            ok, msg = check_oracle_connection(config)
            if ok:
                console.print(f"[success]Connected: {msg}[/success]")
                break
            if attempt < 29:
                console.print(f"[info]  Attempt {attempt + 1}/30: {msg}[/info]")
                time.sleep(5)
        else:
            console.print("[error]Cannot connect to Oracle after 30 attempts[/error]")
            return

    # Run init SQL via sqlplus in the container
    project_root = os.path.dirname(os.path.abspath(__file__))
    init_sql = os.path.join(project_root, "scripts", "init_oracle.sql")

    if not os.path.exists(init_sql):
        console.print("[error]scripts/init_oracle.sql not found[/error]")
        return

    console.print("[info]Running schema initialization...[/info]")
    result = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            "waze-oracle-26ai",
            "sqlplus",
            "-s",
            "sys/WazeIntel2026@//localhost:1521/FREEPDB1 as sysdba",
        ],
        input=open(init_sql).read(),
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        console.print(f"[error]Schema init failed: {result.stderr}[/error]")
    else:
        console.print("[success]Schema initialized successfully[/success]")
        if "ORA-" in result.stdout:
            # Some errors are expected (table already exists)
            console.print("[info]Note: Some 'already exists' warnings are normal[/info]")


@db.command("shell")
def db_shell():
    """Open an interactive sqlplus session in the Oracle container."""
    import subprocess

    console.print("[info]Opening sqlplus session (Ctrl+D to exit)...[/info]")
    subprocess.run(
        [
            "docker",
            "exec",
            "-it",
            "waze-oracle-26ai",
            "sqlplus",
            "waze/WazeIntel2026@//localhost:1521/FREEPDB1",
        ],
    )


# === Trip Reconstruction Commands ===


@cli.command("trips")
@click.argument("username", required=False)
@click.option("--since", default=None, help="Time filter (e.g. 7d, 24h)")
@click.option("--classify/--no-classify", default=True, help="Classify trips against routines")
@click.option("--build", is_flag=True, help="Reconstruct trips for all users")
@click.option("--min-events", default=10, help="Min events per user (with --build)")
@click.option("--json-out", "json_output", is_flag=True, help="Output as JSON")
def trips_cmd(username, since, classify, build, min_events, json_output):
    """Reconstruct driving trips from event sequences."""
    from trip_reconstruction import get_trip_summary, reconstruct_trips

    config = load_config()
    db = get_db()

    if build:
        _build_all_trips(db, config, min_events, classify)
        db.close()
        return

    if not username:
        console.print("[error]Provide a username or use --build for all users[/error]")
        db.close()
        return

    db.close()
    match, dbs = resolve_user_match(username)
    if not match:
        console.print(f"[dim]No events found for {username}[/dim]")
        close_dbs(dbs)
        return

    db = match["db"]
    cursor = db.execute(
        "SELECT latitude, longitude, timestamp_ms, report_type "
        "FROM events WHERE username = ? ORDER BY timestamp_ms",
        (username,),
    )
    events = [
        dict(row)
        if isinstance(row, dict)
        else {
            "latitude": row[0],
            "longitude": row[1],
            "timestamp_ms": row[2],
            "report_type": row[3],
        }
        for row in cursor.fetchall()
    ]

    if since:
        cutoff_ms = _parse_since_to_ms(since)
        events = [e for e in events if e["timestamp_ms"] >= cutoff_ms]

    if not events:
        console.print(f"[dim]No events found for {username}[/dim]")
        close_dbs(dbs)
        return

    # Get routines for classification
    routines = None
    if classify:
        try:
            from intel_routines import infer_routines

            routines = infer_routines(events)
        except Exception:
            pass

    trips = reconstruct_trips(events, username, routines=routines)

    if json_output:
        click.echo(json.dumps([t.to_dict() for t in trips], indent=2, default=str))
        close_dbs(dbs)
        return

    if not trips:
        console.print(f"[dim]No reconstructable trips for {username}[/dim]")
        close_dbs(dbs)
        return

    # Display trips table
    table = Table(title=f"Trips for {username} ({match['region']})", box=box.ROUNDED)
    table.add_column("ID", style="dim", max_width=10)
    table.add_column("Start", style="cyan")
    table.add_column("End", style="cyan")
    table.add_column("Distance", justify="right")
    table.add_column("Duration", justify="right")
    table.add_column("Speed", justify="right")
    table.add_column("Points", justify="right")
    table.add_column("Type", style="bold")

    type_colors = {
        "MORNING_COMMUTE": "bold blue",
        "EVENING_COMMUTE": "bold yellow",
        "ROUND_TRIP": "bold green",
        "HOME_DEPARTURE": "bold cyan",
        "WORK_DEPARTURE": "bold magenta",
        "OTHER": "dim",
    }

    for t in trips:
        start_short = t.started_at[:16].replace("T", " ") if t.started_at else "?"
        end_short = t.ended_at[:16].replace("T", " ") if t.ended_at else "?"
        color = type_colors.get(t.trip_type, "dim")
        table.add_row(
            t.trip_id[:8],
            start_short,
            end_short,
            f"{t.distance_km:.1f} km",
            f"{t.duration_minutes:.0f} min",
            f"{t.avg_speed_kmh:.0f} km/h",
            str(t.waypoint_count),
            Text(t.trip_type, style=color),
        )

    console.print(table)

    # Summary
    summary = get_trip_summary(trips)
    console.print(
        f"\n[info]Total: {summary['total_trips']} trips, "
        f"{summary['total_distance_km']:.1f} km, "
        f"{summary['total_duration_hours']:.1f} hours[/info]"
    )

    close_dbs(dbs)


def _build_all_trips(db, config, min_events, classify):
    """Reconstruct trips for all qualifying users."""
    from trip_reconstruction import reconstruct_trips

    cursor = db.execute(
        "SELECT username, COUNT(*) as cnt FROM events "
        "GROUP BY username HAVING COUNT(*) >= ? ORDER BY cnt DESC",
        (min_events,),
    )
    users = cursor.fetchall()

    console.print(
        f"[info]Building trips for {len(users)} users (min {min_events} events)...[/info]"
    )
    total_trips = 0

    for i, row in enumerate(users):
        uname = row["username"] if isinstance(row, dict) else row[0]
        event_cursor = db.execute(
            "SELECT latitude, longitude, timestamp_ms, report_type "
            "FROM events WHERE username = ? ORDER BY timestamp_ms",
            (uname,),
        )
        events = [
            dict(r)
            if isinstance(r, dict)
            else {"latitude": r[0], "longitude": r[1], "timestamp_ms": r[2], "report_type": r[3]}
            for r in event_cursor.fetchall()
        ]

        routines = None
        if classify:
            try:
                from intel_routines import infer_routines

                routines = infer_routines(events)
            except Exception:
                pass

        trips = reconstruct_trips(events, uname, routines=routines)
        total_trips += len(trips)

        # Store trips in Oracle if available
        if config.get("database_type") == "oracle" and trips:
            _store_trips(db, trips)

        if (i + 1) % 50 == 0:
            console.print(
                f"[info]  Processed {i + 1}/{len(users)} users ({total_trips} trips)...[/info]"
            )

    if config.get("database_type") == "oracle":
        db.commit()
    console.print(f"[success]Built {total_trips} trips for {len(users)} users[/success]")


def _store_trips(db, trips):
    """Store trips in Oracle user_trips table."""
    for t in trips:
        try:
            db.execute(
                """
                MERGE INTO user_trips ut
                USING (SELECT ? AS trip_id FROM DUAL) s
                ON (ut.trip_id = s.trip_id)
                WHEN NOT MATCHED THEN INSERT (
                    trip_id, username, started_at, ended_at,
                    start_lat, start_lon, end_lat, end_lon,
                    distance_km, duration_minutes, avg_speed_kmh,
                    waypoint_count, trip_type, waypoints_json
                ) VALUES (
                    ?, ?,
                    TO_TIMESTAMP_TZ(?, 'YYYY-MM-DD"T"HH24:MI:SSTZH:TZM'),
                    TO_TIMESTAMP_TZ(?, 'YYYY-MM-DD"T"HH24:MI:SSTZH:TZM'),
                    ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    t.trip_id,
                    t.trip_id,
                    t.username,
                    t.started_at,
                    t.ended_at,
                    t.start_lat,
                    t.start_lon,
                    t.end_lat,
                    t.end_lon,
                    t.distance_km,
                    t.duration_minutes,
                    t.avg_speed_kmh,
                    t.waypoint_count,
                    t.trip_type,
                    json.dumps(t.waypoints),
                ),
            )
        except Exception:
            pass  # skip duplicates


def _parse_since_to_ms(since_str):
    """Parse '7d' or '24h' into a cutoff timestamp in ms."""
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    value = int(since_str[:-1])
    unit = since_str[-1].lower()
    if unit == "d":
        return now_ms - value * 86_400_000
    elif unit == "h":
        return now_ms - value * 3_600_000
    return now_ms


# === Privacy Risk Score Command ===


@cli.command("privacy-score")
@click.argument("username", required=False)
@click.option("--json-out", "json_output", is_flag=True, help="Output as JSON")
@click.option("--batch", is_flag=True, help="Score all qualifying users")
@click.option("--min-events", default=20, help="Min events per user (with --batch)")
def privacy_score_cmd(username, json_output, batch, min_events):
    """Compute privacy risk score for a Waze user."""
    from privacy_score import compute_privacy_score, format_privacy_report

    config = load_config()
    db = get_db()

    if batch:
        _batch_privacy_scores(db, config, min_events)
        db.close()
        return

    if not username:
        console.print("[error]Provide a username or use --batch for all users[/error]")
        db.close()
        return

    db.close()
    match, dbs = resolve_user_match(username)
    if not match:
        console.print(f"[error]No events found for {username}[/error]")
        close_dbs(dbs)
        return

    db = match["db"]
    cursor = db.execute(
        "SELECT latitude, longitude, timestamp_ms, report_type "
        "FROM events WHERE username = ? ORDER BY timestamp_ms",
        (username,),
    )
    events = [
        dict(row)
        if isinstance(row, dict)
        else {
            "latitude": row[0],
            "longitude": row[1],
            "timestamp_ms": row[2],
            "report_type": row[3],
        }
        for row in cursor.fetchall()
    ]

    if not events:
        console.print(f"[error]No events found for {username}[/error]")
        close_dbs(dbs)
        return

    console.print(
        f"[info]Analyzing {len(events)} events for {username} from {match['region']}...[/info]"
    )

    # Infer routines
    routines = None
    try:
        from intel_routines import infer_routines

        routines = infer_routines(events)
    except Exception:
        pass

    # Get correlations (Oracle only)
    correlations = None
    if config.get("database_type") == "oracle":
        try:
            corr_cursor = db.execute(
                "SELECT user_a, user_b, combined_score, correlation_type "
                "FROM identity_correlations "
                "WHERE user_a = ? OR user_b = ? "
                "ORDER BY combined_score DESC FETCH FIRST 10 ROWS ONLY",
                (username, username),
            )
            correlations = [
                dict(r)
                if isinstance(r, dict)
                else {
                    "user_a": r[0],
                    "user_b": r[1],
                    "combined_score": r[2],
                    "correlation_type": r[3],
                }
                for r in corr_cursor.fetchall()
            ]
        except Exception:
            pass

    result = compute_privacy_score(
        events=events,
        routines=routines,
        correlations=correlations,
    )

    if json_output:
        click.echo(json.dumps(result, indent=2, default=str))
    else:
        report = format_privacy_report(username, result)
        level = result["risk_level"]
        level_colors = {
            "LOW": "green",
            "MODERATE": "yellow",
            "HIGH": "orange1",
            "CRITICAL": "bold red",
        }
        border = level_colors.get(level, "white")
        console.print(Panel(report, title=f"Privacy Assessment: {username}", border_style=border))

    # Store in Oracle
    if getattr(db, "db_type", "") == "oracle":
        try:
            db.execute(
                """
                MERGE INTO privacy_scores ps
                USING (SELECT ? AS username FROM DUAL) s
                ON (ps.username = s.username)
                WHEN MATCHED THEN UPDATE SET
                    overall_score = ?, risk_level = ?,
                    home_exposure = ?, work_exposure = ?,
                    schedule_score = ?, route_score = ?,
                    identity_score = ?, trackability_score = ?,
                    details_json = ?, computed_at = SYSTIMESTAMP
                WHEN NOT MATCHED THEN INSERT (
                    username, overall_score, risk_level,
                    home_exposure, work_exposure, schedule_score,
                    route_score, identity_score, trackability_score,
                    details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    username,
                    result["overall_score"],
                    result["risk_level"],
                    result["sub_scores"]["home_exposure"],
                    result["sub_scores"]["work_exposure"],
                    result["sub_scores"]["schedule_predictability"],
                    result["sub_scores"]["route_reconstructability"],
                    result["sub_scores"]["identity_linkage"],
                    result["sub_scores"]["trackability"],
                    json.dumps(result["details"], default=str),
                    username,
                    result["overall_score"],
                    result["risk_level"],
                    result["sub_scores"]["home_exposure"],
                    result["sub_scores"]["work_exposure"],
                    result["sub_scores"]["schedule_predictability"],
                    result["sub_scores"]["route_reconstructability"],
                    result["sub_scores"]["identity_linkage"],
                    result["sub_scores"]["trackability"],
                    json.dumps(result["details"], default=str),
                ),
            )
            db.commit()
        except Exception:
            pass

    close_dbs(dbs)


def _batch_privacy_scores(db, config, min_events):
    """Compute privacy scores for all qualifying users."""
    from privacy_score import compute_privacy_score

    cursor = db.execute(
        "SELECT username, COUNT(*) as cnt FROM events "
        "GROUP BY username HAVING COUNT(*) >= ? ORDER BY cnt DESC",
        (min_events,),
    )
    users = cursor.fetchall()

    console.print(f"[info]Scoring {len(users)} users (min {min_events} events)...[/info]")
    results = []

    for i, row in enumerate(users):
        uname = row["username"] if isinstance(row, dict) else row[0]

        event_cursor = db.execute(
            "SELECT latitude, longitude, timestamp_ms, report_type "
            "FROM events WHERE username = ? ORDER BY timestamp_ms",
            (uname,),
        )
        events = [
            dict(r)
            if isinstance(r, dict)
            else {"latitude": r[0], "longitude": r[1], "timestamp_ms": r[2], "report_type": r[3]}
            for r in event_cursor.fetchall()
        ]

        routines = None
        try:
            from intel_routines import infer_routines

            routines = infer_routines(events)
        except Exception:
            pass

        result = compute_privacy_score(events=events, routines=routines)
        results.append((uname, result))

        if (i + 1) % 50 == 0:
            console.print(f"[info]  Scored {i + 1}/{len(users)} users...[/info]")

    # Display results sorted by score
    results.sort(key=lambda x: x[1]["overall_score"], reverse=True)

    table = Table(title="Privacy Risk Scores", box=box.ROUNDED)
    table.add_column("Username", style="cyan")
    table.add_column("Score", justify="right", style="bold")
    table.add_column("Level")
    table.add_column("Home", justify="right")
    table.add_column("Work", justify="right")
    table.add_column("Schedule", justify="right")
    table.add_column("Routes", justify="right")
    table.add_column("Identity", justify="right")
    table.add_column("Track", justify="right")

    level_colors = {
        "LOW": "green",
        "MODERATE": "yellow",
        "HIGH": "orange1",
        "CRITICAL": "bold red",
    }

    for uname, r in results[:50]:
        s = r["sub_scores"]
        lc = level_colors.get(r["risk_level"], "white")
        table.add_row(
            uname[:20],
            f"{r['overall_score']:.0f}",
            Text(r["risk_level"], style=lc),
            f"{s['home_exposure']:.0f}",
            f"{s['work_exposure']:.0f}",
            f"{s['schedule_predictability']:.0f}",
            f"{s['route_reconstructability']:.0f}",
            f"{s['identity_linkage']:.0f}",
            f"{s['trackability']:.0f}",
        )

    console.print(table)
    console.print(f"\n[info]Scored {len(results)} users total[/info]")


@cli.command()
@click.argument("username")
@click.option(
    "--output", "-o", default=None, help="Output file path (default: <username>_dossier.html)"
)
@click.option(
    "--narrative-provider",
    type=click.Choice(["ollama", "muse-glimmer"]),
    default="ollama",
    show_default=True,
    help="Backend for the optional AI narrative",
)
@click.option("--narrative-model", default=None, help="Model name for the AI narrative backend")
@click.option("--narrative-url", default=None, help="Base URL for the AI narrative backend")
def dossier(username, output, narrative_provider, narrative_model, narrative_url):
    """Generate a comprehensive OSINT dossier for a user."""
    from dossier_builder import build_dossier, render_dossier_html

    match, dbs = resolve_user_match(username)
    if match:
        db = match["db"]
    else:
        db = get_db()

    console.print(f"[info]Building dossier for {username}...[/info]")
    data = build_dossier(
        username,
        db,
        narrative_provider=narrative_provider,
        narrative_model=narrative_model,
        narrative_base_url=narrative_url,
    )

    html = render_dossier_html(data)
    safe_name = "".join(c for c in username if c.isalnum() or c in "-_.")
    out_path = output or f"{safe_name}_dossier.html"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)

    console.print(f"[success]Dossier saved to {out_path}[/success]")
    console.print(f"  [info]{data['total_events']} events fused across all intel modules[/info]")

    if match:
        close_dbs(dbs)
    else:
        db.close()


if __name__ == "__main__":
    cli()
