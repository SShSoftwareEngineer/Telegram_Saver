"""
Tests of the database message routes: filters, details, export to HTML, deletion (with tags, the tag list refresh and
the rollback). The Telegram handler is a fake object, the database is real (a temporary SQLite file).
Тесты маршрутов сообщений базы данных: фильтры, детали, экспорт в HTML, удаление (с тегами, обновлением списка тегов и
откатом). Обработчик Telegram - заглушка, база данных - настоящая (временный файл SQLite).
"""

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from config import DialogTypes, GlobalConst, MessageFileTypes, ProjectDirs
from database_handler import DatabaseHandler
from db_models import DbDialog, DbFile, DbMessageGroup, DbTag, message_group_tag_links
from db_state import DbCurrentState, DbMessageSortFilter
from utils import status_messages
from web import forms
from web.routers import database as database_routes
from tests.helpers import ui

DIALOG_SELECT = forms.db_message_filter.dialog_select
SOURCE_SELECT = forms.db_message_filter.source_filter
CURR_TAGS = forms.db_detail_tags.curr_message_tags
ALL_TAGS = forms.db_detail_tags.all_detail_tags
CHECKBOX = forms.db_checkbox_list.db_checkbox_list


@pytest.fixture(name='fresh_state', autouse=True)
def fixture_fresh_state(db_handler: DatabaseHandler) -> None:
    """
    The filter and the current state are class attributes of the handler (shared between tests): give this test its own
    Фильтр и текущее состояние - атрибуты класса обработчика (общие для тестов): даем этому тесту собственные
    """
    db_handler.message_sort_filter = DbMessageSortFilter()
    db_handler.current_state = DbCurrentState()


def add_dialog(session: Session, dialog_id: int, title: str) -> None:
    """Adds a dialog / Добавляет диалог"""
    session.add(DbDialog(dialog_id=dialog_id, title=title, dialog_type_id=DialogTypes.CHANNEL.value))


def add_group(session: Session, number: int, dialog_id: int, text: str,  # pylint: disable=too-many-arguments,too-many-positional-arguments
              tags: tuple[str, ...] = (), file_names: tuple[str, ...] = ()) -> str:
    """Adds a message group with tags (the same name is the same tag) and image files; returns its ID
    Добавляет группу сообщений с тегами (одно имя - один тег) и файлами-изображениями; возвращает ее ID"""
    grouped_id = f'{dialog_id}_{number}'
    group = DbMessageGroup(grouped_id=grouped_id, date=datetime(2026, 1, number, 3, 4, 5), html=text,
                           plain_text=text, truncated_text=text, sender_id=7, dialog_id=dialog_id)
    for name in tags:
        group.tags.append(session.query(DbTag).filter_by(name=name).first() or DbTag(name=name))
    for name in file_names:
        group.files.append(DbFile(file_path=f'chat/{name}', message_id=number, size=10,
                                  file_type_id=MessageFileTypes.IMAGE.type_id))
    session.add(group)
    session.commit()
    return grouped_id


def checkbox(*grouped_ids: str) -> dict:
    """Form with the marked groups: the values carry the prefix the routes remove / Форма с отмеченными группами"""
    return {CHECKBOX: [f'{GlobalConst.select_in_database} {grouped_id}' for grouped_id in grouped_ids]}


# ----------------------------------------------------------------------------------------------------------------------
# Filters / Фильтры
# ----------------------------------------------------------------------------------------------------------------------

def test_apply_filters(client: TestClient, db_handler: DatabaseHandler):
    """The dialog (a repeated field) and the text filters: keys, counter, the list, the cleared details"""
    session = db_handler.session
    add_dialog(session, 1, 'First chat')
    add_dialog(session, 2, 'Second chat')
    add_group(session, 1, 1, 'alpha text')
    add_group(session, 2, 2, 'alpha other')
    add_group(session, 3, 2, 'beta text')
    db_handler.current_state.message_details = {'html': 'old'}
    db_handler.current_state.selected_message_group_id = '1_1'
    form = {DIALOG_SELECT: ['2'], forms.db_message_filter.message_query: 'alpha',
            forms.db_message_filter.sorting_field: '0', forms.db_message_filter.sorting_order: '0'}
    response = client.post('/db_message_apply_filters', data=form)

    assert response.status_code == 200
    data = ui(response)
    assert set(data) == {'db_messages', 'db-messages-count', 'db_details', CURR_TAGS,
                         forms.db_message_filter.source_filter}
    assert data['db-messages-count'] == '(1)'
    assert data['db_details'] == '' and data[CURR_TAGS] == ''
    assert 'alpha other' in data['db_messages'] and 'alpha text' not in data['db_messages']
    assert [g.grouped_id for g in db_handler.current_state.message_group_list] == ['2_2']
    assert db_handler.current_state.message_details is None
    assert db_handler.current_state.selected_message_group_id == ''


def test_apply_filters_empty_form_shows_all(client: TestClient, db_handler: DatabaseHandler):
    """Absent fields give no filter (None, as `request.form.get` in Flask): all groups, the filter is reset"""
    session = db_handler.session
    add_dialog(session, 1, 'First chat')
    add_group(session, 1, 1, 'alpha')
    add_group(session, 2, 1, 'beta')
    client.post('/db_message_apply_filters', data={forms.db_message_filter.message_query: 'alpha'})
    assert len(db_handler.current_state.message_group_list) == 1
    response = client.post('/db_message_apply_filters')
    assert response.status_code == 200
    assert ui(response)['db-messages-count'] == '(2)'


def test_apply_filters_by_tag(client: TestClient, db_handler: DatabaseHandler):
    """The tag filter takes the groups that have a matching tag"""
    session = db_handler.session
    add_dialog(session, 1, 'First chat')
    add_group(session, 1, 1, 'tagged', tags=('travel',))
    add_group(session, 2, 1, 'plain')
    response = client.post('/db_message_apply_filters', data={forms.db_message_filter.tag_query: 'trav'})
    assert ui(response)['db-messages-count'] == '(1)'
    assert 'tagged' in ui(response)['db_messages']


# ----------------------------------------------------------------------------------------------------------------------
# Details / Детали
# ----------------------------------------------------------------------------------------------------------------------

def test_details_with_tags(client: TestClient, db_handler: DatabaseHandler):
    """The details page, the tag select of the message and the selected group in the state"""
    session = db_handler.session
    add_dialog(session, 1, 'First chat')
    grouped_id = add_group(session, 1, 1, 'Detailed text', tags=('travel', 'food'))
    response = client.get(f'/db_details/{grouped_id}')

    assert response.status_code == 200
    data = ui(response)
    assert set(data) == {'db_details', CURR_TAGS}
    assert 'Detailed text' in data['db_details']
    assert '>travel</option>' in data[CURR_TAGS] and '>food</option>' in data[CURR_TAGS]
    assert db_handler.current_state.selected_message_group_id == grouped_id
    details = db_handler.current_state.message_details
    assert details is not None
    assert details['message_group_id'] == grouped_id


def test_details_without_tags(client: TestClient, db_handler: DatabaseHandler):
    """A message without tags: an empty tag select, no error (the tags are an empty list, not None)"""
    session = db_handler.session
    add_dialog(session, 1, 'First chat')
    grouped_id = add_group(session, 1, 1, 'No tags here')
    response = client.get(f'/db_details/{grouped_id}')
    assert response.status_code == 200
    assert ui(response)[CURR_TAGS] == ''
    details = db_handler.current_state.message_details
    assert details is not None
    assert details['tags'] == []


def test_details_of_missing_group_gives_500(error_client: TestClient):
    """An unknown group ID is an error 500 in JSON (as in Flask), not a crash of the server"""
    response = error_client.get('/db_details/1_999')
    assert response.status_code == 500
    assert 'error' in response.json()


# ----------------------------------------------------------------------------------------------------------------------
# Export / Экспорт
# ----------------------------------------------------------------------------------------------------------------------

def test_export_selected_messages(client: TestClient, db_handler: DatabaseHandler, work_dir: Path):
    """Two groups are exported: the HTML file, the copied existing file (the missing one is skipped), the unchecked
    boxes in the response"""
    session = db_handler.session
    add_dialog(session, 1, 'First chat')
    first = add_group(session, 1, 1, 'Exported one', tags=('travel',), file_names=('photo1.jpg',))
    second = add_group(session, 2, 1, 'Exported two', file_names=('missing.jpg',))
    add_group(session, 3, 1, 'Not exported')
    media_file = work_dir / ProjectDirs.media_dir / 'chat' / 'photo1.jpg'
    media_file.parent.mkdir(parents=True)
    media_file.write_bytes(b'image')

    response = client.post('/db_export_selected_messages', data=checkbox(first, second))

    assert response.status_code == 200
    assert ui(response) == {f'{GlobalConst.select_in_database} {first}': False,
                               f'{GlobalConst.select_in_database} {second}': False}
    export_dir = work_dir / ProjectDirs.export_dir
    html_files = list(export_dir.glob('* - 2 messages.html'))
    assert len(html_files) == 1
    html = html_files[0].read_text(encoding='utf-8')
    assert 'Exported one' in html and 'Exported two' in html and 'Not exported' not in html
    assert 'travel' in html and 'photo1.jpg' in html
    copied = [path for path in export_dir.rglob('*') if path.is_file() and path.suffix == '.jpg']
    assert [path.name for path in copied] == ['photo1.jpg']
    assert copied[0].read_bytes() == b'image'


def test_export_creates_export_folder_without_files(client: TestClient, db_handler: DatabaseHandler, work_dir: Path):
    """Messages without files: the export folder does not exist yet and is created for the HTML file"""
    session = db_handler.session
    add_dialog(session, 1, 'First chat')
    grouped_id = add_group(session, 1, 1, 'Only text')
    assert not (work_dir / ProjectDirs.export_dir).exists()
    response = client.post('/db_export_selected_messages', data=checkbox(grouped_id))
    assert response.status_code == 200
    assert len(list((work_dir / ProjectDirs.export_dir).glob('* - 1 messages.html'))) == 1


def test_export_nothing_selected(client: TestClient, work_dir: Path):
    """Without marked messages: an empty JSON and no files"""
    response = client.post('/db_export_selected_messages')
    assert response.status_code == 200
    assert ui(response) == {}
    assert not (work_dir / ProjectDirs.export_dir).exists()


def test_export_writes_json_next_to_html(client: TestClient, db_handler: DatabaseHandler, work_dir: Path):
    """The JSON file has the name of the HTML file: ISO 8601 dates with the time zone, the source chat, the text, the
    tags and the files (a missing file is marked `copied: false`, the HTML file of the message is left out)"""
    session = db_handler.session
    add_dialog(session, 1, 'First chat')
    grouped_id = add_group(session, 1, 1, 'Привет', tags=('travel',), file_names=('photo1.jpg', 'missing.jpg'))
    group = session.get(DbMessageGroup, grouped_id)
    group.source_chat_id, group.source_chat_title = -100, 'Source chat'
    group.files.append(DbFile(file_path='chat/1.html', message_id=0, size=5,
                              file_type_id=MessageFileTypes.CONTENT.type_id))
    session.commit()
    media_file = work_dir / ProjectDirs.media_dir / 'chat' / 'photo1.jpg'
    media_file.parent.mkdir(parents=True)
    media_file.write_bytes(b'image')

    assert client.post('/db_export_selected_messages', data=checkbox(grouped_id)).status_code == 200

    export_dir = work_dir / ProjectDirs.export_dir
    json_path = next(export_dir.glob('* - 1 messages.json'))
    assert json_path.with_suffix('.html').exists()
    text = json_path.read_text(encoding='utf-8')
    assert 'Привет' in text  # not escaped as \uXXXX / не экранировано как \uXXXX
    data = json.loads(text)
    assert data['total_messages'] == 1
    assert datetime.fromisoformat(data['exported_at']).tzinfo is not None
    message = data['messages'][0]
    assert datetime.fromisoformat(message['date']).tzinfo is not None
    assert message['date'] == group.date.astimezone().isoformat(timespec='seconds')
    assert (message['message_group_id'], message['dialog_id'], message['dialog_title']) == (grouped_id, 1, 'First chat')
    assert (message['source_chat_id'], message['source_chat_title']) == (-100, 'Source chat')
    assert (message['sender_id'], message['text'], message['html'], message['tags']) == (7, 'Привет', 'Привет',
                                                                                          ['travel'])
    files = {Path(file['file_path']).name: file for file in message['files']}
    assert set(files) == {'photo1.jpg', 'missing.jpg'}
    assert files['photo1.jpg']['copied'] is True and files['photo1.jpg']['size'] == 10
    assert (export_dir / files['photo1.jpg']['file_path']).read_bytes() == b'image'
    assert files['missing.jpg']['copied'] is False and files['missing.jpg']['file_path'] == 'chat/missing.jpg'


def test_export_json_without_source_has_nulls(client: TestClient, db_handler: DatabaseHandler, work_dir: Path):
    """A message that is not from "Saved Messages" has no source chat: `null`"""
    add_dialog(db_handler.session, 1, 'First chat')
    grouped_id = add_group(db_handler.session, 1, 1, 'Text')
    client.post('/db_export_selected_messages', data=checkbox(grouped_id))
    export_file = next((work_dir / ProjectDirs.export_dir).glob('*.json'))
    message = json.loads(export_file.read_text(encoding='utf-8'))['messages'][0]
    assert message['source_chat_id'] is None and message['source_chat_title'] is None and message['files'] == []


def test_export_and_delete(client: TestClient, db_handler: DatabaseHandler, work_dir: Path,
                           two_groups: tuple[str, str]):
    """Export & Delete: the files are written first, then the group leaves the database (the other one stays)"""
    first, second = two_groups
    response = client.post('/db_export_and_delete_selected_messages', data=checkbox(first))
    assert response.status_code == 200
    export_dir = work_dir / ProjectDirs.export_dir
    assert len(list(export_dir.glob('* - 1 messages.html'))) == 1 and len(list(export_dir.glob('*.json'))) == 1
    assert 'db_messages' in response.json()['html']
    remaining = db_handler.session.execute(select(DbMessageGroup.grouped_id)).scalars().all()
    assert remaining == [second]


def test_export_and_delete_keeps_messages_when_the_export_fails(
        client: TestClient, db_handler: DatabaseHandler, two_groups: tuple[str, str], monkeypatch):
    """An error while exporting: nothing is deleted from the database"""
    first, _ = two_groups

    def broken(*_args, **_kwargs):
        raise OSError('disk is full')

    # The IDE does not resolve the attribute name given as a string: a false warning
    # IDE не разрешает имя атрибута, заданное строкой: ложное предупреждение
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(database_routes, 'render_fragment', broken)
    with pytest.raises(OSError):
        client.post('/db_export_and_delete_selected_messages', data=checkbox(first))
    assert db_handler.session.get(DbMessageGroup, first) is not None


def test_export_and_delete_nothing_selected(client: TestClient, work_dir: Path):
    """Without marked messages: nothing is exported, nothing is deleted"""
    response = client.post('/db_export_and_delete_selected_messages')
    assert response.status_code == 200 and ui(response) == {}
    assert not (work_dir / ProjectDirs.export_dir).exists()


# ----------------------------------------------------------------------------------------------------------------------
# Deletion / Удаление
# ----------------------------------------------------------------------------------------------------------------------

@pytest.fixture(name='two_groups')
def fixture_two_groups(db_handler: DatabaseHandler) -> tuple[str, str]:
    """The first group (dialog 1) has the tags 'only-first' and 'shared' and a file, the second (dialog 2) has the
    tag 'shared' / Первая группа (диалог 1): теги 'only-first' и 'shared' и файл, вторая (диалог 2): тег 'shared'"""
    session = db_handler.session
    add_dialog(session, 1, 'First chat')
    add_dialog(session, 2, 'Second chat')
    first = add_group(session, 1, 1, 'First', tags=('only-first', 'shared'), file_names=('photo1.jpg',))
    second = add_group(session, 2, 2, 'Second', tags=('shared',))
    db_handler.all_tags_list = db_handler.get_all_tag_list()
    return first, second


def test_delete_selected_group_with_tags(client: TestClient, db_handler: DatabaseHandler,
                                         two_groups: tuple[str, str]):
    """A group with tags is deleted (a bulk DELETE fails on the tag links): its files and links go too, the tag that
    is left without messages disappears, the dialog without messages disappears, the response refreshes the lists"""
    first, second = two_groups
    db_handler.current_state.message_details = {'html': 'old'}
    db_handler.current_state.selected_message_group_id = first
    response = client.post('/db_delete_selected_from_database', data=checkbox(first))

    assert response.status_code == 200
    data = ui(response)
    assert set(data) == {'db_messages', 'db-messages-count', 'db_details', CURR_TAGS, ALL_TAGS, DIALOG_SELECT,
                       SOURCE_SELECT}
    assert data['db-messages-count'] == '(1)'
    assert data['db_details'] == '' and data[CURR_TAGS] == ''
    assert 'Second' in data['db_messages'] and 'First' not in data['db_messages']
    # The database / База данных
    session = db_handler.session
    assert [g.grouped_id for g in session.query(DbMessageGroup)] == [second]
    assert session.query(DbFile).count() == 0
    assert session.execute(select(message_group_tag_links.c.message_group_id)).scalars().all() == [second]
    assert [tag.name for tag in session.query(DbTag)] == ['shared']
    # The lists in the response and in the state / Списки в ответе и в состоянии
    assert '>shared</option>' in data[ALL_TAGS] and 'only-first' not in data[ALL_TAGS]
    assert [tag.name for tag in db_handler.all_tags_list or []] == ['shared']
    assert '>Second chat</option>' in data[DIALOG_SELECT] and 'First chat' not in data[DIALOG_SELECT]
    assert [d.dialog_id for d in db_handler.current_state.dialog_list] == [2]
    assert db_handler.current_state.message_details is None
    assert db_handler.current_state.selected_message_group_id == ''


@pytest.mark.usefixtures('two_groups')
def test_delete_nothing_selected(client: TestClient, db_handler: DatabaseHandler):
    """Without marked messages nothing is deleted"""
    response = client.post('/db_delete_selected_from_database')
    assert response.status_code == 200
    assert ui(response)['db-messages-count'] == '(2)'
    assert db_handler.session.query(DbMessageGroup).count() == 2
    assert db_handler.session.query(DbTag).count() == 2


def test_delete_error_rolls_back_everything(error_client: TestClient, db_handler: DatabaseHandler,
                                            two_groups: tuple[str, str], monkeypatch: pytest.MonkeyPatch,
                                            work_dir: Path):
    """An error on the second group: 500 in JSON, the first deletion is rolled back (one transaction) and its file
    stays on the disk, the session is usable afterward (the lock is free)"""
    session = db_handler.session
    media_file = make_media_file(work_dir, 'chat/photo1.jpg')
    real_delete = session.delete
    calls = MagicMock(side_effect=[None, RuntimeError('delete failed')])

    def failing_delete(instance):
        calls()  # the first call passes, the second raises / первый вызов проходит, второй падает
        real_delete(instance)

    # The IDE does not resolve the attribute name given as a string: a false warning
    # IDE не разрешает имя атрибута, заданное строкой: ложное предупреждение
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(session, 'delete', failing_delete)
    response = error_client.post('/db_delete_selected_from_database', data=checkbox(*two_groups))

    assert response.status_code == 500
    assert response.json() == {'error': 'RuntimeError: delete failed'}
    assert session.query(DbMessageGroup).count() == 2
    assert session.query(DbFile).count() == 1
    assert media_file.is_file()
    # The next request works / Следующий запрос работает
    # The IDE does not resolve the attribute name given as a string: a false warning
    # IDE не разрешает имя атрибута, заданное строкой: ложное предупреждение
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(session, 'delete', real_delete)
    assert error_client.post('/db_delete_selected_from_database', data=checkbox(*two_groups)).status_code == 200
    assert session.query(DbMessageGroup).count() == 0
    assert not media_file.exists()


# ----------------------------------------------------------------------------------------------------------------------
# Deletion of the files / Удаление файлов
# ----------------------------------------------------------------------------------------------------------------------

def make_media_file(work_dir: Path, file_path: str) -> Path:
    """Creates a media file by its path relative to the media directory / Создает файл медиа по относительному пути"""
    path = work_dir / ProjectDirs.media_dir / file_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'image')
    return path


@pytest.fixture(name='three_groups_with_files')
def fixture_three_groups_with_files(db_handler: DatabaseHandler, work_dir: Path) -> tuple[str, str, str]:
    """Dialog 'chat': the groups 1 and 2 are of the same date (one directory), the group 3 is of another date"""
    session = db_handler.session
    add_dialog(session, 1, 'chat')
    first = add_group(session, 1, 1, 'First', file_names=('2026-01-01/a.jpg',))
    second = add_group(session, 2, 1, 'Second', file_names=('2026-01-01/b.jpg',))
    third = add_group(session, 3, 1, 'Third', file_names=('2026-01-02/c.jpg',))
    for name in ('2026-01-01/a.jpg', '2026-01-01/b.jpg', '2026-01-02/c.jpg'):
        make_media_file(work_dir, f'chat/{name}')
    return first, second, third


def test_delete_removes_files_and_empty_directories(client: TestClient, three_groups_with_files: tuple[str, str, str],
                                                    work_dir: Path):
    """The files of the deleted messages go; a directory is removed when it is empty (the date directory, then the
    dialog directory), the media directory stays"""
    first, second, third = three_groups_with_files
    media = work_dir / ProjectDirs.media_dir
    assert client.post('/db_delete_selected_from_database', data=checkbox(first, third)).status_code == 200
    # The date directory of the second message still has its file, so it and the dialog directory stay
    # В каталоге даты второго сообщения остался его файл, поэтому он и каталог диалога остаются
    assert not (media / 'chat' / '2026-01-01' / 'a.jpg').exists()
    assert (media / 'chat' / '2026-01-01' / 'b.jpg').is_file()
    assert not (media / 'chat' / '2026-01-02').exists()

    assert client.post('/db_delete_selected_from_database', data=checkbox(second)).status_code == 200
    assert media.is_dir() and not list(media.iterdir())


def test_delete_reports_deleted_files_in_status_bar(client: TestClient, three_groups_with_files: tuple[str, str, str]):
    """The status bar shows the number of deleted files"""
    first, second, _ = three_groups_with_files
    client.post('/db_delete_selected_from_database', data=checkbox(first, second))
    assert any('Files deleted from local storage: 2' in line for line in status_messages.report_list or [])


def test_delete_file_error_does_not_fail_the_request(client: TestClient, db_handler: DatabaseHandler,
                                                     three_groups_with_files: tuple[str, str, str], work_dir: Path,
                                                     monkeypatch: pytest.MonkeyPatch):
    """A file that cannot be deleted: the record is deleted anyway, the file stays, the error is in the status bar"""
    first = three_groups_with_files[0]
    real_unlink = Path.unlink

    def unlink(self: Path, *args, **kwargs):
        if self.name == 'a.jpg':
            raise PermissionError('busy')
        # `Path.unlink` is called as a plain function with `self`: a false warning of the IDE
        # `Path.unlink` вызывается как обычная функция с `self`: ложное предупреждение IDE
        # noinspection PyTypeChecker
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', unlink)
    response = client.post('/db_delete_selected_from_database', data=checkbox(first))

    assert response.status_code == 200
    assert db_handler.session.query(DbMessageGroup).filter_by(grouped_id=first).count() == 0
    assert (work_dir / ProjectDirs.media_dir / 'chat' / '2026-01-01' / 'a.jpg').is_file()
    expected = 'File was not deleted: chat/2026-01-01/a.jpg: busy'
    assert any(expected in line for line in status_messages.report_list or [])


def test_delete_without_files_reports_nothing_about_files(client: TestClient, db_handler: DatabaseHandler):
    """Messages without files: nothing to delete and nothing is reported about files"""
    add_dialog(db_handler.session, 1, 'chat')
    grouped_id = add_group(db_handler.session, 1, 1, 'Only text')
    assert client.post('/db_delete_selected_from_database', data=checkbox(grouped_id)).status_code == 200
    assert not any('Files deleted' in line for line in status_messages.report_list or [])


def test_delete_updates_saved_flags_of_the_telegram_list(client: TestClient, tg_handler: SimpleNamespace,
                                                         three_groups_with_files: tuple[str, str, str],
                                                         monkeypatch: pytest.MonkeyPatch):
    """The opened Telegram dialog: the deleted messages lose the saved flag and the Telegram list is redrawn"""
    first, second, third = three_groups_with_files
    tg_groups = [SimpleNamespace(grouped_id=grouped_id, saved_to_db=True) for grouped_id in (first, second, third)]
    tg_handler.current_state.message_group_list = tg_groups
    real_render = database_routes.render_fragment
    # The IDE does not resolve the attribute name given as a string: a false warning
    # IDE не разрешает имя атрибута, заданное строкой: ложное предупреждение
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(database_routes, 'render_fragment',
                        lambda request, name, **context: 'TG LIST' if name == 'tg_messages.html'
                        else real_render(request, name, **context))

    response = client.post('/db_delete_selected_from_database', data=checkbox(first, third))

    assert ui(response)['tg_messages'] == 'TG LIST'
    assert [group.saved_to_db for group in tg_groups] == [False, True, False]


def test_delete_without_opened_telegram_dialog_has_no_telegram_list(client: TestClient,
                                                                    three_groups_with_files: tuple[str, str, str]):
    """No Telegram dialog was opened (the list is None): the response has no Telegram list key, no error"""
    response = client.post('/db_delete_selected_from_database', data=checkbox(three_groups_with_files[0]))
    assert response.status_code == 200
    assert 'tg_messages' not in ui(response)
