
from pathlib import Path
from datetime import date, timedelta
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from decimal import Decimal
from uuid import uuid4
import json
import os
import sqlite3
import stat
import hashlib
import threading
import shutil
import tempfile
import zipfile
import secrets
import mimetypes
import time
from html.parser import HTMLParser
from xml.etree import ElementTree
from dotenv import load_dotenv
from email_validator import EmailNotValidError, validate_email
from flask_migrate import Migrate
from sqlalchemy import update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    send_from_directory,
    send_file
)

from flask_login import (
    LoginManager,
    login_user,
    logout_user,
    login_required,
    current_user
)
from werkzeug.utils import secure_filename
from src.extensions import csrf, db, login_manager
from src import storage


# =====================================================
# 1. PROJECT DIRECTORIES
# =====================================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
DATA_DIR = Path(os.getenv("LIBRARY_DATA_DIR", BASE_DIR / "data"))
UPLOAD_DIR = Path(os.getenv("LIBRARY_UPLOAD_DIR", BASE_DIR / "uploads"))
DIGITAL_BOOK_DIR = UPLOAD_DIR / "books"
BACKUP_DIR = DATA_DIR / "backups"

DATA_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(exist_ok=True)
DIGITAL_BOOK_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR.mkdir(parents=True, exist_ok=True)


# =====================================================
# 2. FLASK APPLICATION
# =====================================================

app = Flask(__name__)

configured_secret = os.getenv("LIBRARY_SECRET_KEY")
if not configured_secret and os.getenv("LIBRARY_DEMO_MODE", "0") != "1":
    raise RuntimeError("LIBRARY_SECRET_KEY must be configured before starting the application")
app.config["SECRET_KEY"] = configured_secret or secrets.token_urlsafe(32)


def _normalise_database_url(value):
    """Normalize common dashboard copy/paste wrappers around a database URL."""
    database_url = (value or "").strip()
    for _ in range(2):
        if len(database_url) >= 2 and database_url[0] == database_url[-1] and database_url[0] in {"'", '"'}:
            database_url = database_url[1:-1].strip()
        if database_url.startswith("DATABASE_URL="):
            database_url = database_url[len("DATABASE_URL="):].strip()
        else:
            break
    if database_url.startswith("postgres://"):
        database_url = "postgresql+psycopg2://" + database_url[len("postgres://"):]
    elif database_url.startswith("postgresql://"):
        database_url = "postgresql+psycopg2://" + database_url[len("postgresql://"):]
    elif database_url.startswith("postgresql+psycopg://"):
        database_url = "postgresql+psycopg2://" + database_url[len("postgresql+psycopg://"):]
    return database_url


def _database_engine_options(database_url):
    """Keep PostgreSQL pooled connections alive across managed-host idle periods."""
    if not (database_url or "").startswith("postgresql"):
        return {}
    query = make_url(database_url).query
    sslmode = query.get("sslmode", "require")
    return {
        "pool_pre_ping": True,
        "pool_recycle": 300,
        "pool_size": 5,
        "max_overflow": 2,
        "pool_timeout": 30,
        "connect_args": {"sslmode": sslmode},
    }


database_url = _normalise_database_url(os.getenv("DATABASE_URL", ""))
app.config["SQLALCHEMY_DATABASE_URI"] = database_url or f"sqlite:///{(DATA_DIR / 'library.db').as_posix()}"
app.config["PRODUCTION_DATABASE"] = database_url.startswith("postgresql")
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = _database_engine_options(database_url)


def _validate_production_storage(database_url):
    if not database_url.startswith("postgresql"):
        return
    storage_error = storage.configuration_error()
    if storage_error:
        raise RuntimeError(
            "Production PostgreSQL requires valid Supabase Storage configuration: "
            + storage_error
        )


_validate_production_storage(database_url)

app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = str(UPLOAD_DIR)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("LIBRARY_COOKIE_SECURE", "0") == "1"
app.config["DEMO_MODE"] = os.getenv("LIBRARY_DEMO_MODE", "0") == "1"
app.config["EXTERNAL_STORAGE"] = storage.configured()


# =====================================================
# 3. DATABASE AND LOGIN MANAGER
# =====================================================

db.init_app(app)
migrate = Migrate(app, db, directory=str(BASE_DIR / "migrations"))

login_manager.init_app(app)
login_manager.login_view = "login"
csrf.init_app(app)


# Import models only after db initialization
from src.authentication import User
from src.models import (
    Book, Student, Transaction, Fine, Reservation, ReadingProgress, AuditLog
)
from src import models


@login_manager.user_loader
def load_user(user_id):
    try:
        user = db.session.get(User, int(user_id))
        return user if user and user.is_active else None
    except (TypeError, ValueError):
        return None


# =====================================================
# 4. DATABASE TABLES AND MIGRATIONS
# =====================================================

def _initialise_new_local_database():
    """Create only a brand-new local SQLite database.

    Existing databases are never changed during application import. Production
    PostgreSQL schemas must be changed through an explicit Flask-Migrate
    command, and the skip flag lets that command target a fresh SQLite file
    without this compatibility initializer running first.
    """
    if app.config["PRODUCTION_DATABASE"] or os.getenv("LIBRARY_SKIP_LOCAL_SCHEMA_INIT") == "1":
        return False
    with app.app_context():
        if db.engine.url.get_backend_name() != "sqlite":
            return False
        database_path = Path(db.engine.url.database or "")
        if not database_path.is_absolute():
            database_path = BASE_DIR / database_path
        if database_path.exists():
            return False
        db.create_all()
        return True


_initialise_new_local_database()


def _overdue_amount(transaction):
    """Return the current automatic fine for a transaction."""
    if not transaction.due_date:
        return Decimal("0.00")

    try:
        due_date = date.fromisoformat(str(transaction.due_date))
    except ValueError:
        return Decimal("0.00")

    end_date = date.today()
    if transaction.return_date:
        try:
            end_date = date.fromisoformat(str(transaction.return_date))
        except ValueError:
            end_date = date.today()

    overdue_days = max((end_date - due_date).days - GRACE_PERIOD_DAYS, 0)
    return Decimal(overdue_days) * FINE_PER_DAY


def _sync_overdue_fines(transactions):
    """Create/update fine records without changing loan or book records."""
    for transaction in transactions:
        amount = _overdue_amount(transaction)
        if amount <= 0:
            continue

        fine = Fine.query.filter_by(transaction_id=transaction.transaction_id).first()
        if fine is None:
            fine = Fine(
                transaction_id=transaction.transaction_id,
                amount=amount,
                created_at=date.today().isoformat()
            )
            db.session.add(fine)
        elif not fine.paid:
            fine.amount = amount

    db.session.commit()


def _role_required(*roles):
    return current_user.is_authenticated and current_user.role in roles


SYSTEM_ADMIN_ROLES = ("super_admin", "admin")
LIBRARY_STAFF_ROLES = ("super_admin", "admin", "librarian")


def _normalise_email(value):
    try:
        return validate_email(value, check_deliverability=False).normalized
    except EmailNotValidError:
        return None


def _audit(action, target_user_id=None, details=""):
    """Record an account-management event without storing passwords."""
    db.session.add(AuditLog(
        actor_user_id=current_user.user_id if current_user.is_authenticated else None,
        target_user_id=target_user_id,
        action=action,
        details=details,
        created_at=date.today().isoformat(),
    ))


LOAN_PERIOD_DAYS = 21
GRACE_PERIOD_DAYS = 2
FINE_PER_DAY = Decimal("2.00")
MAX_RENEWALS = 2


def _current_student():
    if current_user.role != "student":
        return None
    return Student.query.filter_by(email=current_user.email).first()


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        if data.strip():
            self.parts.append(data.strip())


def _extract_epub_text(path):
    with zipfile.ZipFile(path) as archive:
        container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
        rootfile = next(iter(container.iter("{urn:oasis:names:tc:opendocument:xmlns:container}rootfile")))
        opf_path = rootfile.attrib["full-path"]
        opf = ElementTree.fromstring(archive.read(opf_path))
        namespace = {"opf": "http://www.idpf.org/2007/opf"}
        manifest = {
            item.attrib["id"]: item.attrib["href"]
            for item in opf.findall("opf:manifest/opf:item", namespace)
        }
        spine_ids = [item.attrib["idref"] for item in opf.findall("opf:spine/opf:itemref", namespace)]
        base = Path(opf_path).parent
        extractor = _TextExtractor()
        for item_id in spine_ids:
            href = manifest.get(item_id)
            if not href:
                continue
            member = str((base / href).as_posix())
            if member in archive.namelist():
                extractor.feed(archive.read(member).decode("utf-8", errors="replace"))
    return "\n\n".join(extractor.parts)


# =====================================================
# 5. HOME
# =====================================================

@app.route("/")
def home():

    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    return redirect(url_for("login"))


# =====================================================
# 6. STUDENT REGISTRATION
# =====================================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        email = _normalise_email(request.form.get("email", "").strip())
        password = request.form.get("password", "")

        if not name or not email or not password:

            flash("All fields are required.", "warning")
            return redirect(url_for("register"))

        if len(password) < 8:

            flash("Password must contain at least 8 characters.", "warning")
            return redirect(url_for("register"))

        existing_user = User.query.filter_by(email=email).first()

        if existing_user:

            flash("Email is already registered.", "danger")
            return redirect(url_for("register"))

        user = User(
            name=name,
            email=email,
            role="student"
        )

        user.set_password(password)

        student = Student(
            name=name,
            email=email
        )

        db.session.add(user)
        db.session.add(student)
        db.session.commit()

        flash("Registration successful. Please log in.", "success")

        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/setup/super-admin", methods=["GET", "POST"])
def setup_super_admin():
    if app.config["DEMO_MODE"] and os.getenv("LIBRARY_ENABLE_SUPER_ADMIN_SETUP", "0") != "1":
        return "Super Admin setup is disabled in the public demo environment.", 404

    setup_token = os.getenv("SUPER_ADMIN_SETUP_TOKEN")
    if not setup_token:
        return "Super Admin setup is disabled until SUPER_ADMIN_SETUP_TOKEN is configured.", 503

    if request.method == "GET":
        try:
            if User.query.filter_by(role="super_admin").first():
                return "Super Admin setup is already complete.", 404
        except SQLAlchemyError:
            db.session.rollback()
            return "Account setup is temporarily unavailable.", 503
        return render_template("setup_super_admin.html")

    supplied_token = request.form.get("setup_token", "")
    name = request.form.get("name", "").strip()
    email = _normalise_email(request.form.get("email", "").strip())
    password = request.form.get("password", "")
    if not secrets.compare_digest(supplied_token, setup_token):
        flash("Invalid setup token.", "danger")
        return render_template("setup_super_admin.html"), 403
    if not name or not email or len(password) < 12:
        flash("Name, valid email and a password of at least 12 characters are required.", "warning")
        return render_template("setup_super_admin.html"), 400

    try:
        if db.engine.dialect.name == "postgresql":
            db.session.execute(db.text("SELECT pg_advisory_xact_lock(731942680114)"))
        elif db.engine.dialect.name == "sqlite":
            db.session.execute(db.text("BEGIN IMMEDIATE"))
        if User.query.filter_by(role="super_admin").first():
            db.session.rollback()
            return "Super Admin setup is already complete.", 404
        if User.query.filter_by(email=email).first():
            db.session.rollback()
            flash("Email is already registered. Existing accounts were not changed.", "danger")
            return render_template("setup_super_admin.html"), 409
        else:
            user = User(name=name, email=email, role="super_admin", is_active=True)
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash("Super Admin created. You can now log in.", "success")
            return redirect(url_for("login"))
    except IntegrityError:
        db.session.rollback()
        return "Super Admin setup is already complete or the email is already registered.", 409
    except SQLAlchemyError:
        db.session.rollback()
        return "Account setup is temporarily unavailable.", 503


# =====================================================
# 7. LOGIN
# =====================================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        email = _normalise_email(request.form.get("email", "").strip())
        password = request.form.get("password", "")

        throttled = _login_is_throttled(email)
        if throttled:
            flash("Too many failed sign-in attempts. Please wait 15 minutes and try again.", "danger")
            return render_template("login.html"), 429

        try:
            user = User.query.filter_by(email=email).first()
            student = Student.query.filter_by(email=email).first()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Sign-in is temporarily unavailable. Please try again shortly.", "warning")
            return render_template("login.html"), 503
        if user and user.is_active and user.check_password(password):
            _login_clear_failures(email)
            if user.role == "student" and (not student or student.verification_status != "Verified"):
                flash("Your student account is awaiting verification.", "warning")
                return render_template("login.html")

            login_user(user)

            return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "danger")
        _login_record_failure(email)

    return render_template("login.html")


@app.route("/account", methods=["GET", "POST"])
@login_required
def account():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = _normalise_email(request.form.get("email", "").strip())
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        if not name or not email:
            flash("Name and email are required.", "warning")
            return redirect(url_for("account"))
        existing = User.query.filter_by(email=email).first()
        if existing and existing.user_id != current_user.user_id:
            flash("That email is already in use.", "danger")
            return redirect(url_for("account"))
        if new_password:
            if not current_user.check_password(current_password) or len(new_password) < 8:
                flash("Current password is invalid or the new password is too short.", "danger")
                return redirect(url_for("account"))
            current_user.set_password(new_password)
        old_email = current_user.email
        current_user.name = name
        current_user.email = email
        linked_student = Student.query.filter_by(email=old_email).first()
        if linked_student:
            linked_student.name = name
            linked_student.email = email
        db.session.commit()
        flash("Account updated successfully.", "success")
        return redirect(url_for("account"))
    return render_template("account.html", user=current_user)


# =====================================================
# 8. USER MANAGEMENT
# =====================================================

LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW_SECONDS = 900
_LOGIN_FAILURES = {}
_LOGIN_FAILURES_LOCK = threading.Lock()


def _login_keys(email):
    address = request.remote_addr or "unknown"
    return tuple(hashlib.sha256(value.encode()).hexdigest() for value in (f"ip:{address}", f"email:{email or ''}"))


def _login_is_throttled(email):
    now = time.monotonic()
    keys = _login_keys(email)
    with _LOGIN_FAILURES_LOCK:
        for key in keys:
            attempts = [stamp for stamp in _LOGIN_FAILURES.get(key, []) if now - stamp < LOGIN_FAILURE_WINDOW_SECONDS]
            if attempts:
                _LOGIN_FAILURES[key] = attempts
            else:
                _LOGIN_FAILURES.pop(key, None)
            if len(attempts) >= LOGIN_FAILURE_LIMIT:
                return True
    return False


def _login_record_failure(email):
    now = time.monotonic()
    with _LOGIN_FAILURES_LOCK:
        for key in _login_keys(email):
            attempts = [stamp for stamp in _LOGIN_FAILURES.get(key, []) if now - stamp < LOGIN_FAILURE_WINDOW_SECONDS]
            attempts.append(now)
            _LOGIN_FAILURES[key] = attempts


def _login_clear_failures(email):
    with _LOGIN_FAILURES_LOCK:
        for key in _login_keys(email):
            _LOGIN_FAILURES.pop(key, None)


@app.route("/admin/users")
@login_required
def manage_users():
    if not _role_required(*SYSTEM_ADMIN_ROLES):
        flash("Only system administrators can manage staff accounts.", "danger")
        return redirect(url_for("dashboard"))
    users = User.query.order_by(User.role, User.name).all()
    return render_template("admin_users.html", users=users)


@app.route("/admin/users/create-librarian", methods=["POST"])
@login_required
def create_librarian():
    if app.config["DEMO_MODE"]:
        flash("Staff account management is disabled in the public demo.", "warning")
        return redirect(url_for("dashboard"))
    if not _role_required(*SYSTEM_ADMIN_ROLES):
        flash("Only system administrators can create librarian accounts.", "danger")
        return redirect(url_for("dashboard"))
    name = request.form.get("name", "").strip()
    email = _normalise_email(request.form.get("email", "").strip())
    initial_password = request.form.get("initial_password", "")
    if not name or not email or len(initial_password) < 12:
        flash("A valid name, email and password of at least 12 characters are required.", "warning")
        return redirect(url_for("manage_users"))
    if User.query.filter_by(email=email).first():
        flash("That email address is already registered.", "danger")
        return redirect(url_for("manage_users"))
    user = User(name=name, email=email, role="librarian", is_active=True)
    user.set_password(initial_password)
    db.session.add(user)
    db.session.flush()
    _audit("librarian_created", user.user_id, f"Created librarian account for {email}")
    db.session.commit()
    flash("Librarian created. Share the password through your approved secure channel.", "success")
    return redirect(url_for("manage_users"))


@app.route("/admin/users/create-admin", methods=["POST"])
@login_required
def create_admin():
    if app.config["DEMO_MODE"] or current_user.role != "super_admin":
        flash("Only the Super Admin can create Admin accounts.", "danger")
        return redirect(url_for("dashboard"))
    name = request.form.get("name", "").strip()
    email = _normalise_email(request.form.get("email", "").strip())
    initial_password = request.form.get("initial_password", "")
    if not name or not email or len(initial_password) < 12:
        flash("A valid name, email and password of at least 12 characters are required.", "warning")
        return redirect(url_for("manage_users"))
    if User.query.filter_by(email=email).first():
        flash("That email address is already registered.", "danger")
        return redirect(url_for("manage_users"))
    user = User(name=name, email=email, role="admin", is_active=True)
    user.set_password(initial_password)
    db.session.add(user)
    db.session.flush()
    _audit("admin_created", user.user_id, f"Created Admin account for {email}")
    db.session.commit()
    flash("Admin created. Share the password through your approved secure channel.", "success")
    return redirect(url_for("manage_users"))


@app.route("/admin/users/<int:user_id>/toggle", methods=["POST"])
@login_required
def toggle_user(user_id):
    if app.config["DEMO_MODE"]:
        flash("Staff account management is disabled in the public demo.", "warning")
        return redirect(url_for("dashboard"))
    if not _role_required(*SYSTEM_ADMIN_ROLES):
        flash("Only system administrators can change account status.", "danger")
        return redirect(url_for("dashboard"))
    user = db.session.get(User, user_id)
    manageable = user and (user.role == "librarian" or (current_user.role == "super_admin" and user.role == "admin"))
    if not manageable or user.user_id == current_user.user_id:
        flash("That account cannot be changed here.", "warning")
        return redirect(url_for("manage_users"))
    user.is_active = not user.is_active
    _audit(f"{user.role}_activated" if user.is_active else f"{user.role}_deactivated", user.user_id)
    db.session.commit()
    flash(f"Librarian account {'activated' if user.is_active else 'deactivated'}.", "success")
    return redirect(url_for("manage_users"))


@app.route("/admin/users/<int:user_id>/reset-password", methods=["POST"])
@login_required
def reset_user_password(user_id):
    if app.config["DEMO_MODE"]:
        flash("Staff account management is disabled in the public demo.", "warning")
        return redirect(url_for("dashboard"))
    if not _role_required(*SYSTEM_ADMIN_ROLES):
        flash("Only system administrators can reset staff passwords.", "danger")
        return redirect(url_for("dashboard"))
    user = db.session.get(User, user_id)
    manageable = user and (user.role == "librarian" or (current_user.role == "super_admin" and user.role == "admin"))
    if not manageable or user.user_id == current_user.user_id:
        flash("That password cannot be reset here.", "warning")
        return redirect(url_for("manage_users"))
    new_password = request.form.get("new_password", "")
    if len(new_password) < 12:
        flash("Enter a new password of at least 12 characters.", "warning")
        return redirect(url_for("manage_users"))
    user.set_password(new_password)
    _audit(f"{user.role}_password_reset", user.user_id)
    db.session.commit()
    flash("Password reset. Share the new password through your approved secure channel.", "success")
    return redirect(url_for("manage_users"))


@app.route("/admin/demo-data", methods=["GET", "POST"])
@login_required
def restore_demo_data():
    if current_user.role != "super_admin":
        flash("Only the Super Admin can restore demo data.", "danger")
        return redirect(url_for("dashboard"))

    from src.demo_restore import preview_demo_restore, restore_demo_records

    if request.method == "GET":
        try:
            return render_template("demo_restore.html", plan=preview_demo_restore())
        except SQLAlchemyError:
            db.session.rollback()
            return "Demo restore preview is temporarily unavailable.", 503

    if request.form.get("confirmation", "") != "RESTORE VERIFIED DEMO DATA":
        flash("Enter the exact confirmation phrase shown before importing.", "warning")
        return redirect(url_for("restore_demo_data"))
    try:
        counts = restore_demo_records(db)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        flash("Demo data import failed. No partial import was committed.", "danger")
        return redirect(url_for("restore_demo_data"))
    summary = ", ".join(f"{count} {kind.replace('_', ' ')}" for kind, count in counts.items() if count)
    flash(f"Demo import completed: {summary or 'no new records; all source records were already present or skipped'}.", "success")
    return redirect(url_for("restore_demo_data"))


# =====================================================
# 9. DASHBOARD
# =====================================================

@app.route("/dashboard")
@login_required
def dashboard():

    total_books = Book.query.count()
    available_copies = db.session.query(
        db.func.coalesce(db.func.sum(Book.available_copies), 0)
    ).scalar()
    active_loans = Transaction.query.filter_by(status="Issued").count()
    student = Student.query.filter_by(email=current_user.email).first()
    student_loans = Transaction.query.filter_by(
        student_id=student.student_id,
        status="Issued"
    ).count() if current_user.role == "student" and student else 0

    return render_template(
        "dashboard.html",
        user=current_user,
        total_books=total_books,
        available_copies=available_copies,
        active_loans=active_loans,
        student_loans=student_loans
    )


@app.route("/my-borrowings")
@login_required
def my_borrowings():
    if current_user.role != "student":
        flash("This page is available to students only.", "warning")
        return redirect(url_for("dashboard"))

    student = Student.query.filter_by(email=current_user.email).first()
    borrowing_list = []
    if student:
        borrowing_list = Transaction.query.filter_by(
            student_id=student.student_id
        ).order_by(Transaction.transaction_id.desc()).all()
        _sync_overdue_fines(borrowing_list)

    return render_template(
        "my_borrowings.html",
        borrowings=borrowing_list,
        today=date.today()
    )


# =====================================================
# 9. BOOK CATALOGUE AND SEARCH
# =====================================================

@app.route("/books")
@login_required
def books():

    search = request.args.get("search", "").strip()
    title = request.args.get("title", "").strip()
    author = request.args.get("author", "").strip()
    isbn = request.args.get("isbn", "").strip()
    category = request.args.get("category", "").strip()
    page = request.args.get("page", 1, type=int) or 1
    filters = []
    if search:
        filters.append(db.or_(
            Book.title.ilike(f"%{search}%"),
            Book.author.ilike(f"%{search}%"),
            Book.isbn.ilike(f"%{search}%"),
            Book.category.ilike(f"%{search}%")
        ))
    if title:
        filters.append(Book.title.ilike(f"%{title}%"))
    if author:
        filters.append(Book.author.ilike(f"%{author}%"))
    if isbn:
        filters.append(Book.isbn.ilike(f"%{isbn}%"))
    if category:
        filters.append(Book.category.ilike(f"%{category}%"))

    query = Book.query
    if filters:
        query = query.filter(*filters)
    book_page = query.order_by(Book.book_id).paginate(page=page, per_page=9, error_out=False)

    return render_template(
        "books.html",
        books=book_page.items,
        book_page=book_page,
        search=search,
        title=title,
        author=author,
        isbn=isbn,
        category=category
    )


# =====================================================
# 10. ADD BOOK
# =====================================================

@app.route("/add-book", methods=["GET", "POST"])
@login_required
def add_book():

    if not _role_required(*LIBRARY_STAFF_ROLES):

        flash("You are not authorized to add books.", "danger")
        return redirect(url_for("dashboard"))

    if request.method == "POST":

        title = request.form.get("title", "").strip()
        author = request.form.get("author", "").strip()
        copies = request.form.get("copies", type=int)
        isbn = request.form.get("isbn", "").strip() or None

        if not title or not author or copies is None or copies <= 0:

            flash("Please enter valid book details.", "warning")
            return redirect(url_for("add_book"))

        duplicate = Book.query.filter_by(isbn=isbn).first() if isbn else Book.query.filter(
            db.and_(Book.title.ilike(title), Book.author.ilike(author))
        ).first()
        if duplicate:
            flash("This book already exists in your catalogue.", "warning")
            return redirect(url_for("books"))

        book = Book(
            title=title,
            author=author,
            isbn=isbn,
            publisher=request.form.get("publisher", "").strip() or None,
            publication_year=request.form.get("publication_year", "").strip() or None,
            category=request.form.get("category", "").strip() or None,
            description=request.form.get("description", "").strip() or None,
            cover_url=request.form.get("cover_url", "").strip() or None,
            total_copies=copies,
            available_copies=copies
        )

        db.session.add(book)
        db.session.commit()

        flash("Book added successfully!", "success")

        return redirect(url_for("books"))

    return render_template(
        "add_book.html",
        book={
            "title": request.args.get("title", "").strip(),
            "author": request.args.get("author", "").strip(),
            "isbn": request.args.get("isbn", "").strip(),
            "publisher": request.args.get("publisher", "").strip(),
            "publication_year": request.args.get("publication_year", "").strip(),
            "category": request.args.get("category", "").strip(),
            "description": request.args.get("description", "").strip(),
            "cover_url": request.args.get("cover_url", "").strip(),
            "copies": request.args.get("copies", type=int) or 1,
        }
    )


# =====================================================
# 11. EDIT BOOK
# =====================================================

@app.route("/edit-book/<int:book_id>", methods=["GET", "POST"])
@login_required
def edit_book(book_id):

    if not _role_required(*LIBRARY_STAFF_ROLES):

        flash("You are not authorized to edit books.", "danger")
        return redirect(url_for("dashboard"))

    book = db.session.get(Book, book_id)

    if not book:

        flash("Book not found.", "warning")
        return redirect(url_for("books"))

    if request.method == "POST":

        title = request.form.get("title", "").strip()
        author = request.form.get("author", "").strip()
        copies = request.form.get("copies", "").strip()

        if not title or not author or not copies:

            flash("All fields are required.", "warning")
            return redirect(url_for("edit_book", book_id=book_id))

        try:

            copies = int(copies)

            if copies < 1:
                raise ValueError

        except ValueError:

            flash("Copies must be a positive number.", "warning")
            return redirect(url_for("edit_book", book_id=book_id))

        borrowed_copies = book.total_copies - book.available_copies

        if copies < borrowed_copies:

            flash(
                "Total copies cannot be less than currently borrowed copies.",
                "danger"
            )

            return redirect(url_for("edit_book", book_id=book_id))

        book.title = title
        book.author = author
        book.total_copies = copies
        book.available_copies = copies - borrowed_copies
        book.isbn = request.form.get("isbn", "").strip() or None
        book.publisher = request.form.get("publisher", "").strip() or None
        book.publication_year = request.form.get("publication_year", "").strip() or None
        book.category = request.form.get("category", "").strip() or None
        book.description = request.form.get("description", "").strip() or None
        book.cover_url = request.form.get("cover_url", "").strip() or None

        db.session.commit()

        flash("Book updated successfully.", "success")

        return redirect(url_for("books"))

    return render_template(
        "edit_book.html",
        book=book
    )


ALLOWED_DIGITAL_EXTENSIONS = {"pdf", "epub", "txt", "doc", "docx", "odt"}
DIGITAL_MIME_TYPES = {
    "pdf": "application/pdf",
    "epub": "application/epub+zip",
    "txt": "text/plain; charset=utf-8",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "odt": "application/vnd.oasis.opendocument.text",
}


def _validate_digital_file(path, extension):
    """Validate basic file signatures and ZIP structure before publishing a file."""
    if not path.is_file() or path.stat().st_size == 0:
        return False
    with path.open("rb") as stream:
        header = stream.read(8)
    if extension == "pdf":
        return header.startswith(b"%PDF-")
    if extension == "doc":
        return header.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
    if extension == "txt":
        try:
            path.read_text(encoding="utf-8-sig")
            return True
        except UnicodeDecodeError:
            return False
    if extension in {"epub", "docx", "odt"}:
        if not header.startswith(b"PK"):
            return False
        try:
            with zipfile.ZipFile(path) as archive:
                if archive.testzip() is not None:
                    return False
                names = set(archive.namelist())
                if extension == "epub":
                    return "META-INF/container.xml" in names and "mimetype" in names and archive.read("mimetype").startswith(b"application/epub+zip")
                if extension == "docx":
                    return "[Content_Types].xml" in names and "word/document.xml" in names
                return "mimetype" in names and archive.read("mimetype").startswith(b"application/vnd.oasis.opendocument.text")
        except (OSError, zipfile.BadZipFile):
            return False
    return True


@app.route("/upload-digital-book/<int:book_id>", methods=["POST"])
@login_required
def upload_digital_book(book_id):
    if not _role_required(*LIBRARY_STAFF_ROLES):
        flash("You are not authorized to upload digital books.", "danger")
        return redirect(url_for("dashboard"))

    book = db.session.get(Book, book_id)
    upload = request.files.get("digital_book")
    if not book or not upload or not upload.filename:
        flash("Select a digital book file to upload.", "warning")
        return redirect(url_for("books"))

    original_name = secure_filename(upload.filename)
    extension = original_name.rsplit(".", 1)[-1].lower() if "." in original_name else ""
    if extension not in ALLOWED_DIGITAL_EXTENSIONS:
        flash("Supported digital documents: PDF, EPUB, TXT, DOC, DOCX and ODT.", "warning")
        return redirect(url_for("books"))

    stored_name = f"{uuid4().hex}.{extension}"
    stored_path = DIGITAL_BOOK_DIR / stored_name
    upload.save(stored_path)
    if not _validate_digital_file(stored_path, extension):
        stored_path.unlink(missing_ok=True)
        flash("The uploaded file is invalid or does not match its extension.", "warning")
        return redirect(url_for("books"))
    if app.config["EXTERNAL_STORAGE"]:
        try:
            storage.upload_file(stored_path, f"books/{stored_name}", DIGITAL_MIME_TYPES.get(extension, "application/octet-stream"))
            stored_path.unlink(missing_ok=True)
        except storage.StorageError as error:
            stored_path.unlink(missing_ok=True)
            flash(str(error), "danger")
            return redirect(url_for("books"))
    book.digital_filename = stored_name
    book.digital_original_name = original_name
    db.session.commit()

    flash("Digital book uploaded successfully.", "success")
    return redirect(url_for("books"))


@app.route("/download-book/<int:book_id>")
@login_required
def download_book(book_id):
    if current_user.role != "student":
        flash("Digital books are available through the student portal.", "warning")
        return redirect(url_for("dashboard"))

    book = db.session.get(Book, book_id)
    if not book or not book.digital_filename:
        flash("No digital copy is available for this book.", "warning")
        return redirect(url_for("books"))

    if app.config["EXTERNAL_STORAGE"]:
        try:
            return redirect(storage.signed_url(f"books/{book.digital_filename}"))
        except storage.StorageError as error:
            flash(str(error), "danger")
            return redirect(url_for("books"))
    file_path = (DIGITAL_BOOK_DIR / book.digital_filename).resolve()
    try:
        file_path.relative_to(DIGITAL_BOOK_DIR.resolve())
    except ValueError:
        flash("The digital file path is invalid.", "danger")
        return redirect(url_for("books"))
    if not file_path.is_file():
        flash("The digital file is unavailable.", "warning")
        return redirect(url_for("books"))
    extension = file_path.suffix.lower().lstrip(".")
    mimetype = DIGITAL_MIME_TYPES.get(extension, mimetypes.guess_type(file_path.name)[0])
    return send_file(
        file_path,
        mimetype=mimetype,
        as_attachment=extension not in {"pdf"},
        download_name=book.digital_original_name or file_path.name,
    )


@app.route("/read-book/<int:book_id>")
@login_required
def read_book(book_id):
    if current_user.role != "student":
        flash("Online reading is available through the student portal.", "warning")
        return redirect(url_for("dashboard"))
    book = db.session.get(Book, book_id)
    if not book or not book.digital_filename:
        flash("No digital copy is available for this book.", "warning")
        return redirect(url_for("books"))
    student = _current_student()
    progress = ReadingProgress.query.filter_by(
        book_id=book_id, student_id=student.student_id
    ).first() if student else None
    return render_template("reader.html", book=book, progress=progress.progress_percent if progress else 0)


@app.route("/read-epub/<int:book_id>")
@login_required
def read_epub(book_id):
    if current_user.role != "student":
        flash("Online reading is available through the student portal.", "warning")
        return redirect(url_for("dashboard"))
    book = db.session.get(Book, book_id)
    if not book or not book.digital_filename or not book.digital_filename.lower().endswith(".epub"):
        flash("This book does not have a readable EPUB copy.", "warning")
        return redirect(url_for("books"))
    if app.config["EXTERNAL_STORAGE"]:
        try:
            with tempfile.NamedTemporaryFile(suffix=".epub", delete=False) as temporary:
                temporary.write(storage.download_bytes(f"books/{book.digital_filename}"))
                file_path = Path(temporary.name)
            content = _extract_epub_text(file_path)
            file_path.unlink(missing_ok=True)
        except (storage.StorageError, OSError, KeyError, ValueError, ElementTree.ParseError, zipfile.BadZipFile):
            flash("The EPUB could not be opened from external storage. Download it instead.", "warning")
            return redirect(url_for("download_book", book_id=book_id))
        return render_template("epub_reader.html", book=book, content=content)
    file_path = DIGITAL_BOOK_DIR / book.digital_filename
    try:
        content = _extract_epub_text(file_path)
    except (OSError, KeyError, ValueError, ElementTree.ParseError, zipfile.BadZipFile):
        flash("The EPUB could not be opened safely. Download it instead.", "warning")
        return redirect(url_for("download_book", book_id=book_id))
    return render_template("epub_reader.html", book=book, content=content)


@app.route("/reading-progress/<int:book_id>", methods=["POST"])
@login_required
def update_reading_progress(book_id):
    if current_user.role != "student":
        flash("Only students can update reading progress.", "danger")
        return redirect(url_for("dashboard"))
    student = _current_student()
    book = db.session.get(Book, book_id)
    try:
        progress_percent = max(0, min(100, int(request.form.get("progress_percent", 0))))
    except (TypeError, ValueError):
        progress_percent = 0
    if not student or not book:
        flash("Book or student was not found.", "warning")
        return redirect(url_for("books"))
    progress = ReadingProgress.query.filter_by(
        book_id=book_id, student_id=student.student_id
    ).first()
    if progress is None:
        progress = ReadingProgress(
            book_id=book_id, student_id=student.student_id,
            progress_percent=progress_percent,
            updated_at=date.today().isoformat()
        )
        db.session.add(progress)
    else:
        progress.progress_percent = progress_percent
        progress.updated_at = date.today().isoformat()
    db.session.commit()
    flash("Reading progress saved.", "success")
    return redirect(url_for("read_book", book_id=book_id))


# =====================================================
# 12. DELETE BOOK
# =====================================================

@app.route("/delete-book/<int:book_id>", methods=["POST"])
@login_required
def delete_book(book_id):

    if app.config["DEMO_MODE"]:
        flash("Book deletion is disabled in the public demo environment.", "warning")
        return redirect(url_for("books"))

    if not _role_required(*LIBRARY_STAFF_ROLES):

        flash("You are not authorized to delete books.", "danger")
        return redirect(url_for("dashboard"))

    book = db.session.get(Book, book_id)

    if not book:

        flash("Book not found.", "warning")
        return redirect(url_for("books"))

    existing_transaction = Transaction.query.filter_by(
        book_id=book_id
    ).first()

    if existing_transaction:

        flash(
            "This book has transaction history and cannot be deleted.",
            "danger"
        )

        return redirect(url_for("books"))

    if Reservation.query.filter_by(book_id=book_id).first() or ReadingProgress.query.filter_by(book_id=book_id).first():
        flash("This book has reservation or reading history and cannot be deleted.", "danger")
        return redirect(url_for("books"))

    db.session.delete(book)
    db.session.commit()

    flash("Book deleted successfully.", "success")

    return redirect(url_for("books"))


# =====================================================
# 13. VIEW STUDENTS
# =====================================================

@app.route("/students")
@login_required
def students():

    if not _role_required(*LIBRARY_STAFF_ROLES):

        flash("You are not authorized to view students.", "danger")
        return redirect(url_for("dashboard"))

    student_list = Student.query.order_by(
        Student.student_id
    ).all()

    return render_template(
        "students.html",
        students=student_list
    )


@app.route("/students/<int:student_id>/verification", methods=["POST"])
@login_required
def update_student_verification(student_id):
    if not _role_required(*LIBRARY_STAFF_ROLES):
        flash("You are not authorized to verify students.", "danger")
        return redirect(url_for("dashboard"))

    student = db.session.get(Student, student_id)
    status = request.form.get("status", "Pending")
    if not student or status not in {"Pending", "Verified", "Rejected"}:
        flash("Invalid student verification request.", "warning")
        return redirect(url_for("students"))

    name = request.form.get("name", "").strip()
    email = _normalise_email(request.form.get("email", "").strip())
    if not name or not email:
        flash("Student name and email are required.", "warning")
        return redirect(url_for("students"))

    linked_user = User.query.filter_by(email=student.email).first()
    conflicting_user = User.query.filter_by(email=email).first()
    if conflicting_user and conflicting_user is not linked_user:
        flash("That email address is already used by another account.", "warning")
        return redirect(url_for("students"))

    student.name = name
    student.email = email
    if linked_user:
        linked_user.name = name
        linked_user.email = email
    student.verification_status = status
    student.external_id = request.form.get("external_id", "").strip() or None
    student.verified_at = date.today().isoformat() if status == "Verified" else None
    db.session.commit()
    flash(f"Student verification status updated to {status}.", "success")
    return redirect(url_for("students"))


# =====================================================
# 14. ISSUE BOOK
# =====================================================

@app.route("/issue-book", methods=["GET", "POST"])
@login_required
def issue_book():

    if not _role_required(*LIBRARY_STAFF_ROLES):

        flash("You are not authorized to issue books.", "danger")
        return redirect(url_for("dashboard"))

    student_list = Student.query.filter_by(
        verification_status="Verified"
    ).order_by(Student.name).all()

    book_list = Book.query.filter(
        Book.available_copies > 0
    ).order_by(Book.title).all()

    if request.method == "POST":

        student_id = request.form.get("student_id", type=int)
        book_id = request.form.get("book_id", type=int)

        student = db.session.get(Student, student_id) if student_id else None
        book = db.session.get(Book, book_id) if book_id else None

        if not student or not book:

            flash("Please select a valid student and book.", "warning")
            return redirect(url_for("issue_book"))

        if student.verification_status != "Verified":
            flash("Only verified students can borrow books.", "warning")
            return redirect(url_for("issue_book"))

        existing_issue = Transaction.query.filter_by(
            student_id=student_id,
            book_id=book_id,
            status="Issued"
        ).first()

        if existing_issue:

            flash(
                "This student has already borrowed this book.",
                "warning"
            )

            return redirect(url_for("issue_book"))

        issue_date = date.today()
        due_date = issue_date + timedelta(days=21)

        transaction = Transaction(
            book_id=book_id,
            student_id=student_id,
            issue_date=issue_date.isoformat(),
            due_date=due_date.isoformat(),
            return_date=None,
            status="Issued"
        )

        claimed = db.session.execute(
            update(Book)
            .where(Book.book_id == book_id, Book.available_copies > 0)
            .values(available_copies=Book.available_copies - 1)
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            db.session.rollback()
            flash("This book is currently unavailable.", "danger")
            return redirect(url_for("issue_book"))
        db.session.add(transaction)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("This student already has an active loan for this book.", "warning")
            return redirect(url_for("issue_book"))

        flash(
            f"Book issued successfully. Due date: {due_date.isoformat()}",
            "success"
        )

        return redirect(url_for("issue_book"))

    return render_template(
        "issue_book.html",
        students=student_list,
        books=book_list
    )


@app.route("/renew-book/<int:transaction_id>", methods=["POST"])
@login_required
def renew_book(transaction_id):
    transaction = db.session.get(Transaction, transaction_id)
    if not transaction or transaction.status != "Issued":
        flash("Only active loans can be renewed.", "warning")
        return redirect(url_for("my_borrowings" if current_user.role == "student" else "transactions"))

    student = _current_student()
    if current_user.role == "student" and (not student or transaction.student_id != student.student_id):
        flash("You can renew only your own loans.", "danger")
        return redirect(url_for("my_borrowings"))
    if not _role_required("student", "super_admin", "librarian"):
        flash("You are not authorized to renew loans.", "danger")
        return redirect(url_for("dashboard"))
    if (transaction.renewal_count or 0) >= MAX_RENEWALS:
        flash("This loan has reached its renewal limit.", "warning")
        return redirect(url_for("my_borrowings" if current_user.role == "student" else "transactions"))

    pending_reservation = Reservation.query.filter_by(
        book_id=transaction.book_id,
        status="Pending"
    ).filter(Reservation.student_id != transaction.student_id).first()
    if pending_reservation:
        flash("This book has a pending reservation and cannot be renewed.", "warning")
        return redirect(url_for("my_borrowings" if current_user.role == "student" else "transactions"))

    try:
        current_due = date.fromisoformat(str(transaction.due_date))
    except (TypeError, ValueError):
        flash("This loan has an invalid due date and cannot be renewed.", "danger")
        return redirect(url_for("my_borrowings" if current_user.role == "student" else "transactions"))
    new_due_date = (max(date.today(), current_due) + timedelta(days=LOAN_PERIOD_DAYS)).isoformat()
    old_count = transaction.renewal_count or 0
    renewed = db.session.execute(
        update(Transaction)
        .where(
            Transaction.transaction_id == transaction_id,
            Transaction.status == "Issued",
            Transaction.renewal_count == old_count,
            Transaction.due_date == transaction.due_date,
            Transaction.renewal_count < MAX_RENEWALS,
        )
        .values(due_date=new_due_date, renewal_count=old_count + 1)
        .execution_options(synchronize_session=False)
    )
    if renewed.rowcount != 1:
        db.session.rollback()
        flash("This loan changed while the renewal was being processed. Please refresh and try again.", "warning")
        return redirect(url_for("my_borrowings" if current_user.role == "student" else "transactions"))
    db.session.commit()
    flash(f"Loan renewed until {new_due_date}.", "success")
    return redirect(url_for("my_borrowings" if current_user.role == "student" else "transactions"))


@app.route("/reserve-book/<int:book_id>", methods=["POST"])
@login_required
def reserve_book(book_id):
    if current_user.role != "student":
        flash("Only students can reserve books.", "danger")
        return redirect(url_for("dashboard"))

    student = _current_student()
    book = db.session.get(Book, book_id)
    if not student or not book:
        flash("Student or book was not found.", "warning")
        return redirect(url_for("books"))
    if student.verification_status != "Verified":
        flash("Only verified students can reserve books.", "warning")
        return redirect(url_for("books"))
    if book.available_copies > 0:
        flash("This book is currently available; reserve it only when unavailable.", "info")
        return redirect(url_for("books"))
    existing = Reservation.query.filter_by(
        book_id=book_id, student_id=student.student_id, status="Pending"
    ).first()
    if existing:
        flash("You already have a pending reservation for this book.", "info")
        return redirect(url_for("books"))

    db.session.add(Reservation(
        book_id=book_id,
        student_id=student.student_id,
        requested_at=date.today().isoformat(),
        status="Pending"
    ))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("You already have a pending reservation for this book.", "info")
        return redirect(url_for("books"))
    flash("Book reservation added.", "success")
    return redirect(url_for("my_borrowings"))


@app.route("/reservations")
@login_required
def reservations():
    if not _role_required(*LIBRARY_STAFF_ROLES):
        flash("You are not authorized to view reservations.", "danger")
        return redirect(url_for("dashboard"))
    reservation_list = Reservation.query.filter_by(status="Pending").order_by(
        Reservation.requested_at
    ).all()
    return render_template("reservations.html", reservations=reservation_list)


@app.route("/reservations/<int:reservation_id>/issue", methods=["POST"])
@login_required
def issue_reservation(reservation_id):
    if not _role_required(*LIBRARY_STAFF_ROLES):
        flash("You are not authorized to issue reservations.", "danger")
        return redirect(url_for("dashboard"))

    reservation = db.session.get(Reservation, reservation_id)
    if not reservation or reservation.status != "Pending":
        flash("Reservation is no longer pending.", "warning")
        return redirect(url_for("reservations"))
    book = db.session.get(Book, reservation.book_id)
    if not book:
        flash("The reserved book is not currently available.", "warning")
        return redirect(url_for("reservations"))
    student = db.session.get(Student, reservation.student_id)
    if not student or student.verification_status != "Verified":
        reservation.status = "Cancelled"
        db.session.commit()
        flash("The reservation was closed because the student is not verified.", "warning")
        return redirect(url_for("reservations"))

    active = Transaction.query.filter_by(
        book_id=book.book_id, student_id=reservation.student_id, status="Issued"
    ).first()
    if active:
        reservation.status = "Fulfilled"
        db.session.commit()
        flash("Reservation closed because the student already has this book.", "info")
        return redirect(url_for("reservations"))

    issue_date = date.today()
    transaction = Transaction(
        book_id=book.book_id,
        student_id=reservation.student_id,
        issue_date=issue_date.isoformat(),
        due_date=(issue_date + timedelta(days=LOAN_PERIOD_DAYS)).isoformat(),
        return_date=None,
        status="Issued",
        renewal_count=0
    )
    db.session.add(transaction)
    claimed = db.session.execute(
        update(Book)
        .where(Book.book_id == book.book_id, Book.available_copies > 0)
        .values(available_copies=Book.available_copies - 1)
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        db.session.rollback()
        flash("The reserved book is not currently available.", "warning")
        return redirect(url_for("reservations"))
    fulfilled = db.session.execute(
        update(Reservation)
        .where(Reservation.reservation_id == reservation_id, Reservation.status == "Pending")
        .values(status="Fulfilled")
        .execution_options(synchronize_session=False)
    )
    if fulfilled.rowcount != 1:
        db.session.rollback()
        flash("Reservation is no longer pending.", "warning")
        return redirect(url_for("reservations"))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("The student already has an active loan for this book.", "warning")
        return redirect(url_for("reservations"))
    flash("Reserved book issued successfully.", "success")
    return redirect(url_for("reservations"))


# =====================================================
# 15. VIEW TRANSACTIONS
# =====================================================

@app.route("/transactions")
@login_required
def transactions():

    if not _role_required(*LIBRARY_STAFF_ROLES, "finance_admin"):

        flash("You are not authorized to view transactions.", "danger")
        return redirect(url_for("dashboard"))

    transaction_list = Transaction.query.order_by(
        Transaction.transaction_id.desc()
    ).all()
    _sync_overdue_fines(transaction_list)

    return render_template(
        "transactions.html",
        transactions=transaction_list,
        today=date.today()
    )


@app.route("/fines")
@login_required
def fines():
    if not _role_required("super_admin", "librarian", "finance_admin"):
        flash("You are not authorized to view fines.", "danger")
        return redirect(url_for("dashboard"))

    transaction_list = Transaction.query.all()
    _sync_overdue_fines(transaction_list)
    fine_list = Fine.query.join(Transaction).order_by(Fine.paid, Fine.fine_id.desc()).all()
    return render_template("fines.html", fines=fine_list)


@app.route("/fines/<int:fine_id>/pay", methods=["POST"])
@login_required
def pay_fine(fine_id):
    if not _role_required("super_admin", "finance_admin"):
        flash("Only finance administrators can record payments.", "danger")
        return redirect(url_for("fines"))

    fine = db.session.get(Fine, fine_id)
    if not fine:
        flash("Fine not found.", "warning")
        return redirect(url_for("fines"))

    fine.paid = True
    db.session.commit()
    flash("Fine payment recorded.", "success")
    return redirect(url_for("fines"))


@app.route("/reports")
@login_required
def reports():
    if not _role_required("super_admin", "librarian", "finance_admin"):
        flash("You are not authorized to view reports.", "danger")
        return redirect(url_for("dashboard"))

    transaction_list = Transaction.query.all()
    _sync_overdue_fines(transaction_list)
    overdue = [transaction for transaction in transaction_list
               if transaction.status == "Issued" and _overdue_amount(transaction) > 0]
    report = {
        "books": Book.query.count(),
        "students": Student.query.count(),
        "total_copies": db.session.query(db.func.coalesce(db.func.sum(Book.total_copies), 0)).scalar(),
        "available_copies": db.session.query(db.func.coalesce(db.func.sum(Book.available_copies), 0)).scalar(),
        "borrowings": len(transaction_list),
        "active_loans": sum(transaction.status == "Issued" for transaction in transaction_list),
        "returned_loans": sum(transaction.status == "Returned" for transaction in transaction_list),
        "overdue_loans": len(overdue),
        "unpaid_fines": sum((fine.amount for fine in Fine.query.filter_by(paid=False)), Decimal("0.00")),
        "paid_fines": sum((fine.amount for fine in Fine.query.filter_by(paid=True)), Decimal("0.00"))
    }
    return render_template("reports.html", report=report, overdue=overdue)


def _make_backup_archive(output_path):
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(DATA_DIR / "library.db", "library.db")
        for file_path in UPLOAD_DIR.rglob("*"):
            if file_path.is_file():
                archive.write(file_path, str(Path("uploads") / file_path.relative_to(UPLOAD_DIR)))


@app.route("/backup")
@login_required
def download_backup():
    if app.config["PRODUCTION_DATABASE"]:
        flash("SQLite backups are disabled for PostgreSQL deployments.", "warning")
        return redirect(url_for("dashboard"))
    if current_user.role != "super_admin":
        flash("Only the super admin can create backups.", "danger")
        return redirect(url_for("dashboard"))
    backup_path = BACKUP_DIR / f"library-backup-{date.today().isoformat()}.zip"
    _make_backup_archive(backup_path)
    return send_file(backup_path, as_attachment=True, download_name=backup_path.name)


@app.route("/restore", methods=["POST"])
@login_required
def restore_backup():
    if app.config["PRODUCTION_DATABASE"]:
        flash("SQLite restore is disabled for PostgreSQL deployments.", "warning")
        return redirect(url_for("dashboard"))
    if app.config["DEMO_MODE"]:
        flash("Backup restore is disabled in the public demo environment.", "warning")
        return redirect(url_for("dashboard"))

    if current_user.role != "super_admin":
        flash("Only the super admin can restore backups.", "danger")
        return redirect(url_for("dashboard"))
    upload = request.files.get("backup_file")
    if not upload or not upload.filename or not upload.filename.lower().endswith(".zip"):
        flash("Upload a valid ZIP backup.", "warning")
        return redirect(url_for("dashboard"))

    with tempfile.TemporaryDirectory() as temp_dir:
        archive_path = Path(temp_dir) / "backup.zip"
        upload.save(archive_path)
        try:
            with zipfile.ZipFile(archive_path) as archive:
                temp_root = Path(temp_dir).resolve()
                for member in archive.infolist():
                    if stat.S_ISLNK(member.external_attr >> 16):
                        raise ValueError("Backup contains an unsafe symbolic link")
                    if member.filename not in {"library.db", "uploads", "uploads/"} and not member.filename.startswith("uploads/"):
                        raise ValueError("Backup contains an unexpected file")
                    target = (Path(temp_dir) / member.filename).resolve()
                    try:
                        target.relative_to(temp_root)
                    except ValueError:
                        raise ValueError("Unsafe backup path")
                names = set(archive.namelist())
                if "library.db" not in names:
                    raise ValueError("Backup does not contain library.db")
                archive.extractall(temp_dir)

            validation_connection = sqlite3.connect(Path(temp_dir) / "library.db")
            try:
                integrity = validation_connection.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise ValueError("Backup database failed integrity validation")
            finally:
                validation_connection.close()

            current_backup = BACKUP_DIR / f"pre-restore-{date.today().isoformat()}.zip"
            _make_backup_archive(current_backup)
            db.session.remove()
            shutil.copy2(Path(temp_dir) / "library.db", DATA_DIR / "library.db")
            restored_uploads = Path(temp_dir) / "uploads"
            if restored_uploads.exists():
                shutil.copytree(restored_uploads, UPLOAD_DIR, dirs_exist_ok=True)
            flash("Backup restored. A pre-restore backup was created first.", "success")
        except (OSError, ValueError, sqlite3.DatabaseError, zipfile.BadZipFile) as error:
            flash(f"Backup restore failed: {error}", "danger")
    return redirect(url_for("dashboard"))


# =====================================================
# 16. RETURN BOOK
# =====================================================

@app.route("/return-book/<int:transaction_id>", methods=["POST"])
@login_required
def return_book(transaction_id):

    if not _role_required(*LIBRARY_STAFF_ROLES):

        flash("You are not authorized to return books.", "danger")
        return redirect(url_for("dashboard"))

    transaction = db.session.get(Transaction, transaction_id)
    if not transaction:

        flash("Transaction not found.", "warning")
        return redirect(url_for("transactions"))

    book_id = transaction.book_id
    book = db.session.get(Book, book_id)

    if not book:

        flash("Associated book record was not found.", "danger")
        return redirect(url_for("transactions"))

    returned = db.session.execute(
        update(Transaction)
        .where(Transaction.transaction_id == transaction_id, Transaction.status == "Issued")
        .values(status="Returned", return_date=date.today().isoformat())
        .execution_options(synchronize_session=False)
    )
    if returned.rowcount != 1:
        db.session.rollback()
        flash("This book has already been returned.", "warning")
        return redirect(url_for("transactions"))
    restored = db.session.execute(
        update(Book)
        .where(Book.book_id == book_id, Book.available_copies < Book.total_copies)
        .values(available_copies=Book.available_copies + 1)
        .execution_options(synchronize_session=False)
    )
    if restored.rowcount != 1:
        db.session.rollback()
        flash("Inventory is inconsistent; the return was not applied.", "danger")
        return redirect(url_for("transactions"))
    db.session.commit()

    flash("Book returned successfully.", "success")

    return redirect(url_for("transactions"))


# =====================================================
# 17. GOOGLE BOOKS API - SEARCH BOOKS
# =====================================================

GOOGLE_BOOKS_ENDPOINT = "https://www.googleapis.com/books/v1/volumes"
GOOGLE_BOOKS_PAGE_SIZE = 10
GOOGLE_BOOKS_MAX_RETRIES = 2
GOOGLE_BOOKS_CACHE_TTL = 60
_GOOGLE_BOOKS_CACHE = {}


class GoogleBooksAPIError(RuntimeError):
    def __init__(self, kind, message, retryable=False):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retryable = retryable


def _google_books_error_from_http(error):
    status = getattr(error, "code", None)
    if status in {401, 403}:
        return GoogleBooksAPIError("auth", "Google Books rejected the API key or the project has no remaining quota.")
    if status == 429:
        return GoogleBooksAPIError("quota", "Google Books is rate-limiting requests right now. Please wait a moment and retry.", True)
    if status in {500, 502, 503, 504}:
        return GoogleBooksAPIError("service", "Google Books is temporarily unavailable. Please retry in a moment.", True)
    return GoogleBooksAPIError("http", f"Google Books returned HTTP {status or 'an unexpected error'}.")


def _normalise_google_book(item):
    info = item.get("volumeInfo") or {}
    identifiers = info.get("industryIdentifiers") or []
    isbn = next((entry.get("identifier", "") for entry in identifiers if entry.get("type") == "ISBN_13"), "")
    isbn = isbn or next((entry.get("identifier", "") for entry in identifiers if entry.get("type") == "ISBN_10"), "")
    image_links = info.get("imageLinks") or {}
    cover_url = image_links.get("thumbnail") or image_links.get("smallThumbnail") or ""
    if cover_url.startswith("http://"):
        cover_url = cover_url.replace("http://", "https://", 1)
    published = str(info.get("publishedDate") or "")
    return {
        "title": str(info.get("title") or "Untitled book"),
        "author": ", ".join(info.get("authors") or ["Unknown author"]),
        "isbn": isbn,
        "publisher": str(info.get("publisher") or ""),
        "publication_year": published[:4],
        "category": ", ".join(info.get("categories") or []),
        "description": str(info.get("description") or ""),
        "cover_url": cover_url,
        "provider": "Google Books",
    }


def _fetch_google_books(search, page=1):
    params = {"q": search, "maxResults": GOOGLE_BOOKS_PAGE_SIZE, "startIndex": max(page - 1, 0) * GOOGLE_BOOKS_PAGE_SIZE}
    api_key = os.getenv("GOOGLE_BOOKS_API_KEY", "").strip()
    cache_key = (search.casefold(), page, bool(api_key))
    cached = _GOOGLE_BOOKS_CACHE.get(cache_key)
    if cached and time.monotonic() - cached["created"] < GOOGLE_BOOKS_CACHE_TTL:
        return cached["data"]
    if api_key:
        params["key"] = api_key
    request_object = Request(
        f"{GOOGLE_BOOKS_ENDPOINT}?{urlencode(params)}",
        headers={"Accept": "application/json", "User-Agent": "HybridLibrary/1.0 (Google Books integration)"},
    )
    for attempt in range(GOOGLE_BOOKS_MAX_RETRIES + 1):
        try:
            with urlopen(request_object, timeout=10) as response:
                status = getattr(response, "status", response.getcode())
                if status < 200 or status >= 300:
                    raise GoogleBooksAPIError("http", f"Google Books returned HTTP {status}.")
                data = json.loads(response.read().decode("utf-8"))
            if not isinstance(data, dict):
                raise GoogleBooksAPIError("response", "Google Books returned an invalid response.")
            _GOOGLE_BOOKS_CACHE[cache_key] = {"created": time.monotonic(), "data": data}
            return data
        except HTTPError as error:
            api_error = _google_books_error_from_http(error)
            if not api_error.retryable or attempt >= GOOGLE_BOOKS_MAX_RETRIES:
                raise api_error from error
            retry_after = error.headers.get("Retry-After") if error.headers else None
            try:
                delay = min(float(retry_after), 4) if retry_after else 2 ** attempt
            except (TypeError, ValueError):
                delay = 2 ** attempt
            time.sleep(delay)
        except (TimeoutError, URLError) as error:
            if attempt >= GOOGLE_BOOKS_MAX_RETRIES:
                raise GoogleBooksAPIError("network", "Google Books could not be reached. Check the server network and retry.", True) from error
            time.sleep(2 ** attempt)
        except json.JSONDecodeError as error:
            raise GoogleBooksAPIError("response", "Google Books returned malformed JSON. Please retry.") from error


def _normalise_open_library_book(item):
    isbn_values = item.get("isbn") or []
    cover_id = item.get("cover_i")
    return {
        "title": str(item.get("title") or "Untitled book"),
        "author": ", ".join(item.get("author_name") or ["Unknown author"]),
        "isbn": str(isbn_values[0]) if isbn_values else "",
        "publisher": str((item.get("publisher") or [""])[0]),
        "publication_year": str(item.get("first_publish_year") or ""),
        "category": ", ".join((item.get("subject") or [])[:3]),
        "description": "",
        "cover_url": f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg" if cover_id else "",
        "provider": "Open Library",
    }


def _fetch_open_library(search, page=1):
    cache_key = ("open-library", search.casefold(), page)
    cached = _GOOGLE_BOOKS_CACHE.get(cache_key)
    if cached and time.monotonic() - cached["created"] < GOOGLE_BOOKS_CACHE_TTL:
        return cached["data"]
    params = {"q": search, "limit": GOOGLE_BOOKS_PAGE_SIZE, "offset": max(page - 1, 0) * GOOGLE_BOOKS_PAGE_SIZE}
    request_object = Request(
        f"https://openlibrary.org/search.json?{urlencode(params)}",
        headers={"Accept": "application/json", "User-Agent": "HybridLibrary/1.0 (metadata fallback)"},
    )
    try:
        with urlopen(request_object, timeout=10) as response:
            data = json.loads(response.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise GoogleBooksAPIError("fallback", "Open Library returned an invalid response.")
        _GOOGLE_BOOKS_CACHE[cache_key] = {"created": time.monotonic(), "data": data}
        return data
    except HTTPError as error:
        raise GoogleBooksAPIError("fallback", f"Open Library returned HTTP {getattr(error, 'code', 'an error')}.") from error
    except (TimeoutError, URLError, json.JSONDecodeError) as error:
        raise GoogleBooksAPIError("fallback", "Open Library could not be reached.") from error

@app.route("/google-books", methods=["GET"])
@login_required
def google_books():

    if not _role_required(*LIBRARY_STAFF_ROLES):
        flash("You are not authorized to use this feature.", "danger")
        return redirect(url_for("dashboard"))

    search = request.args.get("search", "").strip()
    page = max(request.args.get("page", 1, type=int) or 1, 1)
    results, error, error_kind, total_items = [], None, None, 0
    provider_notice = None
    if search:
        open_library_error = None
        try:
            open_library_data = _fetch_open_library(search, page)
            open_library_items = [
                _normalise_open_library_book(item)
                for item in open_library_data.get("docs", [])
                if isinstance(item, dict) and item.get("title")
            ]
            if open_library_items:
                results = open_library_items
                total_items = int(open_library_data.get("numFound") or 0)
            else:
                open_library_error = GoogleBooksAPIError(
                    "fallback", "Open Library returned no useful results."
                )
        except GoogleBooksAPIError as api_error:
            open_library_error = api_error

        if not results:
            try:
                google_data = _fetch_google_books(search, page)
                google_items = [
                    _normalise_google_book(item)
                    for item in google_data.get("items", [])
                    if isinstance(item, dict)
                ]
                results = google_items
                total_items = int(google_data.get("totalItems") or 0)
                if results and open_library_error:
                    provider_notice = (
                        f"{open_library_error.message} Results below are from Google Books."
                    )
            except GoogleBooksAPIError as google_error:
                error = google_error.message
                error_kind = google_error.kind
                if open_library_error:
                    error = f"{open_library_error.message} {google_error.message}"
    return render_template(
        "google_books.html", results=results, search=search, error=error,
        error_kind=error_kind, page=page, total_items=total_items,
        has_more=page * GOOGLE_BOOKS_PAGE_SIZE < total_items,
        provider_notice=provider_notice,
    )

    """Legacy inline Google Books implementation retained below for history only.

    if not _role_required(*LIBRARY_STAFF_ROLES):

        flash("You are not authorized to use this feature.", "danger")
        return redirect(url_for("dashboard"))

    search = request.args.get("search", "").strip()

    results = []
    error = None

    if search:

        try:

            api_url = (
                "https://www.googleapis.com/books/v1/volumes"
                f"?q={quote(search)}&maxResults=20"
            )

            with urlopen(api_url, timeout=15) as response:

                data = json.loads(
                    response.read().decode("utf-8")
                )

            for item in data.get("items", []):

                info = item.get("volumeInfo", {})

                identifiers = info.get("industryIdentifiers", [])

                isbn = ""

                for identifier in identifiers:

                    if identifier.get("type") == "ISBN_13":

                        isbn = identifier.get("identifier", "")
                        break

                if not isbn:

                    for identifier in identifiers:

                        if identifier.get("type") == "ISBN_10":

                            isbn = identifier.get("identifier", "")
                            break

                image_links = info.get("imageLinks", {})

                cover_url = image_links.get("thumbnail", "")

                if cover_url.startswith("http://"):

                    cover_url = cover_url.replace(
                        "http://",
                        "https://",
                        1
                    )

                results.append({

                    "title": info.get(
                        "title",
                        "Unknown title"
                    ),

                    "author": ", ".join(
                        info.get(
                            "authors",
                            ["Unknown author"]
                        )
                    ),

                    "isbn": isbn,

                    "publisher": info.get(
                        "publisher",
                        ""
                    ),

                    "publication_year": info.get(
                        "publishedDate",
                        ""
                    )[:4],

                    "category": ", ".join(
                        info.get("categories", [])
                    ),

                    "description": info.get(
                        "description",
                        ""
                    ),

                    "cover_url": cover_url

                })

        except Exception:

            error = (
                "Unable to fetch books. "
                "Check your internet connection and try again."
            )

    return render_template(
        "google_books.html",
        results=results,
        search=search,
        error=error
    )


# =====================================================
    """
# 18. GOOGLE BOOKS API - ADD TO CATALOGUE
# =====================================================

@app.route("/add-google-book", methods=["POST"])
@login_required
def add_google_book():

    if not _role_required(*LIBRARY_STAFF_ROLES):

        flash("You are not authorized to add books.", "danger")
        return redirect(url_for("dashboard"))

    return redirect(url_for(
        "add_book",
        title=request.form.get("title", "").strip(),
        author=request.form.get("author", "").strip(),
        isbn=request.form.get("isbn", "").strip(),
        publisher=request.form.get("publisher", "").strip(),
        publication_year=request.form.get("publication_year", "").strip(),
        category=request.form.get("category", "").strip(),
        description=request.form.get("description", "").strip(),
        cover_url=request.form.get("cover_url", "").strip(),
        copies=request.form.get("copies", type=int) or 1,
    ))


# =====================================================
# 19. LOGOUT
# =====================================================

@app.route("/logout", methods=["POST"])
@login_required
def logout():

    logout_user()

    flash("You have been logged out.", "success")

    return redirect(url_for("login"))


# =====================================================
# 20. RUN APPLICATION
# =====================================================

if __name__ == "__main__":
    app.run(
        debug=os.getenv("FLASK_DEBUG", "0") == "1",
        host=os.getenv("FLASK_HOST", "127.0.0.1"),
        port=int(os.getenv("FLASK_PORT", "5000"))
    )
