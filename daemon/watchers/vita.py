"""PS Vita play time -> sessions.

The vita-sync service on the Pi (repo vita-sync-pi) exports, after each save
cycle, one JSON per title: {"id", "seconds", "title", "mtime"}. `seconds` is
BetterTrackPlug's running total for that title; `mtime` is when the Vita last
wrote it (UTC ISO). This watcher turns the growth of the total into sessions.

Per ID we remember the last total seen (table vita_playtime_seen):
  - first reading: only the baseline, no session (the history before the
    integration is not reconstructed);
  - total grew: one session of the difference, ending at the file date;
  - total shrank (plugin data reset): new baseline, no session.
With `history` (totals the vitasync plugin logged each time a game closed,
oldest first), every step above the last total seen is its own session,
ending at the time of that step, so play done while the Vita was away from
the Pi keeps its real sessions and dates instead of becoming one.
The session and the new baseline are written in one commit, so a crash never
counts the same seconds twice or loses them.

Host apps (HOST_IDS) only run other games: RetroFlow's game starter (PSP and
PS1 games launched from RetroFlow) and Emu4Vita++. Their steps carry the game
the plugin read on the Vita: `game_id` (a title ID, same game as its own
Adrenaline sessions) or `rom` (a ROM path, same game as RetroArch on the Pi:
retroarch://<normalized name>, platform from the ROM folder). A host step
without a game is not counted. A game behind a host has no record (so no
title) of its own: the step's `game_title` (DuckStation gamedb name, PS1 only)
names it; a game already named by its ID takes the title when it arrives.
"""

import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from daemon.db import name_key as _key, upsert_game
from daemon.session_manager import normalize_game_name
from daemon.watchers.lrtl import _platform_from_db_name

logger = logging.getLogger(__name__)

SOURCE = "vita"

# Title IDs that are tools, launchers or system apps, not games. Their play
# time is never imported.
IGNORED_IDS = frozenset({
    "VITASHELL",   # VitaShell
    "AUTOPLUG2",   # AutoPlugin II
    "TPLG00001",   # TrackPlug
    "VXMB00001",   # VitaXMB
    "VXMBUPDTR",   # VitaXMB Updater
    "UCJS10041",   # VitaXMB Launcher
    "VITADBDLD",   # VitaDB Downloader
    "SKGD3PL0Y",   # VitaDeploy
    "XYZZ00002",   # Moonlight
    "PCSI00011",   # untitled system bubble
    "RETROFLOW",   # RetroFlow launcher (menu time)
    "PKGJ00000",   # PKGj (package installer)
})

# Apps whose time belongs to the game they ran (see the module docstring).
HOST_IDS = frozenset({
    "RETROLNCR",   # RetroFlow's game starter
    "EMU4VPLUS",   # Emu4Vita++
})

_MARKS = re.compile(r"[®™©]")
_SPACES = re.compile(r"\s+")


def platform_for(game_id: str) -> str:
    """Adrenaline runs PS1 (SCUS/SLUS/SLES/SCES...) and PSP (ULUS/UCUS/ULES...)
    games as bubbles with their disc ID; everything else is a Vita title or
    homebrew."""
    prefix = game_id[:2]
    if prefix in ("SL", "SC"):
        return "PS1"
    if prefix in ("UL", "UC"):
        return "PSP"
    return "PS Vita"


def clean_title(title: str) -> str:
    return _SPACES.sub(" ", _MARKS.sub("", title)).strip()


def _ensure_state(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS vita_playtime_seen ("
        "game_id TEXT PRIMARY KEY, seconds INTEGER NOT NULL)"
    )


def _read_entry(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("Vita play time: unreadable %s", path)
        return None
    game_id, seconds = data.get("id"), data.get("seconds")
    if not isinstance(game_id, str) or not game_id or not isinstance(seconds, int) or seconds <= 0:
        return None
    history = []
    for point in data.get("history") or []:
        if isinstance(point, dict) and isinstance(point.get("seconds"), int):
            history.append((point["seconds"], point.get("mtime"), _tag(point)))
    return {"id": game_id, "seconds": seconds, "title": str(data.get("title") or ""),
            "mtime": data.get("mtime"), "history": history, "tag": _tag(data)}


def _tag(data: dict) -> dict:
    return {key: data[key] for key in ("game_id", "rom", "game_title")
            if isinstance(data.get(key), str) and data[key]}


def _ended_at(mtime) -> datetime:
    """Naive UTC, like datetime('now') in the rest of the schema."""
    try:
        return datetime.fromisoformat(mtime).astimezone(timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc).replace(tzinfo=None)


def _resolve_name(conn: sqlite3.Connection, game_id: str, title: str, platform: str,
                  aliases: dict[str, str]) -> str:
    """Alias from the config; else an existing game of the same platform whose
    name matches ignoring case and punctuation (so the Vita's
    "God of War®: Ghost of Sparta" lands on "God of War - Ghost of Sparta");
    else the cleaned title (or the ID when the game has no title)."""
    if aliases.get(game_id):
        return aliases[game_id]
    name = clean_title(title) or game_id
    key = _key(name)
    rows = conn.execute(
        "SELECT DISTINCT COALESCE(canonical_name, display_name) FROM games WHERE platform = ?",
        (platform,),
    ).fetchall()
    for (existing,) in rows:
        if existing and _key(existing) == key:
            return existing
    return name


def _target(conn: sqlite3.Connection, entry: dict, tag: dict, aliases: dict[str, str],
            titles: dict[str, str]) -> tuple[str, str, str | None] | None:
    """(file_path, name, platform) of the game a step belongs to, or None."""
    if entry["id"] not in HOST_IDS:
        platform = platform_for(entry["id"])
        return (f"vita://{entry['id']}",
                _resolve_name(conn, entry["id"], entry["title"], platform, aliases), platform)
    if tag.get("game_id"):
        game_id = tag["game_id"]
        platform = platform_for(game_id)
        title = titles.get(game_id) or normalize_game_name(tag.get("game_title", ""))
        return (f"vita://{game_id}", _resolve_name(conn, game_id, title, platform, aliases), platform)
    if tag.get("rom"):
        folder, _, file_name = tag["rom"].replace("\\", "/").rpartition("/")
        stem = file_name.rsplit(".", 1)[0] if "." in file_name else file_name
        name = normalize_game_name(stem)
        if not name:
            return None
        return f"retroarch://{name}", name, _platform_from_db_name(folder.rpartition("/")[2])
    return None


def _rename_if_named_by_id(conn: sqlite3.Connection, db_id: int, file_path: str, name: str) -> None:
    """A game first seen without a title is named by its ID, and upsert_game
    never replaces a name: when the real one arrives, it takes over (and the
    game goes back to the enricher's queue, which gave up on the ID)."""
    game_id = file_path.removeprefix("vita://")
    if file_path.startswith("vita://") and name != game_id:
        conn.execute(
            "UPDATE games SET display_name = ?, canonical_name = ?, enrichment_retries = 0 "
            "WHERE id = ? AND canonical_name = ?",
            (name, name, db_id, game_id),
        )


def _import_entry(conn: sqlite3.Connection, entry: dict, aliases: dict[str, str],
                  titles: dict[str, str] | None = None) -> int:
    game_id, seconds = entry["id"], entry["seconds"]
    row = conn.execute("SELECT seconds FROM vita_playtime_seen WHERE game_id = ?", (game_id,)).fetchone()
    if row is None:
        conn.execute("INSERT INTO vita_playtime_seen (game_id, seconds) VALUES (?, ?)", (game_id, seconds))
        conn.commit()
        logger.info("Vita play time baseline: %s = %ds", game_id, seconds)
        return 0
    seen = row[0]
    if seconds == seen:
        return 0
    if seconds < seen:
        conn.execute("UPDATE vita_playtime_seen SET seconds = ? WHERE game_id = ?", (seconds, game_id))
        conn.commit()
        logger.warning("Vita play time went down for %s (%d -> %d): new baseline", game_id, seen, seconds)
        return 0

    steps = [step for step in entry["history"] if seen < step[0] < seconds]
    steps.append((seconds, entry["mtime"], entry["tag"]))
    stamp = "%Y-%m-%d %H:%M:%S"
    created = 0
    for total, mtime, tag in sorted(steps, key=lambda step: step[0]):
        delta = total - seen
        if delta <= 0:
            continue
        target = _target(conn, entry, tag, aliases, titles or {})
        if target is None:
            seen = total            # host time with no game: not counted
            continue
        file_path, name, platform = target
        db_id = upsert_game(conn, file_path, display_name=name, canonical_name=name, platform=platform)
        _rename_if_named_by_id(conn, db_id, file_path, name)
        ended = _ended_at(mtime)
        started = ended - timedelta(seconds=delta)
        conn.execute(
            "INSERT INTO sessions (game_id, source, started_at, ended_at, heartbeat_at, duration_s) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (db_id, SOURCE, started.strftime(stamp), ended.strftime(stamp), ended.strftime(stamp), delta),
        )
        seen = total
        created += 1
        logger.info("Imported Vita session: %s (%ds)", name, delta)
    conn.execute("UPDATE vita_playtime_seen SET seconds = ? WHERE game_id = ?", (seconds, game_id))
    conn.commit()
    return created


def import_from_config(conn: sqlite3.Connection, config: dict) -> int:
    """`[watchers] vita_playtime_dir` (empty = off) and the `[vita_aliases]`
    table (title ID -> canonical name) of config.toml."""
    folder = config.get("watchers", {}).get("vita_playtime_dir")
    if not folder:
        return 0
    return import_vita_playtime(conn, folder, config.get("vita_aliases", {}))


def import_vita_playtime(conn: sqlite3.Connection, folder: str | Path,
                         aliases: dict[str, str] | None = None) -> int:
    """Import every exported title in `folder`; returns how many sessions were created."""
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        return 0
    _ensure_state(conn)
    entries = [entry for entry in map(_read_entry, sorted(folder.glob("*.json")))
               if entry is not None and entry["id"] not in IGNORED_IDS]
    titles = {entry["id"]: entry["title"] for entry in entries}   # for the games behind hosts
    imported = 0
    for entry in entries:
        imported += _import_entry(conn, entry, aliases or {}, titles)
    return imported
