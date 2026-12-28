#!/usr/bin/env python3
"""Prepare an installed SpinPrinter SD card for one offline controller update.

On the PC: python controller/offline_update.py E:\\
See docs/OFFLINE_UPDATE.ru.md. Never imports or runs code from the SD on the PC.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid


PACKAGE = "spinprinter-update"
MOUNT = Path("/boot/firmware")
SERVICE = Path("/opt/spinprinter/server.py")
# Offline upgrades keep the systemd unit and player that are already installed.
LEGACY_SERVICE = Path("/opt/spinpi/spinpi.py")
WEB = Path("web/index.html")
RELEASE = (0, 8, 14)
# systemd-run-generator executes the commands in order. Even a late mount must
# succeed before Python runs. Do not retry on a broken or read-only card.
BOOT_ARGS = (
    ' systemd.run="/usr/bin/systemctl start boot-firmware.mount"'
    f' systemd.run="/usr/bin/python3 -IB /boot/firmware/{PACKAGE}/apply.py"'
    ' systemd.run_success_action=reboot systemd.run_failure_action=poweroff'
    ' systemd.unit=kernel-command-line.target'
).encode("ascii")


def version(data):
    match = re.search(rb'^VERSION = "(\d+)\.(\d+)\.(\d+)"\r?$', data, re.M)
    if not match:
        raise ValueError("Не удалось определить версию службы.")
    return tuple(map(int, match.groups()))


def label(v):
    return ".".join(map(str, v))


def checksums(data, page):
    return (f"{hashlib.sha256(data).hexdigest()}  server.py\n"
            f"{hashlib.sha256(page).hexdigest()}  web/index.html\n").encode("ascii")


def validate(data, page):
    if version(data) != RELEASE:
        raise ValueError(f"Нужна служба из комплекта {label(RELEASE)}.")
    compile(data, "server.py", "exec")
    text = page.decode("utf-8-sig").strip().lower()
    if not text.startswith("<!doctype html>") or "spinprinter" not in text or not text.endswith("</html>"):
        raise ValueError("Не удалось проверить веб-страницу SpinPrinter.")


def replace(path, data, mode=None):
    """Write and check the new file before replacing the old one on the same volume."""
    out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(out.name)
    try:
        with out:
            out.write(data)
            if mode is not None:
                os.chmod(tmp, mode)
            out.flush()
            os.fsync(out.fileno())
        if tmp.read_bytes() != data:
            raise OSError("Ошибка записи на карту памяти.")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def armed(original):
    line = original.rstrip(b"\r\n")
    if not line or len(original.splitlines()) != 1 or not re.search(rb"(?:^|\s)root=\S+", line):
        raise ValueError("Нестандартный cmdline.txt. Установка отменена.")
    if re.search(rb"(?:^|\s)(?:systemd\.(?:run\S*|unit)|init|rdinit)=", line):
        raise ValueError("На карте уже есть параметры специальной загрузки.")
    result = line + BOOT_ARGS + b"\n"
    if len(result) > 1024:
        raise ValueError("Слишком длинная строка загрузки.")
    return result


def prepare(boot, source):
    cmd = boot / "cmdline.txt"
    cfg = boot / "config.txt"
    if (cmd.is_symlink() or cfg.is_symlink() or not cmd.is_file() or not cfg.is_file()
            or b"# SpinPrinter" not in cfg.read_bytes() or not (boot / "overlays").is_dir()):
        raise ValueError("Не найден загрузочный раздел Raspberry Pi с установленным SpinPrinter.")
    original = cmd.read_bytes()
    updated = armed(original)
    data = source.read_bytes()
    page = (source.parent / WEB).read_bytes()
    validate(data, page)
    folder = boot / PACKAGE
    if not folder.is_symlink() and all((folder / f).is_file() for f in ("result.txt", "apply.py", "cmdline.txt")):
        # A previous completed install may have used the same version number.
        folder.rename(boot / f"{PACKAGE}.previous-{uuid.uuid4().hex[:8]}")
    folder.mkdir()  # refuse to overwrite an incomplete or unrelated folder
    (folder / WEB).parent.mkdir()
    replace(folder / "cmdline.txt", original)
    replace(folder / "apply.py", Path(__file__).read_bytes())
    replace(folder / "server.py", data)
    replace(folder / WEB, page)
    replace(folder / "sha256", checksums(data, page))
    if cmd.read_bytes() != original:
        raise ValueError("Файл cmdline.txt изменился во время подготовки.")
    replace(cmd, updated)  # make this the very last write
    return RELEASE


def disarm(boot):
    cmd = boot / "cmdline.txt"
    saved = boot / PACKAGE / "cmdline.txt"
    if saved.parent.is_symlink() or saved.is_symlink() or cmd.is_symlink():
        raise ValueError("Нестандартный путь к файлам загрузки.")
    original = saved.read_bytes()
    if cmd.read_bytes() != armed(original):
        raise ValueError("Одноразовая загрузка уже отключена или cmdline.txt изменён.")
    replace(cmd, original)


def installed_service():
    return SERVICE if SERVICE.is_file() else LEGACY_SERVICE


def install(folder, service):
    player = "spinproj" if service.name == LEGACY_SERVICE.name else "player"
    web = service.parent / WEB
    if (service.parent.is_symlink() or web.parent.is_symlink() or
            any(p.is_symlink() or not p.is_file() for p in (service, web, service.parent / player))):
        raise ValueError("Не найдена установленная служба SpinPrinter.")
    data = (folder / "server.py").read_bytes()
    page = (folder / WEB).read_bytes()
    if checksums(data, page) != (folder / "sha256").read_bytes():
        raise ValueError("Повреждён файл обновления.")
    validate(data, page)
    old, old_page = service.read_bytes(), web.read_bytes()
    current = version(old)
    if not (0, 8, 12) <= current <= RELEASE:
        raise ValueError(f"Обновление {label(current)} → {label(RELEASE)} не поддерживается.")
    if old == data and old_page == page:
        return f"Уже установлена версия {label(RELEASE)}."

    # Keep earlier backups. Stage both files on the destination filesystem so
    # out-of-space errors occur before either live file changes.
    backup = Path(tempfile.mkdtemp(prefix=f"before-{label(RELEASE)}-", dir=service.parent))
    (backup / WEB).parent.mkdir()
    with tempfile.TemporaryDirectory(dir=service.parent) as tmp:
        staged = Path(tmp)
        for path, saved, before, after in ((service, backup / service.name, old, data),
                                           (web, backup / WEB, old_page, page)):
            mode = path.stat().st_mode & 0o777
            replace(saved, before, mode)
            replace(staged / path.name, after, mode)
        # Reserve rollback space before swapping either file. Keep both backups intact.
        rollback = staged / "original.html"
        replace(rollback, old_page, web.stat().st_mode & 0o777)
        os.replace(staged / web.name, web)
        try:
            os.replace(staged / service.name, service)
        except OSError:
            os.replace(rollback, web)
            raise
    return f"Установлена версия {label(RELEASE)}. Резервная копия в {backup}."


def apply_once(boot, service):
    # Disarm first. An exception here powers off instead of causing a boot loop.
    disarm(boot)
    if hasattr(os, "sync"):
        os.sync()
    folder = boot / PACKAGE
    try:
        status = install(folder, service)
    except Exception as exc:
        status = f"Ошибка установки. {exc}"
    # With the normal boot restored, let systemd reboot even on a bad payload.
    try:
        replace(folder / "result.txt", (status + "\n").encode("utf-8"))
    except OSError:
        print(status, file=sys.stderr)


def main():
    if Path(__file__).absolute() == MOUNT / PACKAGE / "apply.py":
        if not MOUNT.is_mount() or os.geteuid() != 0:
            raise ValueError("Не удалось подтвердить загрузочный раздел.")
        apply_once(MOUNT, installed_service())
        return
    parser = argparse.ArgumentParser(description="Обновление установленного SpinPrinter без сети")
    parser.add_argument("boot", type=Path, help="Путь к загрузочному разделу карты памяти, например E:\\")
    parser.add_argument("--undo", action="store_true", help="Отменить подготовку до запуска на Raspberry Pi")
    args = parser.parse_args()
    if not args.boot.is_absolute():
        parser.error("Укажи полный путь к загрузочному разделу.")
    if args.undo:
        disarm(args.boot)
        print("Исходный cmdline.txt восстановлен.")
    else:
        new = prepare(args.boot, Path(__file__).with_name("server.py"))
        print(f"Карта готова для обновления до {label(new)}. Безопасно извлеки её и вставь в выключенную Pi.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, SyntaxError) as error:
        sys.exit(str(error))
