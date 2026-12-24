"""
Tests of the Telegram folders and of the cached chat list: the rules of a folder, the folder filter, the filters
without a request to Telegram, and the loading of the chats and folders with a fake client.
Тесты папок Telegram и кэшированного списка чатов: правила папки, фильтр по папке, фильтры без запроса к Telegram и
загрузка чатов и папок с заглушкой клиента.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
import pytest
from fastapi.testclient import TestClient
from telethon.tl.types import (DialogFilter, DialogFilterChatlist, InputPeerChannel, InputPeerChat, InputPeerSelf,
                               InputPeerUser, TextWithEntities)
import telegram_handler
from tests.helpers import ui
from web import forms
from config import GlobalConst
from telegram_handler import TelegramHandler
from tg_models import (FOLDER_KIND_BOT, FOLDER_KIND_BROADCAST, FOLDER_KIND_CONTACT, FOLDER_KIND_GROUP,
                       FOLDER_KIND_NON_CONTACT, TgDialog, TgFolder)
from tg_state import TgDialogSortFilter


def make_tg_dialog(dialog_id: int = 10, title: str = 'Chat', **options: Any) -> TgDialog:
    """A `TgDialog` made from a fake Telethon dialog; options: `kind` ('user', 'group', 'supergroup' or 'channel'),
    `contact`, `bot`, `archived`, `muted`, `unread`
    `TgDialog`, построенный из заглушки диалога Telethon; параметры: `kind` ('user', 'group', 'supergroup' или
    'channel'), `contact`, `bot`, `archived`, `muted`, `unread`"""
    kind, contact, bot = options.get('kind', 'user'), options.get('contact', False), options.get('bot', False)
    archived, unread, muted = options.get('archived', False), options.get('unread', 0), options.get('muted', False)
    mute_until = datetime.now(timezone.utc) + timedelta(days=1) if muted else None
    dialog = SimpleNamespace(
        id=dialog_id, title=title, name=title, unread_count=unread, date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        is_user=kind == 'user', is_group=kind in ('group', 'supergroup'), is_channel=kind in ('supergroup', 'channel'),
        archived=archived, entity=SimpleNamespace(contact=contact, bot=bot, photo=None),
        dialog=SimpleNamespace(notify_settings=SimpleNamespace(mute_until=mute_until), unread_mark=False))
    # A stand-in with only the fields that `TgDialog` reads, on purpose instead of a Telethon `Dialog`
    # Намеренно не `Dialog` из Telethon, а замена только с теми полями, которые читает `TgDialog`
    # noinspection PyTypeChecker
    return TgDialog(dialog)


def test_folder_kind_of_a_chat() -> None:
    """The rules see a bot, a contact, a non-contact, a group (a supergroup too) and a channel
    Правила видят бота, контакт, не контакт, группу (и супергруппу) и канал"""
    assert make_tg_dialog(kind='user', bot=True).folder_kind == FOLDER_KIND_BOT
    assert make_tg_dialog(kind='user', contact=True).folder_kind == FOLDER_KIND_CONTACT
    assert make_tg_dialog(kind='user').folder_kind == FOLDER_KIND_NON_CONTACT
    assert make_tg_dialog(kind='group').folder_kind == FOLDER_KIND_GROUP
    assert make_tg_dialog(kind='supergroup').folder_kind == FOLDER_KIND_GROUP
    assert make_tg_dialog(kind='channel').folder_kind == FOLDER_KIND_BROADCAST


def test_muted_and_unread_of_a_chat() -> None:
    """Muted only while `mute_until` is in the future; unread by the counter or by the manual mark
    Без уведомлений, только пока `mute_until` в будущем; непрочитанный - по счетчику или по пометке"""
    assert make_tg_dialog(muted=True).muted and not make_tg_dialog().muted
    assert TgDialog.is_muted(int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()))
    assert not TgDialog.is_muted(1)
    assert make_tg_dialog(unread=3).has_unread and not make_tg_dialog().has_unread


def test_folder_by_hand_beats_the_rules() -> None:
    """Added by hand - always in; excluded by hand - out even if the rules take it; otherwise the rules decide
    Добавлен вручную - всегда внутри; исключен вручную - вне, даже если правила его берут; иначе решают правила"""
    folder = TgFolder(1, 'F', include_ids={10}, exclude_ids={20}, kinds=frozenset({FOLDER_KIND_GROUP}),
                      exclude_read=True)
    assert folder.contains(make_tg_dialog(10, kind='user'))  # by hand, though a user and read / вручную
    assert not folder.contains(make_tg_dialog(20, kind='group', unread=1))  # excluded by hand / исключен вручную
    assert folder.contains(make_tg_dialog(30, kind='group', unread=1))  # by the rule / по правилу
    assert not folder.contains(make_tg_dialog(31, kind='channel', unread=1))  # the kind is not taken / вид не берется


@pytest.mark.parametrize('flag, chat, inside', [
    ('exclude_read', {'unread': 0}, False), ('exclude_read', {'unread': 2}, True),
    ('exclude_muted', {'muted': True, 'unread': 1}, False), ('exclude_muted', {'unread': 1}, True),
    ('exclude_archived', {'archived': True}, False), ('exclude_archived', {}, True)])
def test_folder_exclusion_flags(flag: str, chat: dict[str, Any], inside: bool) -> None:
    """Each exclusion flag removes only the chats it names / Каждый флаг исключения убирает только свои чаты"""
    folder = TgFolder(1, 'F', kinds=frozenset({FOLDER_KIND_NON_CONTACT}))
    setattr(folder, flag, True)
    chat = {'unread': 1, **chat} if flag != 'exclude_read' else chat
    assert folder.contains(make_tg_dialog(kind='user', **chat)) is inside


def test_a_chat_can_be_in_several_folders_and_in_none() -> None:
    """The folders are checked independently: several at once, or none / Папки проверяются независимо"""
    groups = TgFolder(1, 'Groups', kinds=frozenset({FOLDER_KIND_GROUP}))
    work = TgFolder(2, 'Work', include_ids={10})
    chat = make_tg_dialog(10, kind='group')
    assert {f.folder_id for f in (groups, work) if f.contains(chat)} == {1, 2}
    assert not any(f.contains(make_tg_dialog(11, kind='channel')) for f in (groups, work))


def test_folder_from_telethon_rules_and_chat_ids() -> None:
    """The folder is built from `DialogFilter`: the title text, the chats by hand (with the pinned and the chat with
    yourself), the exclusions and the flags / Папка строится из `DialogFilter`"""
    raw = DialogFilter(
        id=3, title=TextWithEntities('Work', []), pinned_peers=[InputPeerChat(5)],
        include_peers=[InputPeerUser(7, 0), InputPeerSelf(), InputPeerChannel(9, 0)],
        exclude_peers=[InputPeerUser(8, 0)],
        groups=True, bots=True, exclude_muted=True)
    folder = TgFolder.from_telethon(raw, me_id=99)
    assert (folder.folder_id, folder.title) == (3, 'Work')
    assert folder.include_ids == {-5, 7, 99, -1000000000009}
    assert folder.exclude_ids == {8}
    assert folder.kinds == {FOLDER_KIND_GROUP, FOLDER_KIND_BOT}
    assert folder.exclude_muted and not folder.exclude_read and not folder.exclude_archived


def test_shared_folder_has_only_its_chats() -> None:
    """A shared folder (`DialogFilterChatlist`) has no rules: only the chats added to it
    У общей папки (`DialogFilterChatlist`) нет правил: только добавленные в нее чаты"""
    folder = TgFolder.from_telethon(
        DialogFilterChatlist(id=4, title=TextWithEntities('Shared', []), pinned_peers=[],
                             include_peers=[InputPeerChat(5)]), me_id=1)
    assert folder.contains(make_tg_dialog(-5, kind='group'))
    assert not folder.contains(make_tg_dialog(-6, kind='group'))


def test_folder_filter_values() -> None:
    """'' is all chats, `none` the chats in no folder, a number a folder; the filter shows its value for the form,
    an unknown value is all chats, a deleted folder is forgotten / Значения фильтра по папке"""
    inside = make_tg_dialog(1)
    inside.folder_ids = {5, 6}
    outside = make_tg_dialog(2)
    flt = TgDialogSortFilter()
    assert flt.check_filters(inside) and flt.check_filters(outside) and flt.folder_value == ''
    flt.folder('5')
    assert flt.check_filters(inside) and not flt.check_filters(outside) and flt.folder_value == '5'
    flt.folder(GlobalConst.tg_folder_none)
    assert not flt.check_filters(inside) and flt.check_filters(outside)
    assert flt.folder_value == GlobalConst.tg_folder_none
    flt.folder('abc')
    assert flt.check_filters(outside) and flt.folder_value == ''
    flt.folder(None)
    assert flt.folder_value == ''
    flt.folder('7')
    flt.forget_missing_folder({5, 6})
    assert flt.folder_value == ''
    flt.folder('5')
    flt.forget_missing_folder({5, 6})
    assert flt.folder_value == '5'


class FakeClient:
    """Fake Telethon client: the chats and the folders, a count of the requests to Telegram
    Заглушка клиента Telethon: чаты и папки, счетчик запросов к Telegram"""

    def __init__(self, dialogs: list[Any], folders: list[Any]) -> None:
        self.dialogs, self.folders = dialogs, folders
        self.dialog_requests = self.folder_requests = 0

    async def get_dialogs(self) -> list[Any]:
        """The chat list request / Запрос списка чатов"""
        self.dialog_requests += 1
        return self.dialogs

    async def __call__(self, _request: Any) -> list[Any]:
        """The folders request / Запрос папок"""
        self.folder_requests += 1
        return self.folders

    @staticmethod
    async def download_profile_photo(*_args: Any, **_kwargs: Any) -> None:
        """No avatars / Без аватарок"""


def make_handler(monkeypatch: pytest.MonkeyPatch, tmp_path: Any, client: FakeClient) -> TelegramHandler:
    """A handler without the login and the event loop, only with the client and the account
    Обработчик без входа и цикла событий, только с клиентом и аккаунтом"""
    handler = TelegramHandler.__new__(TelegramHandler)
    handler.client = client
    handler.me = SimpleNamespace(id=1)
    handler.all_dialogues_list = []
    handler.folder_list = []
    handler.dialog_sort_filter = TgDialogSortFilter()
    # The loop thread is not started: a coroutine is run on the spot (the name is a string: no protected access)
    # Поток цикла не запущен: корутина выполняется сразу (имя строкой: нет обращения к защищенному члену)
    # The IDE does not resolve the attribute name given as a string: a false warning
    # IDE не разрешает имя атрибута, заданное строкой: ложное предупреждение
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(handler, '_run', asyncio.run)
    monkeypatch.setattr(telegram_handler.ProjectDirs, 'cache_dir', str(tmp_path), raising=False)
    return handler


def fake_dialog(dialog_id: int, title: str, **extra: Any) -> Any:
    """A fake Telethon dialog (the data of `make_tg_dialog`) / Заглушка диалога Telethon"""
    chat = make_tg_dialog(dialog_id, title=title, **extra)
    return SimpleNamespace(
        id=chat.dialog_id, title=title, name=title, unread_count=chat.unread_count, date=chat.last_message_date,
        is_user=chat.folder_kind in (FOLDER_KIND_CONTACT, FOLDER_KIND_NON_CONTACT, FOLDER_KIND_BOT),
        is_group=chat.folder_kind == FOLDER_KIND_GROUP, is_channel=chat.folder_kind == FOLDER_KIND_BROADCAST,
        archived=chat.archived, entity=SimpleNamespace(contact=False, bot=False, photo=None),
        dialog=SimpleNamespace(notify_settings=SimpleNamespace(mute_until=None), unread_mark=False))


def test_load_dialogs_fills_the_folders_and_filters_work_without_the_network(monkeypatch: pytest.MonkeyPatch,
                                                                              tmp_path: Any) -> None:
    """`load_dialogs` asks Telegram once (chats and folders) and puts the chats into the folders; changing the
    filters afterwards only filters the loaded list and never asks Telegram again
    `load_dialogs` запрашивает Telegram один раз (чаты и папки) и раскладывает чаты по папкам; смена фильтров потом
    только фильтрует загруженный список и больше не обращается к Telegram"""
    folders = [DialogFilterChatlist(id=2, title=TextWithEntities('Mine', []), pinned_peers=[],
                                    include_peers=[InputPeerUser(10, 0)]),
               DialogFilter(id=3, title=TextWithEntities('Channels', []), pinned_peers=[], include_peers=[],
                            exclude_peers=[], broadcasts=True)]
    client = FakeClient([fake_dialog(10, 'Anna', kind='user'), fake_dialog(-100, 'News', kind='channel'),
                         fake_dialog(-200, 'Chat', kind='group')], folders)
    handler = make_handler(monkeypatch, tmp_path, client)
    handler.load_dialogs()
    assert (client.dialog_requests, client.folder_requests) == (1, 1)
    assert [folder.title for folder in handler.folder_list] == ['Mine', 'Channels']
    by_id = {chat.dialog_id: chat.folder_ids for chat in handler.all_dialogues_list}
    assert by_id == {10: {2}, -100: {3}, -200: set()}

    handler.dialog_sort_filter.folder('3')
    assert [chat.title for chat in handler.get_dialog_list()] == ['News']
    handler.dialog_sort_filter.folder(GlobalConst.tg_folder_none)
    assert [chat.title for chat in handler.get_dialog_list()] == ['Chat']
    handler.dialog_sort_filter.folder('')
    handler.dialog_sort_filter.title_query('an')
    assert [chat.title for chat in handler.get_dialog_list()] == ['Anna']
    assert len(handler.all_dialogues_list) == 3  # the full list is not narrowed by the filters / полный список цел
    assert (client.dialog_requests, client.folder_requests) == (1, 1)
    assert handler.get_dialog_by_id(-200) is not None  # found even when the filter hides it / находится и при фильтре


def test_a_deleted_folder_is_dropped_from_the_filter_on_refresh(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """After the refresh a filter by a folder that is gone in Telegram shows all chats again
    После обновления фильтр по исчезнувшей в Telegram папке снова показывает все чаты"""
    client = FakeClient([fake_dialog(10, 'Anna', kind='user')], [])
    handler = make_handler(monkeypatch, tmp_path, client)
    handler.dialog_sort_filter.folder('3')
    handler.load_dialogs()
    assert handler.dialog_sort_filter.folder_value == ''
    assert [chat.title for chat in handler.get_dialog_list()] == ['Anna']


def test_refresh_redraws_the_folder_choice(client: TestClient, tg_handler: SimpleNamespace) -> None:
    """The refresh response carries the folder `select`: "All chats", the folders, "Not in any folder", the chosen
    one selected; without folders the block is empty / Ответ обновления содержит `select` папок"""
    cfg = forms.tg_dialog_filter
    assert ui(client.post('/tg_dialogs'))[cfg.folder_filter].strip() == ''
    tg_handler.folder_list = [TgFolder(2, 'Work'), TgFolder(5, 'Family & friends')]
    tg_handler.dialog_sort_filter = TgDialogSortFilter()
    tg_handler.dialog_sort_filter.folder('5')
    block = ui(client.post('/tg_dialogs'))[cfg.folder_filter]
    assert f'id="{cfg.folder}"' in block
    assert block.index('All chats') < block.index('Work') < block.index('Not in any folder')
    assert 'Family &amp; friends' in block  # escaped / экранировано
    assert '<option value="5" selected>' in block and '<option value="2" selected>' not in block


def test_deleted_account_is_labelled_in_the_list_but_keeps_its_title(client: TestClient,
                                                                      tg_handler: SimpleNamespace) -> None:
    """A chat with a deleted account is flagged from the Telethon entity; the list shows "Deleted account" and the ID,
    while the title (the directory name, the database) stays as it is / Чат с удаленным аккаунтом помечается
    флагом; список показывает «Deleted account» и ID, а само название не меняется"""
    assert not make_tg_dialog().is_deleted
    dialog = fake_dialog(1234567890, '', kind='user')
    dialog.entity.deleted = True
    deleted = TgDialog(dialog)
    assert deleted.is_deleted
    tg_handler.get_dialog_list.return_value = [deleted, make_tg_dialog(11, 'Friend')]
    page = ui(client.post('/tg_dialogs'))['tg_dialogs']
    assert 'Deleted account · 1234567890' in page and 'Friend' in page
    assert deleted.title == GlobalConst.dialog_no_title


def test_sorting_by_date_puts_a_chat_without_a_date_as_the_oldest() -> None:
    """A chat without a date of the last message does not break the sorting by date
    Чат без даты последнего сообщения не ломает сортировку по дате"""
    dated, undated = make_tg_dialog(1, 'Dated'), make_tg_dialog(2, 'Undated')
    undated.last_message_date = None
    dialog_filter = TgDialogSortFilter()
    dialog_filter.sort_field('1')
    dialog_filter.sort_order('0')
    assert dialog_filter.sort_dialog_list([dated, undated]) == [undated, dated]
