# Telegram Saver - Content Archive System

[![Checks](https://github.com/SShSoftwareEngineer/Telegram_Saver/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/SShSoftwareEngineer/Telegram_Saver/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green)](LICENSE)

![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![Telethon](https://img.shields.io/badge/Telethon-26A5E4?logo=telegram&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-D71F00?logo=sqlalchemy&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)
![Jinja](https://img.shields.io/badge/Jinja-B41717?logo=jinja&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?logo=javascript&logoColor=black)
![pytest](https://img.shields.io/badge/pytest-0A9EDC?logo=pytest&logoColor=white)
![Poetry](https://img.shields.io/badge/Poetry-60A5FA?logo=poetry&logoColor=white)

Personal archive of Telegram content: select messages in Telegram, save them (with media) to a local database,
then browse, search, tag and export them in a web interface.

## Overview
A single-user application that runs on your computer. It logs in to your Telegram account (Telethon), shows your chats
and messages, and saves the ones you choose to an SQLite database and to a local media directory.

## Screenshots

The data is invented.

**Telegram tab**: chats, messages with the saved ones marked, message details.

![Telegram tab](docs/images/telegram.png)

**Database tab**: the archive with filters and tags.

![Database tab](docs/images/database.png)

## Features
- **Selective saving**: pick messages from any chat (including "Saved Messages") and save them with their media files
- **Multi-type content**: text, photos, video, audio, documents, link previews, polls, locations, contacts, forwarded
  messages, sender metadata
- **Preview before saving**: small files are shown when a message is opened, bigger ones are downloaded by a button
- **Search and filters**: in Telegram by chat type, Telegram folder, chat name, date and message text; in the archive by
  chat, date, text and tags (any or all of them, messages without tags too); both by the source chat of the messages of
  "Saved Messages"
- **Clean up "Saved Messages"**: delete the checked messages from Telegram, or save them first and then delete
- **Tags**: add, remove and rename tags for the checked messages, rename a tag in all messages, sort the tag list,
  pick several tags at once for the tag filter
- **Export**: selected messages to one HTML page and a JSON file with copied media files
- **Read without the application**: every saved message gets its own HTML page, and an export makes one too; copy a page
  together with its media files (the folder of a saved message; for an export, the HTML file and the folder with the
  date) and open it in a browser on another device
- **Maintenance**: report of media files without database records, recreation of lost message HTML files, re-download
  of missing files (up to 100 per run), database backup (also made at the start if the newest copy is older than 14
  days; the latest 10 copies are kept)
- **Database abstraction**: SQLAlchemy ORM with SQLite (the schema is designed to be portable to PostgreSQL); the schema
  is versioned with Alembic migrations that are applied at the start (a backup copy of the database is made first)

## Tech stack

| Area             | Tools                                                    |
|------------------|----------------------------------------------------------|
| Language         | Python 3.14, type annotations checked by mypy            |
| Telegram         | Telethon (MTProto client, a user account, not a bot)     |
| Web              | FastAPI, Uvicorn, Jinja2, vanilla JavaScript and CSS     |
| Database         | SQLite, SQLAlchemy 2 ORM, Alembic migrations             |
| Quality          | pytest (more than 600 tests), pylint, mypy               |
| Delivery         | Poetry, GitHub Actions (checks, release by a version tag) |

## Architecture

```mermaid
flowchart LR
    TG[Telegram] <--> TH[TelegramHandler]
    B[Browser] <--> W[FastAPI routes]
    W <--> TH
    W <--> DH[DatabaseHandler]
    DH <--> DB[(SQLite)]
    TH -- attachments --> M[media_storage]
    W -- HTML copies --> M
    DB -. file paths .-> M
```

- **Telegram**: Telethon; its asyncio event loop runs in a background thread
- **Database**: SQLite via SQLAlchemy ORM
- **Web layer**: FastAPI + Jinja2 templates + Vanilla JavaScript; routes return JSON with HTML fragments
- **Concurrency**: regular `def` routes (run by Starlette in a thread pool) and one global lock around the
  application state; the app is single-user and runs with one worker

## Project structure

```text
telegram_saver.py      the launcher (chooses the profile, starts Uvicorn)
config.py, profiles.py settings and profiles
telegram_handler.py    Telegram client; models in tg_models.py, filters and state in tg_state.py
database_handler.py    database access; models in db_models.py, filters and state in db_state.py
media_text.py          text of link previews, polls, locations and contacts
message_renderer.py    safe HTML from the Telegram text formatting
web/                   FastAPI application: routers, forms, error handling, request protection
templates/, static/    Jinja2 templates, JavaScript and CSS
migrations/            Alembic revisions of the database schema
tools/                 login by QR code
tests/                 pytest tests, Telegram is mocked
docs/                  documentation
profiles/              the data of the accounts (not in git)
```

## Requirements
- Python 3.14 or newer
- [Poetry](https://python-poetry.org/) for dependency management
- A Telegram account and API credentials (see below)
- A current browser: Chrome and Edge are the tested ones; Firefox works (the font is a little smaller); Safari is not
  tested. The interface needs a window of at least 1100 x 600 px (below that the page scrolls)

## Quick start

1. **Clone the repository and install the dependencies** ([Poetry](https://python-poetry.org/docs/#installation)):
   ```bash
   git clone https://github.com/SShSoftwareEngineer/Telegram_Saver.git
   cd Telegram_Saver
   poetry install
   ```
2. **Get `API_ID` and `API_HASH`** of your account at [my.telegram.org](https://my.telegram.org) → **API development
   tools** (any app title and short name).
3. **Start the application:**
   ```bash
   poetry run python telegram_saver.py
   ```
   On the first start it offers to create a profile (`profiles/<profile name>/`, all the data of one account). Fill in
   `profiles/<profile name>/.env` and start again:

   | Variable   | Description                                                                             |
   |------------|-----------------------------------------------------------------------------------------|
   | `PHONE`    | Phone number of the Telegram account in international format, e.g. `+380991234567`      |
   | `PASSWORD` | Cloud (two-step verification) password of the account; leave empty if it is not enabled |
   | `API_ID`   | `App api_id` from my.telegram.org                                                       |
   | `API_HASH` | `App api_hash` from my.telegram.org                                                     |

4. **Log in:** Telegram sends a login code, enter it in the console. Then open `http://localhost:5000` in your browser.

Details (a second profile, login by QR code, stopping, network protection): [Installation](docs/installation.md).

## Usage

The page has two tabs:

- **Telegram**: the list of your chats and the messages of the selected chat. The chats are filtered by type, Telegram
  folder and name; the list is loaded at the start and by **Refresh chats**. The messages are filtered by date (the last
  30 days by default) and text. Check the messages, choose **Save** and press **Do it**: texts, media files and an HTML
  copy of each message are saved to the database and to `media_storage/`. Already saved messages are marked. Under each
  message a line summarizes its files, e.g. `2 Images, Video`. In "Saved Messages" the actions **Delete** (from Telegram,
  the copies in the database stay) and **Save & Delete** are available too.
- **Database**: the archive. Filter by chat, date, text and tags; open a message to see its details. Check messages
  to tag them (the tag buttons act on the checked messages), to export them to HTML and JSON (`exported_messages/`) or
  to delete them together with their files. The buttons that need checked messages are disabled until at least one
  message is checked.

The status bar at the bottom shows the progress and the result of every operation. The button **Database maintenance**
on the Telegram tab reports the files without records, recreates lost message HTML files, downloads missing media again
and backs up the database.

## Data and privacy

- Everything is stored on your computer, in the directory of the profile: the database, the media files, the exports and
  the Telegram session. The application talks only to Telegram; the page loads no external resources.
- The server listens on the local address only and rejects requests sent from other sites.
- Messages are deleted from Telegram only in "Saved Messages", only by your action and after a confirmation.
- The session file and `.env` give access to your account: never share the directory `profiles/`.

## Documentation

- [Installation and profiles](docs/installation.md)
- [Database schema and migrations](docs/database.md)
- [Development: tests, CI, releases](docs/development.md)

## Roadmap

Next:

- Fully asynchronous `TelegramHandler` and async SQLAlchemy sessions instead of the global lock
- Pagination of the archive list, a "whole tag" mode of the tag filter
- Optional: PostgreSQL, deleting messages in other chats, multi-user mode

The detailed plan (in Russian) is in [`ROADMAP.md`](ROADMAP.md).

## License

This project is licensed under the [MIT License](LICENSE).

## Contact

**Sergiy Shypulin**

- Email: [s.shypulin@gmail.com](mailto:s.shypulin@gmail.com)
- LinkedIn: [linkedin.com/in/sergiy-shypulin](https://linkedin.com/in/sergiy-shypulin)
- GitHub: [@SShSoftwareEngineer](https://github.com/SShSoftwareEngineer)
