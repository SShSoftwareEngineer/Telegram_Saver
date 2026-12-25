# Development

## Tests
```bash
poetry run pytest
```

Telethon is mocked: the tests do not connect to Telegram.

## CI

GitHub Actions runs `mypy`, `pylint` and the tests (on Ubuntu and Windows) on every pull request and push to `master`
(`.github/workflows/tests.yml`).

## Releases

A release: raise `version` in `pyproject.toml`, merge it into `master`, then push a tag with the same number
(`git tag v1.2.3`, `git push origin v1.2.3`). `.github/workflows/release.yml` repeats the checks and creates the GitHub
Release; started by hand, it is a dry run without a release. Edit the notes of the release after the workflow has
created it: a release made in the web interface first is kept as it is, without the automatic notes.

## Code style

Comments and docstrings are bilingual (English and Russian): [`docstring-style.md`](docstring-style.md) (in
Russian).

## IDE notes

**PyCharm shows the Telethon classes as unresolved.** PyCharm does not analyze files larger than 2.5 MB, and
`.venv/Lib/site-packages/telethon/tl/types/__init__.py` (all the Telegram types) is about 2.9 MB, so every
`from telethon.tl.types import ...` is marked as an unresolved reference and the values taken from Telethon are shown
as `Any | None`. Raise the limit: *Help -> Edit Custom Properties...*, add the line `idea.max.intellisense.filesize=5000`,
save the file and restart PyCharm.

**PyCharm spelling and "package is not listed" warnings.** Technical words (`testserver`, `noopener`, `caplog`...) are
added to the project dictionary (*Alt+Enter -> Save to project dictionary*). If PyCharm says that `alembic` is not
listed in the requirements, check *Settings -> Project -> Python Interpreter*: it must be `.venv\Scripts\python.exe`.
