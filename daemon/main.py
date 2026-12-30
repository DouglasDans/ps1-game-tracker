import logging
import queue
import sqlite3
import threading
import time
import tomllib
from collections.abc import Iterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from daemon.db import (
    crash_recovery,
    get_active_session,
    get_activity_stats,
    get_opened_canonical,
    get_played_canonical,
    get_daily_series,
    get_game_detail,
    get_games,
    get_longest_sessions,
    get_monthly_series,
    get_monthly_stats,
    get_stats_summary,
    get_unenriched_games,
    get_untried_games,
    init_db,
    reset_all_enrichment,
)
from daemon.enricher import enricher_loop
from daemon.session_manager import SessionManager, normalize_game_name
from daemon import journal
from daemon.collection import collection_summary, scan_collection
from daemon.system import SystemProbe
from daemon.watchers.lrtl import import_sessions, migrate_retroarch_games
from daemon.watchers.procfs import poll as procfs_poll
from daemon.watchers.samba import poll as samba_poll
from daemon.watchers.udpfs import IsoReads, UdpfsWatcher, link_state
from daemon.watchers.vita import import_from_config as import_vita_playtime

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s %(name)s: %(message)s",  # o journal já carimba a hora
)
logger = logging.getLogger(__name__)

ROOT = Path(__file__).parent.parent


def load_config() -> dict:
    config_path = ROOT / "config.toml"
    if not config_path.exists():
        raise FileNotFoundError(
            f"config.toml not found at {config_path}. "
            "Copy config.toml.example and fill in your values."
        )
    with open(config_path, "rb") as f:
        return tomllib.load(f)


def make_conn(db_path: str) -> sqlite3.Connection:
    path = Path(db_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _is_retroarch_running() -> bool:
    try:
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                cmdline = (
                    (entry / "cmdline")
                    .read_bytes()
                    .decode("utf-8", errors="replace")
                    .lower()
                )
                if "retroarch" in cmdline:
                    return True
            except (OSError, PermissionError):
                continue
    except OSError:
        pass
    return False


def _migrate_canonical_names(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        "SELECT id, canonical_name FROM games WHERE canonical_name IS NOT NULL"
    ).fetchall()
    updated = 0
    for row in rows:
        new_name = normalize_game_name(row["canonical_name"])
        if new_name != row["canonical_name"]:
            conn.execute(
                """UPDATE games SET
                       canonical_name = ?,
                       enriched_at    = CASE WHEN cover_url IS NULL THEN NULL ELSE enriched_at END
                   WHERE id = ?""",
                (new_name, row["id"]),
            )
            updated += 1
    if updated:
        conn.commit()
        logger.info("Migrated %d canonical name(s)", updated)


def polling_loop(
    manager: SessionManager,
    config: dict,
    stop: threading.Event,
    conn: sqlite3.Connection,
    enrich_q: queue.Queue,
) -> None:
    process_names = config["watchers"]["process_names"]
    extensions = config["watchers"]["rom_extensions"]
    rom_dirs = config["watchers"].get("rom_dirs", [])
    samba_rom_dirs = config["watchers"].get("samba_rom_dirs", [])
    playlist_dirs = config["watchers"].get("retroarch_playlist_dirs", [])
    interval = config["daemon"]["poll_interval_s"]

    samba_debounce = config["watchers"].get("samba_debounce_polls", 3)
    udpfs_rom_dirs = config["watchers"].get("udpfs_rom_dirs", [])
    udpfs = None
    samba_opened_after = 0.0
    if udpfs_rom_dirs:
        interface = config["watchers"].get("udpfs_interface", "eth0")
        udpfs = UdpfsWatcher(
            IsoReads(udpfs_rom_dirs).drain,
            link=lambda: link_state(interface),
            active=manager._active_file_path if manager._active_source == "udpfs" else None,
        )
    retroarch_was_running = False
    # The Vita has no "game closed" event we can see: the vita-sync service
    # drops fresh JSON files into vita_playtime_dir and we look every so often.
    vita_every_s = config["watchers"].get("vita_import_interval_s", 60)
    vita_last_check = time.monotonic()      # startup already imported once
    consecutive_misses = 0
    # A session adopted at startup keeps its source, so a PS2 one still gets
    # the samba debounce on the first polls.
    active_source: str | None = manager._active_source
    last_enqueued_path: str | None = None

    while not stop.is_set():
        try:
            file_path, source = procfs_poll(process_names, extensions, rom_dirs)

            # O PS2 é um só: jogando por UDPFS, o que o Samba abriu antes já morreu.
            if not file_path and udpfs:
                file_path, source = udpfs.poll()
                if file_path:
                    samba_opened_after = time.time()

            if not file_path and samba_rom_dirs:
                file_path, source = samba_poll(samba_rom_dirs, samba_opened_after)

            if file_path:
                consecutive_misses = 0
                active_source = source
                manager.on_game_start(file_path, source)
                if file_path != last_enqueued_path:
                    row = conn.execute(
                        "SELECT id, file_path, display_name, platform, canonical_name "
                        "FROM games WHERE file_path = ? AND enriched_at IS NULL AND enrichment_retries < 3",
                        (file_path,),
                    ).fetchone()
                    if row:
                        enrich_q.put(dict(row))
                    last_enqueued_path = file_path
            elif manager._active_session_id is not None:
                consecutive_misses += 1
                threshold = samba_debounce if active_source in ("samba", "udpfs") else 1
                if consecutive_misses >= threshold:
                    manager.on_game_stop()
                    consecutive_misses = 0
                    active_source = None
            else:
                consecutive_misses = 0
                active_source = None

            manager.send_heartbeat()

            if playlist_dirs:
                retroarch_running = _is_retroarch_running()
                if retroarch_was_running and not retroarch_running:
                    n = import_sessions(conn, playlist_dirs)
                    if n:
                        logger.info("lrtl import on RetroArch exit: %d session(s)", n)
                retroarch_was_running = retroarch_running

            if time.monotonic() - vita_last_check >= vita_every_s:
                vita_last_check = time.monotonic()
                n = import_vita_playtime(conn, config)
                if n:
                    logger.info("Vita play time import: %d session(s)", n)
                    for game in get_untried_games(conn, "vita://"):
                        enrich_q.put(game)

        except Exception:
            logger.exception("Error in polling loop")
        stop.wait(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config = load_config()
    db_path = config["daemon"]["db_path"]
    # This connection is owned by the startup code and then by the polling
    # thread alone. The enricher and every request open their own (see
    # get_conn): a sqlite3 connection used from several threads at once
    # interleaves cursors — concurrent requests got each other's rows or 500s.
    conn = make_conn(db_path)
    init_db(conn)

    recovered = crash_recovery(conn)
    if recovered:
        logger.info("Crash recovery: closed %d orphaned session(s)", recovered)

    _migrate_canonical_names(conn)

    playlist_dirs = config["watchers"].get("retroarch_playlist_dirs", [])
    if playlist_dirs:
        migrate_retroarch_games(conn, playlist_dirs)
        n = import_sessions(conn, playlist_dirs)
        if n:
            logger.info("lrtl startup import: %d session(s)", n)

    n = import_vita_playtime(conn, config)
    if n:
        logger.info("Vita play time startup import: %d session(s)", n)

    resume_grace_s = config["watchers"].get("session_resume_grace_s", 35)
    manager = SessionManager(conn, resume_grace_s=resume_grace_s)
    manager.adopt_open_session()
    stop_event = threading.Event()
    enrich_q: queue.Queue = queue.Queue()
    app.state.db_path = db_path
    app.state.enrich_q = enrich_q

    for game in get_unenriched_games(conn):
        enrich_q.put(game)
    logger.info("Enrichment queue: %d game(s) pending", enrich_q.qsize())

    enrich_conn = make_conn(db_path)
    poll_thread = threading.Thread(
        target=polling_loop,
        args=(manager, config, stop_event, conn, enrich_q),
        daemon=True,
        name="procfs-poller",
    )
    enrich_thread = threading.Thread(
        target=enricher_loop,
        args=(enrich_conn, config, stop_event, enrich_q),
        daemon=True,
        name="enricher",
    )
    poll_thread.start()
    enrich_thread.start()
    logger.info("Polling thread started (interval: %ss)", config["daemon"]["poll_interval_s"])

    yield

    stop_event.set()
    poll_thread.join(timeout=10)
    enrich_thread.join(timeout=10)
    enrich_conn.close()
    conn.close()
    logger.info("Daemon stopped")


async def add_no_store_header(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    conn = make_conn(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()


app = FastAPI(title="PS1 Game Tracker", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"])
app.middleware("http")(add_no_store_header)


# Uma instância só: CPU, rede e processos são taxas contra a leitura anterior,
# e a tela Sistema chama este endpoint em intervalo fixo.
_system_probe = SystemProbe()


@app.get("/system/live")
def system_live():
    return _system_probe.snapshot()


# Varre os pendrives a cada chamada: ~10ms para ~80 jogos, e o resultado
# acompanha o disco na hora (jogo novo copiado já aparece).
@app.get("/stats/collection")
def stats_collection(conn: sqlite3.Connection = Depends(get_conn)):
    return collection_summary(scan_collection(), get_played_canonical(conn), get_opened_canonical(conn))


# Histórico, alertas e desempenho por sessão vêm do journal (fonte única de
# logs do Pi) — ler 7 dias custa ~20ms, então não há cache nem tabela.
HISTORY_WINDOWS_H = (6, 24, 168)


@app.get("/system/history")
def system_history(hours: int = 24):
    if hours not in HISTORY_WINDOWS_H:
        raise HTTPException(status_code=400, detail=f"hours must be one of {HISTORY_WINDOWS_H}")
    end = time.time()
    return journal.history(journal.read_entries(f"-{hours}h"), start=end - hours * 3600, end=end)


@app.get("/system/alerts")
def system_alerts(days: int = 7):
    return journal.alerts(journal.read_entries(f"-{days}d"))


@app.get("/system/sessions")
def system_sessions():
    return journal.session_list(journal.read_entries("-30d"))


@app.get("/system/sessions/{session_id}")
def system_session_perf(session_id: int):
    perf = journal.session_perf(journal.read_entries("-30d"), session_id)
    if perf is None:
        raise HTTPException(status_code=404, detail="no performance data for this session")
    return perf


@app.get("/sessions/active")
def active_session(conn: sqlite3.Connection = Depends(get_conn)):
    return get_active_session(conn)


@app.get("/games")
def games(conn: sqlite3.Connection = Depends(get_conn)):
    return get_games(conn)


@app.get("/games/{game_id}")
def game_detail(game_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    result = get_game_detail(conn, game_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Game not found")
    return result


@app.get("/stats/summary")
def stats_summary(conn: sqlite3.Connection = Depends(get_conn)):
    return get_stats_summary(conn)


@app.get("/stats/activity")
def stats_activity(conn: sqlite3.Connection = Depends(get_conn)):
    return get_activity_stats(conn)


@app.get("/stats/monthly")
def stats_monthly(conn: sqlite3.Connection = Depends(get_conn)):
    return get_monthly_stats(conn)


@app.get("/stats/monthly-series")
def stats_monthly_series(conn: sqlite3.Connection = Depends(get_conn)):
    return get_monthly_series(conn)


@app.get("/stats/daily-series")
def stats_daily_series(conn: sqlite3.Connection = Depends(get_conn)):
    return get_daily_series(conn)


@app.get("/stats/longest-sessions")
def stats_longest_sessions(limit: int = 10, conn: sqlite3.Connection = Depends(get_conn)):
    return get_longest_sessions(conn, limit=limit)


@app.post("/admin/reset-enrichment")
def admin_reset_enrichment(conn: sqlite3.Connection = Depends(get_conn)):
    n = reset_all_enrichment(conn)
    for game in get_unenriched_games(conn):
        app.state.enrich_q.put(game)
    queued = app.state.enrich_q.qsize()
    return {"reset": n, "queued": queued}


app.mount("/", StaticFiles(directory=str(ROOT / "web"), html=True), name="static")
