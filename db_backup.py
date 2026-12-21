"""
Database backups: a consistent copy of the SQLite database, the rotation of the copies and the check of their age at the
start of the application. The module does not import Telegram or the web layer.
Резервные копии базы данных: согласованная копия базы SQLite, ротация копий и проверка их давности при старте
приложения. Модуль не импортирует Telegram и веб-слой.

create_database_backup(): makes a copy `<stem>_<date><suffix>` in the backup directory
rotate_database_backups(): keeps only the latest copies
latest_backup_time(): the date of the newest copy
backup_if_stale(): at the start makes a copy if the newest one is older than the limit
"""

import glob
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from config import GlobalConst, TableNames

logger = logging.getLogger(__name__)


def create_database_backup(database_file: Path, backup_dir: Path) -> Path:
    """
    Makes a copy `<stem>_<date><suffix>` of the database in `backup_dir`. The database works in the WAL mode: the
    recent commits live in the `-wal` file, so copying the main file gives an incomplete backup. The SQLite backup API
    makes a consistent copy of the live database.
    Делает копию `<stem>_<дата><suffix>` базы данных в `backup_dir`. База данных работает в режиме WAL: свежие коммиты
    лежат в файле `-wal`, поэтому копия основного файла получается неполной. API резервного копирования SQLite делает
    согласованную копию работающей базы.
    """
    stamp = datetime.now().strftime(GlobalConst.file_datetime_format)
    backup_file = backup_dir / f'{database_file.stem}_{stamp}{database_file.suffix}'
    backup_file.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_file)) as source, closing(sqlite3.connect(backup_file)) as target:
        source.backup(target)
    return backup_file


def _list_backups(backup_dir: Path, stem: str, suffix: str) -> list[tuple[datetime, Path]]:
    """
    Returns the copies `<stem>_<date><suffix>` of `backup_dir` (date, path), the newest first. Other files (manual
    copies, `*_before_migration_*`) are not included.
    Возвращает копии `<stem>_<дата><suffix>` из `backup_dir` (дата, путь), новые первыми. Остальные файлы (ручные копии,
    `*_before_migration_*`) не включаются.
    """
    backups: list[tuple[datetime, Path]] = []
    for path in backup_dir.glob(f'{glob.escape(stem)}_*{glob.escape(suffix)}'):
        if not path.is_file():
            continue
        try:
            backups.append((datetime.strptime(path.name.removeprefix(f'{stem}_').removesuffix(suffix),
                                              GlobalConst.file_datetime_format), path))
        except ValueError:
            continue  # Not a backup made by maintenance / Не копия, созданная сервисным обслуживанием
    backups.sort(key=lambda item: item[0], reverse=True)
    return backups


def rotate_database_backups(backup_dir: Path, stem: str, suffix: str, keep: int) -> tuple[int, list[str]]:
    """
    Keeps only the `keep` latest backups in `backup_dir`, deletes the older ones. Only the files named
    `<stem>_<date><suffix>` (the date in `GlobalConst.file_datetime_format`) are considered: other files are not
    touched. The age is taken from the date in the name, not from the file time: copying a file does not change its
    place.
    Returns the number of deleted files and the names of the files that could not be deleted.
    Оставляет в `backup_dir` только `keep` последних резервных копий, более старые удаляет. Учитываются только файлы
    `<stem>_<дата><suffix>` (дата в формате `GlobalConst.file_datetime_format`): остальные не трогаются. Возраст берется
    из даты в имени, а не из времени файла: копирование файла не меняет его место в порядке.
    Возвращает число удаленных файлов и имена файлов, которые удалить не удалось.
    """
    deleted = 0
    failed: list[str] = []
    # At least the latest backup is always kept / Последняя копия остается всегда
    for _, path in _list_backups(backup_dir, stem, suffix)[max(keep, 1):]:
        try:
            path.unlink()
            deleted += 1
        except OSError:
            failed.append(path.name)
    return deleted, failed


def latest_backup_time(backup_dir: Path, stem: str, suffix: str) -> datetime | None:
    """
    Returns the date of the newest copy `<stem>_<date><suffix>` in `backup_dir` (None if there are none).
    Возвращает дату самой новой копии `<stem>_<дата><suffix>` в `backup_dir` (None, если копий нет).
    """
    backups = _list_backups(backup_dir, stem, suffix)
    return backups[0][0] if backups else None


def _has_messages(database_file: Path) -> bool:
    """
    True if the database has at least one saved message. A new or empty database has nothing to protect.
    True, если в базе есть хотя бы одно сохраненное сообщение. В новой или пустой базе защищать нечего.
    """
    try:
        with closing(sqlite3.connect(database_file)) as connection:
            return connection.execute(f'SELECT 1 FROM {TableNames.message_groups} LIMIT 1').fetchone() is not None
    except sqlite3.Error:
        return False


def backup_if_stale(database_file: Path, backup_dir: Path, max_age_days: int, keep: int,
                    now: datetime | None = None) -> Path | None:
    """
    At the start of the application: makes a copy of the database if there are no copies or the newest one is older
    than `max_age_days`, then rotates the copies. Does nothing for a missing or empty database. It never raises: an
    error is logged, the start goes on.
    При старте приложения: делает копию базы, если копий нет или самая новая старше `max_age_days`, затем ротирует
    копии. Для отсутствующей или пустой базы ничего не делает. Исключений не бросает: ошибка пишется в лог, запуск
    продолжается.
    Returns:
        Path | None: The new copy or None if it was not made
    """
    try:
        if not database_file.is_file() or not _has_messages(database_file):
            return None
        latest = latest_backup_time(backup_dir, database_file.stem, database_file.suffix)
        if latest is not None and (now or datetime.now()) - latest <= timedelta(days=max_age_days):
            return None
        backup_file = create_database_backup(database_file, backup_dir)
        logger.info('Database backup created at the start: %s', backup_file)
        _, failed = rotate_database_backups(backup_dir, database_file.stem, database_file.suffix, keep)
        if failed:
            logger.warning('Could not remove old backups: %s', ', '.join(failed))
        return backup_file
    except (OSError, sqlite3.Error):
        logger.exception('Database backup at the start failed')
        return None
