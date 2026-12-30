import pytest

from daemon.watchers.udpfs import START_READS, START_WINDOW, IsoReads, UdpfsWatcher

GT3 = "/srv/ps2/DVD/PBPX_955.03.Gran Turismo 3.iso"
CNK = "/srv/ps2/DVD/SLUS_206.49.Crash Nitro Kart.iso"


class Console:
    """PS2 de mentira: o que foi lido, o que o udpfsd tem aberto e o link."""

    def __init__(self):
        self.read: set[str] = set()
        self.open = {GT3, CNK}
        self.up = True
        self.drops = 5
        self.bytes = 0
        self.udpfsd_reads = True

    def activity(self):
        self.bytes += 2048 if self.udpfsd_reads else 0
        return self.open, self.bytes

    def watcher(self, **kwargs):
        return UdpfsWatcher(lambda: self.read, self.activity, lambda: (self.up, self.drops), **kwargs)


@pytest.fixture
def ps2():
    return Console()


def play(ps2, watcher, path=GT3, polls=START_READS):
    ps2.read = {path}
    result = None
    for _ in range(polls):
        result = watcher.poll()
    ps2.read = set()
    return result


def test_open_iso_without_reads_is_not_a_game(ps2):
    # O udpfsd mantém ISOs abertas depois que o jogo acaba.
    assert ps2.watcher().poll() == (None, None)


def test_brief_read_is_not_a_game(ps2):
    assert play(ps2, ps2.watcher(), polls=START_READS - 1) == (None, None)


def test_old_reads_expire(ps2):
    watcher = ps2.watcher()
    play(ps2, watcher, polls=START_READS - 1)
    for _ in range(START_WINDOW):
        watcher.poll()
    assert play(ps2, watcher, polls=1) == (None, None)


def test_sustained_read_starts_the_game(ps2):
    assert play(ps2, ps2.watcher()) == (GT3, "udpfs")


def test_reads_by_another_program_are_ignored(ps2):
    ps2.open = {CNK}
    assert play(ps2, ps2.watcher()) == (None, None)


def test_samba_reading_an_iso_udpfsd_left_open_is_ignored(ps2):
    ps2.udpfsd_reads = False
    assert play(ps2, ps2.watcher()) == (None, None)


def test_pause_without_reads_keeps_the_game(ps2):
    watcher = ps2.watcher()
    play(ps2, watcher)
    for _ in range(200):
        assert watcher.poll() == (GT3, "udpfs")


def test_link_down_ends_the_game(ps2):
    watcher = ps2.watcher()
    play(ps2, watcher)
    ps2.up = False
    assert watcher.poll() == (None, None)


def test_link_flap_between_polls_ends_the_game(ps2):
    # Sair para o menu do RiptOPL: o link cai e volta antes do próximo poll.
    watcher = ps2.watcher()
    play(ps2, watcher)
    ps2.drops += 1
    assert watcher.poll() == (None, None)
    assert watcher.poll() == (None, None)


def test_switches_to_another_game(ps2):
    watcher = ps2.watcher()
    play(ps2, watcher)
    assert play(ps2, watcher, CNK) == (CNK, "udpfs")


def test_adopted_game_survives_a_daemon_restart(ps2):
    assert ps2.watcher(active=GT3).poll() == (GT3, "udpfs")


def test_adopted_game_is_dropped_when_ps2_is_off(ps2):
    ps2.up = False
    assert ps2.watcher(active=GT3).poll() == (None, None)


def test_iso_reads_sees_only_opl_games(tmp_path):
    dvd = tmp_path / "DVD"
    dvd.mkdir()
    iso, other = dvd / "SLUS_000.00.Game.iso", dvd / "games.bin"
    iso.write_bytes(b"x")
    other.write_bytes(b"x")
    reads = IsoReads([str(tmp_path)])
    assert reads.drain() == set()
    iso.read_bytes()
    other.read_bytes()
    assert reads.drain() == {str(iso)}
    assert reads.drain() == set()
    reads.close()


def test_iso_reads_picks_up_a_folder_mounted_later(tmp_path):
    reads = IsoReads([str(tmp_path)])
    assert reads.drain() == set()
    cd = tmp_path / "CD"
    cd.mkdir()
    iso = cd / "SLUS_000.00.Game.iso"
    iso.write_bytes(b"x")
    reads.drain()
    iso.read_bytes()
    assert reads.drain() == {str(iso)}
    reads.close()
