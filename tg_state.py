"""
Telegram state: the sorting and filters of the dialogs and of the messages, and the current state of the Telegram
client
Состояние Telegram: сортировка и фильтры диалогов и сообщений, а также текущее состояние клиента Telegram
"""

from dataclasses import dataclass, field
from typing import Any, Callable
from datetime import datetime, timezone
from config import GlobalConst, DialogTypes
from utils import ChatSource, MessageFilterBase, local_day_start
from tg_models import TgDialog, TgMessageGroup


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
    def _sort_by_last_message_date(x: TgDialog) -> datetime:
        """
        Sort by date of last update, a chat without a date counts as the oldest one
        Функция сортировки по дате последнего обновления, чат без даты считается самым старым
        """
        return x.last_message_date or datetime.min.replace(tzinfo=timezone.utc)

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
class TgMessageSortFilter(MessageFilterBase):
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
        # The tab sorts by date only, so the options are "Newest first" (0) and "Oldest first" (1): 0 is descending, the
        # condition is the reverse of the database filter, whose options are "Ascending" (0) and "Descending" (1)
        # because it also sorts by the chat title.
        # Вкладка сортирует только по дате, поэтому варианты - «Newest first» (0) и «Oldest first» (1): 0 - по убыванию,
        # условие обратное фильтру БД, где варианты «Ascending» (0) и «Descending» (1), так как там есть и сортировка по
        # названию чата.
        self._sort_order = value == '0'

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
