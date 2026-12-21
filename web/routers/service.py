"""
Service routes: the main page, the status bar, the database and file system maintenance.
Служебные маршруты: главная страница, строка статуса, сервисное обслуживание базы данных и файловой системы.
"""

from pathlib import Path
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from db_backup import create_database_backup, rotate_database_backups
from config import GlobalConst, MessageFileTypes, ProjectDirs
from database_handler import DatabaseHandler, get_db_handler
from db_models import DbFile
from telegram_handler import TelegramHandler, get_tg_handler
from utils import format_file_size, limit_list, status_messages
from web import forms
from web.deps import state_lock, templates
from web.ui import ui_update
from web.message_html import write_message_html

router = APIRouter()

# Paths (relative to the media directory) that maintenance could not download: they are not retried until the restart
# Пути (относительно директории медиа), которые сервисное обслуживание не смогло скачать: до перезапуска не повторяются
_failed_downloads: set[str] = set()


@router.get('/status_output')
def status_output(since: int | None = None) -> JSONResponse:
    """
    Updating the status bar. Without the lock: the page polls it while long operations hold the lock.
    `since` is the version the page has already shown: if it is the current one, the body is empty (nothing to
    redraw); the current version is always in the `X-Status-Version` header. Any other value (including one left
    from before a server restart) gets the messages.
    Обновление строки статуса. Без замка: страница опрашивает его, пока долгие операции держат замок.
    `since` - версия, которую страница уже показала: если она текущая, тело пустое (перерисовывать нечего); текущая
    версия всегда в заголовке `X-Status-Version`. Любое другое значение (в том числе оставшееся от запуска до
    перезапуска сервера) получает сообщения.
    """
    version = status_messages.version
    return ui_update(None if since == version else status_messages.messages,
                     headers={'X-Status-Version': str(version)})


@router.get('/', response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    """
    Application home page
    Главная страница приложения

    Args:
        request: The request (for the template)
    Returns:
        The rendered page
    """
    with state_lock:
        # The lists, the counters next to them and the filter dates all come from the current state of the handlers
        # (the context processor), so after a reload they agree on every tab
        # Списки, счетчики рядом с ними и даты фильтров берутся из текущего состояния обработчиков (контекстный
        # процессор), поэтому после перезагрузки они согласованы на каждой вкладке
        return templates.TemplateResponse(request, 'index.html')


def _format_size(size: int) -> str:
    """
    Human-readable file size
    Размер файла в удобном для чтения виде

    Args:
        size: Size in bytes
    Returns:
        The size in MB (from 1 MB) or in KB
    """
    return f'{size / 2 ** 20:.2f} MB' if size >= 2 ** 20 else f'{size / 2 ** 10:.1f} KB'


# The extensions of the files that maintenance synchronizes: the database stores the paths relative to the media
# directory
# Расширения файлов, которые синхронизирует сервисное обслуживание: в базе данных пути хранятся относительно директории
# медиа
_SYNC_EXTENSIONS = [
    MessageFileTypes.IMAGE.default_ext,  # '.jpg'
    MessageFileTypes.VIDEO.default_ext,  # '.mp4'
    MessageFileTypes.CONTENT.default_ext  # '.html'
]


def _sync_local_files(request: Request, db_handler: DatabaseHandler, media_dir: Path) -> list[str]:
    """
    Steps 1 and 1a of the maintenance: compares the files of the database with the local files, reports the local files
    without a record (they are only reported, to delete manually) and recreates the lost HTML files of messages.
    Шаги 1 и 1а сервисного обслуживания: сверяет файлы базы данных с локальными, сообщает о локальных файлах без
    записи (только сообщает, для ручного удаления) и пересоздает потерянные HTML файлы сообщений.

    Args:
        request: The request (the HTML files are rendered with the templates)
        db_handler: The database handler
        media_dir: The media directory
    Returns:
        The sorted paths of the files that are in the database but not in the local file system (the HTML files that
        could not be restored are among them)
    """
    database_files = set(db_handler.get_file_list_by_extension(_SYNC_EXTENSIONS))
    local_files = {path.relative_to(media_dir).as_posix() for ext in _SYNC_EXTENSIONS
                   for path in media_dir.rglob(f'*{ext}') if path.is_file()}
    # 1. Local files without a record in the database: only report them, with sizes, to delete manually
    # 1. Локальные файлы без записи в базе данных: только сообщаем о них с размерами, для ручного удаления
    orphan_files = sorted(local_files - database_files)
    orphan_lines = [f'{name} ({_format_size((media_dir / name).stat().st_size)})'
                    for name in orphan_files]
    total_size = sum((media_dir / name).stat().st_size for name in orphan_files)
    status_messages.mess_update('Synchronizing the list of local files with the database',
                                f'Local files without a record in the database: {len(orphan_files)}'
                                f'{f" ({_format_size(total_size)})" if orphan_files else ""}', True)
    for line in limit_list(orphan_lines, GlobalConst.status_list_max_items):
        status_messages.mess_update('', line)
    # 1a. Recreate the HTML files of the messages that are in the database but not in the local file system:
    # they are rendered from the database, so Telegram is not needed (and there is no limit as for downloading)
    # 1а. Пересоздаем HTML файлы сообщений, которые есть в базе данных, но отсутствуют в локальной файловой системе:
    # они строятся по базе данных, поэтому Telegram не нужен (и лимита, как у докачки, нет)
    restored_count = 0
    unrestored_lines = []
    for file_path in sorted(database_files - local_files):
        if Path(file_path).suffix != MessageFileTypes.CONTENT.default_ext:
            continue
        # The path is unique and every file record belongs to a message group (a foreign key, NOT NULL)
        # Путь уникален, а каждая запись файла принадлежит группе сообщений (внешний ключ, NOT NULL)
        db_file = db_handler.session.query(DbFile).filter_by(file_path=file_path).one()
        try:
            db_file.size = write_message_html(request, db_file.message_group, media_dir / file_path)
        except OSError as error:
            unrestored_lines.append(f'{file_path}: {error.strerror or error}')
            continue
        restored_count += 1
    db_handler.session.commit()
    if restored_count:
        status_messages.mess_update('', f'HTML files restored: {restored_count}')
    if unrestored_lines:
        status_messages.mess_update('', f'HTML files not restored: {len(unrestored_lines)}')
        for line in limit_list(unrestored_lines, GlobalConst.status_list_max_items):
            status_messages.mess_update('', line)
    return sorted(database_files - local_files)


def _download_missing_files(tg_handler: TelegramHandler, db_handler: DatabaseHandler, media_dir: Path,
                            missing_paths: list[str]) -> None:
    """
    Step 2 of the maintenance: downloads the files that are in the database but not in the local file system,
    excluding the HTML files (step 1a restores them). Not more than `maintenance_max_downloads` per run: the lock is
    held all this time, so a lost media directory must not freeze the application for minutes; the next run continues
    with the rest.
    Шаг 2 сервисного обслуживания: докачивает файлы, которые есть в базе данных, но отсутствуют в локальной файловой
    системе, кроме HTML (их восстанавливает шаг 1а). Не больше `maintenance_max_downloads` за запуск: замок держится
    все это время, поэтому потерянная директория медиа не должна подвешивать приложение на минуты; следующий запуск
    продолжит с остатка.

    Args:
        tg_handler: The Telegram handler (downloads the files)
        db_handler: The database handler
        media_dir: The media directory
        missing_paths: The paths of the files missing in the local file system (the result of step 1)
    """
    missing_files = []
    skipped_count = 0
    too_big_count = 0
    for file_path in missing_paths:
        if Path(file_path).suffix == MessageFileTypes.CONTENT.default_ext:
            continue
        if file_path in _failed_downloads:
            skipped_count += 1
            continue
        downloaded_file = db_handler.get_file_by_local_path(file_path)
        if downloaded_file and (downloaded_file['size'] or 0) > GlobalConst.button_download_size:
            # A file over the limit is downloaded by the button "Download anyway", not by the maintenance
            # Файл больше лимита загружается кнопкой «Download anyway», а не сервисным обслуживанием
            too_big_count += 1
        elif downloaded_file:
            missing_files.append(downloaded_file)
    batch = missing_files[:GlobalConst.maintenance_max_downloads]
    if batch:
        tg_handler.download_message_file_from_list(batch)
        # A file that is still missing could not be downloaded (e.g. the message is deleted in Telegram): do not
        # try it again until the restart, otherwise such files would take the whole limit of every run
        # Файл, которого все еще нет, скачать не удалось (например, сообщение удалено в Telegram): повторно не
        # пытаемся до перезапуска, иначе такие файлы занимали бы весь лимит каждого запуска
        failed = [f['file_path'] for f in batch if not (media_dir / f['file_path']).exists()]
        _failed_downloads.update(failed)
        status_messages.mess_update('', f'Missing files processed: {len(batch)} of {len(missing_files)}, '
                                        f'failed to download: {len(failed)}')
        if len(missing_files) > len(batch):
            status_messages.mess_update('', f'Limit of {GlobalConst.maintenance_max_downloads} files per run, '
                                            f'run again to download the rest')
    if too_big_count:
        status_messages.mess_update('', f'Skipped {too_big_count} files over the limit of '
                                        f'{format_file_size(GlobalConst.button_download_size)}')
    if skipped_count:
        status_messages.mess_update('', f'Skipped {skipped_count} files that could not be downloaded earlier '
                                        f'(retried after the restart)')


def _backup_database() -> None:
    """
    Step 3 of the maintenance: backs up the database (SQLite backup API: the database is in the WAL mode) and deletes
    the oldest backups over the limit.
    Шаг 3 сервисного обслуживания: резервная копия базы данных (SQLite backup API: база в режиме WAL) и удаление
    самых старых копий сверх лимита.
    """
    database_file = Path(ProjectDirs.data_base_file)
    database_backup = create_database_backup(database_file, Path(ProjectDirs.data_base_dir) / 'backup')
    status_messages.mess_update('', 'Database backup created')
    # Delete the oldest backups over the limit / Удаляем самые старые копии сверх лимита
    deleted_backups, failed_backups = rotate_database_backups(
        database_backup.parent, database_file.stem, database_file.suffix, GlobalConst.db_backup_keep)
    if deleted_backups:
        status_messages.mess_update('', f'Old backups removed: {deleted_backups} '
                                        f'(the latest {GlobalConst.db_backup_keep} are kept)')
    if failed_backups:
        status_messages.mess_update('', f'Could not remove old backups: {", ".join(failed_backups)}')


def _refresh_database_lists(db_handler: DatabaseHandler) -> dict[str, str]:
    """
    Step 4 of the maintenance: refreshes the lists of dialogs (the unused ones are deleted) and of tags (the usage is
    recalculated, the unused ones are deleted), both sorted by the current settings.
    Шаг 4 сервисного обслуживания: обновляет списки диалогов (неиспользуемые удаляются) и тегов (пересчет
    использования, удаление неиспользуемых), оба с сортировкой по текущим установкам.

    Args:
        db_handler: The database handler
    Returns:
        The fragments of the database form to update (the dialog list and the tag list)
    """
    db_handler.all_dialogues_list = db_handler.get_dialog_list()
    db_handler.current_state.dialog_list = db_handler.all_dialogues_list.copy()
    db_handler.all_tags_list = db_handler.get_all_tag_list()
    return {forms.db_message_filter.dialog_select: db_handler.get_select_content_string(
                db_handler.current_state.dialog_list, 'dialog_id', 'title'),
            forms.db_detail_tags.all_detail_tags: db_handler.get_all_tags_select()}


@router.post('/db_database_maintenance')
def db_database_maintenance(request: Request) -> JSONResponse:
    """
    Database and file system maintenance. Nothing is deleted here: the files and directories of deleted messages are
    removed together with the messages (`/db_delete_selected_from_database`).
        1. Reporting the local files that are not referenced in the database (to delete them manually)
        1a. Recreating the HTML files of messages (from the database, same template as when saving) that are referenced
            in the database but are not present in the local file system
        2. Downloading files that are referenced in the database but are not present in the local file system (not more
           than `GlobalConst.maintenance_max_downloads` per run; the files that failed are skipped until the restart)
        3. Backing up the database (SQLite backup API: the database is in the WAL mode)
        4. Refreshing the lists of dialogs (unused ones are deleted) and tags (usage is recalculated,
           unused are deleted)
    Сервисное обслуживание базы данных и файловой системы. Здесь ничего не удаляется: файлы и директории удаленных
    сообщений удаляются вместе с сообщениями (`/db_delete_selected_from_database`).
        1. Отчет о локальных файлах, на которые нет ссылок в базе данных (для ручного удаления)
        1а. Пересоздание HTML файлов сообщений (из базы данных, тем же шаблоном, что при сохранении), на которые есть
            ссылки в базе данных, но которых нет в локальной файловой системе
        2. Докачка файлов, на которые есть ссылки в базе данных, но которых нет в локальной файловой системе (не больше
           `GlobalConst.maintenance_max_downloads` за запуск; файлы, которые не скачались, пропускаются до перезапуска)
        3. Резервное копирование базы данных
        4. Обновление списков диалогов (неиспользуемые удаляются) и тегов (пересчет использования, удаление
           неиспользуемых)
    """

    # The route only runs the stages in a row, under the lock: the work of each stage is in its own function, so that
    # the route stays readable and every stage can be read (and tested) on its own
    # Роут только по очереди запускает этапы под замком: работа каждого этапа в своей функции, чтобы роут оставался
    # читаемым, а каждый этап можно было читать (и тестировать) отдельно
    with state_lock:
        tg_handler = get_tg_handler()
        db_handler = get_db_handler()
        media_dir = Path(ProjectDirs.media_dir)
        # Steps 1 and 1a go together: both compare the database with the local files, and step 2 needs their result
        # (the list of the missing files)
        # Шаги 1 и 1а идут вместе: оба сверяют базу данных с локальными файлами, а шагу 2 нужен их результат (список
        # отсутствующих файлов)
        missing_paths = _sync_local_files(request, db_handler, media_dir)
        # Step 2: download what is still missing (the HTML files are not downloaded, step 1a restored them)
        # Шаг 2: докачиваем то, чего все еще нет (HTML не докачиваются, их восстановил шаг 1а)
        _download_missing_files(tg_handler, db_handler, media_dir, missing_paths)
        # Step 3: the backup goes after the changes of the steps above, so it holds the restored state
        # Шаг 3: копия делается после изменений предыдущих шагов, поэтому содержит восстановленное состояние
        _backup_database()
        # Step 4: the lists of the database form are updated last (the unused dialogs and tags are deleted on the way)
        # Шаг 4: списки формы базы данных обновляются последними (неиспользуемые диалоги и теги удаляются попутно)
        return ui_update(_refresh_database_lists(db_handler))
