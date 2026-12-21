"""
Telegram routes: reading dialogs, messages and message details, applying filters, saving messages to the database.
Every route is a regular `def` (Starlette runs it in a thread) and holds the global state lock for the whole request.
Маршруты Telegram: чтение диалогов, сообщений и деталей сообщения, применение фильтров, сохранение сообщений в БД.
Каждый роут - обычная `def` (Starlette выполняет ее в потоке) и держит глобальный замок состояния на весь запрос.
"""

from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from config import GlobalConst, MessageFileTypes, ProjectDirs
from utils import format_file_size, status_messages
from telegram_handler import (DOWNLOAD_CONFIRM, get_tg_handler, make_progress_reporter, TelegramHandler, TgDialog,
                              TgFile, TgMessageGroup)
from database_handler import (get_db_handler, DatabaseHandler, DbDialog, DbMessageGroup, DbFile, DbDialogType,
                              DbFileType)
from web import forms
from web.deps import FormDep, form_list, form_str, render_fragment, state_lock
from web.message_html import write_message_html
from web.ui import ui_update

router = APIRouter()

DELETE_ONLY_SAVED_MESSAGES = 'Messages can be deleted from Telegram only in "Saved Messages"'


@router.post('/tg_dialogs')
def tg_get_dialogs(request: Request) -> JSONResponse:
    """
    Reloading the chats and the folders from Telegram (the refresh button) and showing the list with the current filters
    Повторная загрузка чатов и папок из Telegram (кнопка обновления) и показ списка с текущими фильтрами
    """
    with state_lock:
        tg_handler = get_tg_handler()
        tg_handler.load_dialogs()
        tg_handler.current_state.dialog_list = tg_handler.get_dialog_list()
        # Updating the list of dialogs, the dialog count counter and the folder choice (the folders may have changed)
        # Обновление списка диалогов, счетчика количества диалогов и выбора папки (папки могли измениться)
        return ui_update({forms.tg_page.dialogs: render_fragment(request, 'tg_dialogs.html'),
                          forms.tg_page.chats_count: f'({len(tg_handler.current_state.dialog_list)})',
                          forms.tg_dialog_filter.folder_filter: render_fragment(request, 'tg_folder_filter.html'), })


@router.get('/tg_messages/{dialog_id}')
def tg_get_messages(request: Request, dialog_id: int) -> JSONResponse:
    """
    Getting a list of messages when the current dialog changes
    Получение списка сообщений при изменении текущего диалога
    Attributes:
        dialog_id (int): ID of the selected dialog (negative for groups and channels) /
            ID выбранного диалога (отрицательный у групп и каналов)
    """
    with state_lock:
        tg_handler = get_tg_handler()
        db_handler = get_db_handler()
        # A new dialog starts without the filter by the source chat (it belongs to the previous dialog)
        # Новый диалог начинается без фильтра по чату-источнику (он относился к прежнему диалогу)
        tg_handler.message_sort_filter.selected_source_list = None
        # Get a list of message groups for the selected dialogue
        # Получаем список групп сообщений для выбранного диалога
        tg_message_groups = tg_handler.get_message_group_list(dialog_id)
        # Check which message groups are already saved in the database
        # Проверяем, какие группы сообщений уже сохранены в базе данных
        for tg_message_group in tg_message_groups:
            tg_message_group.saved_to_db = db_handler.message_group_exists(tg_message_group.grouped_id)
        # Set the Telegram ID of the current dialogue and the list of message groups in the current state of the client
        # Устанавливаем в текущем состоянии клиента Telegram ID текущего диалога и список групп сообщений
        tg_handler.current_state.selected_dialog_id = dialog_id
        tg_handler.current_state.message_group_list = tg_message_groups
        # The details of the previous dialog must not survive a page reload
        # Детали сообщения прежнего диалога не должны появляться после перезагрузки страницы
        tg_handler.current_state.message_details = None
        # Refresh message list, message counter, and clear current message details
        # Обновление списка сообщений, счетчика сообщений и очистка деталей текущего сообщения
        # The filter by the source chat is shown only in "Saved Messages" (the fragment is empty in the other dialogs)
        # Фильтр по чату-источнику показывается только в «Избранном» (в остальных диалогах фрагмент пуст)
        return ui_update({forms.tg_page.messages: render_fragment(request, 'tg_messages.html'),
                          forms.tg_page.messages_count: f'({len(tg_handler.current_state.message_group_list)})',
                          forms.tg_message_filter.source_filter: render_fragment(request, 'tg_source_filter.html'),
                          forms.tg_page.details: '', })


@router.get('/tg_details/{dialog_id}/{message_group_id}')
def tg_get_details(request: Request, dialog_id: int, message_group_id: str) -> JSONResponse:
    """
    Getting detailed information from a Telegram message
    Получение детальной информации сообщения Telegram
    Attributes:
        dialog_id (int): ID of the selected dialog / ID выбранного диалога
        message_group_id (str): ID of the selected message group / ID выбранной группы сообщений
    """
    with state_lock:
        tg_handler = get_tg_handler()
        tg_handler.current_state.message_details = tg_handler.get_message_detail(dialog_id, message_group_id)
        # Updating message details / Обновление деталей сообщения
        return ui_update({forms.tg_page.details: render_fragment(request, 'tg_details.html')})


@router.post('/tg_download_file/{dialog_id}/{message_group_id}')
def tg_download_file(request: Request, dialog_id: int, message_group_id: str, file_path: str) -> JSONResponse:
    """
    Downloading a file of the open message to the cache by the button (a video, a file of an unknown type)
    Загрузка файла открытого сообщения в кэш по кнопке (видео, файл неизвестного типа)
    Attributes:
        dialog_id (int): ID of the dialog / ID диалога
        message_group_id (str): ID of the message group / ID группы сообщений
        file_path (str): path of the file (`TgFile.file_path`), it identifies the file / путь файла
    """
    with state_lock:
        tg_handler = get_tg_handler()
        try:
            tg_handler.current_state.message_details = tg_handler.download_pending_file(
                dialog_id, message_group_id, file_path)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        # Updating message details: now with the file / Обновление деталей сообщения: теперь с файлом
        return ui_update({forms.tg_page.details: render_fragment(request, 'tg_details.html')})


@router.post('/tg_dialog_apply_filters')
def tg_dialog_apply_filters(request: Request, form: FormDep) -> JSONResponse:
    """
    Getting a list of Telegram chats using filters
    Получение списка диалогов Telegram с применением фильтров
    """
    form_cfg = forms.tg_dialog_filter
    with state_lock:
        tg_handler = get_tg_handler()
        # Setting Telegram dialog filter values based on values from the form
        # Установка значений фильтров диалогов Telegram по значениям из формы
        dial_filter = tg_handler.dialog_sort_filter
        dial_filter.sort_field(form_str(form, form_cfg.sorting_field))
        dial_filter.sort_order(form_str(form, form_cfg.sorting_order))
        dial_filter.dialog_type(form_str(form, form_cfg.dialog_type))
        dial_filter.title_query(form_str(form, form_cfg.dialog_title_query))
        dial_filter.folder(form_str(form, form_cfg.folder))
        # Getting a list of dialogs using filters (from the loaded chats, no request to Telegram)
        # Получение списка диалогов с применением фильтров (из загруженных чатов, без запроса к Telegram)
        tg_handler.current_state.dialog_list = tg_handler.get_dialog_list()
        # Clearing the message list and message details in the current state of the client
        # Очистка списка сообщений и деталей сообщений в текущем состоянии клиента
        tg_handler.current_state.message_group_list = []
        tg_handler.current_state.message_details = None
        tg_handler.current_state.source_chat_list = []
        tg_handler.message_sort_filter.selected_source_list = None
        # Update list of dialogs and the dialog counter, clear list of messages, message details, message counter and
        # the filter by the source chat
        # Обновление списка диалогов и счетчика диалогов, очистка списка сообщений, деталей сообщения, счетчика
        # сообщений и фильтра по чату-источнику
        return ui_update({forms.tg_page.dialogs: render_fragment(request, 'tg_dialogs.html'),
                          forms.tg_page.chats_count: f'({len(tg_handler.current_state.dialog_list)})',
                          forms.tg_page.messages_count: '', forms.tg_page.messages: '',
                          forms.tg_message_filter.source_filter: '', forms.tg_page.details: '', })


@router.post('/tg_message_apply_filters')
def tg_message_apply_filters(request: Request, form: FormDep) -> JSONResponse:
    """
    Getting a list of messages from the current Telegram chat using filters
    Получение списка сообщений текущего диалога Telegram с применением фильтров
    """
    form_cfg = forms.tg_message_filter
    with state_lock:
        tg_handler = get_tg_handler()
        # Setting current dialog Telegram message list filter values based on values from the form
        # Установка значений фильтров списка сообщений текущего диалога Telegram по значениям из формы
        mess_filter = tg_handler.message_sort_filter
        mess_filter.sort_order = form_str(form, form_cfg.sorting_order)
        mess_filter.date_from = form_str(form, form_cfg.date_from)
        mess_filter.date_to = form_str(form, form_cfg.date_to)
        mess_filter.message_query = form_str(form, form_cfg.message_query)
        mess_filter.selected_source_list = form_list(form, form_cfg.source_select)
        # Getting a list of messages using filters / Получение списка сообщений с применением фильтров
        dialog_id = tg_handler.current_state.selected_dialog_id
        if dialog_id is None:
            raise HTTPException(status_code=409, detail='No chat is selected')
        tg_handler.current_state.message_group_list = tg_handler.get_message_group_list(dialog_id)
        # Clearing the message details window / Очистка окна деталей сообщения
        tg_handler.current_state.message_details = None
        # Updating the message list, message counter, and clearing the message details
        # Обновление списка сообщений, счетчика сообщений и очистка деталей сообщения
        # The filter list is redrawn with the selection kept (the options come from all the loaded messages)
        # Список фильтра перерисовывается с сохранением выбора (пункты берутся из всех загруженных сообщений)
        return ui_update({forms.tg_page.messages: render_fragment(request, 'tg_messages.html'),
                          forms.tg_page.messages_count: f'({len(tg_handler.current_state.message_group_list)})',
                          forms.tg_message_filter.source_filter: render_fragment(request, 'tg_source_filter.html'),
                          forms.tg_page.details: '', })


def _upsert_group_records(tg_handler: TelegramHandler, db_handler: DatabaseHandler,
                          tg_message_group: TgMessageGroup) -> tuple[TgDialog, DbMessageGroup]:
    """
    The database part of saving a message group: the records of its dialog, of the group itself and of its files (with
    the relationships). The caller holds the transaction; nothing is written to the disk here.
    Часть сохранения группы сообщений, относящаяся к базе данных: записи ее диалога, самой группы и ее файлов (со
    связями). Транзакцию держит вызывающий; на диск здесь ничего не пишется.

    Args:
        tg_handler: The Telegram handler (the dialog of the group)
        db_handler: The database handler
        tg_message_group: The group to save
    Returns:
        The dialog of the group and the record of the group in the database
    """
    # Save or update the dialog / Сохраняем или обновляем диалог
    tg_dialog = tg_handler.get_dialog_by_id(tg_message_group.dialog_id)
    if tg_dialog is None:
        raise LookupError(f'The chat {tg_message_group.dialog_id} is not in the list of chats')
    db_dialog = db_handler.upsert_record(DbDialog, {'dialog_id': tg_dialog.dialog_id},
                                         {'title': tg_dialog.title,
                                          'dialog_type_id': tg_dialog.type.value})
    # Set the relationship for the dialog if it is not already set
    # Устанавливаем relationship для диалога, если не установлен
    if db_dialog.dialog_type is None:
        db_dialog.dialog_type = db_handler.session.query(DbDialogType).filter_by(
            dialog_type_id=tg_dialog.type.value).first()
    # Saving a group of messages / Сохраняем группу сообщений
    db_message_group = db_handler.upsert_record(DbMessageGroup, {'grouped_id': tg_message_group.grouped_id},
                                                {'date': tg_message_group.date,
                                                 'html': tg_message_group.html,
                                                 'plain_text': tg_message_group.plain_text,
                                                 'truncated_text': tg_message_group.truncated_text,
                                                 'sender_id': tg_message_group.sender_id,
                                                 'source_chat_id': tg_message_group.source_chat_id,
                                                 'source_chat_title':
                                                     tg_message_group.source_chat_title or None,
                                                 'dialog_id': tg_dialog.dialog_id})
    # Set the relationship for the message group, if not already set
    # Устанавливаем relationship для группы сообщений, если не установлен
    if db_message_group.dialog is None:
        db_message_group.dialog = db_dialog
    # Save or update data about message files belonging to the group
    # Сохраняем или обновляем данные о файлах сообщений, входящих в группу
    for tg_file in tg_message_group.files:
        db_file = db_handler.upsert_record(DbFile, {'file_path': tg_file.file_path},
                                           {'message_id': tg_file.message_id,
                                            'size': tg_file.size,
                                            'grouped_id': tg_message_group.grouped_id,
                                            'file_type_id': tg_file.file_type.type_id})
        # Set relationships for the file, if not already set
        # Устанавливаем relationships для файла, если не установлено
        if db_file.message_group is None:
            db_file.message_group = db_message_group
        if db_file.file_type is None:
            db_file.file_type = db_handler.session.query(DbFileType).filter_by(
                file_type_id=tg_file.file_type.type_id).first()
    return tg_dialog, db_message_group


def _download_group_files(tg_handler: TelegramHandler, tg_message_group: TgMessageGroup) -> None:
    """
    The file part of saving a message group: downloads the files of the group to the media directory, reporting each to
    the status bar. A file over the limit is skipped unless it was downloaded by the button "Download anyway" before.
    Часть сохранения группы сообщений, относящаяся к файлам: скачивает файлы группы в директорию медиа, сообщая о
    каждом в строку статуса. Файл больше лимита пропускается, если до этого он не был загружен кнопкой «Download
    anyway».

    Args:
        tg_handler: The Telegram handler (downloads the files)
        tg_message_group: The group whose files are downloaded
    """
    status_messages.mess_update('Downloading files', '', new_list=True)
    for tg_file in tg_message_group.files:
        # Download file if it is not in specified directory of the file system and its size is less than
        # the limit / Скачиваем файл, если его нет в заданной директории файловой системы и его размер
        # меньше предельного
        status_messages.mess_update('Downloading files', tg_file.file_path)
        if (tg_file.download_level == DOWNLOAD_CONFIRM and not tg_file.is_exists()
                and not tg_file.is_cached()):
            # A big file is saved only if it was downloaded by the button "Download anyway" before
            # Большой файл сохраняется, только если до этого он был загружен кнопкой «Download anyway»
            report_msg = (f'{tg_file.file_path} skipped: {format_file_size(tg_file.size)} is over the '
                          f'limit of {format_file_size(GlobalConst.button_download_size)} '
                          f'(use "Download anyway" before saving)')
        else:
            downloading_result = tg_handler.download_message_file(
                tg_file, progress_callback=make_progress_reporter('Downloading files'))
            report_msg = f'{tg_file.file_path} downloaded successfully' \
                if downloading_result else f'Failed to download file {tg_file.file_path}'
        status_messages.mess_update('Downloading files', report_msg)


def _write_group_html(request: Request, db_handler: DatabaseHandler, tg_dialog: TgDialog,
                      tg_message_group: TgMessageGroup, db_message_group: DbMessageGroup) -> None:
    """
    The last part of saving a message group: renders the HTML file of the group from its database records, writes it to
    the media directory and adds its record to the database. Both the disk and the database are used here: the HTML is
    built from the records (so they are flushed first) and its size goes into its record.
    Последняя часть сохранения группы сообщений: строит HTML файл группы по ее записям в базе данных, записывает его в
    директорию медиа и добавляет его запись в базу данных. Здесь нужны и диск, и база данных: HTML строится по записям
    (поэтому их сначала сбрасывают на сервер БД), а его размер попадает в его запись.

    Args:
        request: The request (the HTML is rendered with the templates)
        db_handler: The database handler
        tg_dialog: The dialog of the group (the folder of the file)
        tg_message_group: The group being saved
        db_message_group: The record of the group in the database
    """
    # Not a commit: the group is not saved until the HTML file is written, the rollback is still possible
    # Это не фиксация: группа не сохранена, пока не записан HTML файл, откат еще возможен
    db_handler.session.flush()
    # Generating paths to files and subdirectories in the file system
    # Формирование пути к файлу и вложенных директорий в файловой системе
    if tg_message_group.date is None:
        raise ValueError(f'The message group {tg_message_group.grouped_id} has no date')
    file_name = TgFile.get_self_file_name(tg_message_group.date,
                                          MessageFileTypes.CONTENT, tg_message_group.grouped_id, 0,
                                          MessageFileTypes.CONTENT.default_ext)
    file_path = (Path(ProjectDirs.media_dir) / tg_dialog.get_self_dir() / tg_message_group.get_self_dir()
                 / file_name)
    # Render the HTML file with the message content and save it in the file system (the same code
    # restores a lost file in maintenance)
    # Строим HTML файл с контентом сообщения и сохраняем его в файловой системе (тот же код восстанавливает
    # потерянный файл в сервисном обслуживании)
    html_size = write_message_html(request, db_message_group, file_path)
    # Create a record about the HTML file in the database for the corresponding message group. The path is
    # relative to the media directory, like the other files (deletion and maintenance rely on it)
    # Создаем запись о HTML файле в базе данных для соответствующей группы сообщений. Путь относительно
    # директории медиа, как у остальных файлов (на него опираются удаление и сервисное обслуживание)
    relative_path = file_path.relative_to(ProjectDirs.media_dir).as_posix()
    db_file = db_handler.upsert_record(DbFile, {'file_path': relative_path},
                                       {'message_id': 0,
                                        'size': html_size,
                                        'grouped_id': tg_message_group.grouped_id,
                                        'file_type_id': MessageFileTypes.CONTENT.type_id})
    # Set relationships for the file, if not already set
    # Устанавливаем relationships для файла, если не установлено
    if db_file.message_group is None:
        db_file.message_group = db_message_group
    if db_file.file_type is None:
        db_file.file_type = db_handler.session.query(DbFileType).filter_by(
            file_type_id=MessageFileTypes.CONTENT.type_id).first()


def save_groups(request: Request, selected_messages_ids: list[str]) -> dict[str, str]:
    """
    Saves the marked message groups to the database and the file system; the caller holds the state lock.
    Returns the HTML fragments to update (empty if there is nothing to update).
    Сохраняет отмеченные группы сообщений в БД и файловой системе; замок состояния держит вызывающий.
    Возвращает фрагменты HTML для обновления (пусто, если обновлять нечего).
    """
    tg_handler = get_tg_handler()
    db_handler = get_db_handler()
    message_groups = tg_handler.current_state.message_group_list
    if not message_groups:
        # No dialog has been opened yet (or it is empty), so there is nothing to save: an empty JSON changes nothing on
        # the page. Flask failed here with a TypeError (500).
        # Диалог еще не открывался (или он пуст), сохранять нечего: пустой JSON ничего не меняет на странице. Во Flask
        # здесь возникала ошибка TypeError (500).
        return {}
    # Processing the list of message groups in the current state of the client
    # Обработка списка групп сообщений в текущего состояния клиента
    for tg_message_group in message_groups:
        if tg_message_group.grouped_id not in selected_messages_ids or tg_message_group.saved_to_db:
            # Not marked, or already saved (in "Saved Messages" the saved groups have a check-box too, for deletion)
            # Не отмечена или уже сохранена (в «Избранном» у сохраненных групп тоже есть чек-бокс, для удаления)
            continue
        # If the message group ID is in the list marked for saving, save it to the database. One transaction per
        # group: an error rolls back only this group, the groups saved before it stay (as in Flask, where
        # `commit` was called for every group). The session starts the transaction itself on the first query.
        # Если ID группы сообщений находится в списке отмеченных для сохранения, сохраняем её в базе данных.
        # Одна транзакция на группу: ошибка откатывает только эту группу, сохраненные ранее остаются (как во Flask,
        # где `commit` вызывался для каждой группы). Транзакцию сессия начинает сама при первом запросе.
        with db_handler.transaction():
            # One group is saved in three parts, in this order, inside one transaction: the database records (they
            # need no disk), the files from Telegram (a slow part, so a database error shows up before it), the HTML
            # file of the group (it is built from the records and gets its own record). A failure in any part rolls
            # the whole group back.
            # Одна группа сохраняется тремя частями, в таком порядке, в одной транзакции: записи БД (диск не нужен),
            # файлы из Telegram (медленная часть, поэтому ошибка БД проявится до нее), HTML файл группы (строится по
            # записям и получает свою запись). Сбой в любой части откатывает всю группу.
            tg_dialog, db_message_group = _upsert_group_records(tg_handler, db_handler, tg_message_group)
            _download_group_files(tg_handler, tg_message_group)
            _write_group_html(request, db_handler, tg_dialog, tg_message_group, db_message_group)
        # The transaction is committed on leaving `with`; after that, set the save flag for the message group
        # Транзакция зафиксирована при выходе из `with`; после этого устанавливаем признак сохранения группы
        tg_message_group.saved_to_db = True
    # Nothing was marked: nothing was saved, so the database lists and the flags stay as they were (as in Flask)
    # Ничего не отмечено: ничего не сохранялось, поэтому списки БД и признаки остаются прежними (как во Flask)
    if selected_messages_ids:
        # Updating the list of dialogs stored in the database
        # Обновляем список диалогов, сохраненных в базе данных
        db_handler.all_dialogues_list = db_handler.get_dialog_list()
        db_handler.current_state.dialog_list = db_handler.all_dialogues_list.copy()
        # Set the save flag for message groups that are already saved in the database (one pass after the loop;
        # in Flask it was nested in the loop over the same list and shadowed the loop variable)
        # Устанавливаем признак сохранения для групп сообщений, которые уже сохранены в базе данных (один проход
        # после цикла; во Flask он был вложен в цикл по тому же списку и перекрывал переменную цикла)
        for tg_message_group in message_groups:
            tg_message_group.saved_to_db = db_handler.message_group_exists(tg_message_group.grouped_id)
    # Update the message list, message counter, and dialogue list in the database dialogue filter
    # Обновление списка сообщений, счетчика сообщений и списка диалогов в фильтре диалогов базы данных
    dialog_select_id = forms.db_message_filter.dialog_select
    return {forms.tg_page.messages: render_fragment(request, 'tg_messages.html'),
                      forms.tg_page.messages_count: f'({len(message_groups)})',
                      dialog_select_id: db_handler.get_select_content_string(
                          db_handler.current_state.dialog_list, 'dialog_id', 'title'),
                      forms.db_message_filter.source_filter: render_fragment(request, 'db_source_filter.html')}


@router.post('/tg_save_selected_message_to_db')
def tg_save_selected_message_to_db(request: Request, form: FormDep) -> JSONResponse:
    """
    Saving marked messages in the database
    Сохранение отмеченных сообщений в базе данных
    """
    # Getting a list of IDs of message groups marked for saving from the form
    # Получение из формы списка ID групп сообщений, отмеченных для сохранения
    selected_messages_ids = [x.replace(GlobalConst.select_in_telegram, '').strip()
                             for x in form_list(form, forms.tg_checkbox_list.tg_checkbox_list)]
    with state_lock:
        return ui_update(save_groups(request, selected_messages_ids))


def delete_groups(request: Request, selected_messages_ids: list[str]) -> dict[str, str]:
    """
    Deletes the marked groups of "Saved Messages" in Telegram and reloads the list; the caller holds the state lock.
    Returns the HTML fragments to update (empty if nothing was marked).
    Удаляет отмеченные группы «Избранного» в Telegram и перечитывает список; замок состояния держит вызывающий.
    Возвращает фрагменты HTML для обновления (пусто, если ничего не отмечено).
    """
    tg_handler = get_tg_handler()
    db_handler = get_db_handler()
    state = tg_handler.current_state
    if state.selected_dialog_id != tg_handler.me.id:
        raise HTTPException(status_code=403, detail=DELETE_ONLY_SAVED_MESSAGES)
    # The messages of the marked groups (an album goes entirely) / Сообщения отмеченных групп (альбом целиком)
    message_ids = [message_id for group in state.message_group_list
                   if group.grouped_id in selected_messages_ids for message_id in group.ids]
    if not message_ids:
        return {}
    try:
        tg_handler.delete_messages(tg_handler.me.id, message_ids)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error

    def load_groups() -> None:
        """
        Reload the list of "Saved Messages" with the filters
        Перечитывает список «Избранного» с фильтрами
        """
        state.message_group_list = tg_handler.get_message_group_list(tg_handler.me.id)
        for group in state.message_group_list:
            group.saved_to_db = db_handler.message_group_exists(group.grouped_id)

    load_groups()
    # The chosen source may have gone with the deleted messages: then no filter, or the list would be empty
    # Выбранный источник мог исчезнуть вместе с удаленными сообщениями: тогда без фильтра, иначе список был бы пуст
    selected_sources = tg_handler.message_sort_filter.selected_source_list
    if selected_sources and not set(selected_sources) & {x.key for x in state.source_chat_list}:
        tg_handler.message_sort_filter.selected_source_list = None
        load_groups()
    # The open message may be deleted: clear the details / Открытое сообщение могло быть удалено: очистка деталей
    state.message_details = None
    return {forms.tg_page.messages: render_fragment(request, 'tg_messages.html'),
                      forms.tg_page.messages_count: f'({len(state.message_group_list)})',
                      forms.tg_message_filter.source_filter: render_fragment(request, 'tg_source_filter.html'),
                      forms.tg_page.details: '', }


@router.post('/tg_delete_selected_messages')
def tg_delete_selected_messages(request: Request, form: FormDep) -> JSONResponse:
    """
    Deleting marked messages from "Saved Messages" in Telegram (irreversible, the page asks for confirmation first).
    The copies in the database stay. Other chats are refused.
    Удаление отмеченных сообщений из «Избранного» в Telegram (необратимо, страница сначала просит подтверждение).
    Копии в базе данных остаются. Другие чаты отклоняются.
    """
    selected_messages_ids = [x.replace(GlobalConst.select_in_telegram, '').strip()
                             for x in form_list(form, forms.tg_checkbox_list.tg_checkbox_list)]
    with state_lock:
        return ui_update(delete_groups(request, selected_messages_ids))


@router.post('/tg_save_and_delete_selected_messages')
def tg_save_and_delete_selected_messages(request: Request, form: FormDep) -> JSONResponse:
    """
    Saving the marked messages to the database and then deleting them from "Saved Messages" in Telegram. The
    deletion starts only after the saving: a failure while saving (an exception) leaves everything in Telegram.
    Сохранение отмеченных сообщений в БД и затем их удаление из «Избранного» в Telegram. Удаление начинается только
    после сохранения: сбой при сохранении (исключение) оставляет все в Telegram.
    """
    selected_messages_ids = [x.replace(GlobalConst.select_in_telegram, '').strip()
                             for x in form_list(form, forms.tg_checkbox_list.tg_checkbox_list)]
    with state_lock:
        tg_handler = get_tg_handler()
        if tg_handler.current_state.selected_dialog_id != tg_handler.me.id:
            raise HTTPException(status_code=403, detail=DELETE_ONLY_SAVED_MESSAGES)
        # The list is redrawn by the deletion, the fragments of the database lists come from the saving
        # Список перерисовывает удаление, фрагменты списков БД приходят от сохранения
        return ui_update({**save_groups(request, selected_messages_ids),
                          **delete_groups(request, selected_messages_ids)})
