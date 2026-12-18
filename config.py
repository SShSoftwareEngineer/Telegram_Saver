"""
Project configuration: profile, directories, constants and web form settings
Конфигурация проекта: профиль, каталоги, константы и настройки веб-форм
"""

import os
from typing import Any
from dataclasses import dataclass
from pathlib import Path
from enum import Enum, StrEnum
from profiles import (CACHE_DIR_NAME, DATABASE_DIR_NAME, EXPORT_DIR_NAME, MEDIA_DIR_NAME, PROFILE_ENV_VAR,
                      PROFILES_DIR, list_profiles, read_profile)

# The project root: all paths are built from it, so the application works from any current directory
# Корень проекта: от него строятся все пути, поэтому приложение работает из любой текущей директории
BASE_DIR = Path(__file__).resolve().parent

# The profile of this run: the directory `profiles/<PROFILE>/` holds all the data of one Telegram account. It comes from
# the environment variable `TELEGRAM_SAVER_PROFILE` (the launcher `telegram_saver.py` sets it after the choice of the
# profile; with a direct `uvicorn web.main:app` it can be set by hand, PowerShell:
# `$env:TELEGRAM_SAVER_PROFILE='work'`),
# otherwise the only existing profile is taken. '' means that no profile is selected (see `ensure_profile_selected`).
# Профиль этого запуска: каталог `profiles/<PROFILE>/` хранит все данные одного аккаунта Telegram. Берется из переменной
# окружения `TELEGRAM_SAVER_PROFILE` (запускатель `telegram_saver.py` выставляет ее после выбора профиля; при прямом
# `uvicorn web.main:app` ее можно задать вручную, PowerShell: `$env:TELEGRAM_SAVER_PROFILE='work'`), иначе берется
# единственный существующий профиль. '' - профиль не выбран (см. `ensure_profile_selected`).
_existing_profiles = list_profiles()
PROFILE = read_profile(os.environ) or (_existing_profiles[0] if len(_existing_profiles) == 1 else '')


def ensure_profile_selected() -> None:
    """
    Raise an error if no profile is selected (the application must not create its data outside a profile)
    Выбрасывает ошибку, если профиль не выбран (приложение не должно создавать свои данные вне профиля)
    Raises:
        RuntimeError: If no profile is selected
    """
    if not PROFILE:
        raise RuntimeError('No profile selected: start the application with `python telegram_saver.py` or set '
                           f'{PROFILE_ENV_VAR} / Профиль не выбран: запустите `python telegram_saver.py` '
                           f'или задайте {PROFILE_ENV_VAR}')


# The address of the web server: the launcher listens on it and the request guard (`web/middleware.py`) accepts only
# requests addressed to it. The app is single-user and local, so it is never bound to a public interface.
# Адрес веб-сервера: на нем слушает запускатель, а защита запросов (`web/middleware.py`) принимает только запросы,
# адресованные ему. Приложение однопользовательское и локальное, поэтому к публичному интерфейсу оно не привязывается.
HOST = '127.0.0.1'
PORT = 5000


# The directory of the selected profile (a stub name if no profile is selected, so nothing is created outside
# `profiles/`)
# Каталог выбранного профиля (имя-заглушка, если профиль не выбран, чтобы ничего не создавалось вне `profiles/`)
_profile_dir = PROFILES_DIR / (PROFILE or '_not_selected')


@dataclass(frozen=True)
class ProjectDirs:
    """
    Directory paths of the selected profile; all paths are absolute (built from the project root)
    Пути к каталогам выбранного профиля; все пути абсолютные (строятся от корня проекта)

    Attributes:
        profile_dir (Path): Directory of the profile (`profiles/<PROFILE>/`)
        media_dir_name (str): Name of the media directory, also the URL prefix of the media files
                              (`/media_storage/...`);
                              the prefix does not depend on the profile, so the links in the database stay valid
        media_dir (Path): Directory for storing downloaded media files from Telegram
        export_dir (Path): Directory for exporting messages to HTML files
        cache_dir_name (str): Name of the cache directory, also the URL prefix of the cached files (`/cache/...`)
        cache_dir (Path): Directory of the cache (previews, chat avatars); maintenance does not check it
        telegram_settings_file (Path): Telegram API settings file (`.env` of the profile)
        session_file (Path): Telethon session file without the extension (Telethon adds `.session`)
        profile_info_file (Path): `profile.json` (ID and name of the Telegram account of the profile)
        data_base_dir (Path): Directory for storing the SQLite database file and its backups
        data_base_file (Path): SQLite database file
    """

    profile_dir = _profile_dir
    media_dir_name = MEDIA_DIR_NAME
    media_dir = _profile_dir / media_dir_name
    export_dir = _profile_dir / EXPORT_DIR_NAME
    cache_dir_name = CACHE_DIR_NAME
    cache_dir = _profile_dir / cache_dir_name
    telegram_settings_file = _profile_dir / '.env'
    session_file = _profile_dir / 'telegram'
    profile_info_file = _profile_dir / 'profile.json'
    data_base_dir = _profile_dir / DATABASE_DIR_NAME
    data_base_file = data_base_dir / 'telegram_archive.db'


@dataclass(frozen=True)
class GlobalConst:
    """
    Constant values of the project (limits, formats, labels, key names)
    Константы проекта (лимиты, форматы, подписи, имена ключей)
    """

    # Download of the message files by size (see `telegram_handler.download_level`): up to `auto_preview_size` the file
    # is downloaded to the cache when the details are opened; up to `button_download_size` - by the button, and
    # automatically when the message is saved; a bigger one - only by the button "Download anyway"
    # Скачивание файлов сообщений по размеру (см. `telegram_handler.download_level`): файл до `auto_preview_size`
    # скачивается в кэш при открытии деталей; до `button_download_size` - по кнопке и автоматически при сохранении
    # сообщения; больший - только по кнопке «Download anyway»
    auto_preview_size = 2 * 2 ** 20  # 2 MB (about 2 s at 1 MB/s) / около 2 с при 1 МБ/с
    button_download_size = 25 * 2 ** 20  # 25 MB (about 23 s at 1 MB/s) / около 23 с при 1 МБ/с
    # Map of the links for locations: 'openstreetmap' or 'google' (see `media_text.MAP_URLS`)
    # Карта для ссылок на геопозицию: 'openstreetmap' или 'google' (см. `media_text.MAP_URLS`)
    map_service = 'openstreetmap'
    # Maximum length of text to display in the web page
    # Максимальная длина текста для показа на веб-странице
    truncated_text_length = 175
    # Maximum length of dialog title to display in the web page
    # Максимальная длина названия диалога для показа на веб-странице
    truncated_title_length = 25
    # Default number of last days for the messages filter of the Telegram tab
    # Число последних дней по умолчанию для фильтра сообщений вкладки Telegram
    tg_last_days_by_default = 30
    # Default number of last days for the messages filter of the database tab
    # Число последних дней по умолчанию для фильтра сообщений вкладки БД
    db_last_days_by_default = 30
    # Format for displaying date and time for messages and details
    # Формат показа даты и времени сообщений и деталей
    message_datetime_format = '%d-%m-%Y %H:%M:%S'
    # Date and time format for file names
    # Формат даты и времени в именах файлов
    file_datetime_format = '%Y-%m-%d %H_%M_%S'
    # Label to indicate that a message has been saved to the database
    # Подпись, что сообщение сохранено в БД
    saved_to_db_label = '✔ Saved'
    # Label for the checkbox to save a message to the database
    # Подпись чек-бокса сохранения сообщения в БД
    save_to_db_label = 'Save'
    checked_in_db_label = ''  # '✔ Checked' # Not use now / Не используется сейчас
    check_in_db_label = ''  # 'Check' # Not use now / Не используется сейчас
    # Key name for message group ID in HTML templates
    # Имя ключа ID группы сообщений в HTML шаблонах
    mess_group_id = 'message_group_id'
    # Key name for message selection in Telegram for HTML templates
    # Имя ключа выбора сообщения в Telegram для HTML шаблонов
    select_in_telegram = 'select_in_telegram'
    # Key name for message selection in database for HTML templates
    # Имя ключа выбора сообщения в БД для HTML шаблонов
    select_in_database = 'select_in_database'
    # Separator for tags in the filter tags field
    # Разделитель тегов в поле фильтра по тегам
    tag_filter_separator = ';'
    # Name of the special "tag" of the messages without tags (not stored, no real tag has it)
    # Название особого «тега» сообщений без тегов (не хранится, у настоящих тегов его нет)
    no_tags_name = '(No tags)'
    # Value of its option in the list of all tags (the IDs of real tags start from 1)
    # Значение его пункта в списке всех тегов (ID настоящих тегов начинаются с 1)
    no_tags_id = 0
    # Title for the "Saved Messages" dialog
    # Название диалога «Избранное»
    me_dialog_title = 'Saved Messages (Favorites)'
    dialog_no_title = '<No Title>'  # Title for dialogs without a title / Название диалогов без названия
    # Maximum number of list items (e.g. file names) shown in the status bar report
    # Максимальное число элементов списка (например, имен файлов) в отчете строки статуса
    status_list_max_items = 20
    # Maximum number of missing files that maintenance downloads in one run
    # Максимальное число недостающих файлов, которые обслуживание докачивает за один запуск
    maintenance_max_downloads = 100
    # Number of the latest database backups that maintenance keeps (older ones are deleted)
    # Сколько последних копий БД хранит обслуживание (старые удаляются)
    db_backup_keep = 10
    # If the newest database backup is older, a copy is made at the start (0 = every start)
    # Если новейшая копия БД старше, при запуске делается новая (0 = при каждом запуске)
    db_backup_max_age_days = 14
    # Previews and videos in the cache older than this are deleted at the start
    # Превью и видео в кэше старше этого срока удаляются при запуске
    cache_max_age_days = 30
    # Number of chat avatars downloaded from Telegram at the same time
    # Сколько аватарок чатов скачивается из Telegram одновременно
    avatar_parallel_downloads = 5
    # Subdirectory of the cache with the chat avatars (the cleaning does not touch it)
    # Подкаталог кэша с аватарками чатов (очистка его не трогает)
    cache_avatars_dir = '_avatars'


class DialogTypes(Enum):
    """
    IDs and names of the dialog types in Telegram
    ID и названия типов диалогов в Telegram
    """

    CHANNEL = 1
    GROUP = 2
    USER = 3
    UNKNOWN = 4

    @staticmethod
    def get_type_name(is_channel: bool, is_group: bool, is_user: bool) -> str:
        """
        Return the type name for the given dialog flags
        Возвращает название типа для заданных признаков диалога

        Args:
            is_channel: True if the dialog is a channel
            is_group: True if the dialog is a group
            is_user: True if the dialog is a user
        Returns:
            The type name of the dialog (`UNKNOWN` if no flag is set)
        """
        if is_channel:
            return DialogTypes.CHANNEL.name
        if is_group:
            return DialogTypes.GROUP.name
        if is_user:
            return DialogTypes.USER.name
        return DialogTypes.UNKNOWN.name


class UnavailableReason(StrEnum):
    """
    Why a file of a saved message is not available (the values are stored in `files.unavailable_reason`)
    Почему файл сохраненного сообщения недоступен (значения хранятся в `files.unavailable_reason`)
    """

    TOO_LARGE = 'too_large'  # Over the download limit, not downloaded / Больше лимита, не загружен
    DELETED = 'deleted'  # Deleted in Telegram / Удален в Telegram
    MISSING_ON_DISK = 'missing_on_disk'  # Lost on the disk / Потерян на диске


class MessageFileTypes(Enum):
    """
    Names, types, extensions and signatures of message files
    Названия, типы, расширения и подписи файлов сообщений
    """

    PHOTO = (1, 'Image', '.jpg', 'pho')
    IMAGE = (2, 'Image', '.jpg', 'img')
    VIDEO = (3, 'Video', '.mp4', 'vid')
    THUMBNAIL = (4, 'Image', '.jpg', 'vth')
    AUDIO = (5, 'Audio', '.mp4', 'aud')
    WEBPAGE = (6, 'Image', '.jpg', 'wpg')
    CONTENT = (7, 'Content', '.html', 'ctx')
    UNKNOWN = (10, 'Unknown', '.unk', 'unk')

    def __init__(self, type_id: int, alt_text: str, default_ext: str, sign: str) -> None:
        """
        Set the attributes of a file type from the member value
        Задает атрибуты типа файла из значения члена перечисления

        Args:
            type_id: The ID of the file type
            alt_text: The alternative text for the file type
            default_ext: The default file extension for the file type
            sign: The short sign for the file type
        """
        self.type_id = type_id
        self.alt_text = alt_text
        self.default_ext = default_ext
        self.sign = sign

    @classmethod
    def get_file_type_by_type_id(cls, type_id: int) -> 'MessageFileTypes':
        """
        Return the member for the given file type ID
        Возвращает член перечисления для заданного ID типа файла

        Args:
            type_id: The ID of the file type
        Returns:
            The corresponding member (`UNKNOWN` if the ID is not found)
        """
        result = MessageFileTypes.UNKNOWN
        for item in cls:
            if item.type_id == type_id:
                result = item
        return result

    def __repr__(self) -> str:
        """
        Return a string representation of the member
        Возвращает строковое представление члена перечисления
        """
        return f'{self.__class__.__name__}.{self.name}'


@dataclass
class TableNames:
    """
    Names of the database tables
    Имена таблиц базы данных
    """

    dialogs = 'dialogs'
    dialog_types = 'dialog_types'
    message_groups = 'message_groups'
    files = 'files'
    file_types = 'file_types'
    tags = 'tags'
    message_group_tag_links = 'message_group_tag_links'


@dataclass
class FormCfg:
    """
    Configurations of form controls in the web interface that allow you to obtain the values of all forms using
    a single processing function
    Конфигурации элементов управления форм в веб-интерфейсе, которые позволяют получать значения всех форм с помощью
    одной функции обработки

    Attributes:
        tg_dialog_filter: Telegram dialog filter form configuration
        tg_message_filter: Telegram message filter form configuration
        db_message_filter: Database message filter form configuration
        db_detail_tags: Database tag control form configuration
        tg_checkbox_list: Configuration of checkboxes Telegram messages list
        db_checkbox_list: Configuration of checkboxes database messages list
    """

    # Telegram dialog filter form configuration / Конфигурация формы фильтра диалогов Telegram
    tg_dialog_filter = {'sorting_field': 'tg_sorting_field', 'sorting_order': 'tg_dial_sort_order',
                        'dialog_type': 'tg_dialog_type', 'dialog_title_query': 'tg_title_query',
                        'radio': ['sorting_field', 'sorting_order', 'dialog_type'],
                        'input': ['dialog_title_query']}
    # Telegram message filter form configuration / Конфигурация формы фильтра сообщений Telegram
    tg_message_filter = {'sorting_order': 'tg_mess_sort_order', 'date_from': 'tg_mess_date_from',
                         'date_to': 'tg_mess_date_to', 'message_query': 'tg_message_query',
                         'source_select': 'tg_source_select', 'source_filter': 'tg_source_filter',
                         'radio': ['sorting_order'],
                         'input': ['date_from', 'date_to', 'message_query'], 'select': ['source_select']}
    # Database message filter form configuration / Конфигурация формы фильтра сообщений базы данных
    db_message_filter = {'dialog_select': 'db_dialog_select', 'source_select': 'db_source_select',
                         'source_filter': 'db_source_filter',
                         'sorting_field': 'db_mess_sort_field',
                         'sorting_order': 'db_mess_sort_order',
                         'date_from': 'db_mess_date_from', 'date_to': 'db_mess_date_to',
                         'message_query': 'db_message_query', 'tag_query': 'db_tag_query',
                         'tag_mode': 'db_tag_mode',
                         'radio': ['sorting_field', 'sorting_order', 'tag_mode'],
                         'input': ['date_from', 'date_to', 'message_query', 'tag_query'],
                         'select': ['dialog_select', 'source_select']}
    # Database tag control form configuration / Конфигурация формы управления тегов базы данных
    db_detail_tags = {'edit_tag_name': 'db_edit_tag_name', 'old_tag_name': 'db_old_tag_name',
                      'curr_message_tags': 'db_current_message_tags', 'all_detail_tags': 'db_all_detail_tags',
                      'tag_sorting_field': 'db_tag_sorting_field',
                      # The tag buttons act on the messages checked in the list of the database tab
                      # Кнопки тегов действуют на сообщения, отмеченные в списке вкладки БД
                      'db_checkbox_list': 'db-message-checkbox',
                      'input': ['edit_tag_name', 'old_tag_name'],
                      'select': ['curr_message_tags', 'all_detail_tags'], 'radio': ['tag_sorting_field'],
                      'checkbox_list': ['db_checkbox_list']}
    # Configuration of checkboxes Telegram messages list / Конфигурация чекбоксов списка сообщений Telegram
    tg_checkbox_list = {'tg_checkbox_list': 'tg-message-checkbox',
                        'checkbox_list': ['tg_checkbox_list']}
    # Configuration of checkboxes database messages list / Конфигурация чекбоксов списка сообщений базы данных
    db_checkbox_list = {'db_checkbox_list': 'db-message-checkbox',
                        'checkbox_list': ['db_checkbox_list']}

    @staticmethod
    def get_form_cfg(form_cfg: dict) -> dict:
        """
        Return the configuration of controls of the given form for the form processing button
        Возвращает конфигурацию элементов управления заданной формы для кнопки обработки формы

        Args:
            form_cfg: The form configuration dictionary
        Returns:
            The button configuration dictionary
        """
        result: dict[str, list[Any]] = {'radio': [], 'input': [], 'select': [], 'checkbox': [],
                                        # Default structure, do not change key names
                                        # Структура по умолчанию, имена ключей не менять
                                        'checkbox_list': []}
        for key, value in result.items():
            if key == 'checkbox_list':
                for field_name in form_cfg.get(key) or []:
                    value.append({
                        'selector': f'input.{form_cfg[field_name]}',
                        'name': form_cfg[field_name]
                    })
            else:
                for field_name in form_cfg.get(key) or []:
                    value.append({'id': form_cfg[field_name], 'name': form_cfg[field_name]})
        return result


@dataclass
class TagsSorting:
    """
    Tag sorting options
    Варианты сортировки тегов
    """

    NAME_ASC = {'field': 'name', 'order': 'asc'}
    NAME_DESC = {'field': 'name', 'order': 'desc'}
    USAGE_COUNT_ASC = {'field': 'usage_count', 'order': 'asc'}
    USAGE_COUNT_DESC = {'field': 'usage_count', 'order': 'desc'}
    CREATED_AT_ASC = {'field': 'created_at', 'order': 'asc'}
    CREATED_AT_DESC = {'field': 'created_at', 'order': 'desc'}


if __name__ == '__main__':
    pass
