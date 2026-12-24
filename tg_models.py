"""
Telegram models: the dialogs, the folders, the message files and the message groups of the Telegram client, and the
download levels of the files
Модели Telegram: диалоги, папки, файлы сообщений и группы сообщений клиента Telegram, а также уровни загрузки файлов
"""

from textwrap import shorten
from dataclasses import dataclass, field
from typing import Any
from datetime import datetime, timezone
from pathlib import Path
from telethon.tl.custom import Dialog, Message
from telethon.tl.types import DialogFilter, DialogFilterChatlist, InputPeerSelf
from telethon.utils import get_peer_id
from config import ProjectDirs, GlobalConst, MessageFileTypes, DialogTypes
from utils import ChatSource, clean_file_path, format_files_report, to_local
from message_renderer import render_message_html
from media_text import describe_media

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


# A data container: the attributes are the properties of a chat that the lists and the filters read; splitting them into
# sub-objects would only hide the structure and change the templates.
# Контейнер данных: атрибуты - свойства чата, которые читают списки и фильтры; разбиение на подобъекты лишь скроет
# структуру и потребует правки шаблонов.
@dataclass
class TgDialog:  # pylint: disable=too-many-instance-attributes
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
        Вид чата, каким его видят правила папок: бот, контакт, не контакт, группа (супергруппа здесь группа, в отличие
        от `set_type`) или канал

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


# A data container: the attributes are the rules of a Telegram folder, one per field of the server answer.
# Контейнер данных: атрибуты - правила папки Telegram, по одному на поле ответа сервера.
@dataclass
class TgFolder:  # pylint: disable=too-many-instance-attributes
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


# A data container: the attributes are the properties of a message file (name, type, size, paths).
# Контейнер данных: атрибуты - свойства файла сообщения (имя, тип, размер, пути).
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


# A data container: the attributes are the properties of a message group that the pages and the saving read.
# Контейнер данных: атрибуты - свойства группы сообщений, которые читают страницы и сохранение.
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
