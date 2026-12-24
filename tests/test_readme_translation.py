"""
The Russian README (`docs/README.ru.md`) is a translation of `README.md`: what must be the same in both (commands,
diagram, headings, links, pictures, badges) is compared, the text itself is not checked.
Русский README (`docs/README.ru.md`) - перевод `README.md`: сравнивается то, что должно совпадать в обоих (команды,
диаграмма, заголовки, ссылки, картинки, бейджи), сам текст не проверяется.
"""

import posixpath
import re
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
ENGLISH = 'README.md'
RUSSIAN = 'docs/README.ru.md'

# A fenced block with its language; the indented blocks of the lists too
# Блок кода с его языком; в том числе блоки с отступом внутри списков
CODE_BLOCK = re.compile(r'^[ \t]*```(\w*)\n(.*?)^[ \t]*```', re.MULTILINE | re.DOTALL)
# The address of a link or of a picture: `](address)`
# Адрес ссылки или картинки: `](address)`
LINK_TARGET = re.compile(r']\(([^)\s]+)\)')
HEADING = re.compile(r'^(#+) ', re.MULTILINE)


def _read(name: str) -> str:
    """The text of a file of the repository / Текст файла репозитория"""
    return (ROOT / name).read_text(encoding='utf-8')


def _commands(name: str) -> list[tuple[str, str]]:
    """
    The code blocks that are not translated: all but the `text` ones (the tree of the project has descriptions)
    Блоки кода, которые не переводятся: все, кроме `text` (в дереве проекта есть описания)
    """
    return [(language, body) for language, body in CODE_BLOCK.findall(_read(name)) if language != 'text']


def _targets(name: str) -> set[str]:
    """
    The addresses of the links and pictures, the relative ones counted from the repository root. The link from the
    translation to the original is left out: there is no link in the other direction.
    Адреса ссылок и картинок, относительные пересчитаны от корня репозитория. Ссылка из перевода на оригинал не
    учитывается: обратной ссылки нет.
    """
    result = set()
    for target in LINK_TARGET.findall(_read(name)):
        if not target.startswith(('https:', 'http:', 'mailto:', '#')):
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
        if not (name == RUSSIAN and target == ENGLISH):
            result.add(target)
    return result


def test_commands_and_diagram_are_the_same():
    """The commands and the diagram of the translation are the original ones / Команды и диаграмма те же"""
    assert _commands(RUSSIAN) == _commands(ENGLISH)


def test_headings_have_the_same_structure():
    """The same headings of the same levels in the same order / Те же заголовки тех же уровней в том же порядке"""
    levels = [HEADING.findall(CODE_BLOCK.sub('', _read(name))) for name in (ENGLISH, RUSSIAN)]
    assert levels[1] == levels[0]


def test_links_pictures_and_badges_are_the_same():
    """Both files point to the same places / Оба файла ссылаются на одно и то же"""
    assert _targets(RUSSIAN) == _targets(ENGLISH)


@pytest.mark.parametrize('name', [ENGLISH, RUSSIAN])
def test_relative_links_lead_to_existing_files(name: str):
    """A relative link leads to a file of the repository / Относительная ссылка ведет на файл репозитория"""
    missing = [target for target in _targets(name)
               if not target.startswith(('https:', 'http:', 'mailto:', '#')) and not (ROOT / target).exists()]
    assert not missing
