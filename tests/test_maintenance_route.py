"""
Tests of the maintenance route: the report of files without records, the download of missing files, the database backup,
the refresh of the dialog and tag lists. Nothing is deleted. Telegram is a fake object, the database is real.
Тесты маршрута обслуживания: отчет о файлах без записей, докачка отсутствующих файлов, резервная копия базы данных,
обновление списков диалогов и тегов. Ничего не удаляется. Telegram - заглушка, база данных - настоящая.
"""

import sqlite3
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient
from config import DialogTypes, GlobalConst, MessageFileTypes, ProjectDirs
from database_handler import DatabaseHandler
from db_models import DbDialog, DbFile, DbMessageGroup, DbTag
from utils import OPERATION_DONE, status_messages
from web import forms
from web.routers import service
from tests.helpers import ui

DIALOG_SELECT = forms.db_message_filter.dialog_select
ALL_TAGS = forms.db_detail_tags.all_detail_tags


@pytest.fixture(name='download_mock', autouse=True)
def fixture_download_mock(tg_handler: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """The fake Telegram handler gets the download method; the list of failed files (it lives as long as the process)
    starts empty in every test / Заглушка Telegram получает метод скачивания; список неудачных файлов (живет, пока
    работает процесс) в каждом тесте пуст"""
    monkeypatch.setattr(service, '_failed_downloads', set())
    tg_handler.download_message_file_from_list = MagicMock(return_value='')
    return tg_handler.download_message_file_from_list


# The helper takes the fields of a saved message, hence the number of arguments
# Помощник принимает поля сохраняемого сообщения, отсюда число аргументов
def add_message(db_handler: DatabaseHandler, dialog_id: int, title: str, file_paths: tuple[str, ...],  # pylint: disable=too-many-arguments,too-many-positional-arguments
                html_paths: tuple[str, ...] = (), tags: tuple[str, ...] = ()) -> DbMessageGroup:
    """Adds a dialog with one message group that has the given image files, the records of its HTML files (type
    Content) and tags / Диалог с одной группой сообщений, файлами-изображениями, записями HTML файлов и тегами"""
    session = db_handler.session
    session.add(DbDialog(dialog_id=dialog_id, title=title, dialog_type_id=DialogTypes.CHANNEL.value))
    group = DbMessageGroup(grouped_id=f'{dialog_id}_1', date=datetime(2026, 1, 1, 3, 4, 5), html='text',
                           plain_text='text', truncated_text='text', sender_id=7, dialog_id=dialog_id)
    for number, file_path in enumerate(file_paths, start=1):
        group.files.append(DbFile(file_path=file_path, message_id=number, size=10 * number,
                                  file_type_id=MessageFileTypes.IMAGE.type_id))
    for file_path in html_paths:
        group.files.append(DbFile(file_path=file_path, message_id=0, size=1,
                                  file_type_id=MessageFileTypes.CONTENT.type_id))
    for tag_name in tags:
        group.tags.append(DbTag(name=tag_name, usage_count=1))
    session.add(group)
    session.commit()
    return group


def make_media_file(work_dir: Path, file_path: str, size: int = 5) -> Path:
    """Creates a media file by its path relative to the media directory / Создает файл медиа по относительному пути"""
    path = work_dir / ProjectDirs.media_dir / file_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    return path


def report() -> list[str]:
    """The current status bar report lines / Текущие строки отчета в строке статуса"""
    return status_messages.report_list or []


def test_maintenance_response_keys_and_list_refresh(client: TestClient, db_handler: DatabaseHandler):
    """The response refreshes the dialog and tag selects: the dialog without messages and the unused tag are gone"""
    add_message(db_handler, 1, 'Used chat', ())
    db_handler.session.add(DbDialog(dialog_id=2, title='Unused chat', dialog_type_id=DialogTypes.CHANNEL.value))
    db_handler.session.add(DbTag(name='stale'))
    db_handler.session.commit()

    response = client.post('/db_database_maintenance')

    assert response.status_code == 200
    data = ui(response)
    assert set(data) == {DIALOG_SELECT, ALL_TAGS}
    assert '>Used chat</option>' in data[DIALOG_SELECT] and 'Unused chat' not in data[DIALOG_SELECT]
    assert 'stale' not in data[ALL_TAGS]
    assert [dialog.dialog_id for dialog in db_handler.current_state.dialog_list] == [1]
    assert db_handler.session.query(DbTag).count() == 0


def test_maintenance_downloads_missing_files_except_html(client: TestClient, db_handler: DatabaseHandler,
                                                         work_dir: Path, download_mock: MagicMock):
    """The file with a record but not on the disk is downloaded by its relative path; an existing file and a missing
    HTML file are not"""
    add_message(db_handler, 1, 'chat', ('chat/2026-01-01/kept.jpg', 'chat/2026-01-01/missing.jpg',
                                        'chat/2026-01-01/missing.html'))
    make_media_file(work_dir, 'chat/2026-01-01/kept.jpg')

    assert client.post('/db_database_maintenance').status_code == 200

    download_mock.assert_called_once()
    files = download_mock.call_args.args[0]
    assert [(f['file_path'], f['dialog_id'], f['message_id']) for f in files] == [('chat/2026-01-01/missing.jpg', 1, 2)]


def test_maintenance_does_not_call_download_when_nothing_is_missing(client: TestClient, db_handler: DatabaseHandler,
                                                                    work_dir: Path, download_mock: MagicMock):
    """All files are on the disk: no download call"""
    add_message(db_handler, 1, 'chat', ('chat/2026-01-01/kept.jpg',))
    make_media_file(work_dir, 'chat/2026-01-01/kept.jpg')
    assert client.post('/db_database_maintenance').status_code == 200
    download_mock.assert_not_called()


@pytest.fixture(name='small_limit')
def fixture_small_limit(monkeypatch: pytest.MonkeyPatch) -> int:
    """
    A small download limit, to test it with a few files
    Малый лимит докачки, чтобы проверять его на нескольких файлах
    """
    monkeypatch.setattr(GlobalConst, 'maintenance_max_downloads', 3)
    return 3


def add_missing_files(db_handler: DatabaseHandler, count: int) -> list[str]:
    """Adds a message with `count` files that are not on the disk, returns their paths in the download order"""
    paths = [f'chat/2026-01-01/f{number}.jpg' for number in range(count)]
    add_message(db_handler, 1, 'chat', tuple(paths))
    return paths


def downloaded_paths(download_mock: MagicMock) -> list[list[str]]:
    """The paths passed to every call of the download method / Пути, переданные в каждый вызов скачивания"""
    return [[f['file_path'] for f in call.args[0]] for call in download_mock.call_args_list]


def test_maintenance_downloads_up_to_the_limit(client: TestClient, db_handler: DatabaseHandler,
                                               download_mock: MagicMock, small_limit: int):
    """Exactly the limit of missing files: all are requested in one call, no hint about the rest"""
    paths = add_missing_files(db_handler, small_limit)
    assert client.post('/db_database_maintenance').status_code == 200
    assert downloaded_paths(download_mock) == [paths]
    assert not any('run again' in line for line in report())


def test_maintenance_limits_downloads_and_continues_next_run(client: TestClient, db_handler: DatabaseHandler,
                                                             work_dir: Path, download_mock: MagicMock,
                                                             small_limit: int):
    """More files than the limit: one run takes the first ones and says so, the next run takes the rest"""
    def create_files(files: list) -> str:
        for file in files:
            make_media_file(work_dir, file['file_path'])
        return ''

    download_mock.side_effect = create_files
    paths = add_missing_files(db_handler, small_limit + 2)

    client.post('/db_database_maintenance')
    assert downloaded_paths(download_mock) == [paths[:small_limit]]
    assert any(f'Missing files processed: {small_limit} of {small_limit + 2}, failed to download: 0' in line
               for line in report())
    assert any(f'Limit of {small_limit} files per run, run again' in line for line in report())

    client.post('/db_database_maintenance')
    assert downloaded_paths(download_mock) == [paths[:small_limit], paths[small_limit:]]
    assert not any('run again' in line for line in report())


def test_maintenance_does_not_retry_failed_files(client: TestClient, db_handler: DatabaseHandler,
                                                 download_mock: MagicMock, small_limit: int):
    """Files that stay missing after the download (the mock creates nothing) are skipped by the next runs, otherwise
    they would take the limit again and again and the rest would never be reached"""
    paths = add_missing_files(db_handler, small_limit + 2)

    client.post('/db_database_maintenance')
    assert any('failed to download: 3' in line for line in report())

    client.post('/db_database_maintenance')
    assert downloaded_paths(download_mock) == [paths[:small_limit], paths[small_limit:]]
    assert any(f'Skipped {small_limit} files' in line for line in report())

    client.post('/db_database_maintenance')
    # everything was tried, nothing is left to download
    # перепробовали все, докачивать нечего
    assert len(download_mock.call_args_list) == 2
    assert any(f'Skipped {small_limit + 2} files' in line for line in report())


HTML_PATH = 'chat/2026-01-01/ctx.html'


def test_maintenance_restores_lost_html_from_the_database(client: TestClient, db_handler: DatabaseHandler,
                                                          work_dir: Path, download_mock: MagicMock):
    """A lost HTML file is rendered again at the path of its record: text, tags and the attachments line come from
    the database, the record of the HTML itself is not listed as a file, the size in the record is the new size, and
    Telegram is not asked for it"""
    add_message(db_handler, 1, 'chat', ('chat/2026-01-01/kept.jpg',), (HTML_PATH,), tags=('first', 'second'))
    make_media_file(work_dir, 'chat/2026-01-01/kept.jpg')

    assert client.post('/db_database_maintenance').status_code == 200

    html_path = work_dir / ProjectDirs.media_dir / HTML_PATH
    html = html_path.read_text(encoding='utf-8')
    assert 'text' in html and 'Message tags: first, second' in html and 'Attachments: Image' in html
    # the page does not list itself
    # страница не перечисляет саму себя
    assert 'src="kept.jpg"' in html and 'ctx.html' not in html
    assert 'media-files-one-column' in html  # one file, not two / один файл, а не два
    record = db_handler.session.query(DbFile).filter_by(file_path=HTML_PATH).one()
    assert record.size == len(html.encode('utf-8')) != 1
    assert any('HTML files restored: 1' in line for line in report())
    download_mock.assert_not_called()


def test_maintenance_keeps_existing_html(client: TestClient, db_handler: DatabaseHandler, work_dir: Path):
    """An HTML file that is on the disk is not rendered again / HTML файл, который есть на диске, не пересоздается"""
    add_message(db_handler, 1, 'chat', (), (HTML_PATH,))
    path = make_media_file(work_dir, HTML_PATH)
    path.write_text('my own content', encoding='utf-8')

    assert client.post('/db_database_maintenance').status_code == 200

    assert path.read_text(encoding='utf-8') == 'my own content'
    assert not any('HTML files restored' in line for line in report())


def test_maintenance_reports_html_it_cannot_restore(client: TestClient, db_handler: DatabaseHandler, work_dir: Path):
    """A file that cannot be written (the parent of its directory is a file) is reported and does not stop the
    others; the operation is not an error / Файл, который нельзя записать, попадает в отчет и не останавливает
    остальные"""
    # `chat` becomes a file below, so the path is blocked
    # `chat` ниже становится файлом, поэтому путь занят
    add_message(db_handler, 1, 'chat', (), ('chat/a.html',))
    add_message(db_handler, 2, 'chat2', (), ('chat2/ok.html',))
    make_media_file(work_dir, 'chat')

    assert client.post('/db_database_maintenance').status_code == 200

    assert (work_dir / ProjectDirs.media_dir / 'chat2' / 'ok.html').is_file()
    lines = report()
    assert any('HTML files restored: 1' in line for line in lines)
    assert any('HTML files not restored: 1' in line for line in lines)
    assert any('chat/a.html:' in line for line in lines)
    assert status_messages.state == OPERATION_DONE


def test_maintenance_reports_files_without_records_and_deletes_nothing(client: TestClient, db_handler: DatabaseHandler,
                                                                       work_dir: Path):
    """The local files without records are listed with sizes and totals (the report keeps the original names, they
    are escaped when the status bar HTML is built); the files, the directories and the files with records stay"""
    add_message(db_handler, 1, 'chat', ('chat/2026-01-01/kept.jpg',))
    kept = make_media_file(work_dir, 'chat/2026-01-01/kept.jpg')
    orphan = make_media_file(work_dir, 'chat/2026-01-01/a&b.jpg', size=2048)
    video = make_media_file(work_dir, 'old/clip.mp4', size=3 * 2 ** 20)
    # A file of any extension is synchronized
    # Сверяется файл с любым расширением
    other = make_media_file(work_dir, 'chat/2026-01-01/notes.txt')
    empty_dir = work_dir / ProjectDirs.media_dir / 'empty'
    empty_dir.mkdir()

    assert client.post('/db_database_maintenance').status_code == 200

    lines = report()
    assert any('Local files without a record in the database: 3 (3.00 MB)' in line for line in lines)
    assert any('chat/2026-01-01/a&b.jpg (2.0 KB)' in line for line in lines)
    assert any('old/clip.mp4 (3.00 MB)' in line for line in lines)
    assert any('chat/2026-01-01/notes.txt' in line for line in lines)
    assert not any('kept.jpg' in line for line in lines)
    assert all(path.exists() for path in (kept, orphan, video, other, empty_dir))


def test_maintenance_downloads_a_missing_file_of_any_extension(client: TestClient, db_handler: DatabaseHandler,
                                                              download_mock: MagicMock):
    """The extension of an attachment depends on its content: a lost audio file or document is downloaded too"""
    add_message(db_handler, 1, 'chat', ('chat/2026-01-01/voice.ogg', 'chat/2026-01-01/book.fb2'))
    client.post('/db_database_maintenance')
    paths = [file['file_path'] for file in download_mock.call_args.args[0]]
    assert sorted(paths) == ['chat/2026-01-01/book.fb2', 'chat/2026-01-01/voice.ogg']


def test_maintenance_without_orphan_files_reports_zero(client: TestClient, db_handler: DatabaseHandler,
                                                       work_dir: Path):
    """No files without records: the count is 0 and there are no size and no list"""
    add_message(db_handler, 1, 'chat', ('chat/2026-01-01/kept.jpg',))
    make_media_file(work_dir, 'chat/2026-01-01/kept.jpg')
    client.post('/db_database_maintenance')
    assert any(line.endswith('Local files without a record in the database: 0') for line in report())


def test_maintenance_cuts_long_orphan_list(client: TestClient, db_handler: DatabaseHandler, work_dir: Path):
    """More files than the limit: only the limit is listed, then '...'; the count in the header is the full one"""
    add_message(db_handler, 1, 'chat', ())
    total = GlobalConst.status_list_max_items + 5
    for number in range(total):
        make_media_file(work_dir, f'old/file_{number:03d}.jpg')

    client.post('/db_database_maintenance')

    lines = report()
    assert any(f'Local files without a record in the database: {total}' in line for line in lines)
    listed = [line for line in lines if 'old/file_' in line]
    assert len(listed) == GlobalConst.status_list_max_items
    assert 'old/file_000.jpg' in listed[0] and f'old/file_{GlobalConst.status_list_max_items - 1:03d}.jpg' in listed[-1]
    assert sum(line.endswith(' - ...') for line in lines) == 1


def test_maintenance_creates_database_backup(client: TestClient, db_handler: DatabaseHandler, work_dir: Path):
    """The backup file appears in `backup` next to the database and is a valid copy of it"""
    add_message(db_handler, 1, 'chat', ())
    assert client.post('/db_database_maintenance').status_code == 200

    backups = list((work_dir / ProjectDirs.data_base_dir / 'backup').glob(f'{ProjectDirs.data_base_file.stem}_*.db'))
    assert len(backups) == 1
    connection = sqlite3.connect(backups[0])
    try:
        assert connection.execute('SELECT COUNT(*) FROM message_groups').fetchone() == (1,)
    finally:
        connection.close()
    assert any('Database backup created' in line for line in report())


def make_old_backups(work_dir: Path, count: int) -> Path:
    """Creates `count` backups from 2020-01-01: the bigger the number, the newer the backup / Создает `count` копий
    с датами 2020 года: чем больше номер, тем новее копия"""
    backup_dir = work_dir / ProjectDirs.data_base_dir / 'backup'
    backup_dir.mkdir(parents=True, exist_ok=True)
    stem, suffix = ProjectDirs.data_base_file.stem, ProjectDirs.data_base_file.suffix
    for number in range(1, count + 1):
        (backup_dir / f'{stem}_2020-01-{number:02d} 00_00_00{suffix}').write_bytes(b'old')
    return backup_dir


def test_maintenance_keeps_only_the_latest_backups(client: TestClient, work_dir: Path,
                                                   monkeypatch: pytest.MonkeyPatch):
    """With the limit 3 the new backup and the two newest old ones stay, the rest are deleted and reported"""
    monkeypatch.setattr(GlobalConst, 'db_backup_keep', 3)
    backup_dir = make_old_backups(work_dir, 5)
    assert client.post('/db_database_maintenance').status_code == 200

    names = sorted(path.name for path in backup_dir.iterdir())
    assert len(names) == 3
    assert any('2020-01-05' in name for name in names) and any('2020-01-04' in name for name in names)
    assert not any('2020-01-03' in name for name in names)
    assert any('Old backups removed: 3' in line for line in report())


def test_maintenance_does_not_delete_backups_within_the_limit(client: TestClient, work_dir: Path,
                                                              monkeypatch: pytest.MonkeyPatch):
    """Not more backups than the limit: nothing is deleted and nothing is reported"""
    monkeypatch.setattr(GlobalConst, 'db_backup_keep', 3)
    backup_dir = make_old_backups(work_dir, 2)
    assert client.post('/db_database_maintenance').status_code == 200

    assert len(list(backup_dir.iterdir())) == 3
    assert not any('Old backups removed' in line for line in report())


def test_backup_rotation_does_not_touch_foreign_files(work_dir: Path):
    """Only `<stem>_<date><suffix>` files are rotated: other names, other extensions and directories stay"""
    backup_dir = make_old_backups(work_dir, 4)
    stem, suffix = ProjectDirs.data_base_file.stem, ProjectDirs.data_base_file.suffix
    foreign = [backup_dir / f'{stem}_manual{suffix}', backup_dir / f'{stem}_2020-01-01 00_00_00.txt',
               backup_dir / 'notes.db']
    for path in foreign:
        path.write_bytes(b'mine')
    # A directory with a backup-like name
    # Каталог с именем, похожим на резервную копию
    (backup_dir / f'{stem}_2019-01-01 00_00_00{suffix}').mkdir()

    deleted, failed = service.rotate_database_backups(backup_dir, stem, suffix, keep=2)

    assert (deleted, failed) == (2, [])
    assert all(path.exists() for path in foreign)
    assert (backup_dir / f'{stem}_2019-01-01 00_00_00{suffix}').is_dir()
    assert len(list(backup_dir.glob(f'{stem}_2020-*{suffix}'))) == 2


def test_backup_rotation_reports_files_it_cannot_delete(work_dir: Path, monkeypatch: pytest.MonkeyPatch):
    """A file that cannot be deleted is reported and the rotation goes on with the other files"""
    backup_dir = make_old_backups(work_dir, 4)
    stem, suffix = ProjectDirs.data_base_file.stem, ProjectDirs.data_base_file.suffix
    locked = f'{stem}_2020-01-01 00_00_00{suffix}'
    original_unlink = Path.unlink

    def fake_unlink(self: Path, *args, **kwargs):
        if self.name == locked:
            raise PermissionError('in use')
        # `Path.unlink` is called as a plain function with `self`: a false warning of the IDE
        # `Path.unlink` вызывается как обычная функция с `self`: ложное предупреждение IDE
        # noinspection PyTypeChecker
        original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', fake_unlink)
    deleted, failed = service.rotate_database_backups(backup_dir, stem, suffix, keep=2)

    assert deleted == 1 and failed == [locked]


def test_maintenance_skips_the_files_over_the_limit(client: TestClient, db_handler: DatabaseHandler,
                                                    download_mock: MagicMock):
    """A file over the limit is not downloaded by the maintenance (it is for the button "Download anyway"); the report
    says how many were skipped, not that they failed"""
    group = add_message(db_handler, 1, 'chat', ('chat/2026-01-01/big.mp4', 'chat/2026-01-01/small.jpg'))
    group.files[0].size = GlobalConst.button_download_size + 1
    db_handler.session.commit()

    assert client.post('/db_database_maintenance').status_code == 200

    assert [f['file_path'] for f in download_mock.call_args.args[0]] == ['chat/2026-01-01/small.jpg']
    assert any('Skipped 1 files over the limit' in line for line in report())


def test_database_details_tell_about_the_files_not_on_the_disk(client: TestClient, db_handler: DatabaseHandler,
                                                               work_dir: Path):
    """A big file that was not downloaded is marked as such, a lost small file as not found; a file on the disk and the
    HTML record are not marked"""
    group = add_message(db_handler, 1, 'chat', ('chat/2026-01-01/big.mp4', 'chat/2026-01-01/lost.jpg',
                                                'chat/2026-01-01/kept.jpg'), ('chat/2026-01-01/message.html',))
    group.files[0].size = GlobalConst.button_download_size + 1
    db_handler.session.commit()
    make_media_file(work_dir, 'chat/2026-01-01/kept.jpg')

    html = ui(client.get(f'/db_details/{group.grouped_id}'))['db_details']

    assert 'big.mp4' in html and 'not downloaded, larger than the limit (25.0 MB)' in html
    assert 'lost.jpg' in html and 'file not found on the disk' in html
    assert 'message.html' not in html and html.count('class="media-file-name"') == 2
