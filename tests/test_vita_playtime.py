"""Vita play time importer (rules VT-01..VT-14).

The vita-sync service on the Pi exports one JSON per game ({id, seconds, title,
mtime}); this watcher turns the growth of that running total into sessions."""

import json

from daemon.db import upsert_game
from daemon.watchers.vita import (
    clean_title,
    import_vita_playtime,
    platform_for,
)


def export(folder, game_id, seconds, title="", mtime="2026-11-24T23:30:00+00:00"):
    (folder / f"{game_id}.json").write_text(
        json.dumps({"id": game_id, "seconds": seconds, "title": title, "mtime": mtime}),
        encoding="utf-8")


def sessions(conn):
    return [dict(r) for r in conn.execute(
        "SELECT g.file_path, g.display_name, g.canonical_name, g.platform, s.source, "
        "s.started_at, s.ended_at, s.heartbeat_at, s.duration_s, s.ended_abnormally "
        "FROM sessions s JOIN games g ON g.id = s.game_id ORDER BY s.id")]


def test_vt01_first_reading_is_only_the_baseline(conn, tmp_path):
    export(tmp_path, "UCUS98632", 6259, "Gran Turismo®")
    assert import_vita_playtime(conn, tmp_path) == 0
    assert sessions(conn) == []


def test_vt05_growth_becomes_one_session_ending_at_the_file_date(conn, tmp_path):
    export(tmp_path, "UCUS98632", 6259, "Gran Turismo®")
    import_vita_playtime(conn, tmp_path)
    export(tmp_path, "UCUS98632", 6259 + 1800, "Gran Turismo®", mtime="2026-11-25T01:00:00+00:00")
    assert import_vita_playtime(conn, tmp_path) == 1
    (session,) = sessions(conn)
    assert session["source"] == "vita"
    assert session["duration_s"] == 1800
    assert session["started_at"] == "2026-11-25 00:30:00"     # naive UTC, like datetime('now')
    assert session["ended_at"] == session["heartbeat_at"] == "2026-11-25 01:00:00"
    assert session["ended_abnormally"] == 0


def test_vt14_running_twice_creates_nothing_new(conn, tmp_path):
    export(tmp_path, "UCUS98632", 100, "Gran Turismo®")
    import_vita_playtime(conn, tmp_path)
    export(tmp_path, "UCUS98632", 700, "Gran Turismo®")
    import_vita_playtime(conn, tmp_path)
    assert import_vita_playtime(conn, tmp_path) == 0
    assert len(sessions(conn)) == 1


def test_vt10_a_counter_that_goes_down_is_a_new_baseline_not_a_negative_session(conn, tmp_path):
    export(tmp_path, "UCUS98632", 5000, "Gran Turismo®")
    import_vita_playtime(conn, tmp_path)
    export(tmp_path, "UCUS98632", 120, "Gran Turismo®")          # plugin data reset
    assert import_vita_playtime(conn, tmp_path) == 0
    export(tmp_path, "UCUS98632", 420, "Gran Turismo®")
    assert import_vita_playtime(conn, tmp_path) == 1
    assert sessions(conn)[0]["duration_s"] == 300


def test_vt12_short_sessions_are_still_recorded(conn, tmp_path):
    export(tmp_path, "UCUS98632", 100, "Gran Turismo®")
    import_vita_playtime(conn, tmp_path)
    export(tmp_path, "UCUS98632", 130, "Gran Turismo®")
    assert import_vita_playtime(conn, tmp_path) == 1


def test_vt02_system_apps_are_never_imported(conn, tmp_path):
    for app in ("VITASHELL", "EMU4VPLUS", "AUTOPLUG2", "TPLG00001", "VXMB00001", "VXMBUPDTR",
                "UCJS10041", "VITADBDLD", "SKGD3PL0Y", "XYZZ00002", "PCSI00011", "RETROFLOW", "RETROLNCR",
                "PKGJ00000"):
        export(tmp_path, app, 100, "x")
    import_vita_playtime(conn, tmp_path)
    for app in ("VITASHELL", "EMU4VPLUS", "AUTOPLUG2", "TPLG00001", "VXMB00001", "VXMBUPDTR",
                "UCJS10041", "VITADBDLD", "SKGD3PL0Y", "XYZZ00002", "PCSI00011", "RETROFLOW", "RETROLNCR",
                "PKGJ00000"):
        export(tmp_path, app, 9000, "x")
    assert import_vita_playtime(conn, tmp_path) == 0
    assert conn.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 0


def test_vt03_platform_comes_from_the_id_prefix():
    assert platform_for("PCSA00011") == "PS Vita"
    assert platform_for("PCSE00791") == "PS Vita"
    assert platform_for("ULUS10160") == "PSP"
    assert platform_for("UCUS98632") == "PSP"
    assert platform_for("SCUS94455") == "PS1"
    assert platform_for("SLUS01369") == "PS1"
    assert platform_for("SCES00000") == "PS1"
    assert platform_for("GTASA0000") == "PS Vita"      # homebrew runs on the Vita
    assert platform_for("SHIPOFHAR") == "PS Vita"


def test_vt06_a_new_game_enters_with_its_cleaned_title_and_platform(conn, tmp_path):
    export(tmp_path, "ULUS10380", 100, "LEGO® Batman™: The Videogame")
    import_vita_playtime(conn, tmp_path)
    export(tmp_path, "ULUS10380", 700, "LEGO® Batman™: The Videogame")
    import_vita_playtime(conn, tmp_path)
    (session,) = sessions(conn)
    assert (session["file_path"], session["platform"]) == ("vita://ULUS10380", "PSP")
    assert session["display_name"] == session["canonical_name"] == "LEGO Batman: The Videogame"


def test_vt06_missing_title_falls_back_to_the_id(conn, tmp_path):
    export(tmp_path, "GTASA0000", 10, "")
    import_vita_playtime(conn, tmp_path)
    export(tmp_path, "GTASA0000", 400, "")
    import_vita_playtime(conn, tmp_path)
    assert sessions(conn)[0]["canonical_name"] == "GTASA0000"


def test_vt07_title_cleaning_removes_trademarks_and_extra_spaces():
    assert clean_title("Gran Turismo®") == "Gran Turismo"
    assert clean_title("CTR: Crash Team Racing™") == "CTR: Crash Team Racing"
    assert clean_title("  Crash™   Tag Team Racing ") == "Crash Tag Team Racing"


def test_vt08_it_joins_an_existing_game_of_the_same_platform_by_name(conn, tmp_path):
    existing = upsert_game(conn, "/mnt/usb-flash/Retrogaming/PSP/God of War - Ghost of Sparta (USA).chd",
                           display_name="God of War: Ghost of Sparta",
                           canonical_name="God of War - Ghost of Sparta", platform="PSP")
    export(tmp_path, "UCUS98737", 100, "God of War®: Ghost of Sparta")
    import_vita_playtime(conn, tmp_path)
    export(tmp_path, "UCUS98737", 1000, "God of War®: Ghost of Sparta")
    import_vita_playtime(conn, tmp_path)
    (session,) = sessions(conn)
    assert session["canonical_name"] == "God of War - Ghost of Sparta"
    assert session["platform"] == "PSP"
    assert existing != conn.execute("SELECT id FROM games WHERE file_path = 'vita://UCUS98737'").fetchone()[0]


def test_vt08_the_same_title_on_another_platform_is_a_different_game(conn, tmp_path):
    upsert_game(conn, "/mnt/usb-flash/Retrogaming/PS1/Gran Turismo (USA).chd",
                display_name="Gran Turismo", canonical_name="Gran Turismo", platform="PS1")
    export(tmp_path, "UCUS98632", 100, "Gran Turismo®")           # the PSP one
    import_vita_playtime(conn, tmp_path)
    export(tmp_path, "UCUS98632", 700, "Gran Turismo®")
    import_vita_playtime(conn, tmp_path)
    assert sessions(conn)[0]["platform"] == "PSP"


def test_vt09_an_alias_wins_over_the_title(conn, tmp_path):
    aliases = {"SCUS94455": "Gran Turismo 2"}
    export(tmp_path, "SCUS94455", 100, "GRAN TURISMO 2 - THE REAL DRIVING SIMULATOR")
    import_vita_playtime(conn, tmp_path, aliases)
    export(tmp_path, "SCUS94455", 900, "GRAN TURISMO 2 - THE REAL DRIVING SIMULATOR")
    import_vita_playtime(conn, tmp_path, aliases)
    assert sessions(conn)[0]["canonical_name"] == "Gran Turismo 2"


def test_vt11_both_discs_of_a_game_become_one_game(conn, tmp_path):
    aliases = {"SCUS94455": "Gran Turismo 2", "SCUS94488": "Gran Turismo 2"}
    for game_id in ("SCUS94455", "SCUS94488"):
        export(tmp_path, game_id, 100, "GRAN TURISMO 2")
    import_vita_playtime(conn, tmp_path, aliases)
    for game_id in ("SCUS94455", "SCUS94488"):
        export(tmp_path, game_id, 400, "GRAN TURISMO 2")
    import_vita_playtime(conn, tmp_path, aliases)
    total = conn.execute(
        "SELECT total_seconds FROM playtime_summary WHERE display_name = 'Gran Turismo 2'").fetchone()[0]
    assert total == 600


def test_vt13_broken_files_do_not_stop_the_import(conn, tmp_path):
    (tmp_path / "BAD.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "EMPTY.json").write_text("{}", encoding="utf-8")
    export(tmp_path, "UCUS98632", 100, "Gran Turismo®")
    import_vita_playtime(conn, tmp_path)
    export(tmp_path, "UCUS98632", 700, "Gran Turismo®")
    assert import_vita_playtime(conn, tmp_path) == 1


def test_vt13_missing_folder_is_nothing_to_do(conn, tmp_path):
    assert import_vita_playtime(conn, tmp_path / "does-not-exist") == 0


def test_vt15_the_folder_and_aliases_come_from_the_config(conn, tmp_path):
    from daemon.watchers.vita import import_from_config
    config = {"watchers": {"vita_playtime_dir": str(tmp_path)},
              "vita_aliases": {"SCUS94455": "Gran Turismo 2"}}
    export(tmp_path, "SCUS94455", 100, "GRAN TURISMO 2")
    import_from_config(conn, config)
    export(tmp_path, "SCUS94455", 700, "GRAN TURISMO 2")
    assert import_from_config(conn, config) == 1
    assert sessions(conn)[0]["canonical_name"] == "Gran Turismo 2"


def test_vt15_without_a_folder_in_the_config_the_watcher_is_off(conn):
    from daemon.watchers.vita import import_from_config
    assert import_from_config(conn, {"watchers": {}}) == 0
    assert import_from_config(conn, {"watchers": {"vita_playtime_dir": ""}}) == 0


def export_with_history(folder, game_id, seconds, history, mtime="2026-11-28T20:00:00+00:00"):
    (folder / f"{game_id}.json").write_text(json.dumps({
        "id": game_id, "seconds": seconds, "title": "Gran Turismo®", "mtime": mtime,
        "history": [{"seconds": s, "mtime": m} for s, m in history]}), encoding="utf-8")


def test_vt16_sessions_played_away_from_the_pi_stay_separate_with_their_dates(conn, tmp_path):
    # three 2 h sessions on the Vita before it talked to the Pi again
    export(tmp_path, "UCUS98632", 1000)
    import_vita_playtime(conn, tmp_path)
    export_with_history(tmp_path, "UCUS98632", 1000 + 21600, [
        (1000 + 7200, "2026-11-23T22:00:00+00:00"),
        (1000 + 14400, "2026-11-25T22:00:00+00:00")],
        mtime="2026-11-27T22:00:00+00:00")
    assert import_vita_playtime(conn, tmp_path) == 3
    got = [(s["started_at"], s["ended_at"], s["duration_s"]) for s in sessions(conn)]
    assert got == [
        ("2026-11-23 20:00:00", "2026-11-23 22:00:00", 7200),
        ("2026-11-25 20:00:00", "2026-11-25 22:00:00", 7200),
        ("2026-11-27 20:00:00", "2026-11-27 22:00:00", 7200)]


def test_vt17_history_already_counted_is_skipped(conn, tmp_path):
    export(tmp_path, "UCUS98632", 1000)
    import_vita_playtime(conn, tmp_path)
    export_with_history(tmp_path, "UCUS98632", 3000, [(2000, "2026-11-23T22:00:00+00:00")])
    import_vita_playtime(conn, tmp_path)
    # later export keeps the old points in history: nothing is counted twice
    export_with_history(tmp_path, "UCUS98632", 4000, [
        (2000, "2026-11-23T22:00:00+00:00"), (3000, "2026-11-28T20:00:00+00:00")],
        mtime="2026-11-29T20:00:00+00:00")
    assert import_vita_playtime(conn, tmp_path) == 1
    assert [s["duration_s"] for s in sessions(conn)] == [1000, 1000, 1000]


def test_vt18_a_point_between_the_baseline_and_a_history_step_is_split_from_the_baseline(conn, tmp_path):
    export(tmp_path, "UCUS98632", 1500)
    import_vita_playtime(conn, tmp_path)
    export_with_history(tmp_path, "UCUS98632", 3000, [
        (1000, "2026-11-20T22:00:00+00:00"), (2000, "2026-11-23T22:00:00+00:00")])
    assert import_vita_playtime(conn, tmp_path) == 2
    assert [s["duration_s"] for s in sessions(conn)] == [500, 1000]


def test_vt19_first_reading_with_history_is_still_only_the_baseline(conn, tmp_path):
    export_with_history(tmp_path, "UCUS98632", 3000, [(2000, "2026-11-23T22:00:00+00:00")])
    assert import_vita_playtime(conn, tmp_path) == 0
    assert sessions(conn) == []


def export_host(folder, host_id, seconds, mtime, history=(), **current):
    (folder / f"{host_id}.json").write_text(json.dumps({
        "id": host_id, "seconds": seconds, "title": "", "mtime": mtime,
        "history": [dict(seconds=s, mtime=m, **tag) for s, m, tag in history], **current}),
        encoding="utf-8")


def test_vt20_psp_time_through_retroflow_goes_to_the_game(conn, tmp_path):
    export(tmp_path, "ULUS10380", 1752, "LEGO® Batman™: The Videogame")
    export_host(tmp_path, "RETROLNCR", 477, "2026-11-28T18:03:06+00:00", game_id="SCUS94244")
    import_vita_playtime(conn, tmp_path)                    # baselines
    export_host(tmp_path, "RETROLNCR", 917, "2026-11-28T18:19:06+00:00", game_id="ULUS10380")
    assert import_vita_playtime(conn, tmp_path) == 1
    (session,) = sessions(conn)
    assert session["file_path"] == "vita://ULUS10380"
    assert session["display_name"] == "LEGO Batman: The Videogame"
    assert session["platform"] == "PSP"
    assert session["duration_s"] == 440
    assert session["ended_at"] == "2026-11-28 18:19:06"


def test_vt21_each_retroflow_step_goes_to_its_own_game(conn, tmp_path):
    export_host(tmp_path, "RETROLNCR", 100, "2026-11-27T10:00:00+00:00")
    import_vita_playtime(conn, tmp_path)
    export_host(tmp_path, "RETROLNCR", 900, "2026-11-28T20:00:00+00:00",
                history=[(400, "2026-11-27T22:00:00+00:00", {"game_id": "SCUS94244"})],
                game_id="UCUS98632")
    assert import_vita_playtime(conn, tmp_path) == 2
    got = [(s["file_path"], s["platform"], s["duration_s"]) for s in sessions(conn)]
    assert got == [("vita://SCUS94244", "PS1", 300), ("vita://UCUS98632", "PSP", 500)]


def test_vt22_emu4vita_time_goes_to_the_rom_like_retroarch_on_the_pi(conn, tmp_path):
    upsert_game(conn, "retroarch://Pokemon - FireRed Version", display_name="Pokemon - FireRed Version",
                canonical_name="Pokemon - FireRed Version", platform="GBA")
    export_host(tmp_path, "EMU4VPLUS", 2901, "2026-11-28T17:47:54+00:00")
    import_vita_playtime(conn, tmp_path)
    rom = "ux0:data/RetroFlow/ROMS/Nintendo - Game Boy Advance/Pokemon - FireRed Version (USA).gba"
    export_host(tmp_path, "EMU4VPLUS", 2995, "2026-11-28T17:49:37+00:00", rom=rom)
    assert import_vita_playtime(conn, tmp_path) == 1
    (session,) = sessions(conn)
    assert session["file_path"] == "retroarch://Pokemon - FireRed Version"
    assert session["platform"] == "GBA"
    assert session["source"] == "vita"
    assert session["duration_s"] == 94


def test_vt23_a_host_step_without_a_game_is_not_counted_but_moves_the_baseline(conn, tmp_path):
    export_host(tmp_path, "RETROLNCR", 100, "2026-11-27T10:00:00+00:00")
    import_vita_playtime(conn, tmp_path)
    export_host(tmp_path, "RETROLNCR", 400, "2026-11-27T22:00:00+00:00")
    assert import_vita_playtime(conn, tmp_path) == 0
    export_host(tmp_path, "RETROLNCR", 700, "2026-11-28T22:00:00+00:00", game_id="UCUS98632")
    assert import_vita_playtime(conn, tmp_path) == 1
    assert [s["duration_s"] for s in sessions(conn)] == [300]


def test_vt24_a_retroflow_game_without_a_record_takes_the_gamedb_title(conn, tmp_path):
    """Games started from RetroFlow have no record (so no title) of their own:
    vita-sync sends the DuckStation gamedb name as `game_title`, which joins
    the game on the Pi (SCUS94154 used to show up as "SCUS94154")."""
    upsert_game(conn, "/mnt/usb-flash/Retrogaming/PS1/Crash Bandicoot 2 - Cortex Strikes Back (USA).chd",
                display_name="Crash Bandicoot 2: Cortex Strikes Back",
                canonical_name="Crash Bandicoot 2 - Cortex Strikes Back", platform="PS1")
    export_host(tmp_path, "RETROLNCR", 100, "2026-12-02T23:00:00+00:00")
    import_vita_playtime(conn, tmp_path)
    export_host(tmp_path, "RETROLNCR", 900, "2026-12-03T00:16:46+00:00",
                history=[(400, "2026-12-02T23:50:40+00:00",
                          {"game_id": "SCUS94163", "game_title": "Final Fantasy VII (Disc 1)"})],
                game_id="SCUS94154", game_title="Crash Bandicoot 2 - Cortex Strikes Back")
    import_vita_playtime(conn, tmp_path)
    got = [(s["file_path"], s["canonical_name"]) for s in sessions(conn)]
    assert got == [("vita://SCUS94163", "Final Fantasy VII"),
                   ("vita://SCUS94154", "Crash Bandicoot 2 - Cortex Strikes Back")]


def test_vt24_a_game_named_by_its_id_is_renamed_when_the_title_arrives(conn, tmp_path):
    export_host(tmp_path, "RETROLNCR", 100, "2026-12-02T23:00:00+00:00")
    import_vita_playtime(conn, tmp_path)
    export_host(tmp_path, "RETROLNCR", 400, "2026-12-02T23:47:47+00:00", game_id="SCUS94154")
    import_vita_playtime(conn, tmp_path)
    assert sessions(conn)[0]["canonical_name"] == "SCUS94154"
    export_host(tmp_path, "RETROLNCR", 900, "2026-12-03T00:16:46+00:00",
                game_id="SCUS94154", game_title="Crash Bandicoot 2 - Cortex Strikes Back")
    import_vita_playtime(conn, tmp_path)
    assert {(s["display_name"], s["canonical_name"]) for s in sessions(conn)} == {
        ("Crash Bandicoot 2 - Cortex Strikes Back", "Crash Bandicoot 2 - Cortex Strikes Back")}
    retries = conn.execute("SELECT enrichment_retries FROM games WHERE file_path = 'vita://SCUS94154'")
    assert retries.fetchone()[0] == 0          # back in the enricher's queue for its cover
