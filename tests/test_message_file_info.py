"""
The type, the extension and the size of the file of a message (`TelegramHandler.get_message_file_info`): real Telethon
objects, Telegram is not connected.
Тип, расширение и размер файла сообщения (`TelegramHandler.get_message_file_info`): настоящие объекты Telethon,
Telegram не подключен.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from telethon.tl.custom import Message
from telethon.tl.types import (Document, DocumentAttributeFilename, MessageActionChatEditPhoto, MessageMediaContact,
                               MessageMediaDocument, MessageMediaPhoto, MessageMediaWebPage, PeerUser, Photo,
                               PhotoSize, PhotoSizeProgressive, WebPage)
from config import MessageFileTypes
from telegram_handler import TelegramHandler

DATE = datetime(2026, 1, 2, tzinfo=timezone.utc)
THUMBS = [PhotoSize(type='m', w=90, h=60, size=77)]


def make_document(mime_type: str, size: int, thumbs: list | None = None, attributes: list | None = None) -> Document:
    """A real document of Telethon / Настоящий документ Telethon"""
    return Document(id=1, access_hash=2, file_reference=b'', date=DATE, mime_type=mime_type, size=size, dc_id=2,
                    attributes=attributes or [], thumbs=thumbs)


def make_message(
        media: MessageMediaDocument | MessageMediaPhoto | MessageMediaWebPage | MessageMediaContact) -> Message:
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


def make_photo(*sizes) -> Photo:
    """A real photo of Telethon / Настоящее фото Telethon"""
    return Photo(id=1, access_hash=2, file_reference=b'', date=DATE, dc_id=2, sizes=list(sizes))


def make_web_media(**attachments) -> MessageMediaWebPage:
    """A web preview with the given attachments / Веб-превью с заданными вложениями"""
    return MessageMediaWebPage(webpage=WebPage(id=1, url='https://e.com', display_url='e.com', hash=0,
                                               **attachments))


def test_the_size_of_a_progressive_photo_is_its_last_step():
    """A progressive photo lists the sizes of its steps: the biggest one is the size of the file"""
    photo = make_photo(PhotoSize(type='s', w=1, h=1, size=10),
                       PhotoSizeProgressive(type='y', w=3, h=3, sizes=[100, 900]))
    tg_file = file_info(make_message(MessageMediaPhoto(photo=photo)))
    assert tg_file is not None and tg_file.size == 900


def test_a_photo_without_sizes_has_the_size_0():
    """The size of a photo without sizes is unknown (0), such a file is not downloaded"""
    tg_file = file_info(make_message(MessageMediaPhoto(photo=make_photo())))
    assert tg_file is not None and tg_file.size == 0


def test_a_web_page_with_a_photo_is_a_web_page_picture():
    """The photo of a web preview is a file of the type WEBPAGE with the size of the photo and the description"""
    media = make_web_media(photo=make_photo(PhotoSize(type='x', w=2, h=2, size=300)))
    tg_file = file_info(make_message(media))
    assert tg_file is not None
    assert tg_file.file_type == MessageFileTypes.WEBPAGE and tg_file.size == 300
    assert tg_file.description == 'https://e.com' and tg_file.file_name.endswith('.jpg')


@pytest.mark.parametrize('media', [make_web_media(), MessageMediaContact(phone_number='1', first_name='a',
                                                                         last_name='b', vcard='', user_id=1)])
def test_a_media_without_a_file_has_no_file_info(media):
    """A web preview without attachments and a contact have no file"""
    assert file_info(make_message(media)) is None


@pytest.mark.parametrize('mime_type, file_name, expected', [('image/png', None, '.png'),
                                                            ('audio/ogg', None, '.ogg'),
                                                            ('video/mp4', 'clip.bin', '.mp4'),
                                                            ('application/octet-stream', 'book.fb2', '.fb2'),
                                                            ('application/x-unheard', 'data.abc', '.abc'),
                                                            ('application/x-unheard', None, '.unk')])
def test_the_extension_follows_the_mime_type_then_the_file_name(mime_type: str, file_name: str | None,
                                                                expected: str):
    """The real extension of the file: by the MIME type, else by the name, else the default of the type"""
    attributes = [DocumentAttributeFilename(file_name=file_name)] if file_name else []
    tg_file = file_info(make_message(MessageMediaDocument(document=make_document(mime_type, 5, None, attributes))))
    assert tg_file is not None and tg_file.file_name.endswith(expected)


def test_a_web_page_with_a_document_only_is_an_ordinary_file():
    """
    A web preview that has a video and no photo: the type and the size of the document, the description of the page
    Веб-превью с видео без фото: тип и размер документа, описание страницы
    """
    tg_file = file_info(make_message(make_web_media(document=make_document('video/mp4', 5000, THUMBS))))
    assert tg_file is not None
    assert tg_file.file_type == MessageFileTypes.VIDEO and tg_file.size == 5000
    assert tg_file.description == 'https://e.com'


def test_the_thumbnail_does_not_repeat_the_description():
    """The thumbnail of the video of a web preview has no description: the video has it already"""
    message = make_message(make_web_media(document=make_document('video/mp4', 5000, THUMBS)))
    tg_file = file_info(message, thumbnail=True)
    assert tg_file is not None and tg_file.file_type == MessageFileTypes.THUMBNAIL
    assert tg_file.description == '' and tg_file.description_html == ''


def test_a_video_without_a_preview_has_no_thumbnail():
    """There is no second file for a video that has no preview"""
    media = MessageMediaDocument(document=make_document('video/mp4', 5000))
    assert file_info(make_message(media), thumbnail=True) is None


def test_the_new_photo_of_a_chat_is_not_downloadable():
    """A service message has a photo, but it cannot be downloaded: its size is 0"""
    photo = make_photo(PhotoSize(type='x', w=2, h=2, size=300))
    message = Message(id=5, peer_id=PeerUser(1), date=DATE, action=MessageActionChatEditPhoto(photo=photo))
    tg_file = file_info(message)
    assert tg_file is not None and tg_file.size == 0


@pytest.mark.parametrize('attachments', [{}, {'document': make_document('video/mp4', 5000)}])
def test_the_photo_of_a_web_page_is_downloaded_even_if_there_is_a_document(attachments: dict):
    """`download_media` would take the document of the page: it gets the photo itself"""
    photo = make_photo(PhotoSize(type='x', w=2, h=2, size=300))
    message = make_message(make_web_media(photo=photo, **attachments))
    handler = MagicMock(spec=TelegramHandler, client=SimpleNamespace(download_media=MagicMock()), _run=MagicMock())
    tg_file = file_info(message)
    assert tg_file is not None and tg_file.file_type == MessageFileTypes.WEBPAGE
    TelegramHandler.download_message_file(handler, tg_file, to_cache=True)
    assert handler.client.download_media.call_args.kwargs['message'] is photo
