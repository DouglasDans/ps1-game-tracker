import logging
import os
import re
import subprocess
import time

logger = logging.getLogger(__name__)

# O OPL só lê jogos de CD/ e DVD/ na raiz do share, e só .iso/.zso — qualquer
# outro arquivo aberto (VMC, games.bin, ART, CFG) não é jogo.
OPL_GAME_DIRS = ("CD", "DVD")
OPL_EXTENSIONS = (".iso", ".zso")

# smbstatus -L timestamp suffix: "Mon May 23 10:30:00 2026"
_TIMESTAMP_RE = re.compile(r"\s+(\w{3}\s+\w{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\s+\d{4})\s*$")


def is_opl_game(relative_path: str) -> bool:
    folder, sep, name = relative_path.partition("/")
    return bool(sep) and folder in OPL_GAME_DIRS and name.lower().endswith(OPL_EXTENSIONS)


def _opened_at(line: str) -> float | None:
    match = _TIMESTAMP_RE.search(line)
    try:
        return time.mktime(time.strptime(match.group(1), "%a %b %d %H:%M:%S %Y")) if match else None
    except ValueError:
        return None


def parse_smbstatus_output(output: str, rom_dirs: list[str], opened_after: float = 0) -> str | None:
    """opened_after ignora arquivos abertos antes disso: quando o PS2 some sem
    fechar a conexão, o smbd segura a ISO por até ~15 min."""
    past_header = False
    for line in output.splitlines():
        if line.startswith("---"):
            past_header = True
            continue
        if not past_header or not line.strip():
            continue
        for share_path in rom_dirs:
            idx = line.find(share_path)
            if idx == -1:
                continue
            rest = line[idx + len(share_path):]
            filename = _TIMESTAMP_RE.sub("", rest).strip()
            if not filename:
                continue
            relative = filename.lstrip("/")
            if is_opl_game(relative) and (_opened_at(line) or opened_after) >= opened_after:
                return os.path.join(share_path, relative)
    return None


def poll(rom_dirs: list[str], opened_after: float = 0) -> tuple[str | None, str | None]:
    if not rom_dirs:
        return None, None
    try:
        result = subprocess.run(
            ["sudo", "smbstatus", "-L"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return None, None
        path = parse_smbstatus_output(result.stdout, rom_dirs, opened_after)
        if path:
            return path, "samba"
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        logger.debug("smbstatus unavailable or timed out")
    return None, None
