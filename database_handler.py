"""
Database access: the handler of the SQLite database (the models are in `db_models`, the filter and the state in
`db_state`)
Доступ к базе данных: обработчик базы данных SQLite (модели в `db_models`, фильтр и состояние в `db_state`)
"""

from collections.abc import Iterable
from contextlib import contextmanager
from html import escape
from pathlib import Path
from typing import Any, Type, Iterator
from sqlalchemy import create_engine, select, asc, desc, and_, or_, update, delete, event, func
from sqlalchemy.orm import selectinload, Session
from config import ProjectDirs, GlobalConst, DialogTypes, MessageFileTypes, TagsSorting
from schema_migrations import migrate_database
from utils import ChatSource, LazyInstance, format_files_report, split_source_keys, status_messages, to_local
from db_models import (is_no_tags_name, Base, ModelType, message_group_tag_links, DbMessageGroup, DbTag, DbDialog,
                       DbDialogType, DbFile, DbFileType)
from db_state import DbMessageSortFilter, TagChange, DbCurrentState


LIKE_ESCAPE_CHAR = '\\'  # Escape character of the LIKE patterns / Символ экранирования в шаблонах LIKE


def escape_like(value: str) -> str:
    """
    Escapes the characters that have a special meaning in a LIKE pattern (%, _ and the escape character itself), so a
    search query is matched literally
    Экранирует символы, имеющие особый смысл в шаблоне LIKE (%, _ и сам символ экранирования), чтобы поисковый запрос
    сравнивался буквально

    Args:
        value: search query
    Returns:
        the query for use in a LIKE pattern with `escape=LIKE_ESCAPE_CHAR`
    """
    return (value.replace(LIKE_ESCAPE_CHAR, LIKE_ESCAPE_CHAR * 2)
            .replace('%', f'{LIKE_ESCAPE_CHAR}%').replace('_', f'{LIKE_ESCAPE_CHAR}_'))


def _unicode_lower(value: Any) -> Any:
    """
    Lower-cases a string for any alphabet (the SQLite built-in `lower()` handles only ASCII); other values stay as is
    Приводит строку к нижнему регистру для любого алфавита (встроенная `lower()` в SQLite умеет только ASCII);
    остальные значения не меняются
    """
    return value.lower() if isinstance(value, str) else value


class DatabaseHandler:
    """
    Handler of the database operations
    Обработчик операций с базой данных

    Attributes:
        all_dialogues_list: list of all database dialogs
        all_tags_list: list of all database tags
        message_sort_filter: current message filter
        current_state: current state of the database
    """

    all_dialogues_list: list[DbDialog]
    all_tags_list: list[DbTag]
    message_sort_filter: DbMessageSortFilter = DbMessageSortFilter()
    current_state: DbCurrentState = DbCurrentState()

    def upsert_record(self, model_class: Type[ModelType],
                      filter_fields: dict[str, Any],
                      update_fields: dict[str, Any]) -> ModelType:
        """
        Universal function for searching and updating/creating records in any database model
        Универсальная функция для поиска и обновления/создания записи в любой модели БД

        Args:
            model_class: model class in which to search/create a record
            filter_fields: fields for searching the record
            update_fields: fields for updating/creating the record
        Returns:
            the found or created/updated record
        """
        # Checking the record for existence / Проверяем запись на существование
        existing = self.session.query(model_class).filter_by(**filter_fields).first()
        if filter_fields and existing:
            # Updating an existing record / Обновляем существующую запись
            for key, value in update_fields.items():
                if hasattr(existing, key):
                    setattr(existing, key, value)
            return existing
        # Create a new record / Создаем новую запись
        new_record = model_class(**{**filter_fields, **update_fields})
        self.session.add(new_record)
        # Flush to get the ID if it's an autoincrement field
        # flush, чтобы получить ID, если поле автоинкрементное
        self.session.flush()
        return new_record

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """
        Context manager for a transaction: commit on success, rollback and re-raise on any exception.
        Контекстный менеджер транзакции: commit при успехе, rollback и повторный выброс при любом исключении.
        Yields:
            Session: the shared database session
        """
        try:
            yield self.session
            self.session.commit()
        except Exception:
            # Without a rollback the shared session stays in a failed state for all later requests
            # Без отката общая сессия остается в неработоспособном состоянии для всех следующих запросов
            self.session.rollback()
            raise

    def setup_database_connection(self) -> None:
        """
        Configuring SQLite database connection settings
        Настройка параметров подключения к базе данных SQLite
        """
        # Enforce foreign key constraints in SQLite / Включить проверку внешних ключей в SQLite
        # `_` (the connection record from SQLAlchemy) is unused and not in the docstring, `pylint` rejects it there:
        # a false warning of the IDE
        # `_` (запись соединения от SQLAlchemy) не используется и не описана в docstring, `pylint` отвергает ее там:
        # ложное предупреждение IDE
        # noinspection PyIncorrectDocstring
        @event.listens_for(self.engine, "connect")
        def set_sqlite_pragma(dbapi_conn: Any, _: Any) -> None:
            """
            Set the SQLite options of every new connection: foreign keys, a Unicode-aware `lower()`, WAL and caches
            Задает параметры SQLite каждого нового соединения: внешние ключи, `lower()` с поддержкой Unicode, WAL и кэши

            Args:
                dbapi_conn: The raw DBAPI connection
            """
            # SQLite `lower()` changes only ASCII letters, and SQLAlchemy renders `ilike` as `lower(a) LIKE lower(b)`.
            # Replace it with a Unicode-aware function, so the search ignores the case of Cyrillic text too.
            # `lower()` в SQLite меняет только ASCII-буквы, а SQLAlchemy превращает `ilike` в `lower(a) LIKE lower(b)`.
            # Заменяем ее функцией с поддержкой Unicode, чтобы поиск не зависел от регистра и у кириллицы.
            dbapi_conn.create_function('lower', 1, _unicode_lower, deterministic=True)
            cursor = dbapi_conn.cursor()
            # Enabling foreign key constraints
            # Включение проверки внешних ключей
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")  # Write-Ahead Logging / Журнал упреждающей записи
            cursor.execute("PRAGMA synchronous=NORMAL")  # Faster writes / Быстрее записи
            cursor.execute("PRAGMA cache_size=-64000")  # 64 MB of cache / 64MB кеша
            cursor.execute("PRAGMA temp_store=MEMORY")  # Временные данные в RAM
            cursor.close()

    def __init__(self) -> None:
        """
        Initializes the database handler by creating an engine, a session, and the necessary tables.
        Инициализирует обработчик базы данных, создавая движок, сессию и необходимые таблицы.
        """
        # SQLite creates the database file but not its folder (a fresh clone has no `database/`)
        # SQLite создает файл базы данных, но не его папку (в свежем клоне нет `database/`)
        Path(ProjectDirs.data_base_dir).mkdir(parents=True, exist_ok=True)
        # Creating database engine and session
        # check_same_thread=False: the session is created in one thread but used from the web server's thread pool;
        # access is serialized by a shared lock outside this class.
        # check_same_thread=False: сессия создается в одном потоке, а используется из пула потоков веб-сервера;
        # доступ сериализуется общим замком вне этого класса.
        # The schema first: a new database gets its tables, an old one gets the pending migrations (with a backup copy)
        # Сначала схема: новая база получает таблицы, старая - недостающие миграции (с резервной копией)
        migrate_database(Base.metadata)
        self.engine = create_engine(f'sqlite:///{ProjectDirs.data_base_file}',
                                    connect_args={'check_same_thread': False})
        self.setup_database_connection()
        self.session = Session(self.engine)
        # Checking the availability of data in the static table with dialogue types and adding them if necessary.
        # Проверяем наличие данных в статической таблице с типами диалогов и добавляем их при необходимости
        for dialog_type in DialogTypes:
            self.upsert_record(DbDialogType, {'dialog_type_id': dialog_type.value}, {'name': dialog_type.name})
        # Checking the availability of data in the static table with file types and adding them if necessary.
        # Проверяем наличие данных в статической таблице с типами файлов и добавляем их при необходимости
        for file_type in MessageFileTypes:
            self.upsert_record(DbFileType, {'file_type_id': file_type.type_id},
                               {'name': file_type.name, 'alt_text': file_type.alt_text,
                                'default_ext': file_type.default_ext, 'sign': file_type.sign})
        # Reset the “marked” flag for all message groups when the application starts.
        # Сбрасываем флаг "отмечена" у всех групп сообщений при старте приложения
        stmt = update(DbMessageGroup).values(selected=False)
        self.session.execute(stmt)
        # Save changes to the database / Сохраняем изменения в базе данных
        self.session.commit()
        # Get a list of saved dialogs from the database / Получаем список сохраненных диалогов из базы данных
        self.all_dialogues_list = self.get_dialog_list()
        # Get a list of all tags from the database / Получаем список всех тегов из базы данных
        self.current_state.all_tags_list_sorting = TagsSorting.NAME_ASC
        self.all_tags_list = self.get_all_tag_list()
        # Set the current state of the database client / Устанавливаем текущее состояние клиента базы данных
        self.current_state.dialog_list = list(self.all_dialogues_list)
        # The handler's own message filter with the defaults (the last days, sorted by date), like the Telegram handler;
        # the form of the tab shows its dates, so the first "Apply" does not load the whole archive. The list of
        # messages stays empty until the filter is applied.
        # Собственный фильтр сообщений обработчика с умолчаниями (последние дни, сортировка по дате), как у обработчика
        # Telegram; форма вкладки показывает его даты, поэтому первое «Apply» не загрузит весь архив. Список сообщений
        # пуст, пока фильтр не применен.
        self.message_sort_filter = DbMessageSortFilter()
        self.message_sort_filter.set_default_filters()
        self.current_state.message_group_list = []

    def get_dialog_list(self) -> list[DbDialog]:
        """
        Getting a list of dialogs available in the database, taking into account filters and sorting
        Получение списка диалогов, имеющихся в БД с учетом фильтров и сортировки
        """
        # Getting the IDs of all dialogs / Получаем множество ID всех диалогов
        all_dialogs_id = set(self.session.execute(select(DbDialog.dialog_id)).scalars().all())
        # Getting a set of dialog IDs that are referenced in message groups
        # Получаем множество ID диалогов, на которые есть ссылки в группах сообщений
        referenced_dialogs_id = set(self.session.execute(select(DbMessageGroup.dialog_id).distinct()).scalars().all())
        # Find unused dialogs / Находим не используемые диалоги
        unused_dialogs_id = all_dialogs_id - referenced_dialogs_id
        # Deleting unused dialogs / Удаляем неиспользуемые диалоги
        if unused_dialogs_id:
            delete_stmt = delete(DbDialog).where(DbDialog.dialog_id.in_(unused_dialogs_id))
            self.session.execute(delete_stmt)
            self.session.commit()
        # Getting the remaining dialogs with filters and sorting applied
        # Получаем оставшиеся диалоги с учетом фильтров и сортировки
        select_stmt = select(DbDialog).order_by(asc(DbDialog.title))
        query_result = self.session.execute(select_stmt).scalars().all()
        return list(query_result)

    def get_all_tag_list(self) -> list[DbTag]:
        """
        Get a list of all tags available in the database, taking into account the sorting specified in
                                                                                        current_state.sorting_tags
        Получение списка всех тегов, имеющихся в БД с учетом сортировки, установленной в current_state.sorting_tags
        """
        # Updating tag usage rates / Обновляем частоту использования тегов
        update_stmt = (update(DbTag).values(
            usage_count=select(func.count())  # pylint: disable=not-callable
            .select_from(message_group_tag_links)
            .where(message_group_tag_links.c.tag_id == DbTag.id)
            .scalar_subquery())
                       .where(DbTag.id.isnot(None))
                       )
        self.session.execute(update_stmt)
        # Remove tags that are not used / Удаляем теги, которые не используются
        self.session.query(DbTag).filter(DbTag.usage_count == 0).delete()
        # Save changes to the database / Сохраняем изменения в базе данных
        self.session.commit()
        # Define the field for sorting / Определяем поле для сортировки
        sort_field = getattr(DbTag, self.current_state.all_tags_list_sorting['field'])
        # Define the sorting direction / Определяем направление сортировки
        if self.current_state.all_tags_list_sorting['order'] == 'asc':
            sort_expr = asc(sort_field)
        else:
            sort_expr = desc(sort_field)
        select_stmt = (
            select(DbTag)
            .group_by(DbTag.name)
            .order_by(sort_expr, DbTag.name)  # Secondary sorting by name / Вторичная сортировка по имени
        )
        query_result = self.session.execute(select_stmt).scalars().all()
        return list(query_result)

    def get_all_tags_select(self) -> str:
        """
        The content of the list of all tags for the page: the special "(No tags)" item (ID 0, bold, always the first
        one, whatever the sorting is), then the tags of `all_tags_list`. The item is not a tag of the database: it
        only goes to the tag filter.
        Содержимое списка всех тегов для страницы: особый пункт «(No tags)» (ID 0, жирный, всегда первый, при любой
        сортировке), затем теги из `all_tags_list`. Пункт не тег БД: он только переносится в фильтр по тегам.
        """
        no_tags_option = (f'<option value="{GlobalConst.no_tags_id}" class="no-tags-option" '
                          f'title="Not a tag: in the filter it adds the messages without tags to the result" >'
                          f'{escape(GlobalConst.no_tags_name)}</option>')
        tag_options = self.get_select_content_string(self.all_tags_list, 'id', 'name')
        return f'{no_tags_option}\n{tag_options}' if tag_options else no_tags_option

    def get_message_group_list(self) -> list[DbMessageGroup]:
        """
        Getting a list of message groups based on filters and sorting
        Получение списка групп сообщений с учетом фильтров и сортировки
        """
        # We uncheck the “marked” flag for all message groups / Сбрасываем флаг "отмечено" у всех групп сообщений
        update_stmt = update(DbMessageGroup).values(selected=False)
        self.session.execute(update_stmt)
        # Save changes to the database / Сохраняем изменения в базе данных
        self.session.commit()
        # Generating a query taking into account filters and sorting / Формируем запрос с учетом фильтров и сортировки
        # The files of the groups are loaded by one more query for the whole list: the list shows the files summary
        # line, which is formed from their type IDs (not stored)
        # Файлы групп подгружаются еще одним запросом на весь список: список показывает строку-резюме файлов,
        # которая формируется по ID их типов (не хранится)
        select_stmt = select(DbMessageGroup).options(selectinload(DbMessageGroup.files))
        # Filter by selected dialogs / Фильтр по выбранным диалогам
        selected_dialogs = self.message_sort_filter.selected_dialog_list
        if selected_dialogs:
            select_stmt = select_stmt.where(DbMessageGroup.dialog_id.in_(selected_dialogs))
        # Filter by the chats the messages were forwarded from: by the chat ID, or by the name of an author without ID
        # Фильтр по чатам, из которых пересланы сообщения: по ID чата или по имени автора без ID
        selected_sources = self.message_sort_filter.selected_source_list
        if selected_sources:
            source_ids, source_names = split_source_keys(selected_sources)
            select_stmt = select_stmt.where(or_(
                DbMessageGroup.source_chat_id.in_(source_ids),
                and_(DbMessageGroup.source_chat_id.is_(None), DbMessageGroup.source_chat_title.in_(source_names))))
        # Filter by date from and to / Фильтр по дате от и до
        if self.message_sort_filter.date_from:
            select_stmt = select_stmt.where(DbMessageGroup.date >= self.message_sort_filter.date_from)
        if self.message_sort_filter.date_to:
            select_stmt = select_stmt.where(DbMessageGroup.date <= self.message_sort_filter.date_to)
        # Filter by message text / Фильтр по текстам сообщений
        message_query = self.message_sort_filter.message_query
        if message_query:
            select_stmt = select_stmt.where(DbMessageGroup.plain_text.ilike(
                f'%{escape_like(message_query)}%', escape=LIKE_ESCAPE_CHAR))
        # Filter by message tags / Фильтр по тегам сообщений
        # The special keyword "(No tags)" adds the messages without tags to the result of the other keywords (or is the
        # whole result if it is alone); it is not searched in the tag names
        # Особое слово «(No tags)» добавляет к результату остальных слов сообщения без тегов (или само является всем
        # результатом, если оно одно); в именах тегов оно не ищется
        tag_keywords = [keyword for keyword in self.message_sort_filter.tag_query or []
                        if not is_no_tags_name(keyword)]
        with_untagged = len(tag_keywords) < len(self.message_sort_filter.tag_query or [])
        if tag_keywords or with_untagged:
            # Create a list of expressions with conditions for searching for key phrases in tags (a part of a tag,
            # `%`, `_` and `\` are ordinary characters, like in the search by message text)
            # Создаем список выражений с условиями для поиска ключевых фраз в тегах (часть тега, `%`, `_` и `\` -
            # обычные символы, как в поиске по тексту сообщений)
            # One condition per keyword: the message has a tag that contains the keyword. OR: any keyword is enough;
            # AND: every keyword must match some tag of the message (not necessarily the same one)
            # Одно условие на слово: у сообщения есть тег, содержащий слово. ИЛИ: достаточно любого слова;
            # И: каждое слово должно совпасть с каким-либо тегом сообщения (не обязательно с одним и тем же)
            tag_conditions = [DbMessageGroup.tags.any(DbTag.name.ilike(f'%{escape_like(keyword)}%',
                                                                       escape=LIKE_ESCAPE_CHAR))
                              for keyword in tag_keywords]
            if tag_conditions:
                tag_filter = and_(*tag_conditions) if self.message_sort_filter.tag_match_all else or_(*tag_conditions)
                # With "(No tags)" the untagged messages are added whatever the mode is
                # С «(No tags)» сообщения без тегов добавляются при любом режиме
                select_stmt = select_stmt.where(or_(tag_filter, ~DbMessageGroup.tags.any()) if with_untagged
                                                else tag_filter)
            else:
                select_stmt = select_stmt.where(~DbMessageGroup.tags.any())
        # Sort by dialogues / Сортировка по диалогам
        if self.message_sort_filter.sorting_field == self.message_sort_filter.sort_by_title:
            select_stmt = select_stmt.join(DbDialog).order_by(
                DbDialog.title.desc() if self.message_sort_filter.sort_order else DbDialog.title.asc(),
                DbMessageGroup.date.desc())
        # Sort by date / Сортировка по дате
        if self.message_sort_filter.sorting_field == self.message_sort_filter.sort_by_date:
            select_stmt = select_stmt.order_by(
                DbMessageGroup.date.desc() if self.message_sort_filter.sort_order else DbMessageGroup.date.asc())
        query_result = self.session.execute(select_stmt).scalars().all()
        status_messages.mess_update('Loading chats from the database',
                                    f'{len(query_result)} chats loaded from the database', True)
        return list(query_result)

    def get_source_list(self) -> list[ChatSource]:
        """
        The chats the saved messages were forwarded from ("Saved Messages"), without repeats, the chat the newest
        message was forwarded from is first (as in Telegram). If a chat was saved under different titles (renamed),
        the title of its newest message is taken.
        Чаты, из которых пересланы сохраненные сообщения («Избранное»), без повторов, первым идет чат, из которого
        пересылали последний раз (как в Telegram). Если чат сохранен под разными названиями (переименован), берется
        название его самого нового сообщения.
        Returns:
            the sources
        """
        stmt = (select(DbMessageGroup.source_chat_id, DbMessageGroup.source_chat_title)
                .where(or_(DbMessageGroup.source_chat_id.is_not(None), DbMessageGroup.source_chat_title.is_not(None)))
                .order_by(DbMessageGroup.date.desc()))
        sources: dict[str, ChatSource] = {}
        for chat_id, title in self.session.execute(stmt).all():
            source = ChatSource(chat_id, title or '')
            if source.key not in sources and (chat_id is not None or title):
                sources[source.key] = source
        return list(sources.values())

    def drop_missing_source_filter(self) -> None:
        """
        Resets the filter by the source chat if the chat has no saved messages any more (after a deletion): the filter
        list no longer has it, so the selection must not stay on the server and hide everything
        Сбрасывает фильтр по чату-источнику, если у чата не осталось сохраненных сообщений (после удаления): в списке
        фильтра его уже нет, поэтому выбор не должен оставаться на сервере и скрывать все
        """
        selected = self.message_sort_filter.selected_source_list
        if selected:
            existing = {source.key for source in self.get_source_list()}
            self.message_sort_filter.selected_source_list = [key for key in selected if key in existing]

    @staticmethod
    def get_select_content_string(db_object_list: list, value: str, visible_text: str) -> str:
        """
        Formats a string for a tag in HTML format for the content of <select>
        Формирует строку для тега в HTML формате для содержимого <select>
        """
        if not db_object_list:
            return ''
        # The values (dialog titles, tag names) are escaped: the string goes to the page as HTML
        # Значения (названия диалогов, имена тегов) экранируются: строка попадает на страницу как HTML
        result = '\n'.join(
            [f'<option value="{escape(str(getattr(db_object, value)))}" >'
             f'{escape(str(getattr(db_object, visible_text)))}</option>'
             for db_object in db_object_list])
        return result

    def get_message_detail(self, message_group_id: str) -> dict:
        """
        Getting message by dialog ID and message group ID
        Получение сообщения по id диалога и id группы сообщений

        Args:
            message_group_id: message group ID
        Returns:
            message details
        """
        # Get the current group of messages by id / Получаем текущую группу сообщений по id
        current_message_group = self.session.query(DbMessageGroup).filter(
            DbMessageGroup.grouped_id == message_group_id).one()
        db_details: dict[str, Any]
        db_details = {'dialog_id': current_message_group.dialog_id,
                      'dialog_title': current_message_group.dialog.title,
                      'message_group_id': message_group_id,
                      'date': current_message_group.date,
                      'html': current_message_group.html if current_message_group.html else '',
                      'files': current_message_group.files,
                      'files_report': format_files_report(
                          db_file.file_type_id for db_file in current_message_group.files),
                      'source_id': current_message_group.source_chat_id,
                      'source_title': (ChatSource(current_message_group.source_chat_id,
                                                  current_message_group.source_chat_title or '').label
                                       if current_message_group.source_chat_id is not None
                                       or current_message_group.source_chat_title else ''),
                      'tags': current_message_group.tags if current_message_group.tags else []}
        db_details['existing_files'] = [db_file for db_file in (db_details.get('files') or []) if db_file.is_exists()]
        # The files that are in the database but not on the disk (the HTML file of the message is restored by the
        # maintenance and is not shown): the page tells about them instead of a silent skip
        # Файлы, которые есть в базе данных, но нет на диске (HTML файл сообщения восстанавливает сервисное
        # обслуживание, он не показывается): страница сообщает о них вместо молчаливого пропуска
        db_details['missing_files'] = [db_file for db_file in (db_details.get('files') or [])
                                       if not db_file.is_exists()
                                       and db_file.file_type_id != MessageFileTypes.CONTENT.type_id]
        message_date = db_details.get('date')
        message_date_str = ''
        if message_date is not None:
            message_date_str = to_local(message_date).strftime(GlobalConst.message_datetime_format)
        status_messages.mess_update(
            f'Loading details of message "{message_date_str}" in chat "{db_details.get('dialog_title')}"',
            'Message details loaded', True)
        return db_details

    def message_group_exists(self, grouped_id: str) -> bool:
        """
        Checks whether a group of messages with the specified grouped_id exists
        Проверяет, существует ли группа сообщений с заданным grouped_id

        Args:
            grouped_id: message group ID
        Returns:
            True if the message group exists, False otherwise
        """
        stmt = select(DbMessageGroup).filter(DbMessageGroup.grouped_id == grouped_id)
        query_result = bool(self.session.execute(stmt).scalars().first())
        return query_result

    def get_file_list_by_extension(self, file_ext: list) -> list[str]:
        """
        Gets a list of files with specified extensions from the database
        Получает из базы данных список файлов с заданными расширениями

        Args:
            file_ext: list of file extensions
        Returns:
            list of file paths
        """
        stmt = select(DbFile.file_path).filter(or_(*[DbFile.file_path.endswith(ext) for ext in file_ext]))
        query_result = self.session.execute(stmt).scalars().all()
        return list(query_result)

    def get_file_by_local_path(self, local_path: str) -> dict[str, Any] | None:
        """
        Gets a file object from the database via a local path
        Получает из базы данных объект файл по локальному пути

        Args:
            local_path: local file path
        Returns:
            file information dictionary or None if not found
        """
        stmt = select(DbFile).filter(DbFile.file_path == local_path)
        query_result = self.session.execute(stmt).scalars().first()
        db_file_info = None
        if query_result:
            db_file_info = {'dialog_id': query_result.message_group.dialog_id,
                            'message_id': query_result.message_id,
                            'file_path': query_result.file_path,
                            'size': query_result.size,
                            'file_type_id': query_result.file_type_id, }
        return db_file_info

    def _get_message_groups(self, message_group_ids: Iterable[str]) -> list[DbMessageGroup]:
        """
        Gets the message groups by their IDs. A repeated ID counts once; an ID of a group that does not exist (for
        example, the page was not refreshed after the group was deleted) is skipped.
        Получает группы сообщений по их ID. Повторяющийся ID учитывается один раз; ID несуществующей группы (например,
        страница не обновилась после удаления группы) пропускается.

        Args:
            message_group_ids: message group IDs
        """
        unique_ids = list(dict.fromkeys(message_group_ids))
        if not unique_ids:
            return []
        stmt = select(DbMessageGroup).where(DbMessageGroup.grouped_id.in_(unique_ids))
        return list(self.session.execute(stmt).scalars().all())

    def _attach_tag(self, message_group: DbMessageGroup, tag_name: str) -> bool:
        """
        Adds a tag to a message group, creating the tag if it does not exist. It does not commit: the caller owns the
        transaction.
        Добавляет тег к группе сообщений, создавая тег, если его нет.
        Не делает commit: транзакцией управляет вызывающий.

        Args:
            message_group: message group
            tag_name: tag name
        Returns:
            True if the tag was added, False if the group already had it
        """
        tag = self.session.query(DbTag).filter(DbTag.name == tag_name).first()
        # Add the tag to the database if it is not there / Добавляем тег в базу данных, если его там нет
        if not tag:
            tag = DbTag(name=tag_name)
            self.session.add(tag)
            self.session.flush()
        # Link the tag with the group if it is not linked yet / Связываем тег с группой, если еще не связан
        if tag not in message_group.tags:
            message_group.tags.append(tag)
            tag.usage_count += 1
            return True
        return False

    def _detach_tag(self, message_group: DbMessageGroup, tag_name: str) -> bool:
        """
        Removes a tag from a message group if the group has it. It does not commit: the caller owns the transaction.
        Удаляет тег из группы сообщений, если он в ней есть. Не делает commit: транзакцией управляет вызывающий.

        Args:
            message_group: message group
            tag_name: tag name
        Returns:
            True if the tag was removed, False if the group did not have it
        """
        tag = self.session.query(DbTag).filter(DbTag.name == tag_name).first()
        if tag and tag in message_group.tags:
            message_group.tags.remove(tag)
            tag.usage_count -= 1
            return True
        return False

    def _tag_change(self, processed_groups: list[DbMessageGroup], changed: int, current_group_id: str) -> TagChange:
        """
        Builds the result of a tag operation. The tags of the open message are returned only if it was among the
        processed groups (otherwise the field of the page stays as it is). The list of all tags is refreshed: it
        recounts the usage and removes unused tags.
        Формирует результат операции с тегами. Теги открытого сообщения возвращаются, только если оно было среди
        обработанных групп (иначе поле страницы остается как есть). Список всех тегов обновляется: пересчитывается
        использование и удаляются неиспользуемые теги.

        Args:
            processed_groups: the groups the operation looked at (checked, or having the tag)
            changed: the number of groups the operation really changed
            current_group_id: ID of the message open in the details ('' if closed)
        """
        current_group = next((group for group in processed_groups if group.grouped_id == current_group_id), None)
        current_tags_select = (self.get_select_content_string(current_group.tags, 'id', 'name')
                               if current_group else None)
        self.all_tags_list = self.get_all_tag_list()
        return TagChange(changed, current_tags_select, self.get_all_tags_select())

    def add_tag_to_message_groups(self, tag_name: str, message_group_ids: Iterable[str],
                                  current_group_id: str = '') -> TagChange:
        """
        Adds a tag to the specified groups of messages (one transaction for all of them)
        Добавляет тег к заданным группам сообщений (одна транзакция на все группы)

        Args:
            tag_name: tag name
            message_group_ids: IDs of the groups (the checked messages)
            current_group_id: ID of the message open in the details ('' if closed)
        Returns:
            the number of groups that got the tag, the select strings to update
        """
        changed = 0
        with self.transaction():
            groups = self._get_message_groups(message_group_ids)
            for message_group in groups:
                changed += self._attach_tag(message_group, tag_name)
        return self._tag_change(groups, changed, current_group_id)

    def remove_tag_from_message_groups(self, tag_name: str, message_group_ids: Iterable[str],
                                       current_group_id: str = '') -> TagChange:
        """
        Removes a tag from the specified groups of messages (one transaction for all of them)
        Удаляет тег из заданных групп сообщений (одна транзакция на все группы)

        Args:
            tag_name: tag name
            message_group_ids: IDs of the groups (the checked messages)
            current_group_id: ID of the message open in the details ('' if closed)
        Returns:
            the number of groups that lost the tag, the select strings to update
        """
        changed = 0
        with self.transaction():
            groups = self._get_message_groups(message_group_ids)
            for message_group in groups:
                changed += self._detach_tag(message_group, tag_name)
        return self._tag_change(groups, changed, current_group_id)

    def update_tag_from_message_groups(self, old_tag_name: str, new_tag_name: str,
                                       message_group_ids: Iterable[str], current_group_id: str = '') -> TagChange:
        """
        Changes the specified tag in the specified groups of messages that have it (one transaction for all of them:
        either all the removals of the old tag and the additions of the new one happen, or none)
        Изменяет заданный тег в заданных группах сообщений, где он есть (одна транзакция на все группы: либо все
        удаления старого тега и добавления нового выполняются, либо ни одно)

        Args:
            old_tag_name: old tag name
            new_tag_name: new tag name
            message_group_ids: IDs of the groups (the checked messages)
            current_group_id: ID of the message open in the details ('' if closed)
        Returns:
            the number of groups where the tag was changed, the select strings to update
        """
        changed = 0
        with self.transaction():
            groups = self._get_message_groups(message_group_ids)
            for message_group in groups:
                # Change the tag only if the group has it / Изменяем тег, только если он есть в группе
                if any(tag.name == old_tag_name for tag in message_group.tags):
                    self._detach_tag(message_group, old_tag_name)
                    self._attach_tag(message_group, new_tag_name)
                    changed += 1
        return self._tag_change(groups, changed, current_group_id)

    def update_tag_everywhere(self, old_tag_name: str, new_tag_name: str, current_group_id: str = '') -> TagChange:
        """
        Updates the tag in all message groups where it is used, whether the messages are checked or not (one
        transaction for all groups)
        Обновляет тег во всех группах сообщений, где он используется, отмечены сообщения или нет (одна транзакция на все
        группы)

        Args:
            old_tag_name: old tag name
            new_tag_name: new tag name
            current_group_id: ID of the message open in the details ('' if closed)
        Returns:
            the number of groups where the tag was renamed, the select strings to update (the tags of the
                open message only if it had the tag)
        """
        # Rename the tag in all message groups where it is used
        # Переименовываем тег во всех группах сообщений, где он используется
        with self.transaction():
            stmt = select(DbMessageGroup).filter(DbMessageGroup.tags.any(name=old_tag_name))
            groups = list(self.session.execute(stmt).scalars().all())
            for message_group in groups:
                self._detach_tag(message_group, old_tag_name)
                self._attach_tag(message_group, new_tag_name)
        return self._tag_change(groups, len(groups), current_group_id)


# The DatabaseHandler instance is created lazily on the first get_db_handler() call, not on module import:
# the constructor opens the database, creates tables and writes reference data.
# Экземпляр DatabaseHandler создается лениво, при первом вызове get_db_handler(), а не при импорте модуля:
# конструктор открывает базу данных, создает таблицы и записывает справочные данные.
# The holder makes two threads create one handler, not two / Держатель не дает двум потокам создать два обработчика
DB_HANDLER_HOLDER = LazyInstance(DatabaseHandler)


def get_db_handler() -> DatabaseHandler:
    """
    Returns the shared DatabaseHandler, creating it on the first call.
    Возвращает общий DatabaseHandler, создавая его при первом вызове.
    Returns:
        the single instance for working with the database
    """
    return DB_HANDLER_HOLDER.get()


if __name__ == '__main__':
    pass
