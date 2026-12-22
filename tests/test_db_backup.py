"""
Tests of the database backup at the start of the application: when a copy is made, when it is not, the rotation, and
that a failure never stops the start.
Тесты резервной копии базы данных при старте приложения: когда копия делается, когда нет, ротация и то, что сбой
не останавливает запуск.
"""

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from config import GlobalConst, TableNames
from db_backup import backup_if_stale, create_database_backup, latest_backup_time

NOW = datetime(2026, 11, 29, 12, 0, 0)


def make_database(path: Path, messages: int = 1) -> Path:
    """A SQLite file with the table of messages and `messages` rows / Файл SQLite с таблицей сообщений"""
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(f'CREATE TABLE {TableNames.message_groups} (id INTEGER PRIMARY KEY)')
        connection.executemany(f'INSERT INTO {TableNames.message_groups} (id) VALUES (?)',
                               [(number,) for number in range(messages)])
        connection.commit()
    return path


def make_backup(backup_dir: Path, moment: datetime) -> Path:
    """An empty file named like a backup made at `moment` / Пустой файл с именем копии, сделанной в момент `moment`"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    path = backup_dir / f'archive_{moment.strftime(GlobalConst.file_datetime_format)}.db'
    path.write_bytes(b'old')
    return path


@pytest.fixture(name='paths')
def fixture_paths(tmp_path: Path) -> tuple[Path, Path]:
    """The database file and the backup directory / Файл базы данных и каталог копий"""
    return make_database(tmp_path / 'archive.db'), tmp_path / 'backup'


def test_backup_is_made_when_there_are_no_copies(paths: tuple[Path, Path]):
    """The first start of a database with messages: a valid copy appears"""
    database, backup_dir = paths
    result = backup_if_stale(database, backup_dir, max_age_days=7, keep=10)
    assert result is not None and result.parent == backup_dir
    with closing(sqlite3.connect(result)) as connection:
        assert connection.execute(f'SELECT COUNT(*) FROM {TableNames.message_groups}').fetchone() == (1,)


def test_backup_is_made_when_the_newest_copy_is_old(paths: tuple[Path, Path]):
    """The newest copy is 8 days old with the limit 7: a new copy is made"""
    database, backup_dir = paths
    make_backup(backup_dir, NOW - timedelta(days=8))
    assert backup_if_stale(database, backup_dir, 7, 10, now=NOW) is not None


def test_backup_is_not_made_when_the_newest_copy_is_fresh(paths: tuple[Path, Path]):
    """The newest copy is 3 days old: nothing is done"""
    database, backup_dir = paths
    make_backup(backup_dir, NOW - timedelta(days=3))
    assert backup_if_stale(database, backup_dir, 7, 10, now=NOW) is None
    assert len(list(backup_dir.iterdir())) == 1


def test_only_the_newest_copy_counts(paths: tuple[Path, Path]):
    """An old copy next to a fresh one does not trigger a backup"""
    database, backup_dir = paths
    make_backup(backup_dir, NOW - timedelta(days=100))
    make_backup(backup_dir, NOW - timedelta(days=1))
    assert backup_if_stale(database, backup_dir, 7, 10, now=NOW) is None


def test_copy_before_migration_is_not_a_regular_backup(paths: tuple[Path, Path]):
    """`*_before_migration_*` does not count as a fresh copy: the regular backup is still made"""
    database, backup_dir = paths
    backup_dir.mkdir()
    stamp = NOW.strftime(GlobalConst.file_datetime_format)
    (backup_dir / f'archive_before_migration_{stamp}.db').write_bytes(b'x')
    assert latest_backup_time(backup_dir, 'archive', '.db') is None
    assert backup_if_stale(database, backup_dir, 7, 10, now=NOW) is not None


def test_empty_or_missing_database_is_not_backed_up(tmp_path: Path):
    """A new profile (no file, or a database without messages) has nothing to protect"""
    backup_dir = tmp_path / 'backup'
    assert backup_if_stale(tmp_path / 'absent.db', backup_dir, 7, 10) is None
    assert backup_if_stale(make_database(tmp_path / 'empty.db', messages=0), backup_dir, 7, 10) is None
    assert not backup_dir.exists()


def test_backup_rotates_old_copies(paths: tuple[Path, Path]):
    """After the new copy only `keep` copies stay"""
    database, backup_dir = paths
    for days in (30, 20, 10):
        make_backup(backup_dir, NOW - timedelta(days=days))
    backup_if_stale(database, backup_dir, 7, keep=2, now=NOW + timedelta(days=1))
    assert len(list(backup_dir.iterdir())) == 2


def test_max_age_zero_backs_up_every_start(paths: tuple[Path, Path]):
    """The limit 0 days: a copy made a minute ago is already old"""
    database, backup_dir = paths
    make_backup(backup_dir, NOW - timedelta(minutes=1))
    assert backup_if_stale(database, backup_dir, 0, 10, now=NOW) is not None


def test_failure_does_not_stop_the_start(paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch):
    """An error while copying is swallowed (logged): the application goes on"""
    database, backup_dir = paths

    def broken(*_args, **_kwargs):
        raise OSError('disk full')

    monkeypatch.setattr('db_backup.create_database_backup', broken)
    assert backup_if_stale(database, backup_dir, 7, 10) is None


def test_create_database_backup_name(paths: tuple[Path, Path]):
    """The name is `<stem>_<date><suffix>`: maintenance and the start use one pattern"""
    database, backup_dir = paths
    assert create_database_backup(database, backup_dir).name.startswith('archive_')


def test_lifespan_makes_backup(client: TestClient):
    """The application does not fail at the start with the backup step (empty database: nothing is created)"""
    assert client.get('/').status_code == 200
