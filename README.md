# Hybrid Library Management System

A portfolio-ready Flask and SQLite library platform with a compatible command-line interface. The system supports physical lending, digital documents, student verification, reservations, renewals, overdue fines, reporting, backups and isolated demo data.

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

Demo accounts are listed in [DEMO_CREDENTIALS.md](./DEMO_CREDENTIALS.md). They are fictional and must not be reused in production. Demo mode disables Super Admin bootstrap, book deletion and backup restore. The seeder is idempotent and includes fictional physical, digital and hybrid catalogue records plus transactions, fines, reservations and reading progress.

## Testing

The test suite creates a separate temporary database and upload directory. It never uses the real local database or uploads:

```powershell
& .\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

Covered workflows include authentication, roles, Super Admin bootstrap, book CRUD, borrowing, returning, renewals, reservations, fines, digital upload/download, reading progress, CSRF, backup and restore.

The suite uses a temporary test database and does not test against `data/library.db`.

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

After configuring a separate Neon `DATABASE_URL`, install dependencies and run migrations explicitly:

```powershell
flask --app app db init
flask --app app db migrate -m "initial schema"
flask --app app db upgrade
```

Never run these commands with the original local SQLite database as the target. Review generated migration SQL before applying it to Neon.

## Public repository safety

- Never commit `.env`, SQLite databases, backups, demo runtime directories or uploaded documents.
- Never commit production credentials or setup tokens.
- The demo credentials are intentionally fictional and isolated from local data.
- Review `git diff` and run a secret scanner before publishing.

## External services and limitations

Production storage is selected automatically: SQLite plus local uploads for development, Neon PostgreSQL plus Supabase Storage when production variables are configured. The Supabase service-role key is backend-only and is never sent to frontend code. External Neon and Supabase credentials must be configured manually; this repository does not create or verify them.

Google Books search uses the public volumes endpoint through the Flask backend. Set the optional `GOOGLE_BOOKS_API_KEY` environment variable for a project quota; anonymous access is attempted when it is omitted. Searches use bounded retries for temporary failures, distinguish quota/auth/service/network errors, and paginate results. No external student-verification provider is configured; verification uses the admin-managed external ID and Pending/Verified/Rejected workflow. EPUB reading is a safe text fallback rather than a full CSS-preserving EPUB reader. DOC/DOCX/ODT files use secure download fallback.
