"""
The type, the extension and the size of the file of a message (`TelegramHandler.get_message_file_info`): real Telethon
objects, Telegram is not connected.
Тип, расширение и размер файла сообщения (`TelegramHandler.get_message_file_info`): настоящие объекты Telethon,
Telegram не подключен.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
import pytest
from telethon.tl.custom import Message
from telethon.tl.types import (Document, DocumentAttributeVideo, MessageMediaDocument, MessageMediaPhoto, PeerUser,
                               Photo, PhotoSize)
from config import MessageFileTypes
from telegram_handler import TelegramHandler

DATE = datetime(2026, 1, 2, tzinfo=timezone.utc)
THUMBS = [PhotoSize(type='m', w=90, h=60, size=77)]


def make_document(mime_type: str, size: int, thumbs: list | None = None) -> Document:
    """A real document of Telethon / Настоящий документ Telethon"""
    return Document(id=1, access_hash=2, file_reference=b'', date=DATE, mime_type=mime_type, size=size, dc_id=2,
                    attributes=[], thumbs=thumbs)


def make_message(media: MessageMediaDocument | MessageMediaPhoto) -> Message:
    """A real message of Telethon with the media / Настоящее сообщение Telethon с медиа"""
    return Message(id=5, peer_id=PeerUser(1), date=DATE, message='', media=media)


def file_info(message: Message, thumbnail: bool = False):
    """The real method on a handler without a connection to Telegram / Метод обработчика без соединения с Telegram"""
    handler = TelegramHandler.__new__(TelegramHandler)
    handler.get_dialog_by_id = lambda dialog_id: SimpleNamespace(  # type: ignore[method-assign]
        get_self_dir=lambda: 'chat')
    group = SimpleNamespace(grouped_id='5_5', get_self_dir=lambda: '2026-01-02')
    return handler.get_message_file_info(1, group, message, thumbnail)  # type: ignore[arg-type]


@pytest.mark.parametrize('mime_type, expected', [('image/png', MessageFileTypes.IMAGE),
                                                 ('audio/mpeg', MessageFileTypes.AUDIO),
                                                 ('video/mp4', MessageFileTypes.VIDEO),
                                                 ('application/pdf', MessageFileTypes.UNKNOWN)])
def test_the_type_of_a_document_is_taken_from_its_mime_type(mime_type: str, expected: MessageFileTypes):
    """The file type of a document follows its MIME type; the size is the size of the document"""
    tg_file = file_info(make_message(MessageMediaDocument(document=make_document(mime_type, 5000))))
    assert tg_file is not None
    assert tg_file.file_type == expected and tg_file.size == 5000


def test_the_thumbnail_of_a_video_is_a_thumbnail_with_its_own_size():
    """With `thumbnail=True` a video that has a preview becomes the preview, and its size is the preview size"""
    media = MessageMediaDocument(document=make_document('video/mp4', 5000, THUMBS))
    tg_file = file_info(make_message(media), thumbnail=True)
    assert tg_file is not None
    assert tg_file.file_type == MessageFileTypes.THUMBNAIL and tg_file.size == 77


def test_the_size_of_a_photo_is_the_biggest_of_its_sizes():
    """The size of a photo is the biggest of the sizes it is available in"""
    photo = Photo(id=1, access_hash=2, file_reference=b'', date=DATE, dc_id=2,
                  sizes=[PhotoSize(type='s', w=1, h=1, size=10), PhotoSize(type='x', w=2, h=2, size=300)])
    tg_file = file_info(make_message(MessageMediaPhoto(photo=photo)))
    assert tg_file is not None
    assert tg_file.file_type == MessageFileTypes.PHOTO and tg_file.size == 300
