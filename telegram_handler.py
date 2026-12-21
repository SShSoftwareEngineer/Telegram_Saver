"""
Work with Telegram (Telethon): dialogs, messages, files, filters. The asyncio event loop of the Telegram client runs in
a background daemon thread owned by `TelegramHandler` (see `TelegramHandler._run` and `TelegramHandler.close`)
Работа с Telegram (Telethon): диалоги, сообщения, файлы, фильтры. Цикл событий asyncio клиента Telegram работает в
фоновом потоке-демоне, которым владеет `TelegramHandler` (см. `TelegramHandler._run` и `TelegramHandler.close`)
"""

import logging
import shutil
from asyncio import Semaphore, gather, new_event_loop, run_coroutine_threadsafe
from mimetypes import guess_extension
from sys import maxsize
from threading import Event, Lock, Thread, current_thread
from textwrap import shorten
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine, cast
from datetime import datetime, timezone
from pathlib import Path
from telethon.errors import RPCError
from telethon.tl.custom import Dialog, Message
from telethon.tl.functions.messages import GetDialogFiltersRequest
from telethon.tl.types import MessageMediaPhoto, MessageMediaDocument, PhotoSize, PhotoCachedSize, PhotoStrippedSize, \
    PhotoSizeProgressive, MessageMediaWebPage, Document, Photo, DialogFilter, DialogFilterChatlist, \
    InputPeerSelf
from telethon import TelegramClient
from telethon.utils import get_display_name, get_peer_id
from dotenv import dotenv_values
from config import ProjectDirs, GlobalConst, MessageFileTypes, DialogTypes, ensure_profile_selected
from profiles import read_api_id, read_profile_info, read_setting, write_profile_info
from utils import (ChatSource, parse_date_string, clean_file_path, format_file_size, format_files_report,
                   local_day_start, remove_empty_dirs, status_messages, to_local)
from message_renderer import render_message_html
from media_text import describe_media

logger = logging.getLogger(__name__)

# How a message file is downloaded, by its size (the limits are in `GlobalConst`) / Как загружается файл сообщения
DOWNLOAD_AUTO = 'auto'  # to the cache when the details are opened; at saving too / в кэш при открытии деталей
DOWNLOAD_BUTTON = 'button'  # by the button; at saving automatically / по кнопке; при сохранении само
# only by the button "Download anyway"; at saving only if it is in the cache already
# только по кнопке «Download anyway»; при сохранении - только если файл уже в кэше
DOWNLOAD_CONFIRM = 'confirm'
DOWNLOAD_NONE = 'none'  # the size is unknown: not downloaded / размер неизвестен: не загружается
# Pictures are small and are the preview itself: they are downloaded automatically up to the size of the button
# Картинки небольшие и сами являются превью: загружаются автоматически до размера кнопки
PICTURE_TYPES = (MessageFileTypes.PHOTO, MessageFileTypes.IMAGE, MessageFileTypes.THUMBNAIL, MessageFileTypes.WEBPAGE)
# The kinds of chats the rules of the Telegram folders tell apart / Виды чатов, которые различают правила папок Telegram
FOLDER_KIND_CONTACT = 'contact'
FOLDER_KIND_NON_CONTACT = 'non_contact'
FOLDER_KIND_BOT = 'bot'
FOLDER_KIND_GROUP = 'group'
FOLDER_KIND_BROADCAST = 'broadcast'


def make_progress_reporter(operation: str) -> Callable[[int, int], None]:
    """
    Callback for `download_media`: writes the percent to the status bar, every 5 percent
    Колбэк для `download_media`: пишет процент в строку статуса, каждые 5%

    Args:
        operation: the operation text of the status bar
    """
    last_percent = -1

    def show_progress(current: int, total: int) -> None:
        """
        Write the percent to the status bar when it passes the next 5 percent
        Пишет процент в строку статуса, когда он проходит очередные 5%

        Args:
            current: Bytes received
            total: Bytes in all (0 if unknown)
        """
        nonlocal last_percent
        percent = current * 100 // total if total else 0
        if percent // 5 != last_percent // 5:
            last_percent = percent
            status_messages.mess_update(operation, '', progress=f'{percent}%')

    return show_progress


class ProfileAccountError(RuntimeError):
    """
    The logged-in Telegram account is not the one the profile belongs to (the launcher reports it as a message)
    Вошедший аккаунт Telegram не тот, которому принадлежит профиль (запускатель сообщает об этом сообщением)
    """


@dataclass
class TgDialog:
    """
    A class to represent a Telegram dialog
    Класс диалога (чата) Telegram
    Attributes:
        dialog_id (int): dialog ID
        title (str): title (name) of dialog
        unread_count (int): number of unread messages
        last_message_date (datetime | None): date and time of last message
        type (DialogTypes): dialog type
        photo_id (int | None): ID of the current photo (avatar) of the chat, None if it has no photo
        entity (Any): Telethon entity of the chat (to download the avatar)
        folder_kind (str): the kind of the chat for the rules of the folders (`FOLDER_KIND_*`)
        is_deleted (bool): the chat is with a deleted account (Telegram gives no name: the title is `<No Title>`)
        archived (bool): the chat is in the archive
        muted (bool): the notifications of the chat are turned off
        has_unread (bool): the chat has unread messages (or is marked as unread)
        folder_ids (set[int]): IDs of the Telegram folders the chat belongs to (set by `TelegramHandler.load_dialogs`)
    """

    dialog_id: int
    title: str
    unread_count: int = 0
    last_message_date: datetime | None = None
    type: DialogTypes = DialogTypes.UNKNOWN

    def __init__(self, dialog: Dialog) -> None:
        """
        Initializes the dialog object with the specified parameters.
        Инициализирует объект диалога с заданными параметрами.
        """
        self.dialog_id = dialog.id
        if dialog.title:
            self.title = dialog.title
        elif dialog.name:
            self.title = dialog.name
        else:
            self.title = GlobalConst.dialog_no_title
        self.unread_count = dialog.unread_count if dialog.unread_count else 0
        # UTC as Telegram gives it / UTC, как отдает Telegram
        # Telethon types the date as `datetime | None`, and the IDE compares the same type with itself: a false warning
        # Telethon описывает дату как `datetime | None`, а IDE сравнивает один и тот же тип с самим собой: ложное
        # предупреждение
        # noinspection PyTypeChecker
        self.last_message_date = dialog.date if dialog.date else None
        self.type = TgDialog.set_type(dialog.is_channel, dialog.is_group, dialog.is_user)
        self.dialog_dir = clean_file_path(f'{self.title}_{self.dialog_id}')
        # The photo ID comes with the dialog list, so it is known without a request to Telegram
        # ID фото приходит вместе со списком диалогов, поэтому известен без запроса к Telegram
        self.entity = getattr(dialog, 'entity', None)
        photo_id = getattr(getattr(self.entity, 'photo', None), 'photo_id', None)
        self.photo_id = photo_id if isinstance(photo_id, int) else None
        # What the rules of the Telegram folders look at (`is True`: the flags of Telethon are `bool | None`)
        # На что смотрят правила папок Telegram (`is True`: флаги Telethon - `bool | None`)
        self.folder_kind = self.set_folder_kind(
            is_user=getattr(dialog, 'is_user', None) is True, is_group=getattr(dialog, 'is_group', None) is True,
            is_channel=getattr(dialog, 'is_channel', None) is True,
            is_bot=getattr(self.entity, 'bot', None) is True, is_contact=getattr(self.entity, 'contact', None) is True)
        self.is_deleted = getattr(self.entity, 'deleted', None) is True
        self.archived = getattr(dialog, 'archived', None) is True
        raw_dialog = getattr(dialog, 'dialog', None)
        self.muted = self.is_muted(getattr(getattr(raw_dialog, 'notify_settings', None), 'mute_until', None))
        self.has_unread = self.unread_count > 0 or getattr(raw_dialog, 'unread_mark', None) is True
        self.folder_ids: set[int] = set()

    @staticmethod
    def set_folder_kind(*, is_user: bool, is_group: bool, is_channel: bool, is_bot: bool, is_contact: bool) -> str:
        """
        The kind of the chat as the rules of the folders see it: a bot, a contact, a non-contact, a group (a supergroup
        is a group here, unlike `set_type`) or a channel
        Вид чата, каким его видят правила папок: бот, контакт, не контакт, группа (супергруппа здесь группа, в отличие от
        `set_type`) или канал

        Args:
            is_user: the chat is a user (a bot is a user too)
            is_group: the chat is a group or a supergroup
            is_channel: the chat is a channel or a supergroup
            is_bot: the user is a bot
            is_contact: the user is in the contacts
        Returns:
            One of `FOLDER_KIND_*`, '' if the kind is unknown
        """
        if is_bot:
            return FOLDER_KIND_BOT
        if is_user:
            return FOLDER_KIND_CONTACT if is_contact else FOLDER_KIND_NON_CONTACT
        if is_group:
            return FOLDER_KIND_GROUP
        if is_channel:
            return FOLDER_KIND_BROADCAST
        return ''

    @staticmethod
    def is_muted(mute_until: Any) -> bool:
        """
        Whether the notifications are off now: `mute_until` is a date (Telethon) or a Unix time in the future
        Отключены ли уведомления сейчас: `mute_until` - дата (Telethon) или Unix-время в будущем

        Args:
            mute_until: `mute_until` of the notification settings of the chat
        """
        if isinstance(mute_until, datetime):
            if mute_until.tzinfo is None:
                mute_until = mute_until.replace(tzinfo=timezone.utc)
            return mute_until > datetime.now(timezone.utc)
        if isinstance(mute_until, int) and not isinstance(mute_until, bool):
            return mute_until > datetime.now(timezone.utc).timestamp()
        return False

    @staticmethod
    def set_type(is_channel: bool, is_group: bool, is_user: bool) -> DialogTypes:
        """
        Returns the name of the dialog type depending on the Telegram dialog type.
        Возвращает имя типа диалога в зависимости от типа диалога Telegram
        """
        if is_channel:
            return DialogTypes.CHANNEL
        if is_group:
            return DialogTypes.GROUP
        if is_user:
            return DialogTypes.USER
        return DialogTypes.UNKNOWN

    def get_self_dir(self) -> str:
        """
        Returns the name of the dialog directory
        Возвращает имя директории диалога
        """
        return clean_file_path(f'{self.title}_{self.dialog_id}') or f'{self.title}_{self.dialog_id}'


@dataclass
class TgFolder:
    """
    A Telegram folder (chat filter) of the account: its name and the rules of what it contains. The server sends the
    rules, not the list of chats: a chat is in the folder if `contains` says so.
    Папка (фильтр чатов) Telegram аккаунта: название и правила содержимого. Сервер присылает правила, а не список
    чатов: чат входит в папку, если так говорит `contains`.
    Attributes:
        folder_id (int): ID of the folder
        title (str): title of the folder
        include_ids (set[int]): chats added by hand, including the pinned ones (always in the folder)
        exclude_ids (set[int]): chats excluded by hand (not in the folder unless added by hand)
        kinds (frozenset[str]): the kinds of chats the folder takes by the rules (`FOLDER_KIND_*`)
        exclude_muted (bool): the rules skip the chats with the notifications off
        exclude_read (bool): the rules skip the chats without unread messages
        exclude_archived (bool): the rules skip the archived chats
    """

    folder_id: int
    title: str
    include_ids: set[int] = field(default_factory=set)
    exclude_ids: set[int] = field(default_factory=set)
    kinds: frozenset[str] = frozenset()
    exclude_muted: bool = False
    exclude_read: bool = False
    exclude_archived: bool = False

    def contains(self, tg_dialog: TgDialog) -> bool:
        """
        Whether the chat is in the folder: added by hand - yes; excluded by hand - no; otherwise by the kind of the
        chat and the exclusions of the rules (muted, read, archived). A shared folder has no rules, only the chats.
        Входит ли чат в папку: добавлен вручную - да; исключен вручную - нет; иначе по виду чата и исключениям
        правил (без уведомлений, прочитанные, архивные). У общей папки правил нет, только чаты.

        Args:
            tg_dialog: the chat to check
        """
        if tg_dialog.dialog_id in self.include_ids:
            return True
        if tg_dialog.dialog_id in self.exclude_ids:
            return False
        if tg_dialog.folder_kind not in self.kinds:
            return False
        if self.exclude_muted and tg_dialog.muted:
            return False
        if self.exclude_read and not tg_dialog.has_unread:
            return False
        return not (self.exclude_archived and tg_dialog.archived)

    @classmethod
    def from_telethon(cls, raw_folder: DialogFilter | DialogFilterChatlist, me_id: int) -> 'TgFolder':
        """
        Builds the folder from the Telethon object (`DialogFilter` with rules or `DialogFilterChatlist`, a shared
        folder with the chats only)
        Строит папку по объекту Telethon (`DialogFilter` с правилами или `DialogFilterChatlist` - общая папка только
        с чатами)

        Args:
            raw_folder: the folder as Telethon returns it
            me_id: ID of the account (the folder can name the chat with yourself as `InputPeerSelf`)
        """
        def peer_ids(peers: list[Any]) -> set[int]:
            """
            Chat IDs of the peers of the folder; a peer without an ID is skipped
            ID чатов из списка участников папки; участник без ID пропускается
            """
            result: set[int] = set()
            for peer in peers:
                if isinstance(peer, InputPeerSelf):
                    result.add(me_id)
                    continue
                try:
                    result.add(get_peer_id(peer))
                except (TypeError, ValueError):
                    continue
            return result

        title = getattr(raw_folder.title, 'text', raw_folder.title)
        kind_flags = {FOLDER_KIND_CONTACT: 'contacts', FOLDER_KIND_NON_CONTACT: 'non_contacts',
                      FOLDER_KIND_GROUP: 'groups', FOLDER_KIND_BROADCAST: 'broadcasts', FOLDER_KIND_BOT: 'bots'}
        return cls(
            folder_id=raw_folder.id, title=str(title) or f'Folder {raw_folder.id}',
            include_ids=peer_ids(list(raw_folder.include_peers) + list(raw_folder.pinned_peers)),
            exclude_ids=peer_ids(list(getattr(raw_folder, 'exclude_peers', []))),
            kinds=frozenset(kind for kind, flag in kind_flags.items() if getattr(raw_folder, flag, None) is True),
            exclude_muted=getattr(raw_folder, 'exclude_muted', None) is True,
            exclude_read=getattr(raw_folder, 'exclude_read', None) is True,
            exclude_archived=getattr(raw_folder, 'exclude_archived', None) is True)


@dataclass
class TgDialogSortFilter:
    """
    A class to represent sorting and filtering options of Telegram dialogs.
    Класс, представляющий текущие параметры фильтра и сортировки диалогов Telegram
    """

    _sorting_field: Callable[[Any], Any] | None = None
    _sort_order: bool = False
    _dialog_type: DialogTypes | None = None
    _title_query: str | None = None
    _folder_id: int | None = None
    _no_folder: bool = False

    @staticmethod
    def _sort_by_title(x: TgDialog) -> str:
        """
        Sort by dialog name function
        Функция сортировки по названию диалога
        """
        return x.title

    @staticmethod
    def _sort_by_last_message_date(x: TgDialog) -> datetime | None:
        """
        Sort by date of last update
        Функция сортировки по дате последнего обновления
        """
        return x.last_message_date

    def sort_field(self, value: str) -> None:
        """
        Sets the sorting field
        Устанавливает поле для сортировки

        Args:
            value: form data
        """
        self._sorting_field = self._sort_by_title if value == '0' else self._sort_by_last_message_date

    def sort_order(self, value: str) -> None:
        """
        Sets the sorting order
        Устанавливает порядок сортировки

        Args:
            value: form data
        """
        self._sort_order = value != '0'

    def dialog_type(self, value: str) -> None:
        """
        Sets a filter by dialog type
        Устанавливает фильтр по типу диалогов

        Args:
            value: form data
        """
        match value:
            case '0':
                self._dialog_type = None
            case '1':
                self._dialog_type = DialogTypes.CHANNEL
            case '2':
                self._dialog_type = DialogTypes.GROUP
            case '3':
                self._dialog_type = DialogTypes.USER
            case _:
                self._dialog_type = DialogTypes.UNKNOWN

    def title_query(self, value: str) -> None:
        """
        Sets a filter by dialog name
        Устанавливает фильтр по названию диалогов

        Args:
            value: form data
        """
        self._title_query = value if value else None

    def folder(self, value: str | None) -> None:
        """
        Sets a filter by Telegram folder: '' is all chats, `GlobalConst.tg_folder_none` is the chats that are in no
        folder, otherwise the ID of the folder (an unknown value means all chats)
        Устанавливает фильтр по папке Telegram: '' - все чаты, `GlobalConst.tg_folder_none` - чаты вне папок, иначе
        ID папки (непонятное значение - все чаты)

        Args:
            value: form data
        """
        self._folder_id = None
        self._no_folder = value == GlobalConst.tg_folder_none
        if value and not self._no_folder and value.isdigit():
            self._folder_id = int(value)

    @property
    def folder_value(self) -> str:
        """
        The folder filter as the value of the folder list of the form ('' - all chats)
        Фильтр по папке в виде значения списка папок формы ('' - все чаты)
        """
        if self._no_folder:
            return GlobalConst.tg_folder_none
        return '' if self._folder_id is None else str(self._folder_id)

    def forget_missing_folder(self, folder_ids: set[int]) -> None:
        """
        Drops the filter by a folder that no longer exists (deleted in Telegram)
        Сбрасывает фильтр по папке, которой больше нет (удалена в Telegram)

        Args:
            folder_ids: IDs of the folders of the account
        """
        if self._folder_id is not None and self._folder_id not in folder_ids:
            self._folder_id = None

    def check_filters(self, tg_dialog: TgDialog) -> bool:
        """
        Checking filters by substring in the name, by type and by folder for a specific dialog
        Проверка фильтров по подстроке в названии и по типу для конкретного диалога

        Args:
            tg_dialog: verification dialog
        Returns:
            filter condition match
        """
        title_query = True
        if self._title_query:
            title_query = self._title_query.lower() in str(tg_dialog.title).lower()
        dialog_type = True
        if self._dialog_type:
            dialog_type = tg_dialog.type == self._dialog_type
        in_folder = True
        if self._no_folder:
            in_folder = not tg_dialog.folder_ids
        elif self._folder_id is not None:
            in_folder = self._folder_id in tg_dialog.folder_ids
        return all([title_query, dialog_type, in_folder])

    def sort_dialog_list(self, dialog_list: list[TgDialog]) -> list[TgDialog]:
        """
        Sorting a list of dialogs by a specified field in a specified order
        Сортировка списка диалогов по заданному полю в заданном порядке

        Args:
            dialog_list: list of dialogs for sorting
        Returns:
            sorted dialogue list
        """
        if self._sorting_field is None:
            self._sorting_field = self._sort_by_title
        result = sorted(dialog_list, key=self._sorting_field, reverse=self._sort_order)
        return result


@dataclass
class TgFile:  # pylint: disable=too-many-instance-attributes
    """
    A class to represent a Telegram message file.
    Класс, представляющий файл сообщения Telegram.
    Attributes:
        dialog_id (int): dialog ID
        message_grouped_id (str): message group ID
        message (Message): Telegram message object
        message_id (int): message ID
        description (str): description of the reference message (plain text)
        file_name (str): file name
        file_path (str): full file path
        alt_text (str): alternate text for media file
        size (int): size of file
        file_type (MessageFileTypes): file type
        description_html (str): safe HTML of the description (escaped text, a link with a checked address)
    """

    dialog_id: int
    message_grouped_id: str
    message: Message
    message_id: int
    description: str
    file_name: str
    file_path: str
    alt_text: str
    size: int
    file_type: MessageFileTypes = MessageFileTypes.UNKNOWN
    description_html: str = ''

    @property
    def type_label(self) -> str:
        """
        The name of the file type for the buttons: `video`, `audio`, ...; for a file of an unknown type the extension
        (`PDF`, `ZIP`) if it is known, else `file`
        Название типа файла для кнопок: `video`, `audio`, ...; для файла неизвестного типа расширение (`PDF`, `ZIP`),
        если оно известно, иначе `file`
        """
        if self.file_type != MessageFileTypes.UNKNOWN:
            return self.alt_text.lower()
        extension = Path(self.file_name).suffix.lstrip('.')
        return extension.upper() if extension and f'.{extension}' != MessageFileTypes.UNKNOWN.default_ext else 'file'

    @property
    def download_level(self) -> str:
        """
        How the file is downloaded, by its size: `DOWNLOAD_AUTO`, `DOWNLOAD_BUTTON`, `DOWNLOAD_CONFIRM` or
        `DOWNLOAD_NONE` (the size is unknown). The limits are `GlobalConst.auto_preview_size` and
        `GlobalConst.button_download_size`; a picture is automatic up to the second one.
        Как загружается файл, по его размеру. Пределы - `GlobalConst.auto_preview_size` и
        `GlobalConst.button_download_size`; картинка автоматическая до второго.
        """
        if self.size <= 0:
            return DOWNLOAD_NONE
        if self.size <= GlobalConst.auto_preview_size or (
                self.file_type in PICTURE_TYPES and self.size <= GlobalConst.button_download_size):
            return DOWNLOAD_AUTO
        return DOWNLOAD_BUTTON if self.size <= GlobalConst.button_download_size else DOWNLOAD_CONFIRM

    def is_exists(self) -> bool:
        """
        Checks whether a file exists in the file system
        Проверяет, существует ли файл в файловой системе
        """
        return (Path(ProjectDirs.media_dir) / self.file_path).exists() if self.file_path else False

    @property
    def preview_path(self) -> str:
        """
        The path of the preview of the file relative to the cache directory (`previews/<the path in the media
        directory>`): saving a message moves the file from the cache to the media directory under the same path
        Путь превью файла относительно директории кэша (`previews/<путь в директории медиа>`): при сохранении сообщения
        файл переносится из кэша в директорию медиа по тому же пути
        """
        return f'previews/{self.file_path}' if self.file_path else ''

    def is_cached(self) -> bool:
        """
        Checks whether the preview of the file exists in the cache
        Проверяет, существует ли превью файла в кэше
        """
        return (Path(ProjectDirs.cache_dir) / self.preview_path).exists() if self.file_path else False

    @staticmethod
    def get_self_file_name(date: datetime, file_type: MessageFileTypes, message_grouped_id: str,
                           message_id: int, file_ext: str) -> str:
        """
        Return template of file name
        Возвращает шаблонное имя файла

        Args:
            date: date and time of file message
            file_type: file type
            message_grouped_id: file message group ID
            message_id: file message ID
            file_ext: file extension
        Returns:
            file name
        """
        file_name = (f'{to_local(date).strftime('%H-%M-%S')}_'
                     f'{file_type.sign}_{message_grouped_id}_{message_id}{file_ext}')
        return clean_file_path(file_name) or file_name


def get_message_source(message: Message) -> tuple[int | None, str]:
    """
    Finds the chat a message of "Saved Messages" was forwarded from. The chain: `fwd_from.saved_from_peer` (the chat
    the message was forwarded to "Saved Messages" from), else `fwd_from.from_id` (the original author), else
    `fwd_from.from_name` (the author hides the account: only a name). `sender_id` does not fit: in "Saved Messages" it
    is always the user.
    Определяет чат, из которого переслано сообщение «Избранного». Цепочка: `fwd_from.saved_from_peer` (чат, откуда
    сообщение переслано в «Избранное»), иначе `fwd_from.from_id` (исходный автор), иначе `fwd_from.from_name` (автор
    скрыл аккаунт: только имя). `sender_id` не подходит: в «Избранном» это всегда сам пользователь.

    Args:
        message: Telegram message
    Returns:
        the marked chat ID (the same as `dialog_id`) and the title, which is empty if there is
            an ID (the handler finds it); (None, name) for a hidden author; (None, '') if the message is not forwarded
    """
    fwd_from = getattr(message, 'fwd_from', None)
    if fwd_from is None:
        return None, ''
    for peer in (getattr(fwd_from, 'saved_from_peer', None), getattr(fwd_from, 'from_id', None)):
        if peer is not None:
            try:
                return get_peer_id(peer), ''
            except TypeError:  # Not a peer Telethon knows / Не тот peer, который знает Telethon
                continue
    return None, (getattr(fwd_from, 'from_name', None) or '').strip()


@dataclass
class TgMessageGroup:  # pylint: disable=too-many-instance-attributes
    """
    A class representing a group of Telegram messages with a single grouped_id
    Класс представляющий группу сообщений Telegram с одним grouped_id
    Attributes:
        grouped_id (str): common grouped ID for a group of messages
        dialog_id (int): group message dialogue ID
        ids (list[int]): ID of messages contained in the message group
        files (list[TgFile]): message files contained in a message group
        date (datetime | None): date of message group
        html (str): safe HTML of the message group text (built by `render_message_html`, output with `|safe`)
        plain_text (str): text of the message group without formatting (for search and truncation)
        truncated_text (str): truncated plain text of message group
        sender_id (int | None): message sender ID (the number `message.sender_id`, not the raw `Peer` object)
        source_chat_id (int | None): the chat the message was forwarded from (only in "Saved Messages", see
            `get_message_source`), None if unknown or hidden
        source_chat_title (str): its title (set by `TelegramHandler`), or the name of the author if there is no ID
        files_report (str | None): summary of message group files
        saved_to_db (bool): database saving status
    """

    grouped_id: str
    dialog_id: int
    ids: list[int]
    files: list[TgFile]
    date: datetime | None = None
    html: str = ''
    plain_text: str = ''
    truncated_text: str = ''
    sender_id: int | None = None
    source_chat_id: int | None = None
    source_chat_title: str = ''
    files_report: str | None = ''
    saved_to_db: bool = False

    def __init__(self, grouped_id: str, dialog_id: int) -> None:
        """
        Initializes a message group
        Инициализирует групу сообщений

        Args:
            grouped_id: common grouped ID for a group of messages
            dialog_id: group message dialogue ID
        """
        self.grouped_id = grouped_id
        self.dialog_id = dialog_id
        self.ids = []
        self.files = []

    @property
    def source(self) -> ChatSource | None:
        """
        The chat the message was forwarded from, None if there is none
        Чат, из которого переслано сообщение, None если его нет
        """
        if self.source_chat_id is None and not self.source_chat_title:
            return None
        return ChatSource(self.source_chat_id, self.source_chat_title)

    def add_message(self, message: Message, with_source: bool = False) -> None:
        """
        Adds a message to a message group
        Добавляет сообщение в группу сообщений

        Args:
            message: added message
            with_source: take the source of the forwarding (for "Saved Messages"); the first message of the
                group that has it gives the source of the group
        """
        if with_source and self.source is None:
            self.source_chat_id, self.source_chat_title = get_message_source(message)
        # `sender_id` is a number (the marked ID); `message.from_id` is a raw `Peer` object that the database and the
        # templates cannot use. It can be None, e.g. for own outgoing messages in a private chat.
        # `sender_id` - число (маркированный ID); `message.from_id` - сырой объект `Peer`, который не подходит для БД и
        # шаблонов. Может быть None, например у собственных исходящих сообщений в личном чате.
        self.sender_id = message.sender_id if self.sender_id is None else self.sender_id
        # The date stays in UTC as Telegram gives it; the local time is only for display and file names (`to_local`)
        # Дата остается в UTC, как ее отдает Telegram; локальное время - только для показа и имен файлов (`to_local`)
        message_date = message.date
        if message_date is not None:
            self.date = message_date if self.date is None else min(self.date, message_date)
        self.ids.append(message.id)
        # `raw_text` has no formatting marks; the formatting is in `entities` and goes to `render_message_html`
        # `raw_text` без знаков форматирования; форматирование лежит в `entities` и обрабатывается `render_message_html`
        if message.raw_text:
            self._append_text(message.raw_text, render_message_html(message.raw_text, message.entities))
        # The text of the media without a file (poll, location, contact, a web page without a picture); the text of
        # the media with a file goes with the file (`add_message_file`)
        # Текст медиа без файла (опрос, геопозиция, контакт, веб-страница без картинки); текст медиа с файлом
        # добавляется вместе с файлом (`add_message_file`)
        media_text = None if getattr(message, 'file', None) else describe_media(getattr(message, 'media', None))
        if media_text:
            self._append_text(*media_text)

    def _append_text(self, plain_text: str, html: str) -> None:
        """
        Appends a text part to the message group: the plain text and its HTML, separated by an empty line
        Добавляет часть текста в группу сообщений: обычный текст и его HTML, через пустую строку

        Args:
            plain_text: plain text of the part
            html: safe HTML of the part
        """
        self.plain_text = '\n\n'.join([self.plain_text, plain_text]).strip() if self.plain_text else plain_text.strip()
        self.html = '<br><br>'.join([self.html, html]) if self.html else html

    def add_message_file(self, message_file: TgFile | None = None) -> None:
        """
        Adds the message file to the message group, if it exists
        Добавляет файл сообщения в группу сообщений, если он есть

        Args:
            message_file: added file
        """
        if message_file:
            self.files.append(message_file)
            if message_file.description:
                self._append_text(message_file.description, message_file.description_html)

    def set_files_report(self) -> None:
        """
        Forming a summary string based on the files available in the group messages and their types
        Формирование строки резюме по имеющимся в группе сообщений файлам и их типам
        """
        self.files_report = format_files_report(file.file_type.type_id for file in self.files)

    def set_truncated_text(self) -> None:
        """
        Trimming the length of a message for display in the web interface of the message list
        The plain text is cut, not the HTML, so a tag can never be cut in half
        Обрезание длины текста сообщения для отображения в веб-интерфейсе списка сообщений
        Обрезается обычный текст, а не HTML, поэтому тег не может быть разрезан пополам
        """
        if self.plain_text:
            self.truncated_text = shorten(self.plain_text, width=GlobalConst.truncated_text_length, placeholder='...')

    def get_self_dir(self) -> str:
        """
        Returns the path to the message group directory
        Возвращает путь к директории группы сообщений
        """
        assert self.date is not None, 'The message group must contain the date'
        date_str = to_local(self.date).strftime('%Y-%m-%d')
        return clean_file_path(date_str) or date_str


@dataclass
class TgMessageSortFilter:
    """
    A class to represent sorting and filtering of Telegram message groups
    Класс представляющий параметры сортировки и фильтрации группы сообщений
    """

    # A new filter is neutral (no period); the handler sets the defaults with `set_default_filters()`, like the
    # database handler does. The filter dates are aware (local time of the system): Telethon takes a naive datetime
    # for UTC.
    # Новый фильтр нейтральный (без периода); умолчания задает обработчик через `set_default_filters()`, как и
    # обработчик БД. Даты фильтра aware (локальное время системы): наивную дату Telethon считает UTC.
    _sort_order: bool = True
    _date_from: datetime | None = None
    _date_to: datetime | None = None
    _message_query: str | None = None
    _selected_source_list: list[str] | None = None

    def set_default_filters(self) -> None:
        """
        Sets the default filters of the tab: the last `tg_last_days_by_default` days (from the start of the local day),
        newest first (as the radio buttons of the filter form are set), no text filter, no filter by the source chat.
        Устанавливает фильтры вкладки по умолчанию: последние `tg_last_days_by_default` дней (с начала локального дня),
        сначала новые (как выставлены радиокнопки формы фильтра), фильтров по тексту и по чату-источнику нет.
        """
        self._sort_order = True
        self._date_from = local_day_start(GlobalConst.tg_last_days_by_default)
        self._date_to = None
        self._message_query = None
        self._selected_source_list = None

    @property
    def selected_source_list(self) -> list[str] | None:
        """
        Returns the keys (`ChatSource.key`) of the source chats selected for filtering the messages of "Saved Messages"
        Возвращает ключи (`ChatSource.key`) чатов-источников, выбранных для фильтрации сообщений «Избранного»
        """
        return self._selected_source_list

    @selected_source_list.setter
    def selected_source_list(self, value: list[str] | None) -> None:
        """
        Sets the keys of the selected source chats (an empty list or None: no filter)
        Задает ключи выбранных чатов-источников (пустой список или None: фильтра нет)

        Args:
            value: keys of the selected sources
        """
        self._selected_source_list = list(value) if value else None

    @property
    def sort_order(self) -> bool:
        """
        Returns the sort order of messages by date
        Возвращает порядок сортировки сообщений по дате
        """
        return self._sort_order

    @sort_order.setter
    def sort_order(self, value: str) -> None:
        """
        Sets the sorting order of messages by date
        Устанавливает порядок сортировки сообщений по дате

        Args:
            value: form data
        """
        self._sort_order = value == '0'

    @property
    def date_from(self) -> datetime | None:
        """
        Returns the date from which to receive messages
        Возвращает дату, с которой получать сообщения
        """
        return self._date_from

    @date_from.setter
    def date_from(self, value: str) -> None:
        """
        Sets the date from which to receive messages
        Устанавливает дату, с которой получать сообщения

        Args:
            value: form data
        """
        self._date_from = parse_date_string(value)

    @property
    def date_to(self) -> datetime | None:
        """
        Returns the date until which messages should be received
        Возвращает дату, до которой получать сообщения
        """
        return self._date_to

    @date_to.setter
    def date_to(self, value: str) -> None:
        """
        Sets the date until which messages should be received
        Устанавливает дату, до которой получать сообщения

        Args:
            value: form data
        """
        self._date_to = parse_date_string(value, end_of_day=True)  # the last day is included / последний день включен

    @property
    def message_query(self) -> str | None:
        """
        Returns a filter by message text
        Возвращает фильтр по тексту сообщений
        """
        return self._message_query

    @message_query.setter
    def message_query(self, value: str) -> None:
        """
        Sets a filter by message text
        Устанавливает фильтр по тексту сообщений

        Args:
            value: form data
        """
        self._message_query = value if value else None

    def sort_message_group_list(self, message_group_list: list[TgMessageGroup]) -> list[TgMessageGroup]:
        """
        Sorting the list of message groups by date
        Сортировка списка групп сообщений по дате

        Args:
            message_group_list: the message groups to sort
        Returns:
            sorted list of message groups
        """
        # A group without a date goes first/last; the key must be aware like the dates (aware and naive do not compare)
        # Группа без даты идет первой/последней; ключ должен быть aware, как даты (aware и naive не сравниваются)
        return sorted(message_group_list, key=lambda group: group.date or datetime.min.replace(tzinfo=timezone.utc),
                      reverse=self.sort_order)


@dataclass
class TgCurrentState:
    """
    Current state of the Telegram client
    Текущее состояние клиента Telegram
    Attributes:
        dialog_list (list[TgDialog]): current dialog list
        selected_dialog_id (int | None): selected dialog ID
        message_group_list (list[TgMessageGroup]): current message group list
        message_details (dict[str, Any] | None): selected message details
        source_chat_list (list[ChatSource]): the chats the messages of the open "Saved Messages" were forwarded from
            (the options of the filter by the source chat); empty in the other dialogs
    """

    dialog_list: list[TgDialog] = field(default_factory=list)
    selected_dialog_id: int | None = None
    message_group_list: list[TgMessageGroup] = field(default_factory=list)
    message_details: dict[str, Any] | None = None
    source_chat_list: list[ChatSource] = field(default_factory=list)


class TelegramHandler:  # pylint: disable=too-many-instance-attributes
    """
    Operations with the Telegram client
    Операции с клиентом Telegram

    Attributes:
        all_dialogues_list (list[TgDialog]): all the chats of the account as Telegram gave them (no filter, no
            sorting); `current_state.dialog_list` is the shown list
        folder_list (list[TgFolder]): the Telegram folders of the account
        dialog_sort_filter (TgDialogSortFilter): current dialog filter
        message_sort_filter (TgMessageSortFilter): current message filter
        current_state (TgCurrentState): current state of the Telegram client
    """

    all_dialogues_list: list[TgDialog]
    folder_list: list[TgFolder]
    dialog_sort_filter: TgDialogSortFilter = TgDialogSortFilter()
    message_sort_filter: TgMessageSortFilter = TgMessageSortFilter()
    current_state: TgCurrentState = TgCurrentState()

    def __init__(self) -> None:
        """
        Initializes the Telegram handler.
        Инициализирует обработчик сообщений Telegram.
        """
        ensure_profile_selected()
        self.all_dialogues_list = []
        self.folder_list = []
        # Load Telegram connection settings from file / Загружаем настройки подключения к Telegram из файла
        self._connection_settings = dotenv_values(ProjectDirs.telegram_settings_file)
        # The handler's own message filter with the defaults (the last days, newest first), like the database handler;
        # the form of the tab shows its dates. The list of messages stays empty until a chat is selected.
        # Собственный фильтр сообщений обработчика с умолчаниями (последние дни, сначала новые), как у обработчика БД;
        # форма вкладки показывает его даты. Список сообщений пуст, пока не выбран чат.
        self.message_sort_filter = TgMessageSortFilter()
        self.message_sort_filter.set_default_filters()
        # Titles of the source chats found in Telegram (chat ID -> title, empty if not found), for the session
        # Названия чатов-источников, найденные в Telegram (ID чата -> название, пусто, если не найдено), на сеанс
        self._source_titles: dict[int, str] = {}
        # Start the event loop of the Telegram client in a background daemon thread
        # Запускаем цикл событий клиента Telegram в фоновом потоке (daemon)
        self._loop = new_event_loop()
        loop_started = Event()
        # The callback runs only when the loop is actually running: Telethon checks loop.is_running() in start()
        # Колбэк выполнится, только когда loop реально запущен: Telethon проверяет loop.is_running() в start()
        self._loop.call_soon_threadsafe(loop_started.set)
        self._loop_thread = Thread(target=self._loop.run_forever, name='telethon-loop', daemon=True)
        self._loop_thread.start()
        loop_started.wait()
        try:
            # Creating and launching a Telegram client / Создаем и запускаем клиент Telegram
            # Telethon ignores the loop argument: client.loop is the loop running in the calling thread,
            # so every call that touches client.loop must be made from inside our loop thread
            # Telethon игнорирует аргумент loop: client.loop - это loop, запущенный в вызывающем потоке,
            # поэтому все вызовы, которые обращаются к client.loop, делаем из потока нашего loop
            # The session file is in the directory of the profile (Telethon adds the `.session` extension)
            # Файл сессии лежит в каталоге профиля (расширение `.session` добавляет Telethon)
            ProjectDirs.session_file.parent.mkdir(parents=True, exist_ok=True)
            self.client = TelegramClient(str(ProjectDirs.session_file),
                                         read_api_id(self._connection_settings, ProjectDirs.telegram_settings_file),
                                         read_setting(self._connection_settings, 'API_HASH',
                                                      ProjectDirs.telegram_settings_file))

            # PHONE is required; PASSWORD only if the two-step verification is enabled (an empty one is not sent)
            # PHONE обязателен; PASSWORD только при включенной двухфакторной защите (пустой не передается)
            phone = read_setting(self._connection_settings, 'PHONE', ProjectDirs.telegram_settings_file)
            password = self._connection_settings.get('PASSWORD') or ''

            async def start_client() -> None:
                """
                Log in to Telegram (inside the loop thread)
                Входит в Telegram (внутри потока цикла событий)
                """
                # Telethon returns a coroutine here, its annotation says otherwise: a false warning of the IDE
                # Telethon здесь возвращает корутину, в его описании типов иначе: ложное предупреждение IDE
                # noinspection PyUnresolvedReferences
                await self.client.start(phone, password)

            self._run(start_client())
            # Get your Telegram username / Получаем имя пользователя Telegram
            self.me = self._run(self.client.get_me())
            # The account must be the one the profile belongs to / Аккаунт должен быть тем, которому принадлежит профиль
            self._check_profile_account()
            # Load all the chats and the folders of the account / Загружаем все чаты и папки аккаунта
            self.load_dialogs()
            # Set the current status of the Telegram client / Устанавливаем текущее состояние клиента Telegram
            self.current_state.dialog_list = self.get_dialog_list()
            if self.current_state.dialog_list:
                # Get the first dialog ID / Получаем ID первого диалога
                self.current_state.selected_dialog_id = self.current_state.dialog_list[0].dialog_id
            self.current_state.message_group_list = []
            self.current_state.message_details = None
        except BaseException:
            # Do not leave the loop thread running if the login failed or was interrupted
            # Не оставляем поток loop работать, если вход не удался или был прерван
            self.close()
            raise

    def _check_profile_account(self) -> None:
        """
        Compares the ID of the logged-in account with the one in `profile.json` of the profile; the first login
        writes the ID and the name there (the name is refreshed on every start). A different account is refused:
        its messages would get into the archive of another one.
        Сверяет ID вошедшего аккаунта с ID в `profile.json` профиля; при первом входе ID и имя записываются туда
        (имя обновляется при каждом запуске). Другой аккаунт не допускается: его сообщения попали бы в архив чужого.
        """
        saved_id = read_profile_info(ProjectDirs.profile_dir).get('user_id')
        if saved_id is not None and saved_id != self.me.id:
            raise ProfileAccountError(
                f'The profile belongs to the Telegram account {saved_id}, but the session is of {self.me.id}: '
                f'use another profile or remove {ProjectDirs.profile_info_file}\n'
                f'Профиль принадлежит аккаунту Telegram {saved_id}, а сессия - аккаунта {self.me.id}: '
                f'выберите другой профиль или удалите {ProjectDirs.profile_info_file}')
        name = ' '.join(filter(None, [self.me.first_name, self.me.last_name])) or self.me.username or str(self.me.id)
        write_profile_info(ProjectDirs.profile_dir, self.me.id, name)

    def _run(self, coro: Coroutine[Any, Any, Any]) -> Any:
        """
        Runs a coroutine in the Telethon event loop thread and waits for its result (no timeout).
        Выполняет корутину в потоке цикла событий Telethon и ждет результат (без таймаута).

        Args:
            coro: the coroutine to run
        Returns:
            the result of the coroutine
        """
        if current_thread() is self._loop_thread:
            # Waiting for the loop from inside the loop would block it forever
            # Ожидание loop из самого loop заблокировало бы его навсегда
            coro.close()
            raise RuntimeError('TelegramHandler._run() must not be called from the Telethon loop thread')
        return run_coroutine_threadsafe(coro, self._loop).result()

    def close(self) -> None:
        """
        Disconnects the Telegram client and stops the event loop thread. Safe to call more than once.
        Отключает клиент Telegram и останавливает поток цикла событий. Можно вызывать повторно.
        """
        if self._loop.is_closed():
            return
        if self._loop_thread.is_alive():
            client = getattr(self, 'client', None)
            if client is not None:
                # disconnect() creates a task in the loop, so it must be called from inside the loop thread
                # disconnect() создает задачу в loop, поэтому его нужно вызывать из потока loop
                async def disconnect_client(active_client: TelegramClient) -> None:
                    """
                    Disconnect the client (inside the loop thread)
                    Отключает клиент (внутри потока цикла событий)

                    Args:
                        active_client: The client to disconnect
                    """
                    # Telethon returns a coroutine here, its annotation says otherwise: a false warning of the IDE
                    # Telethon здесь возвращает корутину, в его описании типов иначе: ложное предупреждение IDE
                    # noinspection PyUnresolvedReferences
                    await active_client.disconnect()

                try:
                    self._run(disconnect_client(client))
                except Exception as error:
                    logger.warning('Telegram client disconnect error: %s', error)
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._loop_thread.join(timeout=5)
        if not self._loop.is_running():
            self._loop.close()

    def get_entity(self, entity_id: int) -> Any:
        """
        Getting a Telegram entity by its ID
        Получение Telegram сущности по ее ID

        Args:
            entity_id: entity ID
        Returns:
            Telegram entity
        """
        entity = self._run(self.client.get_entity(entity_id))
        return entity

    def get_dialog_by_id(self, dialog_id: int) -> TgDialog | None:
        """
        Getting a dialog by its ID
        Получение диалога по его ID

        Args:
            dialog_id: dialog ID
        Returns:
            Telegram dialog object
        """
        found_tg_dialog = next((x for x in self.all_dialogues_list if x.dialog_id == dialog_id), None)
        return found_tg_dialog

    @staticmethod
    def get_message_group_by_id(message_group_list: list, grouped_id: str) -> TgMessageGroup | None:
        """
        Retrieving a group of messages from the message list with the same grouped_id
        Получение группы сообщений из списка сообщений с одинаковым grouped_id

        Args:
            message_group_list: list of message groups
            grouped_id: grouped ID of the message group
        Returns:
            message group object
        """
        found_tg_message_group = next((x for x in message_group_list if x.grouped_id == grouped_id), None)
        return found_tg_message_group

    def load_dialogs(self) -> None:
        """
        Loads all the chats and the folders from Telegram (the only place that asks Telegram for the chat list: at the
        start and by the refresh button), puts each chat into the folders it belongs to and brings the avatars up to
        date. The filters and the sorting work on this list without the network (`get_dialog_list`).
        Загружает из Telegram все чаты и папки (единственное место, которое запрашивает список чатов у Telegram: при
        старте и по кнопке обновления), раскладывает чаты по папкам и обновляет аватарки. Фильтры и сортировка работают
        по этому списку без сети (`get_dialog_list`).
        """
        status_messages.mess_update('Loading chat list from Telegram', '', True)
        dialogs = self._run(self.client.get_dialogs())
        all_dialogs = []
        for dialog in dialogs:
            tg_dialog = TgDialog(dialog)
            if tg_dialog.dialog_id == self.me.id:
                tg_dialog.title = GlobalConst.me_dialog_title
            all_dialogs.append(tg_dialog)
        self.folder_list = self.load_folders()
        for tg_dialog in all_dialogs:
            tg_dialog.folder_ids = {folder.folder_id for folder in self.folder_list if folder.contains(tg_dialog)}
        # A folder deleted in Telegram must not keep filtering the list / Удаленная в Telegram папка не должна фильтровать
        self.dialog_sort_filter.forget_missing_folder({folder.folder_id for folder in self.folder_list})
        self.all_dialogues_list = all_dialogs
        status_messages.mess_update('Loading chat lists', f'{len(all_dialogs)} chats loaded from Telegram')
        self.sync_avatars(all_dialogs)

    def load_folders(self) -> list[TgFolder]:
        """
        Loads the folders of the account from Telegram (the default folder "All chats" is skipped). A refusal of
        Telegram gives an empty list: the chats are shown without the folders.
        Загружает папки аккаунта из Telegram (папка «Все чаты» по умолчанию пропускается). Отказ Telegram дает пустой
        список: чаты показываются без папок.
        """
        try:
            result = self._run(self.client(GetDialogFiltersRequest()))
        except RPCError as error:
            logger.warning('Telegram folders were not loaded: %s', error)
            return []
        # Newer layers wrap the list into `messages.DialogFilters` / Новые слои оборачивают список в `messages.DialogFilters`
        raw_folders = getattr(result, 'filters', result)
        return [TgFolder.from_telethon(raw, self.me.id) for raw in raw_folders
                if isinstance(raw, (DialogFilter, DialogFilterChatlist))]

    def get_dialog_list(self) -> list[TgDialog]:
        """
        The shown list of the chats: the loaded chats (`all_dialogues_list`) with the filters and the sorting, no
        request to Telegram
        Показываемый список чатов: загруженные чаты (`all_dialogues_list`) с фильтрами и сортировкой, без запроса к
        Telegram
        """
        dialog_list = [tg_dialog for tg_dialog in self.all_dialogues_list
                       if self.dialog_sort_filter.check_filters(tg_dialog)]
        return self.dialog_sort_filter.sort_dialog_list(dialog_list)

    def sync_avatars(self, dialog_list: list[TgDialog]) -> None:
        """
        Brings the avatars of the chats in the cache (`cache/_avatars/<dialog_id>/<photo_id>.jpg`) up to date: a chat
        whose current photo is already there is skipped (without a request), otherwise the small photo is downloaded
        (several at once) and the older files of the chat are deleted. A chat without a photo loses its old avatars.
        A failure of one avatar does not stop the others: it is tried again on the next load of the list.
        Приводит аватарки чатов в кэше (`cache/_avatars/<dialog_id>/<photo_id>.jpg`) в актуальное состояние: чат, у
        которого текущее фото уже есть, пропускается (без запроса), иначе маленькое фото скачивается (по несколько
        одновременно), а прежние файлы чата удаляются. Чат без фото теряет старые аватарки. Сбой одной аватарки не
        останавливает остальные: она будет запрошена снова при следующей загрузке списка.

        Args:
            dialog_list: the chats whose avatars are checked
        """
        avatars_dir = Path(ProjectDirs.cache_dir) / GlobalConst.cache_avatars_dir
        jobs: list[tuple[TgDialog, Path]] = []
        for tg_dialog in dialog_list:
            dialog_dir = avatars_dir / str(tg_dialog.dialog_id)
            if tg_dialog.photo_id is None:
                if dialog_dir.is_dir():
                    shutil.rmtree(dialog_dir, ignore_errors=True)
                continue
            avatar_path = dialog_dir / f'{tg_dialog.photo_id}.jpg'
            if not avatar_path.exists():
                jobs.append((tg_dialog, avatar_path))
        if not jobs:
            return
        status_messages.mess_update('', f'Downloading chat avatars: {len(jobs)}')

        async def download_all() -> int:
            """
            Download the missing avatars, a few at a time
            Загружает недостающие аватарки по несколько одновременно
            Returns:
                The number of downloaded avatars
            """
            limit = Semaphore(GlobalConst.avatar_parallel_downloads)

            async def download_one(tg_dialog_: TgDialog, avatar_path_: Path) -> bool:
                """
                Download one avatar under its final name only when it is complete
                Загружает одну аватарку под окончательным именем, только когда она загружена полностью

                Args:
                    tg_dialog_: The dialog of the avatar
                    avatar_path_: The target file
                Returns:
                    True if the avatar was downloaded
                """
                async with limit:
                    temp_path = avatar_path_.with_name(f'{avatar_path_.name}.part')
                    try:
                        avatar_path_.parent.mkdir(parents=True, exist_ok=True)
                        # The file appears under its final name only when it is complete
                        # Файл появляется под окончательным именем, только когда он загружен полностью
                        if not await self.client.download_profile_photo(tg_dialog_.entity, file=str(temp_path),
                                                                        download_big=False):
                            return False
                        temp_path.replace(avatar_path_)
                        for old_path in avatar_path_.parent.glob('*.jpg'):
                            if old_path != avatar_path_:
                                old_path.unlink(missing_ok=True)
                        return True
                    except Exception as error:  # pylint: disable=broad-exception-caught
                        logger.warning('Avatar of the chat %s was not downloaded: %s', tg_dialog_.dialog_id, error)
                        temp_path.unlink(missing_ok=True)
                        return False

            return sum(await gather(*(download_one(tg_dialog_, path) for tg_dialog_, path in jobs)))

        downloaded = self._run(download_all())
        status_messages.mess_update('', f'Chat avatars downloaded: {downloaded} of {len(jobs)}')

    def get_message_list(self, dialog_id: int) -> list[Message]:
        """
        Getting a list of messages from a specified chat, taking into account filters and sorting
        Получение списка сообщений из заданного чата с учетом фильтров и сортировки

        Args:
            dialog_id: dialog ID
        Returns:
            list of Telegram messages
        """
        current_tg_dialog = self.get_dialog_by_id(dialog_id)
        if current_tg_dialog:
            status_messages.mess_update(f'Loading messages for "{current_tg_dialog.title}" dialog', '', True)
        # Get the entity of the dialogue by ID / Получаем сущность диалога по ID
        dialog = self.get_entity(dialog_id)
        # Forming the current message filter parameters / Формируем текущие параметры фильтра сообщений
        message_filters = {'entity': dialog}
        # Set filter parameters by minimum date via message ID
        # Устанавливаем параметры фильтрации по минимальной дате через ID сообщений
        if self.message_sort_filter.date_from:
            message_from = self._run(
                self.client.get_messages(entity=dialog, offset_date=self.message_sort_filter.date_from, limit=1))
            message_filters['min_id'] = message_from[0].id if message_from else 0
        # Set filter parameters by maximum date via message ID
        # Устанавливаем параметры фильтрации по максимальной дате через id сообщений
        if self.message_sort_filter.date_to:
            message_to = self._run(
                self.client.get_messages(entity=dialog, offset_date=self.message_sort_filter.date_to, limit=1,
                                         reverse=True))
            message_filters['max_id'] = message_to[0].id if message_to else maxsize
        # Setting the sort order parameter by date / Установка параметра порядка сортировки по дате
        message_filters['reverse'] = self.message_sort_filter.sort_order
        # Getting a list of messages according to filters / Получение списка сообщений в соответствии с фильтрами
        message_list = self._run(self.client.get_messages(**message_filters))
        status_messages.mess_update('', f'{len(message_list)} messages loaded')
        return message_list

    def _find_chat_title(self, chat_id: int) -> str:
        """
        Finds the title of a chat by its ID: in the dialogs, else asks Telegram (a chat the account does not know any
        more cannot be found: an empty title)
        Находит название чата по его ID: среди диалогов, иначе спрашивает Telegram (чат, который аккаунт больше не
        знает, найти нельзя: пустое название)

        Args:
            chat_id: the marked chat ID
        Returns:
            the title, empty if it is not found
        """
        dialog = self.get_dialog_by_id(chat_id)
        if dialog is not None and dialog.title:
            return dialog.title
        try:
            return get_display_name(self.get_entity(chat_id)) or ''
        except Exception as error:  # pylint: disable=broad-exception-caught
            logger.info('Title of the source chat %s is not found: %s', chat_id, error)
            return ''

    def _resolve_source_titles(self, message_group_list: list[TgMessageGroup]) -> None:
        """
        Sets the titles of the source chats of the groups (once per chat: the results are kept for the session)
        Задает названия чатов-источников групп (один раз на чат: результаты хранятся до конца сеанса)

        Args:
            message_group_list: message groups of "Saved Messages"
        """
        for group in message_group_list:
            if group.source_chat_id is None:
                continue
            if group.source_chat_id not in self._source_titles:
                self._source_titles[group.source_chat_id] = self._find_chat_title(group.source_chat_id)
            group.source_chat_title = self._source_titles[group.source_chat_id]

    @staticmethod
    def _get_source_chat_list(message_group_list: list[TgMessageGroup]) -> list[ChatSource]:
        """
        The different source chats of the groups (the options of the filter by the source chat), the chat the newest
        message was forwarded from is first, as in Telegram
        Различные чаты-источники групп (пункты фильтра по чату-источнику), первым идет чат, из которого пересылали
        последний раз, как в Telegram

        Args:
            message_group_list: message groups of "Saved Messages"
        Returns:
            the sources without repeats
        """
        newest: dict[str, tuple[datetime, ChatSource]] = {}
        for group in message_group_list:
            source = group.source
            if source is not None and group.date is not None and (
                    source.key not in newest or group.date > newest[source.key][0]):
                newest[source.key] = (group.date, source)
        return [source for _, source in sorted(newest.values(), key=lambda item: item[0], reverse=True)]

    def get_message_group_list(self, dialog_id: int) -> list[TgMessageGroup]:
        """
        Create list of message groups from messages in specified chat, taking in accordance filters, sorting, grouping.
        Формирование списка групп сообщений из сообщений заданного чата с учетом фильтров, сортировки и группировки

        Args:
            dialog_id: dialog ID
        Returns:
            list of message groups
        """
        # Creating a list of message groups based on grouping parameters and text filters
        # Создание списка групп сообщений с учетом параметра группировки и фильтра по тексту
        message_group_list: list[TgMessageGroup] = []
        is_saved_messages = dialog_id == self.me.id
        # Creating a list of messages based on grouping by message.grouped_id
        # Составление списка сообщений с учетом группировки по message.grouped_id
        for message in self.get_message_list(dialog_id):
            # If message.grouped_id is None, then use message.id
            # Если message.grouped_id сообщения is None, то используем message.id
            message_grouped_id = f'{dialog_id}_{message.grouped_id if message.grouped_id else message.id}'
            # Check if a message group with the current grouped_id exists
            # Проверяем существование группы сообщений с текущим grouped_id
            tg_message_group = self.get_message_group_by_id(message_group_list, message_grouped_id)
            # If a message group with current grouped_id does not exist, create it and add to the list of message groups
            # Если группа сообщений с текущим grouped_id не существует, создаем ее и добавляем в список групп сообщений
            if tg_message_group is None:
                tg_message_group = TgMessageGroup(message_grouped_id, dialog_id)
                message_group_list.append(tg_message_group)
            # Add the current message to the appropriate message group
            # Добавляем текущее сообщение в соответствующую группу сообщений
            # The source of the forwarding is read only in "Saved Messages"
            # Источник пересылки читается только в «Избранном»
            tg_message_group.add_message(message, with_source=is_saved_messages)
            # Get information about the message file, if it exists / Получаем информацию о файле сообщения, если он есть
            message_file = self.get_message_file_info(dialog_id, tg_message_group, message, False)
            # Add the file, if it exists, to the appropriate message group
            # Добавляем файл, если он есть, в соответствующую группу сообщений
            if message_file:
                tg_message_group.add_message_file(message_file)
                # If it is a video, we check for its presence and obtain information about the file with a thumbnail
                # Если это файл с видео, то проверяем на наличие и получаем информацию о файле с thumbnail
                if message_file.file_type == MessageFileTypes.VIDEO:
                    message_file = self.get_message_file_info(dialog_id, tg_message_group, message, True)
                    tg_message_group.add_message_file(message_file)
        # "Saved Messages": the titles of the source chats, the options of the filter (made of all the loaded groups, so
        # the list does not shrink when a filter is applied) and the filter by the source chat itself
        # «Избранное»: названия чатов-источников, пункты фильтра (из всех загруженных групп, чтобы список не сужался при
        # применении фильтра) и сам фильтр по чату-источнику
        self.current_state.source_chat_list = []
        if is_saved_messages:
            self._resolve_source_titles(message_group_list)
            self.current_state.source_chat_list = self._get_source_chat_list(message_group_list)
            selected_sources = self.message_sort_filter.selected_source_list
            if selected_sources:
                selected_keys = set(selected_sources)
                message_group_list = [group for group in message_group_list
                                      if (source := group.source) is not None and source.key in selected_keys]
        # Apply filter based on message group text, if specified
        # Применение фильтра по тексту группы сообщений, если он задан
        message_query = self.message_sort_filter.message_query
        if message_query:
            for message_group in message_group_list.copy():
                if not message_query.lower() in message_group.plain_text.lower():
                    message_group_list.remove(message_group)
        # Post-processing of the generated message group / Постобработка сформированной группы сообщений
        for tg_message_group in message_group_list:
            # Create a summary string based on the files available in the group messages and their types
            # Формирование строки резюме по имеющимся в группе сообщений файлам и их типам
            tg_message_group.set_files_report()
            # Create a truncated message text for display in the web interface of the message list
            # Формирование обрезанного текста сообщения для отображения в веб-интерфейсе списка сообщений
            tg_message_group.set_truncated_text()
        status_messages.mess_update('', f'{len(message_group_list)} message groups have been formed')
        return self.message_sort_filter.sort_message_group_list(message_group_list)

    def get_message_detail(self, dialog_id: int, message_group_id: str) -> dict:
        """
        Getting message details by dialog ID and message group ID
        Получение деталей сообщения по ID диалога и ID группы сообщений

        Args:
            dialog_id: dialog ID
            message_group_id: message group ID
        Returns:
            details of message group
        """
        # Get the current group of messages by id / Получаем текущую группу сообщений по id
        current_message_group = self.get_message_group_by_id(self.current_state.message_group_list,
                                                             message_group_id)
        assert current_message_group is not None and current_message_group.date is not None, \
            'The message group must exist and contain the date'
        message_date_str = to_local(current_message_group.date).strftime(GlobalConst.message_datetime_format)
        current_dialog = self.get_dialog_by_id(dialog_id)
        # 1. Take the dialog, or None / Берем диалог, или None
        # 2. Take the title from the dialog, or None (if the dialog was None) / У диалога берем title, или None
        # 3. If the result==None, take GlobalConst.dialog_no_title / Если None, берем GlobalConst.dialog_no_title
        detail_dialog_title = (current_dialog.title if current_dialog else None) or GlobalConst.dialog_no_title
        status_messages.mess_update(
            f'Loading details of message {message_date_str} in chat {detail_dialog_title}', '', True)
        source = current_message_group.source
        tg_details = {'dialog_id': dialog_id,
                      'dialog_title': detail_dialog_title,
                      'message_group_id': message_group_id,
                      'date': current_message_group.date,
                      'html': current_message_group.html,
                      'files': current_message_group.files,
                      'files_report': current_message_group.files_report if current_message_group.files_report else '',
                      'source_id': current_message_group.source_chat_id,
                      'source_title': source.label if source else '',
                      'saved_to_db': current_message_group.saved_to_db}
        # Download the previews of the files to the cache (a saved message has its files in the media directory, they
        # are not downloaded again): only the small ones (`DOWNLOAD_AUTO`), the others wait for the button
        # Скачиваем превью файлов в кэш (у сохраненного сообщения файлы лежат в директории медиа, повторно они не
        # скачиваются): только небольшие (`DOWNLOAD_AUTO`), остальные ждут кнопки
        tg_details_files = cast(list[TgFile], tg_details.get('files', []))
        for tg_file in tg_details_files:
            if not tg_file.is_exists() and not tg_file.is_cached() and tg_file.download_level == DOWNLOAD_AUTO:
                status_messages.mess_update('', f'Downloading file {tg_file.file_path}')
                self.download_message_file(tg_file, to_cache=True)
        tg_details['existing_files'] = [tg_file for tg_file in tg_details_files
                                        if tg_file.is_exists() or tg_file.is_cached()]
        # The files that are not downloaded yet and wait for the button (the page marks the ones over
        # `button_download_size` as "Download anyway")
        # Файлы, которые еще не загружены и ждут кнопки (страница помечает файлы больше `button_download_size`
        # как «Download anyway»)
        tg_details['pending_files'] = [tg_file for tg_file in tg_details_files
                                       if not tg_file.is_exists() and not tg_file.is_cached()
                                       and tg_file.download_level in (DOWNLOAD_BUTTON, DOWNLOAD_CONFIRM)]
        status_messages.mess_update('', 'Message details loaded')
        return tg_details

    def delete_messages(self, dialog_id: int, message_ids: list[int]) -> int:
        """
        Deletes messages from the chat in Telegram (irreversible). Only "Saved Messages" is allowed: there the account
        always has the right to delete (the other chats are a separate task of the roadmap)
        Удаляет сообщения из чата в Telegram (необратимо). Разрешено только «Избранное»: там у аккаунта всегда есть
        право удаления (остальные чаты - отдельная задача плана)

        Args:
            dialog_id: dialog ID, it must be the account's own chat / ID диалога, только собственный чат аккаунта
            message_ids: IDs of the messages (all the messages of the groups, an album goes entirely) /
                ID сообщений (все сообщения групп, альбом удаляется целиком)
        Returns:
            the number of the messages deleted by Telegram
        """
        if dialog_id != self.me.id:
            raise PermissionError('Messages can be deleted from Telegram only in "Saved Messages"')
        if not message_ids:
            return 0
        entity = self.get_entity(dialog_id)
        results = self._run(self.client.delete_messages(entity, message_ids))
        deleted = sum(getattr(result, 'pts_count', 0) for result in results)
        status_messages.mess_update('', f'{deleted} messages deleted from Telegram')
        return deleted

    def download_pending_file(self, dialog_id: int, message_group_id: str, file_path: str) -> dict:
        """
        Downloads a file of the open message to the cache by the button, whatever its size; the status bar shows the
        percent. Then the details of the message are built again, now with the file.
        Загружает файл открытого сообщения в кэш по кнопке, любого размера; строка статуса показывает процент. Затем
        детали сообщения строятся заново, уже с файлом.

        Args:
            dialog_id: dialog ID
            message_group_id: message group ID
            file_path: the path of the file in the media directory (`TgFile.file_path`), it identifies the file
        Returns:
            details of the message group
        Raises:
            LookupError: the message group has no such file waiting for the button
            RuntimeError: the file was not downloaded
        """
        message_group = self.get_message_group_by_id(self.current_state.message_group_list, message_group_id)
        tg_file = next((tg_file for tg_file in (message_group.files if message_group else [])
                        if tg_file.file_path == file_path), None)
        if tg_file is None or tg_file.download_level not in (DOWNLOAD_BUTTON, DOWNLOAD_CONFIRM):
            raise LookupError(f'There is no file {file_path} to download by the button in the message group '
                              f'{message_group_id}')
        operation = f'Downloading {tg_file.type_label} {tg_file.file_name}'
        status_messages.mess_update(operation, f'Downloading {format_file_size(tg_file.size)}', True)
        if not self.download_message_file(tg_file, to_cache=True, progress_callback=make_progress_reporter(operation),
                                          ignore_limit=True):
            raise RuntimeError(f'Failed to download the file {tg_file.file_path}')
        details = self.get_message_detail(dialog_id, message_group_id)
        status_messages.mess_update(operation, 'Downloaded')
        return details

    def get_message_file_info(self, dialog_id: int, message_group: TgMessageGroup,
                              # pylint: disable=too-many-statements, too-many-branches
                              message: Message, thumbnail: bool) -> TgFile | None:
        """
        Defining the message file type, its extension and size, creating a path to the file
        Определение типа файла сообщения, его расширения и размера, формирование пути к файлу

        Args:
            dialog_id: dialog ID
            message_group: message group object
            message: Telegram message object
            thumbnail: flag for getting thumbnail information
        Returns:
            message file object
        """
        def get_image_size(images: list) -> int:
            """
            Defines the maximum possible image size in a message
            Определяет максимальный из возможных размер изображения в сообщении

            Args:
                images: specified image list
            Returns:
                maximum image size
            """
            max_image_size = 0
            for image in images:
                if isinstance(image, PhotoSize):
                    max_image_size = max(image.size, max_image_size)
                elif isinstance(image, (PhotoCachedSize, PhotoStrippedSize)):
                    max_image_size = max(len(image.bytes), max_image_size)
                elif isinstance(image, PhotoSizeProgressive):
                    max_image_size = max([*image.sizes, max_image_size])
            return max_image_size

        if not message.file:
            return None
        mess_doc = message.media.document if isinstance(message.media, MessageMediaDocument) else None
        # Define the file type from MessageFileTypes / Определяем тип файла из MessageFileTypes
        file_type = MessageFileTypes.UNKNOWN
        if isinstance(message.media, MessageMediaPhoto):
            file_type = MessageFileTypes.PHOTO
        elif isinstance(message.media, MessageMediaWebPage):
            file_type = MessageFileTypes.WEBPAGE
        elif isinstance(mess_doc, Document):
            if mess_doc.mime_type.startswith('image/'):
                file_type = MessageFileTypes.IMAGE
            elif mess_doc.mime_type.startswith('audio/'):
                file_type = MessageFileTypes.AUDIO
            elif mess_doc.mime_type.startswith('video/') and not thumbnail:
                file_type = MessageFileTypes.VIDEO
            elif thumbnail and mess_doc.thumbs:
                file_type = MessageFileTypes.THUMBNAIL
        # Define file extension / Определяем расширение файла
        if file_type == MessageFileTypes.UNKNOWN:
            file_ext = getattr(message.file, 'ext', None)
            if file_ext is None and isinstance(mess_doc, Document):
                file_ext = guess_extension(mess_doc.mime_type)
            if file_ext is None:
                file_ext = MessageFileTypes.UNKNOWN.default_ext
        else:
            file_ext = file_type.default_ext
        # Getting file size / Получаем размер файла
        file_size = 0
        if isinstance(message.media, MessageMediaPhoto):
            if isinstance(message.media.photo, Photo):
                file_size = get_image_size(message.media.photo.sizes)
        elif isinstance(message.media, MessageMediaWebPage):
            web_photo = getattr(message.media.webpage, 'photo', None)
            if isinstance(web_photo, Photo):
                file_size = get_image_size(web_photo.sizes)
        elif isinstance(message.media, MessageMediaDocument):
            if isinstance(message.media.document, Document):
                if thumbnail and message.media.document.thumbs:
                    file_size = get_image_size(message.media.document.thumbs)
                else:
                    file_size = message.media.document.size
        # Get the file description / Получаем описание файла
        # The description is kept as plain text and as safe HTML (escaped text, a link with a checked address)
        # Описание хранится как обычный текст и как безопасный HTML (экранированный текст, ссылка с проверенным адресом)
        # The same builder as for the media without a file (`TgMessageGroup.add_message`)
        # Тот же построитель, что и для медиа без файла (`TgMessageGroup.add_message`)
        description, description_html = describe_media(message.media) or ('', '')
        # Creating TgFile object / Создаем объект TgFile
        tg_file = TgFile(dialog_id=dialog_id, message_grouped_id=message_group.grouped_id,
                         message=message, message_id=message.id,
                         description=description, description_html=description_html,
                         file_name='', file_path='',
                         alt_text=file_type.alt_text,
                         size=file_size,
                         file_type=file_type)
        # Generating a path to a file in the file system / Формирование пути к файлу в файловой системе
        message_date = message.date
        assert message_date is not None, 'The message with a file must have a date'
        tg_file.file_name = TgFile.get_self_file_name(message_date, tg_file.file_type,
                                                      message_group.grouped_id, message.id, file_ext)
        current_dialog = self.get_dialog_by_id(dialog_id)
        assert current_dialog is not None, 'The dialog must exist'
        file_path = Path(current_dialog.get_self_dir()) / message_group.get_self_dir() / tg_file.file_name
        tg_file.file_path = file_path.as_posix()
        return tg_file

    def download_message_file(self, tg_file: TgFile, to_cache: bool = False,
                              progress_callback: Callable[[int, int], None] | None = None,
                              ignore_limit: bool = False) -> str | None:
        """
        Downloading a message file to the media directory (saving a message), or to the cache of previews. Saving
        takes a file that is already in the cache from there (moves it), without downloading it again.
        Загрузка файла сообщения в директорию медиа (сохранение сообщения) или в кэш превью. При сохранении файл,
        который уже есть в кэше, берется оттуда (переносится), без повторной загрузки.

        Args:
            tg_file: message file object
            to_cache: True - download the preview to the cache (`cache/previews/...`), the file is not saved
            progress_callback: called by Telethon with the downloaded and the total bytes
            ignore_limit: download a file over `GlobalConst.button_download_size` too (the button "Download
                anyway"); a file of an unknown size (0) is never downloaded
        Returns:
            message file path if downloaded, else None
        """
        downloading_param = {}
        result = None
        media_path = Path(ProjectDirs.media_dir) / tg_file.file_path
        target_path = Path(ProjectDirs.cache_dir) / tg_file.preview_path if to_cache else media_path
        # Checking file existence / Проверка существования файла
        if media_path.exists() or (to_cache and target_path.exists()):
            # If the file already exists, return its path / Если файл уже существует, то возвращаем его путь
            result = tg_file.file_path
        elif not to_cache and tg_file.is_cached():
            # The preview of the file is in the cache: move it to the media directory under the same relative path
            # Превью файла есть в кэше: переносим его в директорию медиа по тому же относительному пути
            media_path.parent.mkdir(parents=True, exist_ok=True)
            cached_path = Path(ProjectDirs.cache_dir) / tg_file.preview_path
            shutil.move(cached_path, media_path)
            # The directories of the preview are left empty: nothing else would delete them
            # Каталоги превью остались пустыми: больше их никто не удалит
            remove_empty_dirs(cached_path.parent, Path(ProjectDirs.cache_dir) / 'previews')
            result = tg_file.file_path
        # Check file size is 0 < tg_file.size <= GlobalConst.button_download_size (or any size above 0 if the limit
        # is ignored) / Проверка размера файла: 0 < size <= GlobalConst.button_download_size (или любой размер > 0)
        elif tg_file.size > 0 and (ignore_limit or tg_file.size <= GlobalConst.button_download_size):
            # Create the appropriate directories, if necessary, and download the file
            # Создаем соответствующие директории, при необходимости, и загружаем файл
            target_path.parent.mkdir(parents=True, exist_ok=True)
            downloading_param['message'] = tg_file.message
            downloading_param['file'] = target_path
            if tg_file.file_type == MessageFileTypes.THUMBNAIL:
                downloading_param['thumb'] = -1
            if progress_callback:
                downloading_param['progress_callback'] = progress_callback
            result = self._run(self.client.download_media(**downloading_param))
        return result

    def download_message_file_from_list(self, downloaded_file_list: list) -> str:
        """
        Downloading files from a list with download file parameters
        Загрузка файлов по списку с параметрами файлов для скачивания

        Args:
            downloaded_file_list: downloaded file list with parameters
        Returns:
            resulting report
        """
        # # Setting counters / Установка счетчиков
        successfully_download = 0
        failed_to_download = 0
        no_messages_found = 0
        # Скачивание файлов по списку / Downloading files from a list
        for counter, downloaded_file in enumerate(downloaded_file_list, 1):
            progress = f'{counter} / {len(downloaded_file_list)}'
            dialog = self.get_entity(downloaded_file['dialog_id'])
            message = self._run(
                self.client.get_messages(entity=dialog, ids=downloaded_file['message_id']))
            if message:
                # If the message is found, create a TgFile object and load the file
                # Если сообщение найдено, то создаем объект TgFile и загружаем файл
                tg_file = TgFile(dialog_id=downloaded_file['dialog_id'], message_grouped_id='message_grouped_id',
                                 message=message, message_id=message.id,
                                 description='description',
                                 file_name='', file_path=downloaded_file['file_path'],
                                 alt_text='alt_text',
                                 size=downloaded_file['size'],
                                 file_type=MessageFileTypes.get_file_type_by_type_id(downloaded_file['file_type_id']))
                # Загружаем файл сообщения / Downloading the message file
                status_messages.mess_update('Synchronizing the list of local files with the database',
                                            f'{progress}  Download: {tg_file.file_path}')
                downloading_result = self.download_message_file(tg_file)
                # Depending on the result of the file download, we change the counters
                # В зависимости от результата загрузки файла изменяем счетчики
                if downloading_result:
                    status_messages.mess_update('', f'{progress}  Successfully!')
                    successfully_download += 1
                else:
                    status_messages.mess_update('', f'{progress}  Download failed')
                    failed_to_download += 1
            else:
                status_messages.mess_update('', f'{counter} / {len(downloaded_file_list)} No messages found for '
                                                f'dialog {dialog.title} and message id {downloaded_file["message_id"]}')
                no_messages_found += 1
        # Формирование отчета по результатам загрузки файлов / Generating a report based on file downloading results
        resulting_report = (f'Files to download: {len(downloaded_file_list)};\n '
                            f'Downloaded files: {successfully_download};\n '
                            f'Failed to download files: {failed_to_download};\n '
                            f'No messages found: {no_messages_found}')
        status_messages.mess_update('', resulting_report)
        return resulting_report


# Экземпляр TelegramHandler создается лениво, при первом вызове get_tg_handler(), а не при импорте модуля:
# конструктор подключается к Telegram и может запросить код входа.
# The TelegramHandler instance is created lazily on the first get_tg_handler() call, not on module import:
# the constructor connects to Telegram and may ask for a login code.
_tg_handler: TelegramHandler | None = None
_tg_handler_lock = Lock()


def get_tg_handler() -> TelegramHandler:
    """
    Returns the shared TelegramHandler, creating it on the first call.
    Возвращает общий TelegramHandler, создавая его при первом вызове.
    Returns:
        the single instance for working with the Telegram client
    """
    global _tg_handler
    if _tg_handler is None:
        # The lock prevents two threads from creating two clients at the same time
        # Замок не дает двум потокам одновременно создать два клиента
        with _tg_handler_lock:
            if _tg_handler is None:
                _tg_handler = TelegramHandler()
    return _tg_handler


if __name__ == "__main__":
    pass
