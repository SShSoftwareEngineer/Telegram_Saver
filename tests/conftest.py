"""
Test infrastructure: no network, no Telegram, no real database or media files.
Тестовая инфраструктура: без сети, без Telegram, без настоящих базы данных и медиафайлов.

Every test runs in its own temporary directory: the paths in `ProjectDirs` (absolute) are replaced by paths inside it,
so a test never touches the real media, export or database. The Telegram handler is a fake object, the database
handler is real but works with a SQLite file in that directory.
Каждый тест выполняется в своей временной директории: пути в `ProjectDirs` (абсолютные) заменяются путями внутри нее,
поэтому тест никогда не трогает настоящие медиа, экспорт и базу данных. Обработчик Telegram - заглушка, обработчик БД -
настоящий, но работает с файлом SQLite в этой директории.
"""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles
import database_handler
import telegram_handler
import config
from config import HOST, PORT, ProjectDirs
from database_handler import DatabaseHandler
from tg_state import TgCurrentState, TgMessageSortFilter
from web.main import app

# The clients talk to the server address, otherwise the request guard rejects the default `testserver` host
# Клиенты обращаются к адресу сервера, иначе защита запросов отклонит хост `testserver` по умолчанию
# The address of the local test server, no TLS: a false warning of the IDE
# Адрес локального тестового сервера, без TLS: ложное предупреждение IDE
# noinspection HttpUrlsUsage
BASE_URL = f'http://{HOST}:{PORT}'


def _static_files(mount_name: str) -> StaticFiles:
    """
    Return the static files application mounted into the web application under the given name
    Возвращает приложение статических файлов, смонтированное в веб-приложение под заданным именем
    """
    for route in app.routes:
        if isinstance(route, Mount) and route.name == mount_name and isinstance(route.app, StaticFiles):
            return route.app
    raise LookupError(f'No static files mount named {mount_name}')


@pytest.fixture(name='work_dir', autouse=True)
def fixture_work_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """
    Temporary working directory with the folders the application expects.
    Временная рабочая директория с папками, которые ожидает приложение.
    """
    paths = {
        'media_dir': tmp_path / ProjectDirs.media_dir_name,
        'export_dir': tmp_path / ProjectDirs.export_dir.name,
        'cache_dir': tmp_path / ProjectDirs.cache_dir_name,
        'profile_dir': tmp_path,
        'telegram_settings_file': tmp_path / ProjectDirs.telegram_settings_file.name,
        'session_file': tmp_path / ProjectDirs.session_file.name,
        'profile_info_file': tmp_path / ProjectDirs.profile_info_file.name,
        'data_base_dir': tmp_path / ProjectDirs.data_base_dir.name,
        'data_base_file': tmp_path / ProjectDirs.data_base_dir.name / ProjectDirs.data_base_file.name,
    }
    for name, path in paths.items():
        monkeypatch.setattr(ProjectDirs, name, path)
    # A profile is selected (the lifespan refuses to start without one)
    # Профиль выбран (lifespan отказывается стартовать без него)
    monkeypatch.setattr(config, 'PROFILE', 'test')
    # The media files are served by a mount created when the application was imported: point it to the temp directory
    # Медиафайлы отдает монтирование, созданное при импорте приложения: направляем его в временную директорию
    for mount_name in ('media_dir', 'cache_dir'):
        static_files = _static_files(mount_name)
        monkeypatch.setattr(static_files, 'directory', paths[mount_name])
        monkeypatch.setattr(static_files, 'all_directories', [paths[mount_name]])
    paths['data_base_dir'].mkdir()
    paths['media_dir'].mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture(name='tg_handler')
def fixture_tg_handler() -> Iterator[SimpleNamespace]:
    """
    Fake TelegramHandler with the attributes the templates and lifespan use. It replaces the cached handler, so
    `get_tg_handler()` returns it and never creates a real client.
    Заглушка TelegramHandler с атрибутами, которые используют шаблоны и lifespan. Заменяет кэшированный обработчик,
    поэтому `get_tg_handler()` возвращает ее и не создает настоящий клиент.
    """
    # The real filter with the defaults, as the real handler sets it (the page shows its dates)
    # Настоящий фильтр с умолчаниями, как его задает настоящий обработчик (страница показывает его даты)
    message_filter = TgMessageSortFilter()
    message_filter.set_default_filters()
    fake = SimpleNamespace(
        me=SimpleNamespace(id=1),
        message_sort_filter=message_filter,
        dialog_sort_filter=MagicMock(),
        folder_list=[],
        load_dialogs=MagicMock(),
        current_state=TgCurrentState(),
        # Reading methods: the tests set the return values they need
        # Методы чтения: тесты задают нужные им возвращаемые значения
        get_dialog_list=MagicMock(return_value=[]),
        get_message_group_list=MagicMock(return_value=[]),
        get_message_detail=MagicMock(return_value=None),
        close=MagicMock(),
    )
    telegram_handler.TG_HANDLER_HOLDER.set(fake)  # type: ignore[arg-type]
    yield fake
    telegram_handler.TG_HANDLER_HOLDER.reset()


@pytest.fixture(name='db_handler')
def fixture_db_handler() -> Iterator[DatabaseHandler]:
    """
    Real DatabaseHandler on a temporary SQLite file (created relative to the temporary working directory).
    Настоящий DatabaseHandler на временном файле SQLite (создается относительно временной рабочей директории).
    """
    handler = DatabaseHandler()
    database_handler.DB_HANDLER_HOLDER.set(handler)
    yield handler
    database_handler.DB_HANDLER_HOLDER.reset()
    # The file must be released before pytest deletes the temporary directory (Windows)
    # Файл нужно освободить до того, как pytest удалит временную директорию (Windows)
    handler.session.close()
    handler.engine.dispose()


@pytest.fixture(name='client')
def fixture_client(request: pytest.FixtureRequest) -> Iterator[TestClient]:
    """
    TestClient inside `with`: the application lifespan runs. Server exceptions are re-raised into the test.
    TestClient внутри `with`: выполняется lifespan приложения. Исключения сервера пробрасываются в тест.
    """
    request.getfixturevalue('tg_handler')
    request.getfixturevalue('db_handler')
    with TestClient(app, base_url=BASE_URL) as test_client:
        yield test_client


@pytest.fixture(name='error_client')
def fixture_error_client(request: pytest.FixtureRequest) -> Iterator[TestClient]:
    """
    TestClient that returns the 500 response instead of re-raising the exception (to test the error handlers).
    TestClient, который возвращает ответ 500 вместо повторного выброса исключения (для проверки обработчиков ошибок).
    """
    request.getfixturevalue('tg_handler')
    request.getfixturevalue('db_handler')
    with TestClient(app, base_url=BASE_URL, raise_server_exceptions=False) as test_client:
        yield test_client
