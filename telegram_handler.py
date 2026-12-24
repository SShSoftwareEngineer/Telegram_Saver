"""
Work with Telegram (Telethon): the handler of the client (the models are in `tg_models`, the filters and the state in
`tg_state`). The asyncio event loop of the Telegram client runs in a background daemon thread owned by
`TelegramHandler` (see `TelegramHandler._run` and `TelegramHandler.close`)
Работа с Telegram (Telethon): обработчик клиента (модели в `tg_models`, фильтры и состояние в `tg_state`). Цикл
событий asyncio клиента Telegram работает в фоновом потоке-демоне, которым владеет `TelegramHandler` (см.
`TelegramHandler._run` и `TelegramHandler.close`)
"""

import logging
import shutil
from asyncio import Semaphore, gather, new_event_loop, run_coroutine_threadsafe
from sys import maxsize
from threading import Event, Thread, current_thread
from typing import Any, Callable, Coroutine, cast
from datetime import datetime
from pathlib import Path
from telethon.errors import RPCError
from telethon.tl.custom import Message
from telethon.tl.functions.messages import GetDialogFiltersRequest
from telethon.tl.types import (MessageMediaPhoto, PhotoSize, PhotoCachedSize, PhotoStrippedSize, PhotoSizeProgressive,
                               MessageMediaWebPage, DialogFilter, DialogFilterChatlist)
from telethon import TelegramClient
from telethon.utils import get_display_name
from dotenv import dotenv_values
from config import ProjectDirs, GlobalConst, MessageFileTypes, ensure_profile_selected
from profiles import read_api_id, read_profile_info, read_setting, write_profile_info
from utils import ChatSource, LazyInstance, format_file_size, remove_empty_dirs, status_messages, to_local
from media_text import describe_media
from tg_models import DOWNLOAD_AUTO, DOWNLOAD_BUTTON, DOWNLOAD_CONFIRM, TgDialog, TgFolder, TgFile, TgMessageGroup
from tg_state import TgDialogSortFilter, TgMessageSortFilter, TgCurrentState

logger = logging.getLogger(__name__)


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


# The types of the documents by the first part of their MIME type, the others are unknown. A new type is a line here and
# a member of `MessageFileTypes`
# Типы документов по первой части MIME-типа, остальные неизвестны. Новый тип - это строка здесь и член
# `MessageFileTypes`
_DOCUMENT_TYPES = {'image': MessageFileTypes.IMAGE, 'audio': MessageFileTypes.AUDIO, 'video': MessageFileTypes.VIDEO}
# The MIME type that says nothing about the content: the extension is taken from the file name
# MIME-тип, который ничего не говорит о содержимом: расширение берется из имени файла
_GENERIC_MIME_TYPE = 'application/octet-stream'


def _get_file_type(message: Message, thumbnail: bool) -> MessageFileTypes | None:
    """
    The type of the file of a message. The photo of a web preview is a `WEBPAGE` picture; a web preview with a document
    only has the type of the document.
    Тип файла сообщения. Фото веб-превью - картинка `WEBPAGE`; у веб-превью только с документом - тип документа.

    Args:
        message: Telegram message that has a file
        thumbnail: the type of the thumbnail of the document is asked for
    Returns:
        the file type, or None if the thumbnail is asked for and the message has none
    """
    document = message.document
    if thumbnail:
        return MessageFileTypes.THUMBNAIL if document and document.thumbs else None
    if isinstance(message.media, MessageMediaPhoto):
        return MessageFileTypes.PHOTO
    if isinstance(message.media, MessageMediaWebPage) and message.photo:
        return MessageFileTypes.WEBPAGE
    if document:
        return _DOCUMENT_TYPES.get(document.mime_type.split('/')[0], MessageFileTypes.UNKNOWN)
    return MessageFileTypes.UNKNOWN


def _get_file_extension(message: Message, file_type: MessageFileTypes) -> str:
    """
    The extension of the file: by its MIME type, else from its name, else the default one of the type
    Расширение файла: по MIME-типу, иначе из имени файла, иначе расширение типа по умолчанию

    Args:
        message: Telegram message that has a file
        file_type: the type of the file
    Returns:
        the extension with the dot
    """
    # The thumbnail is a JPEG picture whatever the document is / Миниатюра - картинка JPEG, каким бы ни был документ
    if file_type == MessageFileTypes.THUMBNAIL:
        return file_type.default_ext
    extension = message.file.ext
    if message.file.mime_type == _GENERIC_MIME_TYPE:
        extension = Path(message.file.name or '').suffix or extension
    return extension or file_type.default_ext


def _get_image_size(images: list) -> int:
    """
    Defines the maximum possible image size in a list of the sizes of a thumbnail
    Определяет максимальный из возможных размер изображения в списке размеров миниатюры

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


def _get_file_size(message: Message, file_type: MessageFileTypes) -> int:
    """
    The size of the file in bytes, 0 if it is unknown (such a file is not downloaded)
    Размер файла в байтах, 0 если он неизвестен (такой файл не загружается)

    Args:
        message: Telegram message that has a file
        file_type: the type of the file
    Returns:
        the size of the file
    """
    if file_type == MessageFileTypes.THUMBNAIL:
        return _get_image_size(message.document.thumbs)
    # A service message (a new photo of the chat) has a file, but `download_media` cannot download it
    # У служебного сообщения (новое фото чата) есть файл, но `download_media` не может его загрузить
    if message.media is None:
        return 0
    return message.file.size or 0


class ProfileAccountError(RuntimeError):
    """
    The logged-in Telegram account is not the one the profile belongs to (the launcher reports it as a message)
    Вошедший аккаунт Telegram не тот, которому принадлежит профиль (запускатель сообщает об этом сообщением)
    """


# The handler keeps the whole state of the Telegram tab (client, filters, lists, current state) in one place: the
# application is single-user and the state is global by design.
# Обработчик хранит все состояние вкладки Telegram (клиент, фильтры, списки, текущее состояние) в одном месте:
# приложение однопользовательское, состояние глобальное по замыслу.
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
            client: TelegramClient | None = getattr(self, 'client', None)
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
                # The application is stopping: whatever the disconnect raises (network, Telethon, the session file),
                # the loop thread below must still be stopped, so everything is caught and logged
                # Приложение останавливается: что бы ни бросило отключение (сеть, Telethon, файл сессии), поток цикла
                # ниже все равно надо остановить, поэтому перехватывается все и пишется в лог
                except Exception as error:  # pylint: disable=broad-exception-caught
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
        # A folder deleted in Telegram must not keep filtering the list /Удаленная в Telegram папка не будет фильтровать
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
        # Newer layers wrap the list into `messages.DialogFilters`
        # Новые слои оборачивают список в `messages.DialogFilters`
        raw_folders = result.filters if hasattr(result, 'filters') else list(result)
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
                    # One failed avatar must not stop the others: whatever it is, it is logged and skipped
                    # Неудача с одной аватаркой не должна прерывать остальные: любая ошибка пишется в лог и пропускается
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
        # The title is only decoration: whatever Telethon raises for an unknown chat, an empty title is enough
        # Название лишь для показа: что бы Telethon ни бросил для неизвестного чата, достаточно пустого названия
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

    def get_message_file_info(self, dialog_id: int, message_group: TgMessageGroup, message: Message,
                              thumbnail: bool) -> TgFile | None:
        """
        Defining the message file type, its extension and size, creating a path to the file
        Определение типа файла сообщения, его расширения и размера, формирование пути к файлу

        Args:
            dialog_id: dialog ID
            message_group: message group object
            message: Telegram message object
            thumbnail: flag for getting thumbnail information
        Returns:
            message file object, or None if there is no file (or no thumbnail of it, if `thumbnail`)
        """
        if not message.file:
            return None
        file_type = _get_file_type(message, thumbnail)
        if file_type is None:
            return None
        file_ext = _get_file_extension(message, file_type)
        file_size = _get_file_size(message, file_type)
        # Get the file description / Получаем описание файла
        # The description is kept as plain text and as safe HTML (escaped text, a link with a checked address)
        # Описание хранится как обычный текст и как безопасный HTML (экранированный текст, ссылка с проверенным адресом)
        # The same builder as for the media without a file (`TgMessageGroup.add_message`)
        # Тот же построитель, что и для медиа без файла (`TgMessageGroup.add_message`)
        # The thumbnail is the second file of the same message: its description is in the group already
        # Миниатюра - второй файл того же сообщения: его описание в группе уже есть
        description, description_html = ('', '') if thumbnail else describe_media(message.media) or ('', '')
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
            # `download_media` takes the document of a web page rather than its photo: the photo is given itself
            # Из веб-страницы `download_media` берет документ, а не фото: передаем само фото
            downloading_param['message'] = (tg_file.message.photo if tg_file.file_type == MessageFileTypes.WEBPAGE
                                            else tg_file.message)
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
# The holder makes two threads create one client, not two / Держатель не дает двум потокам создать два клиента
TG_HANDLER_HOLDER = LazyInstance(TelegramHandler)


def get_tg_handler() -> TelegramHandler:
    """
    Returns the shared TelegramHandler, creating it on the first call.
    Возвращает общий TelegramHandler, создавая его при первом вызове.
    Returns:
        the single instance for working with the Telegram client
    """
    return TG_HANDLER_HOLDER.get()


if __name__ == "__main__":
    pass
