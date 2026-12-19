"""
Declarative schema of the page forms: every form control is declared once, together with its element type.
Декларативная схема форм страницы: каждый элемент управления объявлен один раз вместе с типом элемента.

The ID of a control is needed by the routes (the names of the submitted fields and the keys of the response), by the
templates (`id` and `name` of the element) and by the script (`js_config()`), so it is written here only.
ID элемента управления нужен роутам (имена присланных полей и ключи ответа), шаблонам (`id` и `name` элемента) и
скрипту (`js_config()`), поэтому записан только здесь.

Field: the ID of a control (a `str` subclass); the element types `Radio`, `Input`, `Select`, `CheckboxList` extend it
Form: the base class of a form, builds the configuration for the script
The forms are the module-level instances (`tg_dialog_filter`, ..., `db_checkbox_list`); the templates get this module
as `form_ctrl_cfg`.
"""

from typing import ClassVar


class Field(str):
    """
    The ID of a form control: the field is the ID string itself, so it works as a dictionary key, as an argument of
    `form_str` and in a template. A field of the base class has no `kind`: the script does not collect it.
    ID элемента управления формы: поле само является строкой с ID, поэтому работает как ключ словаря, аргумент
    `form_str` и текст в шаблоне. У поля базового класса нет `kind`: скрипт его не собирает.

    Attributes:
        kind: The group of the script configuration (`js_config`) the field goes to, None if it is not collected
    """

    kind: ClassVar[str | None] = None

    def js_item(self) -> dict[str, str]:
        """
        The entry of the field in the script configuration
        Запись поля в конфигурации для скрипта
        """
        return {'id': str(self), 'name': str(self)}


class Radio(Field):
    """
    A group of radio buttons
    Группа радиокнопок
    """

    kind = 'radio'


class Input(Field):
    """
    A text, date or hidden input
    Текстовое поле, поле даты или скрытое поле
    """

    kind = 'input'


class Select(Field):
    """
    A drop-down or multiple-choice list
    Выпадающий список или список с множественным выбором
    """

    kind = 'select'


class CheckboxList(Field):
    """
    A list of checkboxes of the one class (the ID is the class name of the checkboxes)
    Список чек-боксов одного класса (ID - имя класса чек-боксов)
    """

    kind = 'checkbox_list'

    def js_item(self) -> dict[str, str]:
        """
        The entry of the list in the script configuration: the checked boxes are found by the class selector
        Запись списка в конфигурации для скрипта: отмеченные чек-боксы ищутся по селектору класса
        """
        return {'selector': f'input.{self}', 'name': str(self)}


class Form:
    """
    The base class of a form: its fields are the class attributes of the `Field` types, in the order of declaration
    Базовый класс формы: ее поля - атрибуты класса типов `Field`, в порядке объявления
    """

    def fields(self) -> list[Field]:
        """
        The fields of the form in the order of declaration
        Поля формы в порядке объявления
        """
        return [field for field in vars(type(self)).values() if isinstance(field, Field)]

    def js_config(self) -> dict[str, list[dict[str, str]]]:
        """
        The configuration of the controls of the form for the script (the form processing buttons), the field groups
        and the key names are the contract with `submitFormData` in `static/js/my_scripts.js`
        Конфигурация элементов управления формы для скрипта (кнопок обработки формы); группы полей и имена ключей -
        контракт с `submitFormData` в `static/js/my_scripts.js`

        Returns:
            The entries of the fields by groups
        """
        result: dict[str, list[dict[str, str]]] = {'radio': [], 'input': [], 'select': [], 'checkbox': [],
                                                   'checkbox_list': []}
        for field in self.fields():
            if field.kind is not None:
                result[field.kind].append(field.js_item())
        return result


# The checkboxes of the database messages list, used by the action bar and by the tag buttons
# Чек-боксы списка сообщений БД, используются панелью действий и кнопками тегов
DB_MESSAGE_CHECKBOX = CheckboxList('db-message-checkbox')


class TgDialogFilter(Form):
    """
    The filter of the Telegram dialogs / Фильтр диалогов Telegram
    """

    sorting_field = Radio('tg_sorting_field')
    sorting_order = Radio('tg_dial_sort_order')
    dialog_type = Radio('tg_dialog_type')
    dialog_title_query = Input('tg_title_query')


class TgMessageFilter(Form):
    """
    The filter of the Telegram messages / Фильтр сообщений Telegram
    """

    sorting_order = Radio('tg_mess_sort_order')
    date_from = Input('tg_mess_date_from')
    date_to = Input('tg_mess_date_to')
    message_query = Input('tg_message_query')
    source_select = Select('tg_source_select')
    source_filter = Field('tg_source_filter')


class DbMessageFilter(Form):
    """
    The filter of the database messages / Фильтр сообщений базы данных
    """

    dialog_select = Select('db_dialog_select')
    source_select = Select('db_source_select')
    source_filter = Field('db_source_filter')
    sorting_field = Radio('db_mess_sort_field')
    sorting_order = Radio('db_mess_sort_order')
    date_from = Input('db_mess_date_from')
    date_to = Input('db_mess_date_to')
    message_query = Input('db_message_query')
    tag_query = Input('db_tag_query')
    tag_mode = Radio('db_tag_mode')


class DbDetailTags(Form):
    """
    The tag controls of the database tab / Элементы управления тегами вкладки БД
    """

    edit_tag_name = Input('db_edit_tag_name')
    old_tag_name = Input('db_old_tag_name')
    curr_message_tags = Select('db_current_message_tags')
    all_detail_tags = Select('db_all_detail_tags')
    tag_sorting_field = Radio('db_tag_sorting_field')
    # The tag buttons act on the messages checked in the list of the database tab
    # Кнопки тегов действуют на сообщения, отмеченные в списке вкладки БД
    db_checkbox_list = DB_MESSAGE_CHECKBOX


class TgCheckboxList(Form):
    """
    The checkboxes of the Telegram messages list / Чек-боксы списка сообщений Telegram
    """

    tg_checkbox_list = CheckboxList('tg-message-checkbox')


class DbCheckboxList(Form):
    """
    The checkboxes of the database messages list / Чек-боксы списка сообщений базы данных
    """

    db_checkbox_list = DB_MESSAGE_CHECKBOX


tg_dialog_filter = TgDialogFilter()
tg_message_filter = TgMessageFilter()
db_message_filter = DbMessageFilter()
db_detail_tags = DbDetailTags()
tg_checkbox_list = TgCheckboxList()
db_checkbox_list = DbCheckboxList()
