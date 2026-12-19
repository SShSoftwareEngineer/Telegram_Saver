"""
Guard for `alembic.ini`: Alembic reads it in the system encoding (cp1251 on Russian Windows), so the file must stay
ASCII-only (UTF-8 Cyrillic can break the reading, e.g. a capital "I" has the byte 0x98 undefined in cp1251).
Охрана `alembic.ini`: Alembic читает его в системной кодировке (на русской Windows - cp1251), поэтому файл должен
оставаться только из ASCII (кириллица в UTF-8 может сломать чтение: у байта 0x98 в cp1251 нет символа).
"""

from pathlib import Path

ALEMBIC_INI = Path(__file__).resolve().parent.parent / 'alembic.ini'


def test_alembic_ini_is_ascii_only() -> None:
    """
    The file decodes as ASCII; otherwise the message names the first offending line.
    Файл декодируется как ASCII; иначе в сообщении указана первая неподходящая строка.
    """
    data = ALEMBIC_INI.read_bytes()
    try:
        data.decode('ascii')
    except UnicodeDecodeError as error:
        line = data[:error.start].count(b'\n') + 1
        # The message has two halves (EN / RU) and the brackets of the second one close in it: a false warning
        # В сообщении две половины (EN / RU), скобки второй закрываются в ней: ложное предупреждение
        # noinspection GrazieInspection
        raise AssertionError(
            f'alembic.ini must be ASCII-only (line {line}): Alembic reads it in the system encoding, cp1251 on Russian '
            f'Windows. Put Russian text into migrations/env.py instead. / alembic.ini должен быть только из ASCII '
            f'(строка {line}): русский текст - в migrations/env.py.') from error
