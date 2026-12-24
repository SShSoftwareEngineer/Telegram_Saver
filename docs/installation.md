# Installation

## Requirements
- Python 3.14 or newer
- [Poetry](https://python-poetry.org/) for dependency management
- A Telegram account and API credentials (see below)
- A current browser: Chrome and Edge are the tested ones; Firefox works (the font is a little smaller); Safari is not
  tested. The interface needs a window of at least 1100 x 600 px (below that the page scrolls)

## Steps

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
   ```
   The commands below start with `poetry run`: it runs them in the virtual environment of the project.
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

   Which profile runs: `poetry run python telegram_saver.py --profile <profile name>`; without the argument the
   environment variable `TELEGRAM_SAVER_PROFILE` (the launcher sets it itself; set it by hand only to start `uvicorn web.main:app`
   directly); without it the only existing profile; with several profiles a numbered menu in the console (with the
   account names) that also creates a new profile. To change the profile, restart the application. The first login
   stores the account ID in `profile.json`; later the application refuses to work if the session belongs to another
   account. The profile in use is shown in the header of the page.
6. **Run the application:**
   ```bash
   poetry run python telegram_saver.py
   ```
   or, with the profile in the environment variable:
   ```bash
   poetry run uvicorn web.main:app --host 127.0.0.1 --port 5000
   ```
   On the first start Telegram sends a login code (enter it in the console). Then open `http://localhost:5000` in your
   browser.

   If the code does not arrive, log in by QR code (the library `qrcode` is needed only for this):
   ```bash
   poetry run pip install qrcode
   poetry run python tools/telegram_qr_login.py --profile <profile name>
   ```

   Run with **one worker and without `--reload`**: every start logs in to Telegram and the application state is global.

   The server listens only on `127.0.0.1:5000` (`HOST` and `PORT` in `config.py`) and rejects with 403 the
   requests addressed to another host, sent from another site (`Origin`) or marked `Sec-Fetch-Site: cross-site`, so a
   web page open in your browser cannot control the application. Open it at `http://127.0.0.1:5000` or
   `http://localhost:5000`; a reverse proxy or another port needs the same values in the config.
7. **Stop the application:** press `Ctrl+C` in the terminal. In the PyCharm *Run* window `Ctrl+C` does not reach the
   process: use the **Stop** button.

The directory `profiles/` (the `.env` settings, the session files, the databases and the media) gives access to
your account and data: never commit or share it.
