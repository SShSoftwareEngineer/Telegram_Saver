"""
Database state: the sorting and filter of the messages, the result of a tag operation and the current state of the
database client
Состояние базы данных: сортировка и фильтр сообщений, результат операции с тегами и текущее состояние клиента базы
данных
"""

from dataclasses import dataclass, field
from typing import Any
from config import GlobalConst, TagsSorting
from utils import MessageFilterBase, local_day_start
from db_models import DbMessageGroup, DbDialog


# noinspection PyUnresolvedReferences
# The filter keeps every field of the form of the Database tab (its own and the inherited ones, 14 in all): one
# attribute per control, so they are not grouped.
# Фильтр хранит все поля формы вкладки БД (свои и унаследованные, всего 14): по атрибуту на элемент формы, поэтому
# они не группируются.
@dataclass
class DbMessageSortFilter(MessageFilterBase):  # pylint: disable=too-many-instance-attributes
    """
    Sorting and filtering of message groups in the database
    Параметры сортировки и фильтра для групп сообщений в базе данных

    Attributes:
        selected_dialog_list: selected dialog IDs for filtering messages (as strings, as the form sends them)
        sorting_field: field to sort messages by (date or dialog)
        sort_order: sort order: descending (True) or ascending (False)
        tag_query: filter by message tags
        tag_match_all: the tag filter mode: every keyword must match (True, AND) or any (False, OR)
    The period, the text and the source chats are in `MessageFilterBase`.
    Период, текст и чаты-источники - в `MessageFilterBase`.
    """

    _selected_dialog_list: list[str] | None = None
    _sorting_field = None
    _sort_order: bool = False
    _tag_query: list[str] | None = None
    _tag_match_all: bool = False
    sort_by_date: str = 'by date'
    sort_by_title: str = 'by title'

    @property
    def selected_dialog_list(self) -> list[str] | None:
        """
        Returns a list of selected dialogs for filtering messages by dialogs
        Возвращает список выбранных диалогов для фильтрации сообщений по диалогам
        """
        return self._selected_dialog_list

    @selected_dialog_list.setter
    def selected_dialog_list(self, value: list[str]) -> None:
        """
        Sets the list of selected dialogs for filtering messages by dialogs
        Задает список выбранных диалогов для фильтрации сообщений по диалогам

        Args:
            value: selected dialog IDs
        """
        if value:
            self._selected_dialog_list = value
        else:
            self._selected_dialog_list = None

    @property
    def sorting_field(self) -> str | None:
        """
        Returns the field by which messages are sorted
        Возвращает поле, по которому сортируются сообщения
        """
        return self._sorting_field

    @sorting_field.setter
    def sorting_field(self, value: str) -> None:
        """
        Sets the field by which messages are sorted
        Задает поле, по которому сортируются сообщения
        """
        self._sorting_field = self.sort_by_date if value == '0' else self.sort_by_title

    @property
    def sort_order(self) -> bool:
        """
        Returns the sort order of messages by a specified field
        Возвращает порядок сортировки сообщений по заданному полю
        Returns:
            sort order
        """
        return self._sort_order

    @sort_order.setter
    def sort_order(self, value: str) -> None:
        """
        Sets the order of sorting messages by a specified field
        Устанавливает порядок сортировки сообщений по заданному полю

        Args:
            value: form data
        """
        self._sort_order = value != '0'

    @property
    def tag_query(self) -> list[str] | None:
        """
        Returns a list of filters by message tags
        Возвращает список фильтров по тегам сообщений
        Returns:
            message tag fragments
        """
        return self._tag_query

    @tag_query.setter
    def tag_query(self, value: str) -> None:
        """
        Sets a list of filters by message tags. The keywords are the parts between the separators (the spaces inside a
        part stay: `art ad` is one keyword); the edges are trimmed, the empty parts are dropped (an empty keyword would
        match every tag). No keywords: the filter is off.
        Устанавливает список фильтров по тегам сообщений. Ключевые слова - части между разделителями (пробелы внутри
        части сохраняются: `art ad` - одно слово); края обрезаются, пустые части отбрасываются (пустое слово совпало бы
        с любым тегом). Нет слов: фильтр выключен.

        Args:
            value: form data
        """
        keywords = [tag.strip() for tag in value.split(GlobalConst.tag_filter_separator)] if value else []
        self._tag_query = [keyword for keyword in keywords if keyword] or None

    @property
    def tag_match_all(self) -> bool:
        """
        Returns the mode of the tag filter: True - every keyword must match (AND), False - any keyword (OR)
        Возвращает режим фильтра по тегам: True - должны совпасть все слова (И), False - любое слово (ИЛИ)
        Returns:
            the AND mode
        """
        return self._tag_match_all

    @tag_match_all.setter
    def tag_match_all(self, value: str) -> None:
        """
        Sets the mode of the tag filter from the radio buttons of the form: '1' - AND, anything else (also a missing
        value) - OR, the default
        Устанавливает режим фильтра по тегам по радиокнопкам формы: '1' - И, все остальное (в том числе отсутствие
        значения) - ИЛИ, режим по умолчанию

        Args:
            value: form data
        """
        self._tag_match_all = value == '1'

    def set_default_filters(self) -> None:
        """
        Sets the default filters of the tab: the last `db_last_days_by_default` days (from the start of the local day),
        sorted by date, newest first (as the radio buttons of the filter form are set), no other filters.
        Устанавливает фильтры вкладки по умолчанию: последние `db_last_days_by_default` дней (с начала локального дня),
        сортировка по дате, сначала новые (как выставлены радиокнопки формы фильтра), других фильтров нет.
        """
        self._selected_dialog_list = None
        self.sorting_field = '0'  # by date / по дате
        self.sort_order = '1'  # descending / по убыванию
        self._date_from = local_day_start(GlobalConst.db_last_days_by_default)
        self._date_to = None
        self._message_query = None
        self._tag_query = None
        self._tag_match_all = False
        self._selected_source_list = None


@dataclass
class TagChange:
    """
    The result of a tag operation for the page
    Результат операции с тегами для страницы

    Attributes:
        changed: the number of message groups the operation really changed
        current_tags_select: SELECT string with the tags of the open message, None if the open message was
            not processed (the field of the page stays as it is)
        all_tags_select: SELECT string with all tags
    """

    changed: int
    current_tags_select: str | None
    all_tags_select: str


@dataclass
class DbCurrentState:
    """
    The current state of the database client
    Текущее состояние клиента базы данных

    Attributes:
        dialog_list: dialog list
        message_group_list: message group list
        selected_message_group_id: selected message group ID
        message_details: selected message details
        all_tags_list_sorting: sorting options for the list of all tags
    """

    dialog_list: list[DbDialog] = field(default_factory=list)
    message_group_list: list[DbMessageGroup] = field(default_factory=list)
    selected_message_group_id: str = ''
    message_details: dict[str, Any] | None = field(default_factory=dict)
    all_tags_list_sorting: dict = field(
        default_factory=lambda: TagsSorting.NAME_ASC.copy())  # pylint: disable=unnecessary-lambda
