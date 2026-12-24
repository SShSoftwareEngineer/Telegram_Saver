"""
Declarative schema of the page: every form control is declared once, together with its element type, and so is every
other ID of the page (the areas the server fills, the status bar, the action modes).
Декларативная схема страницы: каждый элемент управления формы объявлен один раз вместе с типом элемента, так же
объявлен каждый остальной ID страницы (области, которые заполняет сервер, строка статуса, режимы действий).

The ID is needed by the routes (the names of the submitted fields and the keys of the response), by the templates
(`id` and `name` of the element) and by the script (`js_config()`), so it is written here only.
ID нужен роутам (имена присланных полей и ключи ответа), шаблонам (`id` и `name` элемента) и скрипту (`js_config()`),
поэтому записан только здесь.

Field: the ID of a control (a `str` subclass); the element types `Radio`, `Input`, `Select`, `CheckboxList` extend it
Form: the base class of a form, builds the configuration for the script
The groups are the module-level instances (`tg_dialog_filter`, ..., `db_checkbox_list`, `tg_page`, ...,
`db_action_mode`); the templates get this module as `form_ctrl_cfg`.
"""

from typing import Any, ClassVar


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


GROUPS: dict[str, 'Form'] = {}


class Form:
    """
    The base class of a form or another group of the page IDs: its fields are the class attributes of the `Field`
    types, in the order of declaration. A group has a name (the name of its module-level instance); the script finds
    the configuration of a form by it (`UI.forms[name]`).
    Базовый класс формы или другой группы ID страницы: ее поля - атрибуты класса типов `Field`, в порядке объявления.
    У группы есть имя (имя ее экземпляра в модуле); по нему скрипт находит конфигурацию формы (`UI.forms[name]`).

    Attributes:
        name: The name of the group, the same as the name of its instance in this module
    """

    def __init__(self, name: str) -> None:
        """
        Creates the group and registers it by its name
        Создает группу и регистрирует ее по имени

        Args:
            name: The name of the group
        """
        self.name = name
        GROUPS[name] = self

    def ids(self) -> dict[str, str]:
        """
        The IDs of the fields by the names of the fields, in the order of declaration
        ID полей по именам полей, в порядке объявления
        """
        return {name: str(field) for name, field in vars(type(self)).items() if isinstance(field, Field)}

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
    dialog_type = Select('tg_dialog_type')
    dialog_title_query = Input('tg_title_query')
    folder = Select('tg_folder')
    folder_filter = Field('tg_folder_filter')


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


class TgPage(Form):
    """
    The areas of the Telegram tab that the server fills (the answer of a route) and their counters
    Области вкладки Telegram, которые заполняет сервер (ответ роута), и их счетчики
    """

    dialogs = Field('tg_dialogs')
    messages = Field('tg_messages')
    details = Field('tg_details')
    chats_count = Field('tg-chats-count')
    messages_count = Field('tg-messages-count')


class DbPage(Form):
    """
    The areas of the database tab that the server fills (the answer of a route) and their counter
    Области вкладки БД, которые заполняет сервер (ответ роута), и их счетчик
    """

    messages = Field('db_messages')
    details = Field('db_details')
    messages_count = Field('db-messages-count')


class StatusBar(Form):
    """
    The status bar: the current operation and the list of the reports (the script fills them from `/status`)
    Строка статуса: текущая операция и список отчетов (скрипт заполняет их из `/status`)
    """

    operation = Field('sb_operation')
    report = Field('sb_report')


class TgActionMode(Form):
    """
    The radio buttons of the action mode of the Telegram tab (the name of the group and the ID of each button)
    Радиокнопки режима действия вкладки Telegram (имя группы и ID каждой кнопки)
    """

    group = Field('tg_action_mode')
    save = Field('tg_action_mode_save')
    delete = Field('tg_action_mode_delete')
    save_delete = Field('tg_action_mode_save_delete')


class DbActionMode(Form):
    """
    The radio buttons of the action mode of the database tab (the name of the group and the ID of each button)
    Радиокнопки режима действия вкладки БД (имя группы и ID каждой кнопки)
    """

    group = Field('db_action_mode')
    export = Field('db_action_mode_export')
    delete = Field('db_action_mode_delete')
    export_delete = Field('db_action_mode_export_delete')


tg_dialog_filter = TgDialogFilter('tg_dialog_filter')
tg_message_filter = TgMessageFilter('tg_message_filter')
db_message_filter = DbMessageFilter('db_message_filter')
db_detail_tags = DbDetailTags('db_detail_tags')
tg_checkbox_list = TgCheckboxList('tg_checkbox_list')
db_checkbox_list = DbCheckboxList('db_checkbox_list')
tg_page = TgPage('tg_page')
db_page = DbPage('db_page')
status_bar = StatusBar('status_bar')
tg_action_mode = TgActionMode('tg_action_mode')
db_action_mode = DbActionMode('db_action_mode')


def ui_config() -> dict[str, dict[str, Any]]:
    """
    The data for the script, written into the page once (`const UI` in `index.html`): the configurations of the forms
    for the buttons (`UI.forms[name]`) and the IDs of the groups by the names of the fields (`UI.ids.<group>.<field>`)
    Данные для скрипта, записываются в страницу один раз (`const UI` в `index.html`): конфигурации форм для кнопок
    (`UI.forms[name]`) и ID групп по именам полей (`UI.ids.<группа>.<поле>`)

    Returns:
        The sections `forms` and `ids`
    """
    return {'forms': {name: group.js_config() for name, group in GROUPS.items()},
            'ids': {name: group.ids() for name, group in GROUPS.items()}}
