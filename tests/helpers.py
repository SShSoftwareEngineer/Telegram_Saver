"""
Helpers shared by the tests.
Вспомогательные функции, общие для тестов.
"""

from typing import Any
from starlette.testclient import httpx


# The test client answers with the response class of the HTTP library Starlette uses (`httpx2` here)
# Тестовый клиент отвечает классом ответа HTTP-библиотеки, которую использует Starlette (здесь `httpx2`)
def ui(response: httpx.Response) -> dict[str, Any]:
    """
    The updates of a successful response of the UI contract (`web/ui.py`) as one dict: element id -> new HTML, or the
    new `checked` state of a checkbox. A response with another body (an error) gives an empty dict, use `json()` there.
    Обновления успешного ответа контракта интерфейса (`web/ui.py`) одним словарем: id элемента -> новый HTML или новое
    состояние `checked` чек-бокса. Ответ с другим телом (ошибка) дает пустой словарь, для него нужен `json()`.

    Args:
        response: The response of the test client
    Returns:
        The `html` and `checked` sections merged into one dict
    """
    body = response.json()
    return {**body.get('html', {}), **body.get('checked', {})}
