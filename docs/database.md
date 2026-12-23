# Database

## Current: SQLite

- **Pros**: zero configuration, a single file, suitable for personal use
- **Location**: `profiles/<profile name>/database/telegram_archive.db`

## Schema

The main columns of the tables (the full definition is in `db_models.py`):

```mermaid
erDiagram
    direction LR
    dialog_types ||--o{ dialogs : "type of"
    dialogs ||--o{ message_groups : contains
    message_groups ||--o{ files : has
    files }o--|| file_types : "has type"
    message_groups ||--o{ message_group_tag_links : "tagged by"
    message_group_tag_links }o--|| tags : "refers to"

    dialog_types {
        int dialog_type_id PK
        string name
    }
    dialogs {
        bigint dialog_id PK
        string title
        int dialog_type_id FK
    }
    message_groups {
        string grouped_id PK
        datetime date
        text html
        text plain_text
        bigint sender_id
        bigint source_chat_id
        bigint dialog_id FK
    }
    files {
        int id PK
        bigint message_id
        string file_path UK
        int size
        string grouped_id FK
        int file_type_id FK
    }
    file_types {
        int file_type_id PK
        string name
        string default_ext
    }
    message_group_tag_links {
        string message_group_id PK,FK
        int tag_id PK,FK
    }
    tags {
        int id PK
        string name
        int usage_count
    }
```

## Schema migrations

The schema is versioned with Alembic (`migrations/versions/`, the same scripts for all profiles). At the start the
application brings the database of the selected profile up to date: a new database is created, an old one gets the
pending migrations after a backup copy `database/backup/telegram_archive_before_migration_<date>.db`. Every profile
is migrated when it is started. A schema change is always a new revision, never an edit of an old one:
`poetry run alembic revision --autogenerate -m "description"`
(PowerShell: `$env:TELEGRAM_SAVER_PROFILE='<profile>'` first).

**The start stops with "the database was migrated by a newer version"** - the database has a schema revision that this
code does not know (for example, you went back to an older git branch after a newer one had migrated the profile). The
database is not changed. Either start the newer code (the branch that made the migration), or restore the database
from the copy `*_before_migration_*` in `database/backup/` (it holds the schema before that migration; the data saved
after the migration is lost) and start the older code.

## PostgreSQL

The schema is designed with SQLAlchemy ORM to be portable and the Telegram IDs are `BigInteger`, but PostgreSQL is not
supported yet (see the roadmap).
