# Telegram Saver - Content Archive System

Personal archive of Telegram content: select messages in Telegram, save them (with media) to a local database,
then browse, search, tag and export them in a web interface.

## Overview
A single-user application that runs on your computer. It logs in to your Telegram account (Telethon), shows your chats
and messages, and saves the ones you choose to an SQLite database and to a local media directory.

## Features
- **Selective saving**: pick messages from any chat (including "Saved Messages") and save them with their media files
- **Multi-type content**: text, photos, video, audio, documents, link previews, forwarded messages, sender metadata
- **Search and filters**: by chat, date, text and tags (any or all of the tags), both in Telegram and in the archive
- **Tags**: add, remove and rename tags for the checked messages, rename a tag in all messages, sort the tag list,
  pick several tags at once for the tag filter
- **Export**: selected messages to a standalone HTML page and a JSON file with copied media files
- **Maintenance**: report of media files without database records, recreation of lost message HTML files, re-download
  of missing files (up to 100 per run), database backup (also made at the start if the newest copy is older than 14 days)
- **Database abstraction**: SQLAlchemy ORM with SQLite (the schema is designed to be portable to PostgreSQL); the schema
  is versioned with Alembic migrations that are applied at the start (a backup copy of the database is made first)

## Architecture
- **Telegram**: Telethon; its asyncio event loop runs in a background thread
- **Database**: SQLite via SQLAlchemy ORM
- **Web layer**: FastAPI + Jinja2 templates + Vanilla JavaScript; routes return JSON with HTML fragments
- **Concurrency**: regular `def` routes (run by Starlette in a thread pool) and one global lock around the
  application state; the app is single-user and runs with one worker
- **Data flow**: Telegram API → Telethon handler → SQLAlchemy → SQLite → FastAPI routes → browser

## Requirements
- Python 3.14 or newer
- [Poetry](https://python-poetry.org/) for dependency management
- A Telegram account and API credentials (see below)
- A current browser: Chrome and Edge are the tested ones; Firefox works (the font is a little smaller); Safari is not
  tested. The interface needs a window of at least 1100 x 600 px (below that the page scrolls)

## Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/SShSoftwareEngineer/Telegram_Saver.git
   cd Telegram_Saver
   ```
2. **Install Poetry (if not already installed):**
   - Linux/macOS:
     ```bash
     curl -sSL https://install.python-poetry.org | python3 -
     ```
   - Windows (PowerShell):
     ```powershell
     (Invoke-WebRequest -Uri https://install.python-poetry.org -UseBasicParsing).Content | py -
     ```
3. **Install the dependencies:**
   ```bash
   poetry install
   poetry shell
   ```
4. **Get your Telegram API parameters** (`API_ID` and `API_HASH`):
   1. Open [my.telegram.org](https://my.telegram.org) and log in with your phone number (a code arrives in Telegram).
   2. Open **API development tools**.
   3. Create an application: any *App title* and *Short name*; the platform and description do not matter.
   4. Copy **App api_id** and **App api_hash** from the page. Keep them private: they identify your application and
      belong to your account.
5. **Create a profile.** A profile is a directory `profiles/<profile name>/` with all the data of one Telegram account:
   `.env` (settings), `telegram.session`, `profile.json` (ID and name of the account), `database/` (the database and
   its backups), `media_storage/`, `exported_messages/` and `cache/` (previews, chat avatars). The profile name is any name
   you choose (letters, digits, `_` and `-`), it is the directory name and is stored nowhere else. The directory is
   excluded from git. The easiest way is to start the application (step 6): with no profiles it offers to create one
   (the file `.env` is copied from the template `.env.example`). Fill in `profiles/<profile name>/.env`:

   | Variable   | Description                                                                             |
   |------------|-----------------------------------------------------------------------------------------|
   | `PHONE`    | Phone number of the Telegram account in international format, e.g. `+380991234567`      |
   | `PASSWORD` | Cloud (two-step verification) password of the account; leave empty if it is not enabled |
   | `API_ID`   | `App api_id` from my.telegram.org                                                       |
   | `API_HASH` | `App api_hash` from my.telegram.org                                                     |

   **A second profile** (another account) is created by hand: create the directory `profiles/<second name>/`, copy
   `.env` from the first profile into it and change the settings (at least `PHONE`). Do not copy `telegram.session`,
   `profile.json` and `database/`: they belong to the first account. The other directories are created by the
   application at the first start. With one profile the application takes it without asking, so nothing hints at
   this; with two or more profiles the console menu appears at the start (its item `0` creates a profile too).

   Which profile runs: `python telegram_saver.py --profile <profile name>`; without the argument the environment variable
   `TELEGRAM_SAVER_PROFILE` (the launcher sets it itself; set it by hand only to start `uvicorn web.main:app`
   directly); without it the only existing profile; with several profiles a numbered menu in the console (with the
   account names) that also creates a new profile. To change the profile, restart the application. The first login
   stores the account ID in `profile.json`; later the application refuses to work if the session belongs to another
   account. The profile in use is shown in the header of the page.
6. **Run the application:**
   ```bash
   python telegram_saver.py
   ```
   or, with the profile in the environment variable:
   ```bash
   uvicorn web.main:app --host 127.0.0.1 --port 5000
   ```
   On the first start Telegram sends a login code (enter it in the console). If the code does not arrive, use
   `tools/telegram_qr_login.py [--profile <profile name>]` (login by QR code). Then open `http://localhost:5000` in your browser.

   Run with **one worker and without `--reload`**: every start logs in to Telegram and the application state is global.

   The server listens only on `127.0.0.1:5000` (`HOST` and `PORT` in `config.py`) and rejects with 403 the
   requests addressed to another host, sent from another site (`Origin`) or marked `Sec-Fetch-Site: cross-site`, so a
   web page open in your browser cannot control the application. Open it at `http://127.0.0.1:5000` or
   `http://localhost:5000`; a reverse proxy or another port needs the same values in the config.
7. **Stop the application:** press `Ctrl+C` in the terminal. In the PyCharm *Run* window `Ctrl+C` does not reach the
   process: use the **Stop** button.

The directory `profiles/` (the `.env` settings, the session files, the databases and the media) gives access to
your account and data: never commit or share it.

## Usage

The page has two tabs:

- **Telegram**: the list of your chats (with filters by type, Telegram folder and title; the list is loaded at the
  start and by **Refresh chats**) and the messages of the selected chat (filters by date and text). Check the messages you want and press **Save selection to database**: texts, media
  files and an HTML copy of the message are saved to the database and to `media_storage/`. Already saved messages are
  marked. Under each message a line summarizes its files, e.g. `2 Images, Video`.
- **Database**: the archive. Filter by chat, date, text and tags; open a message to see its details. Check messages
  to tag them (the tag buttons act on the checked messages), export them to HTML (`exported_messages/`) or delete
  them. The buttons that need checked messages are disabled until at least one message is checked.

The status bar at the bottom shows the progress and the result of every operation. Service operations (report of
files without records, recreation of lost message HTML files, re-download of missing media, backup) are in the
database maintenance menu.

## Database

### Current: SQLite

- **Pros**: zero configuration, a single file, suitable for personal use
- **Location**: `profiles/<profile name>/database/telegram_archive.db`

### Schema migrations

The schema is versioned with Alembic (`migrations/versions/`, the same scripts for all profiles). At the start the
application brings the database of the selected profile up to date: a new database is created, an old one gets the
pending migrations after a backup copy `database/backup/telegram_archive_before_migration_<date>.db`. Every profile
is migrated when it is started. A schema change is always a new revision, never an edit of an old one:
`alembic revision --autogenerate -m "description"` (PowerShell: `$env:TELEGRAM_SAVER_PROFILE='<profile>'` first).

**The start stops with "the database was migrated by a newer version"** - the database has a schema revision that this
code does not know (for example, you went back to an older git branch after a newer one had migrated the profile). The
database is not changed. Either start the newer code (the branch that made the migration), or restore the database
from the copy `*_before_migration_*` in `database/backup/` (it holds the schema before that migration; the data saved
after the migration is lost) and start the older code.

### PostgreSQL

The schema is designed with SQLAlchemy ORM to be portable and the Telegram IDs are `BigInteger`, but PostgreSQL is not
supported yet (see the roadmap).

## Tests
```bash
pytest
```

GitHub Actions runs `mypy`, `pylint` and the tests (on Ubuntu and Windows) on every pull request and push to `master`
(`.github/workflows/tests.yml`).

A release: raise `version` in `pyproject.toml`, merge it into `master`, then push a tag with the same number
(`git tag v1.2.3`, `git push origin v1.2.3`). `.github/workflows/release.yml` repeats the checks and creates the GitHub
Release; started by hand, it is a dry run without a release.

### Development notes

**PyCharm shows the Telethon classes as unresolved.** PyCharm does not analyze files larger than 2.5 MB, and
`.venv/Lib/site-packages/telethon/tl/types/__init__.py` (all the Telegram types) is about 2.9 MB, so every
`from telethon.tl.types import ...` is marked as an unresolved reference and the values taken from Telethon are shown
as `Any | None`. Raise the limit: *Help -> Edit Custom Properties...*, add the line `idea.max.intellisense.filesize=5000`,
save the file and restart PyCharm.

**PyCharm spelling and "package is not listed" warnings.** Technical words (`testserver`, `noopener`, `caplog`...) are
added to the project dictionary (*Alt+Enter -> Save to project dictionary*). If PyCharm says that `alembic` is not
listed in the requirements, check *Settings -> Project -> Python Interpreter*: it must be `.venv\Scripts\python.exe`.

Telethon is mocked: the tests do not connect to Telegram.

## Roadmap

The detailed plan (in Russian, with the order of work) is in [`ROADMAP.md`](ROADMAP.md). In short, in this order:

- [ ] Backup rotation, filter of archived messages without tags, one style of the controls
- [x] Data per profile, preview cache, chat avatars
- [x] Audio, other files, polls, locations and contacts are shown; a video and other files can be downloaded before saving
- [ ] Frontend optimization (an explicit contract between the routes and the page)
- [ ] Alembic migrations (`BigInteger` ID columns), source chats of "Saved Messages" (list of chats and a filter),
  deleting messages from "Saved Messages" in Telegram itself
- [x] Export to HTML and JSON; Export / Delete / Export & Delete actions of the database tab
- [x] Database backup at the start if the newest one is older than 14 days; CI (pytest)
- [ ] Interface: the window fits the browser window, a draggable divider between the list and the details, cross-browser check
- [x] Telegram: a filter of the chat list by a Telegram folder, a cache of the chat list
- [ ] CI and releases
- [ ] Fully asynchronous `TelegramHandler` and async SQLAlchemy sessions instead of the global lock
- [ ] Optional: pagination of the archive list, PostgreSQL, multi-user mode (state per session instead of global)

## License

This project is licensed under the MIT License.

## Contact

**Sergiy Shypulin**

- Email: [s.shypulin@gmail.com](mailto:s.shypulin@gmail.com)
- LinkedIn: [linkedin.com/in/sergiy-shypulin](https://linkedin.com/in/sergiy-shypulin)
- GitHub: [@SShSoftwareEngineer](https://github.com/SShSoftwareEngineer)
