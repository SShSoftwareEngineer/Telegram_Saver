"""
Database message routes: applying filters, message details, export to HTML and JSON, deletion.
Every route is a regular `def` (Starlette runs it in a thread) and holds the global state lock for the whole request.
Маршруты сообщений базы данных: применение фильтров, детали сообщения, экспорт в HTML и JSON, удаление.
Каждый роут - обычная `def` (Starlette выполняет ее в потоке) и держит глобальный замок состояния на весь запрос.
"""

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from config import GlobalConst, MessageFileTypes, ProjectDirs
from utils import clean_file_path, delete_media_files, limit_list, status_messages
from telegram_handler import get_tg_handler
from database_handler import get_db_handler
from db_models import DbMessageGroup
from web import forms
from web.deps import FormDep, form_list, form_str, render_fragment, state_lock
from web.ui import ui_update

router = APIRouter()


@router.post('/db_message_apply_filters')
def db_message_apply_filters(request: Request, form: FormDep) -> JSONResponse:
    """
    Getting a list of messages from the database using filters
    Получение списка сообщений из базы данных с применением фильтров
    """
    form_cfg = forms.db_message_filter
    with state_lock:
        db_handler = get_db_handler()
        # Setting filter values for the message list from the database based on values from the form
        # Установка значений фильтра списка сообщений из базы данных по значениям из формы
        mess_filter = db_handler.message_sort_filter
        mess_filter.selected_dialog_list = form_list(form, form_cfg.dialog_select)
        # The source chat exists only in "Saved Messages": the filter works only when it is the only chosen chat (the
        # page hides it otherwise), so a stale choice cannot hide the messages of the other chats
        # Чат-источник есть только у «Избранного»: фильтр работает, только если выбран один этот чат (иначе страница его
        # скрывает), поэтому устаревший выбор не скроет сообщения остальных чатов
        mess_filter.selected_source_list = (
            form_list(form, form_cfg.source_select)
            if mess_filter.selected_dialog_list == [str(get_tg_handler().me.id)] else None)
        mess_filter.sorting_field = form_str(form, form_cfg.sorting_field)
        mess_filter.sort_order = form_str(form, form_cfg.sorting_order)
        mess_filter.date_from = form_str(form, form_cfg.date_from)
        mess_filter.date_to = form_str(form, form_cfg.date_to)
        mess_filter.message_query = form_str(form, form_cfg.message_query)
        mess_filter.tag_query = form_str(form, form_cfg.tag_query)
        mess_filter.tag_match_all = form_str(form, form_cfg.tag_mode)
        # Getting list of messages based on filters and sorting
        # Получение списка сообщений с учетом фильтров и сортировки
        db_handler.current_state.message_group_list = db_handler.get_message_group_list()
        # The details are closed: the selected message is reset too, so the tag buttons do not act on a closed message
        # Детали закрыты: выбранное сообщение тоже сбрасывается, чтобы кнопки тегов не действовали на закрытое сообщение
        db_handler.current_state.message_details = None
        db_handler.current_state.selected_message_group_id = ''
        # Updating the message list, message counter, and clearing the message details and its tags
        # Обновление списка сообщений, счетчика сообщений и очистка деталей сообщения и его тегов
        return ui_update({forms.db_page.messages: render_fragment(request, 'db_messages.html'),
                          forms.db_page.messages_count: f'({len(db_handler.current_state.message_group_list)})',
                          forms.db_page.details: '',
                          forms.db_detail_tags.curr_message_tags: '',
                          # The select shows the filter that the list really has (it is not reset by the page)
                          # Select показывает фильтр, который действительно у списка (страница его не сбрасывает)
                          forms.db_message_filter.source_filter: render_fragment(
                              request, 'db_source_filter.html')})


@router.get('/db_details/{message_group_id}')
def db_get_details(request: Request, message_group_id: str) -> JSONResponse:
    """
    Getting detailed information about a message from the database
    Получение детальной информации о сообщении из базы данных
    Attributes:
        message_group_id (str): ID of the selected message group / ID выбранной группы сообщений
    """
    with state_lock:
        db_handler = get_db_handler()
        details = db_handler.get_message_detail(message_group_id)
        db_handler.current_state.message_details = details
        db_handler.current_state.selected_message_group_id = message_group_id
        # Creating a data structure for updating the tag list
        # Формирование структуры данных для обновления списка тегов
        return ui_update({forms.db_page.details: render_fragment(request, 'db_details.html'),
                          forms.db_detail_tags.curr_message_tags: db_handler.get_select_content_string(
                              details.get('tags', []), 'id', 'name')})


def _export_files(export_data: dict[str, Any], export_date_time: str) -> list[dict[str, Any]]:
    """
    Copies the files of an exported message to the folder named by the date and corrects their paths in `export_data`
    (in place), so the exported HTML file can open them. The HTML file of the message itself is not exported. A file
    that is missing on the disk is not copied: its path stays the one of the media storage.
    Копирует файлы экспортируемого сообщения в папку с названием по дате и исправляет их пути в `export_data` (на
    месте), чтобы их мог открыть экспортированный HTML файл. HTML файл самого сообщения не экспортируется. Файл,
    которого нет на диске, не копируется: его путь остается путем в хранилище медиа.

    Args:
        export_data: the data of the message group (`DbMessageGroup.get_export_data`)
        export_date_time: the name of the export folder (the date and time of the export)
    Returns:
        the files of the message for the JSON file (path, type, size, whether the file was copied)
    """
    json_files = []
    for file in export_data.get('files', []):
        # The HTML file of the message itself is not exported / HTML файл самого сообщения не экспортируется
        if Path(file['file_path']).suffix == MessageFileTypes.CONTENT.default_ext:
            continue
        copied = (Path(ProjectDirs.media_dir) / file['file_path']).exists()
        if copied:
            new_file_path = Path(ProjectDirs.export_dir) / export_date_time / Path(file['file_path']).name
            new_file_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(ProjectDirs.media_dir) / file['file_path'], new_file_path)
            file['file_path'] = (Path(export_date_time) / Path(file['file_path']).name).as_posix()
        # `copied` is false for a file that is missing on the disk: its path is the one of the media storage
        # `copied` ложно у файла, которого нет на диске: его путь - путь в хранилище медиа
        json_files.append({'file_path': file['file_path'], 'type_name': file['type_name'], 'size': file['size'],
                           'copied': copied})
    return json_files


def _json_message(export_data: dict[str, Any], json_files: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Builds the record of a message group for the JSON file of the export (the fields for programs, the same names as
    in the database)
    Формирует запись группы сообщений для JSON файла экспорта (поля для программ, названия как в базе данных)

    Args:
        export_data: the data of the message group (`DbMessageGroup.get_export_data`)
        json_files: the files of the message (the result of `_export_files`)
    Returns:
        the message record for the JSON file
    """
    return {'message_group_id': export_data['message_group_id'],
            'date': export_data['date_iso'],
            'dialog_id': export_data['dialog_id'],
            'dialog_title': export_data['dialog_title'],
            'source_chat_id': export_data['source_chat_id'],
            'source_chat_title': export_data['source_chat_title'],
            'sender_id': export_data['sender_id'],
            'text': export_data['text'],
            'html': export_data['html'],
            'tags': export_data['tags'],
            'files': json_files}


def export_groups(request: Request, message_group_ids: list[str]) -> int:
    """
    Exports the message groups to `exported_messages/`: the HTML file for reading and the JSON file with the same
    name for programs; the files of the messages are copied to the folder named by the date. The caller holds the
    state lock. Returns the number of exported groups; any error is raised, nothing is deleted by this function.
    Экспортирует группы сообщений в `exported_messages/`: HTML файл для чтения и JSON файл с тем же именем для
    программ; файлы сообщений копируются в папку с названием по дате. Замок состояния держит вызывающий. Возвращает
    число экспортированных групп; любая ошибка пробрасывается, эта функция ничего не удаляет.
    """
    db_handler = get_db_handler()
    # Status bar update / Обновление строки статуса
    status_messages.mess_update(f'Export selected {len(message_group_ids)} messages to HTML and JSON files', '',
                                new_list=True)
    # Querying the database for message groups to be exported (read only, no transaction is needed)
    # Запрос в базу данных групп сообщений, подлежащих экспорту (только чтение, транзакция не нужна)
    query_result = db_handler.session.execute(
        select(DbMessageGroup).where(DbMessageGroup.grouped_id.in_(message_group_ids)).order_by(DbMessageGroup.date)
    ).scalars().all()
    exported_messages = []
    json_messages = []
    # Generating a subdirectory name based on the current date and time for exporting files
    # Формирование названия вложенной директории по текущей дате и времени для экспорта файлов
    # (`clean_file_path` returns None only for an empty string, and the date string is never empty)
    # (`clean_file_path` возвращает None только для пустой строки, а строка с датой не бывает пустой)
    now = datetime.now()
    export_date_time = clean_file_path(now.strftime(GlobalConst.message_datetime_format)) or ''
    for counter, result in enumerate(query_result, start=1):
        export_data = result.get_export_data()
        # The work on one message is in two functions, so this loop only shows the order: the files are copied first
        # (their paths in `export_data` are corrected for the exported HTML file), then the JSON record is built from
        # the corrected data and the list of the copied files
        # Работа над одним сообщением разнесена по двум функциям, поэтому цикл лишь показывает порядок: сначала
        # копируются файлы (их пути в `export_data` исправляются для экспортируемого HTML файла), затем по
        # исправленным данным и списку скопированных файлов строится запись для JSON
        json_files = _export_files(export_data, export_date_time)
        exported_messages.append(export_data)
        json_messages.append(_json_message(export_data, json_files))
        status_messages.mess_update('', f'Export message {counter} of {len(message_group_ids)}')
    # Rendering a page with exported messages and saving it to a file. The export folder is created here too:
    # without copied files nothing else creates it (Flask failed with FileNotFoundError on the first export)
    # Рендеринг страницы с экспортированными сообщениями и сохранение её в файл. Папка экспорта создается и здесь:
    # без скопированных файлов ее больше никто не создает (Flask падал с FileNotFoundError при первом экспорте)
    export_dir = Path(ProjectDirs.export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    base_name = f'{export_date_time} - {len(exported_messages)} messages'
    (export_dir / f'{base_name}.html').write_text(
        render_fragment(request, 'export_multiple_messages.html', exported_messages=exported_messages,
                        export_date=now.strftime(GlobalConst.message_datetime_format)), encoding='utf-8')
    (export_dir / f'{base_name}.json').write_text(
        json.dumps({'exported_at': now.astimezone().isoformat(timespec='seconds'),
                    'total_messages': len(json_messages), 'messages': json_messages}, ensure_ascii=False, indent=2),
        encoding='utf-8')
    # Status bar update / Обновление строки статуса
    status_messages.mess_update('', f'{len(exported_messages)} messages exported to HTML and JSON files')
    return len(exported_messages)


def checked_group_ids(form: FormDep) -> list[str]:
    """
    IDs of the message groups checked on the database tab / ID групп сообщений, отмеченных на вкладке базы данных
    """

    return [x.replace(GlobalConst.select_in_database, '').strip()
            for x in form_list(form, forms.db_checkbox_list.db_checkbox_list)]


@router.post('/db_export_selected_messages')
def db_export_selected_messages(request: Request, form: FormDep) -> JSONResponse:
    """
    Export marked messages from the database to HTML and JSON files
    Экспорт отмеченных сообщений из базы данных в файлы HTML и JSON
    """
    # Getting a list of IDs of message groups marked for export from the form
    # Получение из формы списка ID групп сообщений, отмеченных для экспорта
    selected_messages_id = form_list(form, forms.db_checkbox_list.db_checkbox_list)
    export_messages_id = [x.replace(GlobalConst.select_in_database, '').strip() for x in selected_messages_id]
    if not export_messages_id:
        return ui_update()
    with state_lock:
        export_groups(request, export_messages_id)
        # Updating the form to uncheck the exported messages
        # Обновление формы для снятия выделения с экспортированных сообщений
        return ui_update(checked={x: False for x in selected_messages_id})


def delete_groups(request: Request, selected_messages_id: list[str]) -> dict[str, str]:
    """
    Deletes the message groups (records and files) from the database and returns the HTML fragments to update; the
    caller holds the state lock.
    Удаляет группы сообщений (записи и файлы) из базы данных и возвращает фрагменты HTML для обновления; замок
    состояния держит вызывающий.
    """
    db_handler = get_db_handler()
    # Deleting selected message groups from the database in one transaction. The ORM delete (not a bulk SQL
    # DELETE) also removes the links with tags and the file records; the bulk one fails on the tag links.
    # Удаление отмеченных групп сообщений из базы данных в одной транзакции. Удаление через ORM (а не массовый SQL
    # DELETE) убирает и связи с тегами, и записи о файлах; массовый падает на связях с тегами.
    file_paths: list[str] = []
    with db_handler.transaction():
        stmt = select(DbMessageGroup).where(DbMessageGroup.grouped_id.in_(selected_messages_id))
        for message_group in db_handler.session.execute(stmt).scalars().all():
            file_paths.extend(db_file.file_path for db_file in message_group.files if db_file.file_path)
            db_handler.session.delete(message_group)
    # The records are deleted for good (the transaction is committed): now delete the files of these messages and
    # the directories left empty. The file errors go to the status bar and do not fail the request: the files stay.
    # Записи удалены окончательно (транзакция зафиксирована): теперь удаляем файлы этих сообщений и оставшиеся
    # пустыми директории. Ошибки файлов идут в строку статуса и не прерывают запрос: файлы остаются.
    deleted_count, file_errors = delete_media_files(ProjectDirs.media_dir, file_paths)
    # The chosen source chat may have lost all its messages: drop the choice, or the list would stay empty
    # Выбранный чат-источник мог потерять все сообщения: сбрасываем выбор, иначе список останется пустым
    db_handler.drop_missing_source_filter()
    # Updating the message list after deletion from the database
    # Обновление списка сообщений после удаления из базы данных
    db_handler.current_state.message_group_list = db_handler.get_message_group_list()
    db_handler.current_state.message_details = None
    db_handler.current_state.selected_message_group_id = ''
    # Updating the list of dialogs stored in the database
    # Обновление списка диалогов, сохраненных в базе данных
    db_handler.all_dialogues_list = db_handler.get_dialog_list()
    db_handler.current_state.dialog_list = db_handler.all_dialogues_list.copy()
    # Updating the list of all tags: a tag without messages is removed automatically
    # Обновление списка всех тегов: тег без сообщений удаляется автоматически
    db_handler.all_tags_list = db_handler.get_all_tag_list()
    # The report of the file deletion goes last: reloading the lists above rewrites the status bar
    # Отчет об удалении файлов - в конце: перезагрузка списков выше перезаписывает строку статуса
    if file_paths:
        status_messages.mess_update('Deleting messages from the database',
                                    f'Files deleted from local storage: {deleted_count}', True)
        for error in limit_list(file_errors, GlobalConst.status_list_max_items):
            status_messages.mess_update('', f'File was not deleted: {error}')
    html: dict[str, str] = {
        forms.db_page.messages: render_fragment(request, 'db_messages.html'),
        forms.db_page.messages_count: f'({len(db_handler.current_state.message_group_list)})',
        forms.db_page.details: '',
        forms.db_detail_tags.curr_message_tags: '',
        forms.db_detail_tags.all_detail_tags: db_handler.get_all_tags_select(),
        forms.db_message_filter.dialog_select: db_handler.get_select_content_string(
            db_handler.current_state.dialog_list, 'dialog_id', 'title'),
        # A source chat whose messages are all deleted leaves the filter / Чат-источник, все сообщения
        # которого удалены, уходит из фильтра
        forms.db_message_filter.source_filter: render_fragment(request, 'db_source_filter.html')}
    # Deleted messages are no longer saved: recalculate the save flags of the opened Telegram dialog and redraw
    # its list (nothing to redraw until a dialog is opened)
    # Удаленные сообщения больше не сохранены: пересчитываем признаки сохранения открытого диалога Telegram и
    # перерисовываем его список (пока диалог не открыт, перерисовывать нечего)
    tg_message_groups = get_tg_handler().current_state.message_group_list
    if tg_message_groups:
        for tg_message_group in tg_message_groups:
            tg_message_group.saved_to_db = db_handler.message_group_exists(tg_message_group.grouped_id)
        html[forms.tg_page.messages] = render_fragment(request, 'tg_messages.html')
    # Update the list of messages, message counter, message details, tags of the closed message, the dialog filter,
    # the list of all tags and the Telegram message list / Обновление списка сообщений, счетчика сообщений, деталей
    # сообщения, тегов закрытого сообщения, фильтра диалогов, списка всех тегов и списка сообщений Telegram
    return html


@router.post('/db_delete_selected_from_database')
def db_delete_selected_from_database(request: Request, form: FormDep) -> JSONResponse:
    """
    Delete marked messages from the database
    Удаление отмеченных сообщений из базы данных
    """
    selected_messages_id = checked_group_ids(form)
    with state_lock:
        return ui_update(delete_groups(request, selected_messages_id))


@router.post('/db_export_and_delete_selected_messages')
def db_export_and_delete_selected_messages(request: Request, form: FormDep) -> JSONResponse:
    """
    Export marked messages to HTML and JSON files and then delete them from the database. The deletion starts only
    after a successful export: an error while exporting (an exception) leaves everything in the database.
    Экспорт отмеченных сообщений в файлы HTML и JSON и затем их удаление из базы данных. Удаление начинается только
    после успешного экспорта: ошибка при экспорте (исключение) оставляет все в базе данных.
    """
    selected_messages_id = checked_group_ids(form)
    if not selected_messages_id:
        return ui_update()
    with state_lock:
        export_groups(request, selected_messages_id)
        return ui_update(delete_groups(request, selected_messages_id))
