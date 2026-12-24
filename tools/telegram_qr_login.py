"""
One-off Telegram login via QR code. Use it when the login code does not arrive (SMS / in-app message).
It creates the same session file of the profile (`profiles/<profile name>/telegram.session`) the application uses, so
the app will not ask for a code afterwards.
Разовый вход в Telegram по QR-коду. Используется, когда код входа не приходит (SMS / сообщение в приложении).
Создает тот же файл .session, что использует приложение, поэтому код после этого запрашиваться не будет.

Usage / Запуск (from any folder / из любой папки):
    poetry run pip install qrcode
    poetry run python tools/telegram_qr_login.py [--profile <profile name>]
Then in the Telegram app: Settings -> Devices -> Link Desktop Device -> scan the QR from the console.
Затем в приложении Telegram: Настройки -> Устройства -> Подключить устройство -> отсканировать QR из консоли.
The cloud (2FA) password, if enabled, is asked in the console and is never stored.
Облачный пароль (2FA), если он включен, запрашивается в консоли и нигде не сохраняется.
Do not share the QR code or the tg://login link: it is a one-time login to the account.
Не показывайте QR-код и ссылку tg://login никому: это одноразовый вход в аккаунт.
"""

import asyncio
import os
import sys
from getpass import getpass
from pathlib import Path

# The project root must be importable when the script is started as `python tools/telegram_qr_login.py`
# Корень проекта должен быть доступен для импорта при запуске как `python tools/telegram_qr_login.py`
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The imports below must follow the `sys.path` change and the choice of the profile (see below)
# Импорты ниже должны идти после изменения `sys.path` и выбора профиля (см. ниже)
# pylint: disable=wrong-import-position
from dotenv import dotenv_values  # noqa: E402
from telethon import TelegramClient  # noqa: E402
from telethon.errors import SessionPasswordNeededError, PasswordHashInvalidError  # noqa: E402
from telethon.tl.types import User  # noqa: E402
from profiles import PROFILE_ENV_VAR, choose_profile, read_api_id, read_setting  # noqa: E402

# The profile is chosen like in the launcher (`--profile <profile name>`, the variable, the only profile or the menu)
# before `config` is imported: it reads the profile when it is imported
# Профиль выбирается как в запускателе (`--profile <имя профиля>`, переменная, единственный профиль или меню) до импорта
# `config`: он читает профиль при своем импорте
os.environ[PROFILE_ENV_VAR] = choose_profile(sys.argv[1:], os.environ)
from config import ProjectDirs  # noqa: E402

# The optional library is imported in try/except to give a hint if it is missing
# Необязательная библиотека импортируется в try/except, чтобы подсказать, если ее нет
try:
    # The library is needed only by this script and is installed by hand: it is not declared on purpose
    # Библиотека нужна только этому скрипту и ставится вручную: в зависимости намеренно не включена
    # noinspection PyUnusedImports,PyPackageRequirements
    import qrcode
except ImportError:
    sys.exit('Install the QR library first / Сначала установите библиотеку QR:  poetry run pip install qrcode')

MAX_PASSWORD_ATTEMPTS = 3  # Too many wrong passwords cause a temporary Telegram limit / Частые ошибки включают лимит


def show_qr(url: str) -> None:
    """
    Prints the QR code with the login link to the console.
    Выводит в консоль QR-код со ссылкой для входа.
    """

    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make()
    qr.print_ascii(invert=True)


async def ask_password(client: TelegramClient) -> None:
    """
    Asks for the cloud password in the console and signs in; stops after several wrong attempts.
    Запрашивает облачный пароль в консоли и входит; останавливается после нескольких неверных попыток.
    """

    for attempt in range(1, MAX_PASSWORD_ATTEMPTS + 1):
        try:
            await client.sign_in(password=getpass('Telegram cloud (2FA) password: '))
            return
        except PasswordHashInvalidError:
            print(f'Wrong password ({attempt}/{MAX_PASSWORD_ATTEMPTS}).')
    sys.exit('Too many wrong passwords, stopping / Слишком много неверных паролей, остановка.')


async def main() -> None:
    """
    Logs in by QR code and saves the session file.
    Выполняет вход по QR-коду и сохраняет файл сессии.
    """

    cfg = dotenv_values(ProjectDirs.telegram_settings_file)
    # The same session file as the application uses: in the directory of the profile
    # Тот же файл сессии, что использует приложение: в каталоге профиля
    ProjectDirs.session_file.parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(ProjectDirs.session_file), read_api_id(cfg, ProjectDirs.telegram_settings_file),
                            read_setting(cfg, 'API_HASH', ProjectDirs.telegram_settings_file))
    await client.connect()
    if await client.is_user_authorized():
        print('Already authorized, nothing to do / Уже авторизован, делать нечего.')
        # Telethon returns a coroutine here, its annotation says otherwise: a false warning of the IDE
        # Telethon здесь возвращает корутину, в его описании типов иначе: ложное предупреждение IDE
        # noinspection PyUnresolvedReferences
        await client.disconnect()
        return
    qr_login = await client.qr_login()
    while True:
        print('\nTelegram app -> Settings -> Devices -> Link Desktop Device -> scan this QR:\n')
        show_qr(qr_login.url)
        try:
            await qr_login.wait(timeout=60)
            break
        except asyncio.TimeoutError:
            await qr_login.recreate()  # The QR expires every ~30-60 s / QR устаревает каждые ~30-60 с
        except SessionPasswordNeededError:
            await ask_password(client)
            break
    me = await client.get_me()
    print('Logged in as / Вход выполнен:', me.first_name if isinstance(me, User) else '',
          '| session saved / сессия сохранена')
    # Telethon returns a coroutine here, its annotation says otherwise: a false warning of the IDE
    # Telethon здесь возвращает корутину, в его описании типов иначе: ложное предупреждение IDE
    # noinspection PyUnresolvedReferences
    await client.disconnect()


if __name__ == '__main__':
    asyncio.run(main())
