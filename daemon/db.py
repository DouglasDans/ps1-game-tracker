import re
import sqlite3
from datetime import date

from daemon.activity import compute_activity_patterns, compute_daily_series, compute_monthly, compute_monthly_series

# Sessões mais curtas que isso são "abri pra testar" — ficam no banco, mas
# fora de todas as estatísticas (via view played_sessions).
MIN_SESSION_S = 120


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS games (
            id               INTEGER PRIMARY KEY,
            file_path        TEXT UNIQUE NOT NULL,
            file_md5         TEXT,
            display_name     TEXT,
            platform         TEXT,
            cover_url        TEXT,
            genre            TEXT,
            release_year     INTEGER,
            enriched_at      DATETIME,
            notion_page_id   TEXT,
            igdb_id          INTEGER,
            screenscraper_id INTEGER,
            ra_game_id       INTEGER
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id               INTEGER PRIMARY KEY,
            game_id          INTEGER NOT NULL REFERENCES games(id),
            source           TEXT NOT NULL,
            started_at       DATETIME NOT NULL DEFAULT (datetime('now')),
            ended_at         DATETIME,
            heartbeat_at     DATETIME,
            duration_s       INTEGER,
            ended_abnormally INTEGER DEFAULT 0,
            synced_to_notion INTEGER DEFAULT 0
        );
    """)
    for col, typedef in [
        ("canonical_name", "TEXT"),
        ("igdb_id", "INTEGER"),
        ("screenscraper_id", "INTEGER"),
        ("enrichment_retries", "INTEGER DEFAULT 0"),
        ("summary", "TEXT"),
        ("developer", "TEXT"),
        ("game_modes", "TEXT"),
        ("publisher", "TEXT"),
    ]:
        try:
            conn.execute(f"ALTER TABLE games ADD COLUMN {col} {typedef}")
            conn.commit()
        except Exception:
            pass
    conn.executescript(f"""
        DROP VIEW IF EXISTS playtime_summary;
        DROP VIEW IF EXISTS played_sessions;
        CREATE VIEW played_sessions AS
        SELECT * FROM sessions
        WHERE ended_at IS NOT NULL AND duration_s >= {MIN_SESSION_S};

        CREATE VIEW playtime_summary AS
        SELECT
            MIN(g.id)                                                          AS id,
            MIN(g.file_path)                                                   AS file_path,
            COALESCE(g.canonical_name, COALESCE(g.display_name, g.file_path)) AS display_name,
            MIN(g.platform)                                                    AS platform,
            MIN(g.cover_url)                                                   AS cover_url,
            MIN(g.genre)                                                       AS genre,
            MIN(g.release_year)                                                AS release_year,
            MIN(g.developer)                                                   AS developer,
            MIN(g.game_modes)                                                  AS game_modes,
            MIN(g.summary)                                                     AS summary,
            COUNT(s.id)                                                        AS session_count,
            SUM(s.duration_s)                                                  AS total_seconds,
            COUNT(DISTINCT DATE(s.started_at))                                 AS days_played,
            MAX(s.started_at)                                                  AS last_played,
            (
                SELECT s2.source
                FROM played_sessions s2
                JOIN games g2 ON g2.id = s2.game_id
                WHERE COALESCE(g2.canonical_name, g2.file_path) = COALESCE(g.canonical_name, g.file_path)
                  AND COALESCE(g2.platform, '') = COALESCE(g.platform, '')
                ORDER BY s2.started_at DESC
                LIMIT 1
            )                                                                  AS last_source
        FROM games g
        JOIN played_sessions s ON s.game_id = g.id
        GROUP BY COALESCE(g.canonical_name, g.file_path), COALESCE(g.platform, '')
        ORDER BY total_seconds DESC;
    """)
    conn.commit()


def upsert_game(
    conn: sqlite3.Connection,
    file_path: str,
    display_name: str | None = None,
    platform: str | None = None,
    canonical_name: str | None = None,
) -> int:
    conn.execute(
        """
        INSERT INTO games (file_path, display_name, platform, canonical_name)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(file_path) DO UPDATE SET
            display_name   = COALESCE(games.display_name,   excluded.display_name),
            platform       = COALESCE(games.platform,       excluded.platform),
            canonical_name = COALESCE(games.canonical_name, excluded.canonical_name)
        """,
        (file_path, display_name, platform, canonical_name),
    )
    conn.commit()
    row = conn.execute("SELECT id FROM games WHERE file_path = ?", (file_path,)).fetchone()
    return row[0]


_NOT_ALNUM = re.compile(r"[\W_]+")


def name_key(name: str) -> str:
    """Nome sem caixa, pontuação nem espaço: "LEGO Batman: The Videogame" e
    "LEGO Batman - The Video Game" dão a mesma chave."""
    return _NOT_ALNUM.sub("", name.lower())


def adopt_vita_games(conn: sqlite3.Connection, canonical_name: str, platform: str | None) -> None:
    """Um jogo local (nome do arquivo) assume as linhas vita:// da mesma
    plataforma com a mesma chave de nome, que o Vita pode ter criado antes
    com o título dele: assim as duas se agrupam no dashboard e na Biblioteca,
    seja qual for a ordem em que o jogo apareceu."""
    key = name_key(canonical_name)
    rows = conn.execute(
        "SELECT id, canonical_name FROM games "
        "WHERE file_path LIKE 'vita://%' AND platform = ? AND canonical_name != ?",
        (platform, canonical_name),
    ).fetchall()
    ids = [row[0] for row in rows if row[1] and name_key(row[1]) == key]
    if ids:
        conn.executemany("UPDATE games SET canonical_name = ? WHERE id = ?",
                         [(canonical_name, game_id) for game_id in ids])
        conn.commit()


def open_session(conn: sqlite3.Connection, game_id: int, source: str) -> int:
    cursor = conn.execute(
        "INSERT INTO sessions (game_id, source, started_at, heartbeat_at) "
        "VALUES (?, ?, datetime('now'), datetime('now'))",
        (game_id, source),
    )
    conn.commit()
    return cursor.lastrowid


def close_session(conn: sqlite3.Connection, session_id: int, abnormal: bool = False) -> None:
    conn.execute(
        """
        UPDATE sessions
        SET ended_at         = datetime('now'),
            heartbeat_at     = datetime('now'),
            duration_s       = CAST(
                (julianday('now') - julianday(started_at)) * 86400 AS INTEGER
            ),
            ended_abnormally = ?
        WHERE id = ?
        """,
        (1 if abnormal else 0, session_id),
    )
    conn.commit()


def resume_session(conn: sqlite3.Connection, session_id: int) -> None:
    conn.execute(
        """
        UPDATE sessions
        SET ended_at         = NULL,
            duration_s       = NULL,
            ended_abnormally = 0,
            heartbeat_at     = datetime('now')
        WHERE id = ?
        """,
        (session_id,),
    )
    conn.commit()


def heartbeat(conn: sqlite3.Connection, session_id: int) -> None:
    conn.execute(
        "UPDATE sessions SET heartbeat_at = datetime('now') WHERE id = ?",
        (session_id,),
    )
    conn.commit()


def get_played_canonical(conn: sqlite3.Connection) -> list[dict]:
    """Jogos jogados por canonical_name (a view usa o canonical como
    display_name) — a chave para cruzar com os arquivos do disco."""
    rows = conn.execute(
        "SELECT display_name AS canonical_name, platform, total_seconds FROM playtime_summary"
    ).fetchall()
    return [dict(r) for r in rows]


def get_opened_canonical(conn: sqlite3.Connection) -> list[dict]:
    """Todo jogo com alguma sessão, inclusive as curtas (< MIN_SESSION_S)
    que ficam fora da playtime_summary — "abriu, mas não jogou"."""
    rows = conn.execute(
        "SELECT DISTINCT COALESCE(g.canonical_name, g.file_path) AS canonical_name, g.platform "
        "FROM games g JOIN sessions s ON s.game_id = g.id"
    ).fetchall()
    return [dict(r) for r in rows]


def get_open_sessions(conn: sqlite3.Connection) -> list[dict]:
    """Sessões sem ended_at, mais recente primeiro (com o file_path do jogo)."""
    rows = conn.execute(
        """
        SELECT s.id, s.source, g.file_path
        FROM sessions s
        JOIN games g ON g.id = s.game_id
        WHERE s.ended_at IS NULL
        ORDER BY s.started_at DESC, s.id DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def close_orphan_session(conn: sqlite3.Connection, session_id: int) -> None:
    """Fecha no último heartbeat, como o crash_recovery (não em 'agora')."""
    conn.execute(
        """
        UPDATE sessions
        SET ended_at         = COALESCE(heartbeat_at, started_at),
            duration_s       = CAST(
                (julianday(COALESCE(heartbeat_at, started_at)) - julianday(started_at)) * 86400
                AS INTEGER
            ),
            ended_abnormally = 1
        WHERE id = ?
        """,
        (session_id,),
    )
    conn.commit()


def crash_recovery(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        """
        UPDATE sessions
        SET ended_at         = COALESCE(heartbeat_at, started_at),
            duration_s       = CAST(
                (julianday(COALESCE(heartbeat_at, started_at)) - julianday(started_at)) * 86400
                AS INTEGER
            ),
            ended_abnormally = 1
        WHERE ended_at IS NULL
          AND (heartbeat_at IS NULL OR heartbeat_at < datetime('now', '-5 minutes'))
        """
    )
    conn.commit()
    return cursor.rowcount


def get_active_session(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        """
        SELECT s.id, s.game_id, s.source, s.started_at,
               g.file_path,
               COALESCE(g.display_name, g.file_path) AS display_name
        FROM sessions s
        JOIN games g ON g.id = s.game_id
        WHERE s.ended_at IS NULL
        ORDER BY s.started_at DESC
        LIMIT 1
        """
    ).fetchone()
    return dict(row) if row else None


def reset_all_enrichment(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        """
        UPDATE games SET
            enriched_at        = NULL,
            enrichment_retries = 0,
            cover_url          = NULL,
            igdb_id            = NULL,
            screenscraper_id   = NULL,
            display_name       = COALESCE(canonical_name, display_name)
        WHERE enriched_at IS NOT NULL OR enrichment_retries > 0
        """
    )
    conn.commit()
    return cursor.rowcount


def get_unenriched_games(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id, file_path, display_name, platform, canonical_name "
        "FROM games WHERE enriched_at IS NULL AND enrichment_retries < 3"
    ).fetchall()
    return [dict(r) for r in rows]


def get_untried_games(conn: sqlite3.Connection, path_prefix: str) -> list[dict]:
    """Games under path_prefix the enricher never looked at.

    For importers that create games outside the startup queue: after one try
    the retry count moves off 0, so polling this never queues a game twice.
    """
    rows = conn.execute(
        "SELECT id, file_path, display_name, platform, canonical_name "
        "FROM games WHERE enriched_at IS NULL AND enrichment_retries = 0 "
        "AND file_path LIKE ? || '%'",
        (path_prefix,),
    ).fetchall()
    return [dict(r) for r in rows]


def update_game_enrichment(
    conn: sqlite3.Connection,
    game_id: int,
    *,
    display_name: str | None = None,
    cover_url: str | None = None,
    genre: str | None = None,
    release_year: int | None = None,
    igdb_id: int | None = None,
    screenscraper_id: int | None = None,
    summary: str | None = None,
    developer: str | None = None,
    publisher: str | None = None,
    game_modes: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE games SET
            display_name     = COALESCE(?, display_name),
            cover_url        = COALESCE(?, cover_url),
            genre            = COALESCE(?, genre),
            release_year     = COALESCE(?, release_year),
            igdb_id          = COALESCE(?, igdb_id),
            screenscraper_id = COALESCE(?, screenscraper_id),
            summary          = COALESCE(?, summary),
            developer        = COALESCE(?, developer),
            publisher        = COALESCE(?, publisher),
            game_modes       = COALESCE(?, game_modes),
            enriched_at      = datetime('now')
        WHERE id = ?
        """,
        (display_name, cover_url, genre, release_year, igdb_id, screenscraper_id,
         summary, developer, publisher, game_modes, game_id),
    )
    conn.commit()


def increment_enrichment_retries(conn: sqlite3.Connection, game_id: int) -> None:
    conn.execute(
        "UPDATE games SET enrichment_retries = enrichment_retries + 1 WHERE id = ?",
        (game_id,),
    )
    conn.commit()


def get_game_detail(conn: sqlite3.Connection, game_id: int) -> dict | None:
    game = conn.execute(
        "SELECT id, file_path, display_name, platform, cover_url, genre, release_year, igdb_id, canonical_name, "
        "summary, developer, publisher, game_modes "
        "FROM games WHERE id = ?",
        (game_id,),
    ).fetchone()
    if not game:
        return None

    group_key = game["canonical_name"] or game["file_path"]
    platform_key = game["platform"] or ""

    summary = conn.execute(
        """
        SELECT COUNT(s.id) AS session_count,
               COALESCE(SUM(s.duration_s), 0) AS total_seconds,
               MAX(s.started_at) AS last_played,
               MIN(s.started_at) AS first_played,
               CASE WHEN COUNT(s.id) > 0 THEN AVG(s.duration_s) ELSE NULL END AS avg_session_s,
               MAX(s.duration_s) AS longest_session_s
        FROM played_sessions s
        JOIN games g ON g.id = s.game_id
        WHERE COALESCE(g.canonical_name, g.file_path) = ?
          AND COALESCE(g.platform, '') = ?
        """,
        (group_key, platform_key),
    ).fetchone()

    longest_row = conn.execute(
        """
        SELECT DATE(s.started_at) AS day
        FROM played_sessions s
        JOIN games g ON g.id = s.game_id
        WHERE COALESCE(g.canonical_name, g.file_path) = ?
          AND COALESCE(g.platform, '') = ?
        ORDER BY s.duration_s DESC
        LIMIT 1
        """,
        (group_key, platform_key),
    ).fetchone()

    best_day_row = conn.execute(
        """
        SELECT DATE(s.started_at) AS day, SUM(s.duration_s) AS total
        FROM played_sessions s
        JOIN games g ON g.id = s.game_id
        WHERE COALESCE(g.canonical_name, g.file_path) = ?
          AND COALESCE(g.platform, '') = ?
        GROUP BY DATE(s.started_at)
        ORDER BY total DESC
        LIMIT 1
        """,
        (group_key, platform_key),
    ).fetchone()

    sessions = conn.execute(
        """
        SELECT s.id, s.started_at, s.ended_at, s.duration_s, s.source
        FROM played_sessions s
        JOIN games g ON g.id = s.game_id
        WHERE COALESCE(g.canonical_name, g.file_path) = ?
          AND COALESCE(g.platform, '') = ?
        ORDER BY s.started_at DESC
        """,
        (group_key, platform_key),
    ).fetchall()

    return {
        "id": game_id,
        "display_name": game["display_name"],
        "platform": game["platform"],
        "cover_url": game["cover_url"],
        "genre": game["genre"],
        "release_year": game["release_year"],
        "igdb_id": game["igdb_id"],
        "summary": game["summary"],
        "developer": game["developer"],
        "publisher": game["publisher"],
        "game_modes": game["game_modes"],
        "total_seconds": summary["total_seconds"],
        "session_count": summary["session_count"],
        "last_played": summary["last_played"],
        "first_played": summary["first_played"],
        "avg_session_s": summary["avg_session_s"],
        "longest_session_s": summary["longest_session_s"],
        "longest_session_date": longest_row["day"] if longest_row else None,
        "best_day": best_day_row["day"] if best_day_row else None,
        "best_day_total_s": best_day_row["total"] if best_day_row else None,
        "sessions": [dict(s) for s in sessions],
    }


def get_stats_summary(conn: sqlite3.Connection) -> dict:
    totals = conn.execute(
        """
        SELECT COALESCE(SUM(s.duration_s), 0) AS total_seconds,
               COUNT(DISTINCT COALESCE(g.canonical_name, g.file_path) || '|' || COALESCE(g.platform, '')) AS total_games,
               COUNT(s.id) AS total_sessions,
               COUNT(DISTINCT DATE(s.started_at)) AS total_days_played
        FROM played_sessions s
        JOIN games g ON g.id = s.game_id
        """,
    ).fetchone()

    most_played = conn.execute(
        "SELECT id, display_name, total_seconds FROM playtime_summary LIMIT 1"
    ).fetchone()

    longest = conn.execute(
        """
        SELECT s.duration_s, s.started_at,
               COALESCE(g.canonical_name, g.display_name, g.file_path) AS display_name
        FROM played_sessions s
        JOIN games g ON g.id = s.game_id
        ORDER BY s.duration_s DESC
        LIMIT 1
        """,
    ).fetchone()

    total_secs = totals["total_seconds"]

    by_platform = conn.execute(
        """
        WITH resolved AS (
            SELECT s.duration_s,
                   COALESCE(
                       g.platform,
                       (SELECT g2.platform FROM games g2
                        WHERE g2.canonical_name = g.canonical_name
                          AND g2.platform IS NOT NULL
                        LIMIT 1),
                       'Outros'
                   ) AS platform
            FROM played_sessions s
            JOIN games g ON g.id = s.game_id
        )
        SELECT platform, COALESCE(SUM(duration_s), 0) AS total_seconds
        FROM resolved
        GROUP BY platform
        ORDER BY total_seconds DESC
        """,
    ).fetchall()

    return {
        "total_seconds": total_secs,
        "total_games": totals["total_games"],
        "total_sessions": totals["total_sessions"],
        "total_days_played": totals["total_days_played"],
        "most_played": dict(most_played) if most_played else None,
        "longest_session": dict(longest) if longest else None,
        "by_platform": [
            {
                "platform": row["platform"],
                "total_seconds": row["total_seconds"],
                "pct": round(row["total_seconds"] * 100 / total_secs) if total_secs > 0 else 0,
            }
            for row in by_platform
        ],
    }


def get_activity_stats(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        "SELECT started_at, duration_s FROM played_sessions"
    ).fetchall()
    return compute_activity_patterns([dict(r) for r in rows])


def _monthly_rows(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT s.started_at, s.duration_s, g.id AS game_id,
               COALESCE(g.canonical_name, g.file_path) || '|' || COALESCE(g.platform, '') AS game_key,
               COALESCE(g.canonical_name, g.display_name, g.file_path) AS display_name,
               g.platform, g.cover_url
        FROM played_sessions s
        JOIN games g ON g.id = s.game_id
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_monthly_stats(conn: sqlite3.Connection, today: date | None = None) -> list[dict]:
    return compute_monthly(_monthly_rows(conn), today=today)


def get_monthly_series(conn: sqlite3.Connection, today: date | None = None) -> dict:
    return compute_monthly_series(_monthly_rows(conn), today=today)


def get_daily_series(conn: sqlite3.Connection, today: date | None = None) -> dict:
    return compute_daily_series(_monthly_rows(conn), today=today)


def get_longest_sessions(conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
    rows = conn.execute(
        """
        SELECT s.id, s.game_id,
               COALESCE(g.canonical_name, g.display_name, g.file_path) AS display_name,
               g.platform, g.cover_url, s.source,
               s.started_at, s.ended_at, s.duration_s
        FROM played_sessions s
        JOIN games g ON g.id = s.game_id
        ORDER BY s.duration_s DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_games(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id, file_path, display_name, platform, cover_url, genre, release_year, "
        "developer, game_modes, summary, "
        "session_count, total_seconds, days_played, last_played, last_source FROM playtime_summary"
    ).fetchall()
    return [dict(r) for r in rows]
