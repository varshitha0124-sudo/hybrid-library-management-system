# Hybrid Library Management System

A portfolio-ready Flask and SQLite library platform with a compatible command-line interface. The system supports physical lending, digital documents, student verification, reservations, renewals, overdue fines, reporting, backups and isolated demo data.

## Problem and proposed solution

Small libraries often track catalogue records, circulation, student eligibility and digital documents in separate spreadsheets or tools. This project brings those workflows into one role-based web application, with a local SQLite option and a PostgreSQL-compatible deployment path.

## Objectives

- Keep catalogue and circulation records in one application.
- Enforce role-based access and student verification.
- Track physical loans, reservations, renewals, overdue fines and digital reading progress.
- Support local development without cloud credentials while allowing managed PostgreSQL and object storage in deployment.
- Demonstrate secure file handling, database integrity, backups and isolated automated testing.

## Features

- Super Admin, Librarian and Student roles; legacy `finance_admin` accounts remain supported.
- Password hashing, CSRF protection, role authorization and secure sessions.
- One-time Super Admin bootstrap protected by `SUPER_ADMIN_SETUP_TOKEN`.
- Super Admin-only librarian provisioning, activation/deactivation, temporary password reset and account audit logs.
- Book CRUD, metadata, title/author/ISBN/category search, filters and pagination.
- Physical issue, return, two renewals, 21-day loans and reservations.
- Two-day grace period and automatic ₹2-per-day overdue fines.
- Student accounts, verification workflow, borrowing history, fines and reading progress.
- Secure PDF, EPUB, TXT, DOC, DOCX and ODT uploads with unique filenames.
- PDF browser embedding, safe EPUB text fallback and download fallback for office documents.
- Reports for books, students, loans, overdue items, reservations and fines.
- ZIP backup and validated restore with an automatic pre-restore backup.
- Separate fictional demo database and demo uploads.
- Preserved terminal/CLI application.

## Screenshots

Add portfolio screenshots here before publishing, for example:

1. Role-based dashboard
2. Book catalogue and filters
3. Student borrowing page
4. Digital reader and reports

Do not capture real user records, passwords, private uploads or production secrets.

## Architecture

- `app.py`: Flask application, routes, authorization, migrations and services.
- `src/extensions.py`: shared SQLAlchemy, Flask-Login and CSRF extensions.
- `src/models.py`: database models.
- `src/authentication.py`: user model and password hashing.
- `src/database.py` and `src/library.py`: preserved CLI database/library functions.
- `templates/`: Jinja templates.
- `static/`: CSS and static assets.
- `uploads/`: local/private digital documents; ignored by Git.
- `data/library.db`: local database; ignored by Git.
- `scripts/seed_demo.py`: idempotent isolated demo seeder.
- `tests/`: pytest suite using temporary database and upload paths.

```mermaid
flowchart LR
    Browser[Browser and Jinja templates] --> Flask[Flask routes and authorization]
    CLI[Preserved command-line interface] --> Library[Library service functions]
    Flask --> Models[SQLAlchemy models]
    Library --> Models
    Models --> DB[(SQLite locally or PostgreSQL in deployment)]
    Flask --> Files[Storage adapter]
    Files --> Local[Local uploads]
    Files --> Cloud[Optional Supabase Storage]
    Flask --> BooksAPI[Optional Google Books API]
```

### Main data relationships

Users authenticate separately from student library profiles. A student profile can have many transactions, reservations and reading-progress rows. A book can have many transactions, reservations and reading-progress rows. A transaction can have one fine. Partial unique indexes prevent duplicate active loans and duplicate pending reservations for a student/book pair.

### Main user workflow

```mermaid
flowchart TD
    Login[Register or log in] --> Role{Role}
    Role -->|Student| Browse[Browse and search catalogue]
    Browse --> Action{Available copy?}
    Action -->|Yes| Borrow[Borrow or open digital book]
    Action -->|No| Reserve[Place reservation]
    Borrow --> Track[Track due date and reading progress]
    Track --> Return[Return or request renewal]
    Role -->|Librarian or Admin| Operate[Manage books, verification and circulation]
    Operate --> Reports[Review reports and fines]
    Role -->|Super Admin| Admin[Manage staff and protected operations]
```

### Technology choices

| Technology | Purpose |
| --- | --- |
| Python and Flask | Server-rendered routes and application logic in a compact, explainable stack. |
| SQLAlchemy and Flask-Migrate | Shared database model layer and reviewed schema revisions. |
| SQLite | Self-contained local setup and isolated tests. |
| PostgreSQL | Managed relational persistence for deployment. |
| Jinja, HTML, CSS and JavaScript | Responsive server-rendered pages without a required frontend build pipeline. |
| Flask-Login and Flask-WTF | Login sessions, CSRF protection and form handling. |
| Optional Supabase Storage | Private digital-file storage and time-limited signed downloads. |
| pytest | Regression coverage using isolated test databases. |

## Local Windows / VS Code setup

```powershell
Set-Location "C:\Users\prema\OneDrive\Documents\Python Projects\Library Management System"
py -m venv .venv
& .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Configure local secrets in the terminal or in an untracked `.env` file:

```powershell
$env:LIBRARY_SECRET_KEY = "replace-with-a-long-random-value"
$env:SUPER_ADMIN_SETUP_TOKEN = "replace-with-a-separate-bootstrap-token"
$env:LIBRARY_COOKIE_SECURE = "0"
$env:FLASK_DEBUG = "0"
```

Start the web app:

```powershell
& .\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:5000/login`. On a fresh database, visit `/setup/super-admin` once while `SUPER_ADMIN_SETUP_TOKEN` is configured. The setup route is disabled after the first Super Admin is created.

Run the preserved CLI:

```powershell
& .\.venv\Scripts\python.exe main.py
```

## Isolated demo environment

The demo seeder never uses `data/library.db`. It forces storage into `demo_data/` and `demo_uploads/`, both ignored by Git:

```powershell
& .\.venv\Scripts\python.exe scripts\seed_demo.py
```

Start the demo explicitly:

```powershell
$env:LIBRARY_DATA_DIR = "$PWD\demo_data"
$env:LIBRARY_UPLOAD_DIR = "$PWD\demo_uploads"
$env:LIBRARY_DEMO_MODE = "1"
$env:LIBRARY_SECRET_KEY = "generate-a-demo-only-random-value"
& .\.venv\Scripts\python.exe app.py
```

Demo accounts are listed in [DEMO_CREDENTIALS.md](./DEMO_CREDENTIALS.md). They are fictional and must not be reused in production. Demo mode disables Super Admin bootstrap by default, book deletion and backup restore. The seeder is idempotent and includes fictional physical, digital and hybrid catalogue records plus transactions, fines, reservations and reading progress.

The demo seeder refuses to run when `DATABASE_URL` is set. It uses only the
isolated local `demo_data/` SQLite database and `demo_uploads/` directory; it
cannot seed Neon. Render does not run this seeder during startup. Do not add it
to the Render start command.

### Restoring the recovered demo catalogue to production

`src/demo_restore_data.json` is a read-only extraction from the existing local
`demo_data/library.db`; it contains no user table or password data. It records
12 books, 6 fictional student profiles, 3 transactions, 2 fines, 1 reservation
and 2 reading-progress rows. The production-only restore page is available to
the Super Admin at `/admin/demo-data`. It previews inserts and skips, then
requires CSRF and the exact typed confirmation before adding only missing
records in one transaction. It never updates users or matching records. The
8 referenced demo digital files are not uploaded to Supabase and demo login
users are not imported. The Super Admin must review the page and explicitly
submit the import; deployment and startup do not perform it.

### One-time production Super Admin setup

Render keeps `LIBRARY_ENABLE_SUPER_ADMIN_SETUP=0` by default. To bootstrap an
empty administrative surface safely, temporarily set this variable to `1` in
the existing Render service and set a strong random `SUPER_ADMIN_SETUP_TOKEN`
there. Open `/setup/super-admin`, provide the token, your own email, name and a
unique password of at least 12 characters. The endpoint is CSRF protected,
checks the token server-side and creates only the first Super Admin. Concurrent
requests are serialized by a PostgreSQL advisory transaction lock. Existing
accounts are never changed; using an existing email is rejected. After setup,
set `LIBRARY_ENABLE_SUPER_ADMIN_SETUP=0` again. Keep the token private and
rotate/remove it after bootstrap. Verify using a read-only Neon query selecting
only `email`, `role` and `is_active`; never select `password_hash`.

## Testing

The test suite creates a separate temporary database and upload directory. It never uses the real local database or uploads:

```powershell
& .\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

Covered workflows include authentication, roles, Super Admin bootstrap, book CRUD, borrowing, returning, renewals, reservations, fines, digital upload/download, reading progress, CSRF, backup and restore.

The suite uses a temporary test database and does not test against `data/library.db`.

The automated suite is route/service testing, not a substitute for checking the hosted layout in real browsers. No browser automation runner is currently included.

## Backup and restore

Super Admins can download a ZIP containing the SQLite database and uploaded files. Restore accepts only validated ZIP archives containing `library.db`, rejects path traversal, checks SQLite integrity and creates a pre-restore backup first. Backup and restore are disabled in demo mode.

## Render Free deployment

This repository includes [render.yaml](./render.yaml). Do not deploy automatically from this project session. In Render:

1. Create a Web Service from the GitHub repository.
2. Use the repository `render.yaml`, or set the following manually:
   - Build command: `pip install -r requirements.txt`
   - Start command: `gunicorn --bind 0.0.0.0:$PORT app:app`
3. Create a separate free Neon PostgreSQL database and set `DATABASE_URL` in Render.
4. Create a private Supabase Storage bucket and set `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and `SUPABASE_STORAGE_BUCKET`.
5. Configure `LIBRARY_COOKIE_SECURE=1`, `LIBRARY_DEMO_MODE=1`, and private `LIBRARY_SECRET_KEY`.
6. Do not configure local data/upload paths on Render; the service uses Neon and Supabase when those variables are present.
7. Demo seeding must target only the separate demo database. Never run it against local `data/library.db`.

Local development continues to use SQLite and `uploads/` when `DATABASE_URL` and Supabase variables are absent. SQLite backup/restore remains local-only; restore is disabled for PostgreSQL deployments.

### PostgreSQL schema migrations

The committed [migrations/](./migrations/) directory is the reviewed Alembic
baseline for the current SQLAlchemy models. Gunicorn startup never creates or
changes a PostgreSQL schema. Run migration commands as a separate, controlled
deployment step and review every generated revision before applying it.

For a **new, empty** Neon database:

```powershell
flask --app app db upgrade
flask --app app db current
```

For an **existing** database, first inspect its tables and columns and compare
them with [migrations/versions/0001_initial_schema.py](./migrations/versions/0001_initial_schema.py).
If and only if the existing schema already matches that baseline, register the
baseline without executing its create-table operations, then upgrade future
revisions:

```powershell
flask --app app db stamp 0001_initial_schema
flask --app app db upgrade
```

Do not stamp an older or partially migrated database. Create a reviewed,
targeted revision for any schema difference first. Never run these commands
against the original local SQLite database without an explicit backup and
approval. A brand-new local SQLite database is initialized automatically for
normal local development; existing local database files are not changed during
application startup.

When models change, generate and review a revision in a controlled environment:

```powershell
flask --app app db migrate -m "describe the schema change"
flask --app app db check
flask --app app db upgrade
```

The `migrate` output is a draft. Review its operations and test it against a
new temporary database before applying it to any shared environment.

### Preflight for migration 0002

Before upgrading an existing database, inspect duplicate active loans and
pending reservations with read-only queries:

```sql
SELECT student_id, book_id, COUNT(*) AS active_count
FROM transactions
WHERE status = 'Issued'
GROUP BY student_id, book_id
HAVING COUNT(*) > 1;

SELECT student_id, book_id, COUNT(*) AS pending_count
FROM reservations
WHERE status = 'Pending'
GROUP BY student_id, book_id
HAVING COUNT(*) > 1;
```

These queries work in SQLite and PostgreSQL. Review every returned group and
its inventory/loan history. Resolve duplicates through an audited, reviewed
data-fix plan that retains the correct loan or reservation and reconciles
`available_copies`; do not delete rows or run generic cleanup SQL. Re-run both
queries and confirm they return no rows before applying migration 0002.

### Role permissions

| Role | Permissions |
| --- | --- |
| Super Admin (`super_admin`) | Full user/staff administration, library operations, finance and backup/restore. |
| Admin (`admin`) | Staff and library administration, books, student verification, circulation, reservations, reports and fine viewing. Cannot create/disable Admin or Super Admin accounts or record fine payments. |
| Librarian (`librarian`) | Books, student verification, circulation, reservations and fine viewing. |
| Student (`student`) | Own account, catalogue, own loans/reservations and digital reading. |
| Finance (`finance_admin`, retained) | Reports and fine viewing/payment; no library or staff administration. |

Role values are stored as strings, so adding `admin` does not require rewriting
existing role data. Existing `finance_admin` assignments remain unchanged.

### Remaining operational notes

Login throttling is in process memory. It protects a single process and is
reset when the process restarts; a multi-worker deployment should use a shared
rate-limit store before relying on it as the only brute-force control. Staff
password setup/reset requires the Super Admin to enter a password and deliver
it through an approved out-of-band channel. No email delivery service is
configured. No automated browser runner is part of the project dependencies;
use the manual viewport checklist in the QA report for 375px, 768px and 1366px.

## Interview and portfolio notes

### Application flow

1. A user registers or logs in; Flask-Login loads the account and role checks guard protected routes.
2. Staff maintain catalogue records and verify student profiles.
3. Borrowing and reservation operations update records in database transactions; unique partial indexes protect key duplicate cases.
4. Returns close loans and calculate eligible fines; students can review their circulation and reading state.
5. Digital uploads use local storage in development or optional private Supabase Storage in deployment.

### Resume summary

Built a role-based hybrid library management application using Flask, SQLAlchemy, SQLite/PostgreSQL and optional Supabase Storage. Implemented catalogue management, student verification, circulation, reservations, renewals, fines, digital reading, protected backups, database integrity safeguards and isolated pytest coverage.

### Likely interview questions

**Why support SQLite and PostgreSQL?** SQLite makes local setup and tests self-contained; PostgreSQL supports managed deployment while SQLAlchemy keeps the model layer shared.

**How are duplicate active loans prevented?** Application checks provide useful messages, while partial unique indexes enforce one active loan per student/book pair under competing requests.

**How are passwords stored?** Werkzeug password hashing is used; plaintext passwords are not stored. Staff password setup/reset requires secure out-of-band delivery because no email service is configured.

**How are digital files protected?** Upload validation and generated storage names are used; cloud downloads can use signed URLs. The service-role key remains server-side. Office formats use download fallback and EPUB support is a text fallback.

**How is test data isolated?** Pytest configures temporary database and upload paths. Production services and the original local database are not test targets.

**What would you improve next?** Add a shared rate-limit backend for multi-worker deployments, browser-driven responsive tests, a real password-delivery service, and broader EPUB rendering and accessibility checks.

## Manual browser checklist

When a browser runner is available, verify registration/login, role-specific dashboards, catalogue filters and pagination, add/edit/delete flows, borrowing/return/renewal/reservation, digital reading/download, form errors, navigation and console/network errors at 375px, 768px and 1366px. Use fictional demo accounts only and avoid real user records.

## Public repository safety

- Never commit `.env`, SQLite databases, backups, demo runtime directories or uploaded documents.
- Never commit production credentials or setup tokens.
- The demo credentials are intentionally fictional and isolated from local data.
- Review `git diff` and run a secret scanner before publishing.

## External services and limitations

Production storage is selected automatically: SQLite plus local uploads for development, Neon PostgreSQL plus Supabase Storage when production variables are configured. The Supabase service-role key is backend-only and is never sent to frontend code. External Neon and Supabase credentials must be configured manually; this repository does not create or verify them.

Google Books search uses the public volumes endpoint through the Flask backend. Set the optional `GOOGLE_BOOKS_API_KEY` environment variable for a project quota; anonymous access is attempted when it is omitted. Searches use bounded retries for temporary failures, distinguish quota/auth/service/network errors, and paginate results. No external student-verification provider is configured; verification uses the admin-managed external ID and Pending/Verified/Rejected workflow. EPUB reading is a safe text fallback rather than a full CSS-preserving EPUB reader. DOC/DOCX/ODT files use secure download fallback.
