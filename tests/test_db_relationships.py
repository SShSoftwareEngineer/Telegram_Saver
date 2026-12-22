"""
The one-to-many relationships of the database models
Связи «один ко многим» моделей базы данных
"""

from datetime import datetime, timezone
import pytest
from config import DialogTypes
from database_handler import DatabaseHandler
from db_models import DbDialog, DbDialogType, DbMessageGroup


@pytest.mark.parametrize('model, attribute', [(DbDialog, 'message_groups'), (DbDialogType, 'dialogs')])
def test_the_parent_side_is_a_list(model: type, attribute: str) -> None:
    """A dialog has many message groups and a type has many dialogs
    У диалога много групп сообщений, у типа много диалогов"""
    assert getattr(model, attribute).property.uselist


def test_reading_the_dialog_groups_does_not_detach_them(db_handler: DatabaseHandler) -> None:
    """With a scalar relationship, a new group of an already read dialog detached the old one (NOT NULL error)
    При одиночной связи новая группа уже прочитанного диалога отвязывала прежнюю (ошибка NOT NULL)"""
    session = db_handler.session
    session.add(DbDialog(dialog_id=1, title='Chat', dialog_type_id=DialogTypes.CHANNEL.value))
    session.add(DbMessageGroup(grouped_id='a', date=datetime(2026, 1, 1, tzinfo=timezone.utc), dialog_id=1))
    session.commit()
    dialog = session.get(DbDialog, 1)
    assert dialog is not None
    assert len(dialog.message_groups) == 1
    new_group = DbMessageGroup(grouped_id='b', date=datetime(2026, 1, 2, tzinfo=timezone.utc))
    new_group.dialog = dialog
    session.add(new_group)
    session.commit()
    assert sorted(group.grouped_id for group in dialog.message_groups) == ['a', 'b']
