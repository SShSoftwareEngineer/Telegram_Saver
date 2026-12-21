"""
Database models: the SQLAlchemy tables of the archive (message groups, dialogs, tags, files) and their helpers
Модели базы данных: таблицы SQLAlchemy архива (группы сообщений, диалоги, теги, файлы) и их вспомогательные средства
"""

from datetime import datetime, timezone
from pathlib import Path
# List - necessary for relationships
# List нужен для relationship
from typing import List, TypeVar
from sqlalchemy import BigInteger, Integer, ForeignKey, Text, String, Table, Column, Boolean, DateTime
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator
from config import ProjectDirs, GlobalConst, TableNames
from utils import to_local, to_utc


def is_no_tags_name(name: str) -> bool:
    """
    True if the name is the special "(No tags)" name (ignoring spaces around and the case): such a tag cannot be created
    Истина, если имя - особое «(No tags)» (без учета пробелов по краям и регистра): такой тег создать нельзя
    """
    return name.strip().casefold() == GlobalConst.no_tags_name.casefold()


class UtcDateTime(TypeDecorator):  # pylint: disable=too-many-ancestors,abstract-method
    """
    Date and time stored in UTC. SQLite keeps a date as a string without a time zone, so the value is converted to UTC
    on write (a naive datetime is local time, as in Python) and comes back as an aware datetime in UTC. It works for the
    values of the query filters too (they are bound through the same type).
    Дата и время, хранимые в UTC. SQLite хранит дату строкой без часового пояса, поэтому при записи значение переводится
    в UTC (наивная дата-время - локальное время, как в Python), а читается как aware дата-время в UTC. Работает и для
    значений фильтров запросов (они передаются через тот же тип).
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        """
        Convert a value to UTC before writing to the database
        Переводит значение в UTC перед записью в БД

        Args:
            value: Date and time (naive means local time)
            dialect: SQLAlchemy dialect (not used)
        Returns:
            The aware value in UTC, or None
        """
        return to_utc(value) if value is not None else None

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        """
        Mark a value read from the database as UTC
        Помечает значение, прочитанное из БД, как UTC

        Args:
            value: Date and time as read from the database
            dialect: SQLAlchemy dialect (not used)
        Returns:
            The aware value in UTC, or None
        """
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def utc_now() -> datetime:
    """
    Current moment as an aware datetime in UTC (a column default)
    Текущий момент как aware дата-время в UTC (значение столбца по умолчанию)
    """
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):  # pylint: disable=too-few-public-methods
    """
    A declarative class for creating tables in the database
    Декларативный класс для создания таблиц в базе данных
    """

    # Every `Mapped[datetime]` column is stored in UTC / Каждый столбец `Mapped[datetime]` хранится в UTC
    type_annotation_map = {datetime: UtcDateTime}


# TypeVar for model classes, bound to Base / TypeVar для классов моделей, ограничен классом Base
ModelType = TypeVar('ModelType', bound=Base)  # pylint: disable=invalid-name

# Table implementing a many-to-many relationship between the MessageGroup and DbTag tables
# Таблица, реализующая отношение «многие-ко-многим» к таблицам «MessageGroup» и «DbTag»
message_group_tag_links = Table(
    TableNames.message_group_tag_links, Base.metadata,
    Column('message_group_id', String,
           ForeignKey(f'{TableNames.message_groups}.grouped_id'), primary_key=True),
    Column('tag_id', Integer,
           ForeignKey(f'{TableNames.tags}.id'), primary_key=True)
)


class DbMessageGroup(Base):  # pylint: disable=too-few-public-methods
    """
    A class to represent a message group in the database.
    Класс для представления группы сообщений в базе данных.
    """

    __tablename__ = TableNames.message_groups  # Table name in the database / Имя таблицы в базе данных
    grouped_id: Mapped[str] = mapped_column(String, primary_key=True, unique=True, index=True, nullable=False)
    date: Mapped[datetime]
    # Safe HTML of the message text (built by `render_message_html`) and the same text without formatting for search
    # Безопасный HTML текста сообщения (строит `render_message_html`) и тот же текст без форматирования для поиска
    html: Mapped[str] = mapped_column(Text, nullable=True)
    plain_text: Mapped[str] = mapped_column(Text, nullable=True)
    truncated_text: Mapped[str] = mapped_column(Text, nullable=True)
    # Telegram IDs do not fit into int32 (for example 8837960131 or -100... of channels): BigInteger
    # ID Telegram не помещаются в int32 (например, 8837960131 или -100... у каналов): BigInteger
    sender_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
    # The chat the message of "Saved Messages" was forwarded from (see `tg_models.get_message_source`): the ID
    # and the title; the title alone is the name of an author who hides the account; both are empty for the other
    # messages
    # Чат, из которого переслано сообщение «Избранного» (см. `tg_models.get_message_source`): ID и название;
    # одно название - имя автора, скрывшего аккаунт; у остальных сообщений оба пусты
    source_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
    source_chat_title: Mapped[str] = mapped_column(Text, nullable=True)
    selected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Relationships to 'DbDialog' table / Связи с таблицей 'DbDialog'
    dialog_id: Mapped[int] = mapped_column(BigInteger, ForeignKey(f'{TableNames.dialogs}.dialog_id'))
    dialog: Mapped['DbDialog'] = relationship(back_populates='message_groups')
    # Relationships to 'DbFile' table / Связи с таблицей 'DbFile'
    files: Mapped[List['DbFile']] = relationship(back_populates='message_group', cascade="all, delete-orphan")
    # Relationships to 'DbTag' table / Связи с таблицей 'DbTag'
    tags: Mapped[List['DbTag']] = relationship(secondary=message_group_tag_links, back_populates='message_groups')

    def get_export_data(self) -> dict:
        """
        Returns message group data as a dictionary for export to HTML or JSON (`date` is for reading, `date_iso` is
        ISO 8601 with the time zone for programs)
        Возвращает данные группы сообщений в виде словаря для экспорта в HTML или JSON (`date` - для чтения,
        `date_iso` - ISO 8601 с часовым поясом - для программ)
        """
        export_data = {'dialog_id': self.dialog_id,
                       'dialog_title': self.dialog.title if self.dialog else '',
                       'source_chat_id': self.source_chat_id,
                       'source_chat_title': self.source_chat_title,
                       'message_group_id': self.grouped_id,
                       'date': to_local(self.date).strftime(GlobalConst.message_datetime_format) if self.date else '',
                       'date_iso': to_local(self.date).isoformat(timespec='seconds') if self.date else None,
                       'html': self.html if self.html else '',
                       'text': self.plain_text if self.plain_text else '',
                       'sender_id': self.sender_id,
                       'files': [{'file_path': db_file.file_path,
                                  'alt_text': db_file.file_type.alt_text,
                                  'size': db_file.size or 0,
                                  'type_name': db_file.file_type.name if db_file.file_type else ''}
                                 for db_file in self.files] if self.files else [],
                       'tags': [db_tag.name for db_tag in self.tags] if self.tags else []
                       }
        return export_data


class DbTag(Base):  # pylint: disable=too-few-public-methods
    """
    A class to represent a tag associated with a message group in the database.
    Класс для представления тега, связанного с группой сообщений в базе данных.
    """

    __tablename__ = TableNames.tags  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True, index=True)
    name: Mapped[str] = mapped_column(Text, default='', nullable=False)
    usage_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    # Relationships to 'DbMessageGroup' table / Связи с таблицей 'DbMessageGroup'
    message_groups: Mapped[List['DbMessageGroup']] = relationship(secondary=message_group_tag_links,
                                                                  back_populates='tags')


class DbDialog(Base):  # pylint: disable=too-few-public-methods
    """
    A class to represent a dialog (chat) in the database.
    Класс для представления диалога (чата) в базе данных.
    """

    __tablename__ = TableNames.dialogs  # Table name in the database / Имя таблицы в базе данных
    dialog_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(Text)
    # Relationships to 'DbMessageGroup' table / Связи с таблицей 'DbMessageGroup'
    message_groups: Mapped['DbMessageGroup'] = relationship(back_populates='dialog')
    # Relationships to 'DbDialogType' table / Связи с таблицей 'DbDialogType'
    dialog_type_id: Mapped[int] = mapped_column(Integer, ForeignKey(f'{TableNames.dialog_types}.dialog_type_id'))
    dialog_type: Mapped['DbDialogType'] = relationship(back_populates='dialogs')


class DbDialogType(Base):  # pylint: disable=too-few-public-methods
    """
    A class to represent a type of dialog (chat) in the database.
    Класс для представления типа диалога (чата) в базе данных.
    """

    __tablename__ = TableNames.dialog_types  # Table name in the database / Имя таблицы в базе данных
    dialog_type_id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, unique=True)
    # Relationships to 'DbDialog' table / Связи с таблицей 'DbDialog'
    dialogs: Mapped['DbDialog'] = relationship(back_populates='dialog_type')


class DbFile(Base):  # pylint: disable=too-few-public-methods
    """
    A file associated with a message group in the database
    Файл, связанный с группой сообщений в базе данных
    """

    __tablename__ = TableNames.files  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True, index=True)
    message_id: Mapped[int] = mapped_column(BigInteger)
    file_path: Mapped[str] = mapped_column(String, unique=True)
    size: Mapped[int] = mapped_column(Integer, nullable=True)
    # Why the file is not available (`UnavailableReason`), None - it is available or the reason is not known. Shown on
    # the database tab; written later (the report journal of maintenance)
    # Почему файл недоступен (`UnavailableReason`), None - он доступен или причина неизвестна. Показывается на вкладке
    # БД; запись - позже (журнал отчетов обслуживания)
    unavailable_reason: Mapped[str] = mapped_column(String, nullable=True)
    # Relationships to 'DbMessageGroup' table / Связи с таблицей 'DbMessageGroup'
    grouped_id: Mapped[str] = mapped_column(String,
                                            ForeignKey(f'{TableNames.message_groups}.grouped_id', ondelete='CASCADE'))
    message_group: Mapped['DbMessageGroup'] = relationship(back_populates='files')
    # Relationships to 'DbFileType' table / Связи с таблицей 'DbFileType'
    file_type_id: Mapped[int] = mapped_column(Integer, ForeignKey(f'{TableNames.file_types}.file_type_id'))
    file_type: Mapped['DbFileType'] = relationship(back_populates='files')

    def is_exists(self) -> bool:
        """
        Check for the existing file in the file system
        Проверка на существование файла в файловой системе
        """
        return (Path(ProjectDirs.media_dir) / self.file_path).exists() if self.file_path else False


class DbFileType(Base):  # pylint: disable=too-few-public-methods
    """
    A class to represent a type of file associated with a message group in the database.
    Класс для представления типа файла, связанного с группой сообщений в базе данных.
    """

    __tablename__ = TableNames.file_types  # Table name in the database / Имя таблицы в базе данных
    file_type_id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, unique=True)
    alt_text: Mapped[str] = mapped_column(String)
    default_ext: Mapped[str] = mapped_column(String)
    sign: Mapped[str] = mapped_column(String)
    # Relationships to 'DbFile' table / Связи с таблицей 'DbFile'
    files: Mapped[List['DbFile']] = relationship(back_populates='file_type')
