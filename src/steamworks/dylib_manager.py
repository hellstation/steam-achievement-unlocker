import logging
import platform
import hashlib
import subprocess
from pathlib import Path

from rich.console import Console
from rich.prompt import Confirm, Prompt

from ..constants import LOCAL_DYLIB, STEAMAPPS_PATHS

console = Console()
logger = logging.getLogger("steam_unlock.steamworks.dylib")

MIN_DYLIB_BYTES = 100 * 1024


def validate_dylib(path: Path, *, host_machine: str | None = None) -> tuple[bool, str]:
    """Return (ok, reason). reason is empty on success."""
    if not path or not Path(path).is_file():
        return False, "Файл dylib не найден"
    path = Path(path)
    size = path.stat().st_size
    if size < MIN_DYLIB_BYTES:
        return False, f"Файл слишком маленький ({size // 1024} KB), ожидается ≥ 100 KB"

    with open(path, "rb") as f:
        head = f.read(256)
    if head.lstrip().startswith(b"<!") or head.lstrip().lower().startswith(b"<html"):
        return False, "Файл похож на HTML, а не на libsteam_api.dylib"

    machine = host_machine or platform.machine()
    try:
        r = subprocess.run(
            ["file", "-b", str(path)],
            capture_output=True,
            text=True,
            timeout=5,
        )
        info = (r.stdout or "").lower()
        if r.returncode or "mach-o" not in info or "dynamically linked shared library" not in info:
            return False, "Ожидается динамическая библиотека Mach-O"
        if machine.lower() not in info:
            return False, f"Нет поддержки {machine}"
    except (subprocess.TimeoutExpired, OSError):
        return False, "Не удалось проверить архитектуру"

    return True, ""


def find_dylib_for_game(app_id: int) -> Path | None:
    for steamapps in STEAMAPPS_PATHS:
        if not steamapps.exists():
            continue
        acf = steamapps / f"appmanifest_{app_id}.acf"
        if not acf.exists():
            continue
        install_dir = None
        for line in acf.read_text(errors="ignore").splitlines():
            if '"installdir"' in line.lower():
                parts = line.split('"')
                if len(parts) >= 4:
                    install_dir = parts[3]
                    break
        if install_dir:
            dylib = steamapps / "common" / install_dir / "libsteam_api.dylib"
            if dylib.exists():
                return dylib
    return None


def _candidates(app_id: int):
    yield LOCAL_DYLIB
    yield find_dylib_for_game(app_id)
    for steamapps in STEAMAPPS_PATHS:
        if steamapps.exists():
            yield from steamapps.rglob("libsteam_api.dylib")


def _approved(path: Path) -> bool:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    pin = LOCAL_DYLIB.with_suffix(".sha256")
    if pin.is_file() and pin.read_text(errors="replace").strip() == digest:
        return True
    console.print(f"Файл Steamworks: {path.resolve()}\nSHA-256: {digest}", markup=False)
    if not Confirm.ask("Доверяете источнику файла и разрешаете его загрузку?", default=False):
        return False
    pin.write_text(digest)
    return True


def pick_dylib(app_id: int) -> Path | None:
    try:
        for path in _candidates(app_id):
            if path and path.is_file() and validate_dylib(path)[0]:
                if _approved(path):
                    return path
                break
        raw = Prompt.ask("Путь к доверенной libsteam_api.dylib (Enter для отмены)", default="")
        if raw:
            path = Path(raw).expanduser()
            ok, reason = validate_dylib(path)
            if not ok:
                console.print(reason, markup=False)
            elif _approved(path):
                return path
    except OSError as exc:
        console.print(f"Ошибка доступа к библиотеке: {exc}", markup=False)
    return None
