"""
Style test: every module, class and function of the application code has a bilingual docstring and type hints
Тест стиля: у каждого модуля, класса и функции кода приложения есть двуязычный docstring и аннотации типов

The rules are described in docs/docstring-style.md; the files not brought to the style yet are listed in `PENDING`
(see ROADMAP.md, F21).
Правила описаны в docs/docstring-style.md; файлы, еще не приведенные к стилю, перечислены в `PENDING`
(см. ROADMAP.md, F21).
"""

import ast
import re
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
# The application code: the modules of the root, the packages `web` and `tools`, the migrations (not the tests)
# Код приложения: модули корня, пакеты `web` и `tools`, миграции (не тесты)
SOURCE_FILES = sorted([*ROOT_DIR.glob('*.py'), *(path for folder in ('web', 'tools', 'migrations')
                                                 for path in (ROOT_DIR / folder).rglob('*.py'))])
# The functions every migration has by the Alembic template: the revision docstring describes them
# Функции, которые есть в каждой миграции по шаблону Alembic: их описывает docstring ревизии
MIGRATION_FUNCTIONS = ('upgrade', 'downgrade')
# Files that do not follow the style yet: their test is expected to fail (`xfail`, strict). A file that is brought to
# the style must be removed from the list, otherwise its test reports "unexpectedly passed". The list is emptied by F21.
# Файлы, еще не приведенные к стилю: их тест ожидаемо падает (`xfail`, strict). Приведенный к стилю файл нужно убрать из
# списка, иначе его тест сообщит «неожиданно прошел». Список опустошается пунктом F21.
PENDING: set[str] = {
    'config.py',
    'database_handler.py',
    'media_text.py',
    'migrations/env.py',
    'migrations/versions/0001_initial_schema.py',
    'migrations/versions/0002_biginteger_ids_unavailable_reason.py',
    'migrations/versions/0003_source_chat_of_the_forwarded_messages.py',
    'schema_migrations.py',
    'telegram_handler.py',
    'utils.py',
    'web/__init__.py',
    'web/main.py',
    'web/middleware.py',
    'web/routers/__init__.py',
    'web/routers/service.py',
    'web/routers/telegram.py',
}
CYRILLIC = re.compile('[а-яА-ЯёЁ]')
SECTION = re.compile(r'^\s*(Args|Returns|Yields|Raises|Attributes):\s*$')

COMPLIANT_SOURCE = '''"""
Module summary
Описание модуля
"""


class Sample:
    """
    Class summary
    Описание класса
    """

    def method(self, value: int) -> int:
        """
        Method summary
        Описание метода

        Args:
            value: Any number
        Returns:
            int: The same number
        """
        return value
'''

BROKEN_SOURCE = '''"""Module summary only in English"""


def no_docstring(value: int) -> int:
    return value


def english_only(value: int) -> int:
    """
    Only English
    """
    return value


def not_on_its_own_line(value: int) -> int:
    """Summary / Описание"""
    return value


def no_hints(value):
    """
    Summary
    Описание
    """
    return value


def blank_between_sections(value: int) -> int:
    """
    Summary
    Описание

    Args:
        value: Any number

    Returns:
        int: The same number
    """
    return value
'''


def find_problems(source: str, is_migration: bool = False) -> list[str]:
    """
    Find the places of a source text that break the docstring and type hint rules
    Находит места исходного текста, нарушающие правила docstring и аннотаций типов

    Args:
        source: Python source text
        is_migration: True for a revision of Alembic (`upgrade` and `downgrade` need no docstring)

    Returns:
        list[str]: One line per problem: 'name (line N): what is wrong'
    """
    tree = ast.parse(source)
    problems: list[str] = []
    methods = {id(item) for node in ast.walk(tree) if isinstance(node, ast.ClassDef) for item in node.body}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        name = getattr(node, 'name', '<module>')
        if is_migration and name in MIGRATION_FUNCTIONS:
            continue
        where = f'{name} (line {getattr(node, "lineno", 1)})'
        docstring = ast.get_docstring(node, clean=False)
        if docstring is None:
            problems.append(f'{where}: no docstring')
        else:
            if not docstring.startswith('\n'):
                problems.append(f'{where}: the docstring does not start on its own line')
            if not CYRILLIC.search(docstring):
                problems.append(f'{where}: the docstring has no Russian text')
            if has_blank_line_between_sections(docstring):
                problems.append(f'{where}: blank line between the docstring sections')
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and lacks_type_hints(node, id(node) in methods):
            problems.append(f'{where}: missing type hints')
    return problems


def has_blank_line_between_sections(docstring: str) -> bool:
    """
    Check whether a blank line separates two Google sections (only the first section follows a blank line)
    Проверяет, отделены ли две секции Google пустой строкой (пустая строка нужна только перед первой секцией)

    Args:
        docstring: Docstring text

    Returns:
        bool: True if a section header other than the first one follows a blank line
    """
    lines = docstring.split('\n')
    seen_section = False
    for index, line in enumerate(lines):
        if SECTION.match(line):
            if seen_section and not lines[index - 1].strip():
                return True
            seen_section = True
    return False


def lacks_type_hints(node: ast.FunctionDef | ast.AsyncFunctionDef, in_class: bool) -> bool:
    """
    Check whether a function lacks the hint of a parameter or of the return value (self and cls need none)
    Проверяет, нет ли у функции аннотации параметра или возвращаемого значения (self и cls не нужны)

    Args:
        node: Function definition
        in_class: True if the function is defined directly in a class body

    Returns:
        bool: True if something is not annotated
    """
    args = node.args
    positional = args.posonlyargs + args.args
    is_static = any(isinstance(item, ast.Name) and item.id == 'staticmethod' for item in node.decorator_list)
    if in_class and not is_static and positional and positional[0].arg in ('self', 'cls'):
        positional = positional[1:]
    every_arg = positional + args.kwonlyargs + [item for item in (args.vararg, args.kwarg) if item is not None]
    return node.returns is None or any(item.annotation is None for item in every_arg)


def _file_params() -> list:
    """
    Parameters of the style test: one per file, the files of `PENDING` are expected to fail
    Параметры теста стиля: по одному на файл, файлы из `PENDING` ожидаемо падают

    Returns:
        list: `pytest.param` items
    """
    params = []
    for path in SOURCE_FILES:
        name = path.relative_to(ROOT_DIR).as_posix()
        marks = [pytest.mark.xfail(strict=True, reason='not brought to the docstring style yet')] if name in PENDING \
            else []
        params.append(pytest.param(path, id=name, marks=marks))
    return params


@pytest.mark.parametrize('path', _file_params())
def test_application_code_follows_the_docstring_style(path: Path) -> None:
    """
    Test that every module, class and function of the application code is documented in both languages and typed
    Проверяет, что каждый модуль, класс и функция кода приложения описаны на двух языках и снабжены типами
    """
    name = path.relative_to(ROOT_DIR).as_posix()
    problems = find_problems(path.read_text(encoding='utf-8'), is_migration='migrations/versions' in name)
    assert not problems, f'{name}:\n' + '\n'.join(problems)


def test_the_checker_accepts_a_compliant_source() -> None:
    """
    Test that a source that follows the rules has no problems
    Проверяет, что у исходного текста, соответствующего правилам, нет замечаний
    """
    assert not find_problems(COMPLIANT_SOURCE)


def test_the_checker_reports_every_kind_of_problem() -> None:
    """
    Test that each broken rule is reported: no docstring, no Russian, not on its own line, no hints, blank lines
    Проверяет, что каждое нарушенное правило замечено: нет docstring, нет русского, не на своей строке, нет аннотаций,
    пустые строки
    """
    problems = find_problems(BROKEN_SOURCE)
    expected = [
        '<module> (line 1): the docstring does not start on its own line',
        '<module> (line 1): the docstring has no Russian text',
        'no_docstring (line 4): no docstring',
        'english_only (line 8): the docstring has no Russian text',
        'not_on_its_own_line (line 15): the docstring does not start on its own line',
        'no_hints (line 20): missing type hints',
        'blank_between_sections (line 28): blank line between the docstring sections',
    ]
    assert sorted(problems) == sorted(expected)


def test_the_checker_skips_the_template_functions_of_a_migration() -> None:
    """
    Test that `upgrade` and `downgrade` of a migration need no docstring, other functions do
    Проверяет, что `upgrade` и `downgrade` миграции не требуют docstring, остальные функции требуют
    """
    source = ('''"""
Revision
Ревизия
"""


def upgrade() -> None:
    pass


def helper() -> None:
    pass
''')
    assert find_problems(source, is_migration=True) == ['helper (line 11): no docstring']
