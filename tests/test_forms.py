"""
Tests of the form schema (`web/forms.py`): the configuration for the page script (`js_config`) keeps the contract with
`submitFormData` in `static/js/my_scripts.js`, the field is the ID string itself.
Тесты схемы форм (`web/forms.py`): конфигурация для скрипта страницы (`js_config`) сохраняет контракт с `submitFormData`
в `static/js/my_scripts.js`, поле само является строкой с ID.
"""

from collections import Counter
from fastapi.testclient import TestClient
from web import forms


def test_field_is_the_id_string() -> None:
    """The field works as its ID: a dictionary key, a text, an equal string / Поле работает как свой ID"""
    field = forms.db_message_filter.date_from
    assert field == 'db_mess_date_from'
    assert {field: 1}['db_mess_date_from'] == 1
    assert f'id="{field}"' == 'id="db_mess_date_from"'


def test_js_config_of_the_message_filter_groups_the_fields_by_type() -> None:
    """The fields go to the groups of their element types in the order of declaration / Поля по группам типов"""
    assert forms.db_message_filter.js_config() == {
        'radio': [{'id': 'db_mess_sort_field', 'name': 'db_mess_sort_field'},
                  {'id': 'db_mess_sort_order', 'name': 'db_mess_sort_order'},
                  {'id': 'db_tag_mode', 'name': 'db_tag_mode'}],
        'input': [{'id': 'db_mess_date_from', 'name': 'db_mess_date_from'},
                  {'id': 'db_mess_date_to', 'name': 'db_mess_date_to'},
                  {'id': 'db_message_query', 'name': 'db_message_query'},
                  {'id': 'db_tag_query', 'name': 'db_tag_query'}],
        'select': [{'id': 'db_dialog_select', 'name': 'db_dialog_select'},
                   {'id': 'db_source_select', 'name': 'db_source_select'}],
        'checkbox': [],
        'checkbox_list': []}


def test_field_without_a_type_is_not_collected_by_the_script() -> None:
    """The source filter block has an ID but is not a control: it is absent from `js_config` / Блока нет в js_config"""
    for form in (forms.tg_message_filter, forms.db_message_filter):
        collected = {item['id'] for group in form.js_config().values() for item in group if 'id' in item}
        assert form.source_filter not in collected


def test_checkbox_list_is_found_by_the_class_selector() -> None:
    """The checkbox list is found by the selector of its class, not by an ID / Список чек-боксов по селектору класса"""
    assert forms.tg_checkbox_list.js_config()['checkbox_list'] == [
        {'selector': 'input.tg-message-checkbox', 'name': 'tg-message-checkbox'}]
    assert forms.db_checkbox_list.js_config()['checkbox_list'] == [
        {'selector': 'input.db-message-checkbox', 'name': 'db-message-checkbox'}]


def test_database_checkboxes_are_declared_once() -> None:
    """The tag form and the messages list use the same checkbox class / Форма тегов и список используют один класс"""
    assert forms.db_detail_tags.db_checkbox_list is forms.db_checkbox_list.db_checkbox_list
    assert forms.db_detail_tags.js_config()['checkbox_list'] == forms.db_checkbox_list.js_config()['checkbox_list']


def all_groups() -> dict[str, forms.Form]:
    """All the form and page groups of the module by name / Все группы форм и страницы модуля по имени"""
    return {name: value for name, value in vars(forms).items() if isinstance(value, forms.Form)}


def test_ids_are_unique_across_all_groups() -> None:
    """One ID belongs to one element of the page: a repeat would break `getElementById` / Один ID - один элемент"""
    # The checkbox list of the database tab is shared by the tag form and the list on purpose: it is one class name
    # Список чек-боксов вкладки БД намеренно общий для формы тегов и списка: это одно имя класса
    ids = [str(field) for group in all_groups().values() for field in group.fields()
           if field is not forms.DB_MESSAGE_CHECKBOX]
    repeated = [name for name, count in Counter(ids).items() if count > 1]
    assert not repeated


def test_page_ids_are_on_the_page(client: TestClient) -> None:
    """The areas, the counters and the status bar of the schema are elements of the page / ID схемы есть на странице"""
    page = client.get('/').text
    for group in (forms.tg_page, forms.db_page, forms.status_bar):
        for field in group.fields():
            assert f'id="{field}"' in page, f'{field} is not on the page'


def test_action_modes_are_on_the_page(client: TestClient) -> None:
    """Each action mode radio button has its ID and the name of the group / У радиокнопки режима есть ID и имя группы"""
    page = client.get('/').text
    for mode in (forms.tg_action_mode, forms.db_action_mode):
        assert f'name="{mode.group}"' in page
        for button in mode.fields():
            if button is not mode.group:
                assert f'id="{button}"' in page, f'{button} is not on the page'


def test_group_name_is_the_name_of_its_instance() -> None:
    """The script finds a form by `name`: it is the name of the instance in the module / Имя группы - имя экземпляра"""
    for name, group in all_groups().items():
        assert group.name == name
    assert set(forms.GROUPS) == set(all_groups())


def test_ui_config_gives_the_script_the_forms_and_the_ids(client: TestClient) -> None:
    """The page has `const UI` before the page script, with the forms and the IDs by the names / UI на странице"""
    config = forms.ui_config()
    assert config['forms']['db_message_filter'] == forms.db_message_filter.js_config()
    assert config['ids']['status_bar'] == {'operation': 'sb_operation', 'report': 'sb_report'}
    assert config['ids']['db_message_filter']['dialog_select'] == 'db_dialog_select'
    page = client.get('/').text
    assert page.index('const UI = ') < page.index('js/my_scripts.js')
    assert '"sb_operation"' in page


def test_buttons_name_their_form(client: TestClient) -> None:
    """A button gives its form by the name, not by the configuration: the configuration is in `UI.forms` / По имени"""
    page = client.get('/').text
    assert "pressFormButton('db_message_filter', '/db_message_apply_filters', true)" in page
    assert "pressFormButton('tg_message_filter', '/tg_message_apply_filters', true)" in page
    assert "doTgAction('tg_checkbox_list')" in page
    assert "doDbAction('db_checkbox_list')" in page
    assert "'radio':" not in page.split('const UI = ')[0]
