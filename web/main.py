"""
The FastAPI application: lifespan, static files and routers. Run: `uvicorn web.main:app` (one worker, no --reload:
every start logs in to Telegram).
Приложение FastAPI: lifespan, статические файлы и роутеры. Запуск: `uvicorn web.main:app` (один воркер, без --reload:
каждый старт входит в Telegram).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from anyio import to_thread
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from config import GlobalConst, ProjectDirs, ensure_profile_selected
from telegram_handler import get_tg_handler
from database_handler import get_db_handler
from db_backup import backup_if_stale
from utils import clean_cache, status_messages
from web.deps import BASE_DIR
from web.errors import register_error_handlers
from web.middleware import OperationTracker, RequestGuard
from web.routers import service, telegram, database, tags


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """
    Create the handlers on startup (Telegram login is blocking, so it runs in a thread) and close Telegram
    on shutdown (the Flask `atexit` equivalent)
    Создает обработчики при старте (вход в Telegram блокирующий, поэтому выполняется в потоке) и закрывает Telegram
    при остановке (аналог Flask `atexit`)

    Yields:
        None: While the application is running
    """
    ensure_profile_selected()
    Path(ProjectDirs.media_dir).mkdir(parents=True, exist_ok=True)
    Path(ProjectDirs.cache_dir).mkdir(parents=True, exist_ok=True)
    # Old previews and videos are deleted at the start (the chat avatars are not touched)
    # Старые превью и видео удаляются при старте (аватарки чатов не трогаются)
    # The IDE wrongly requires the optional `now` argument here: a false warning
    # IDE ошибочно требует здесь необязательный аргумент `now`: ложное предупреждение
    # noinspection PyTypeChecker
    await to_thread.run_sync(clean_cache, Path(ProjectDirs.cache_dir), GlobalConst.cache_max_age_days)
    tg_handler = await to_thread.run_sync(get_tg_handler)
    try:
        await to_thread.run_sync(get_db_handler)
        # A copy of the database if the newest one is old (after the migrations, so the schema is up to date)
        # Копия базы, если самая новая устарела (после миграций, чтобы схема была актуальной)
        # The IDE wrongly requires the optional `now` argument here: a false warning
        # IDE ошибочно требует здесь необязательный аргумент `now`: ложное предупреждение
        # noinspection PyTypeChecker
        await to_thread.run_sync(
            backup_if_stale, Path(ProjectDirs.data_base_file), Path(ProjectDirs.data_base_dir) / 'backup',
            GlobalConst.db_backup_max_age_days, GlobalConst.db_backup_keep)
        # The handlers load the chat lists in their constructors (outside any request, so the request middleware does
        # not see it): mark that startup operation as finished, otherwise the spinner would stay
        # Обработчики загружают списки чатов в конструкторах (вне запроса, поэтому middleware запросов этого не видит):
        # отмечаем стартовую операцию завершенной, иначе крутилка останется
        status_messages.finish()
        yield
    finally:
        await to_thread.run_sync(tg_handler.close)


app = FastAPI(lifespan=lifespan)
register_error_handlers(app)
app.add_middleware(OperationTracker)
# Added last, so it is the outermost: a rejected request reaches nothing else
# Добавлен последним, поэтому он внешний: отклоненный запрос ничего больше не затрагивает
app.add_middleware(RequestGuard)
app.mount('/static', StaticFiles(directory=BASE_DIR / 'static'), name='static')
# The directory is created in lifespan, so it is not checked when the app is built
# Директория создается в lifespan, поэтому при создании приложения ее наличие не проверяется
app.mount(f'/{ProjectDirs.media_dir_name}', StaticFiles(directory=ProjectDirs.media_dir, check_dir=False),
          name='media_dir')
app.mount(f'/{ProjectDirs.cache_dir_name}', StaticFiles(directory=ProjectDirs.cache_dir, check_dir=False),
          name='cache_dir')
app.include_router(service.router)
app.include_router(telegram.router)
app.include_router(database.router)
app.include_router(tags.router)
