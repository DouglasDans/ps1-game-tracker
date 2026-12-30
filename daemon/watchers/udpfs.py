import ctypes
import logging
import os
import struct
from collections import deque
from collections.abc import Callable
from pathlib import Path

from daemon.watchers.samba import OPL_GAME_DIRS, is_opl_game

logger = logging.getLogger(__name__)

IN_ACCESS = 0x00000001
IN_IGNORED = 0x00008000
_EVENT = struct.Struct("iIII")

# Passar pela lista do OPL ou ler o cabeçalho de uma ISO toca nela uma vez;
# carregar um jogo lê sem parar. Só conta como jogo com leitura em
# START_READS polls dentro dos últimos START_WINDOW.
START_READS = 3
START_WINDOW = 10


class IsoReads:
    """Quais ISOs das pastas do OPL foram lidas desde a última consulta (inotify)."""

    def __init__(self, rom_dirs: list[str]) -> None:
        self._libc = ctypes.CDLL(None, use_errno=True)
        self._fd = self._libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self._fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1")
        self._pending = {os.path.join(root, d) for root in rom_dirs for d in OPL_GAME_DIRS}
        self._watches: dict[int, str] = {}

    def _watch_pending(self) -> None:
        # O pendrive pode montar depois do daemon, ou ser remontado.
        for folder in list(self._pending):
            wd = self._libc.inotify_add_watch(self._fd, os.fsencode(folder), IN_ACCESS)
            if wd >= 0:
                self._watches[wd] = folder
                self._pending.discard(folder)

    def drain(self) -> set[str]:
        self._watch_pending()
        read: set[str] = set()
        while True:
            try:
                data = os.read(self._fd, 65536)
            except BlockingIOError:
                return read
            offset = 0
            while offset < len(data):
                wd, mask, _, length = _EVENT.unpack_from(data, offset)
                offset += _EVENT.size
                name = os.fsdecode(data[offset:offset + length].rstrip(b"\0"))
                offset += length
                if mask & IN_IGNORED:
                    folder = self._watches.pop(wd, None)
                    if folder:
                        self._pending.add(folder)
                    continue
                folder = self._watches.get(wd)
                if folder and is_opl_game(f"{os.path.basename(folder)}/{name}"):
                    read.add(os.path.join(folder, name))

    def close(self) -> None:
        os.close(self._fd)


def udpfsd_activity() -> tuple[set[str], int]:
    """(arquivos que o udpfsd tem abertos, bytes que ele já leu)."""
    files: set[str] = set()
    bytes_read = 0
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            if comm.read_text().strip() != "udpfsd":
                continue
            bytes_read += int((comm.parent / "io").read_text().split()[1])     # rchar
            for fd in (comm.parent / "fd").iterdir():
                try:
                    files.add(os.readlink(fd))
                except OSError:
                    continue
        except (OSError, ValueError, IndexError):
            continue
    return files, bytes_read


def link_state(interface: str) -> tuple[bool, int]:
    """(cabo com link, quantas vezes o link já caiu)."""
    base = Path("/sys/class/net") / interface
    try:
        up = (base / "carrier").read_text().strip() == "1"
    except OSError:     # interface desativada: o kernel recusa a leitura
        up = False
    try:
        drops = int((base / "carrier_down_count").read_text())
    except (OSError, ValueError):
        drops = 0
    return up, drops


class UdpfsWatcher:
    """Jogo de PS2 em execução via UDPFS (RiptOPL).

    O udpfsd não fecha a ISO quando o jogo acaba, então "ISO aberta" não
    significa "jogando". O começo é a leitura contínua da ISO; o fim é o link
    da eth0 cair: desligar o PS2 ou sair do jogo (IGR) reinicia a rede dele.
    Ficar sem ler o disco (pausa, menu do jogo) não encerra nada.
    """

    def __init__(
        self,
        drain: Callable[[], set[str]],
        activity: Callable[[], tuple[set[str], int]] = udpfsd_activity,
        link: Callable[[], tuple[bool, int]] = lambda: link_state("eth0"),
        active: str | None = None,
    ) -> None:
        self._drain = drain
        self._activity = activity
        _, self._bytes_read = activity()
        self._link = link
        up, self._drops = link()
        self._active = active if up else None
        self._history: deque[set[str]] = deque(maxlen=START_WINDOW)

    def poll(self) -> tuple[str | None, str | None]:
        read = self._drain()
        open_files, bytes_read = self._activity()
        udpfsd_read = bytes_read > self._bytes_read
        self._bytes_read = bytes_read
        up, drops = self._link()
        if not up or drops != self._drops:
            self._drops = drops
            self._active = None
            self._history.clear()
            return None, None

        # O Samba lê as mesmas ISOs, e o udpfsd ainda pode ter aberta a que ele
        # está lendo: só vale se o próprio udpfsd leu alguma coisa.
        self._history.append(read & open_files if udpfsd_read else set())
        for path in sorted(self._history[-1]):
            if path != self._active and sum(path in r for r in self._history) >= START_READS:
                self._active = path
                self._history.clear()
                break
        return (self._active, "udpfs") if self._active else (None, None)
