import io
import json
from urllib.error import HTTPError

import app as app_module
from app import Book, User, db


class FakeResponse:
    status = 200

    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def getcode(self):
        return self.status

    def read(self):
        return self.payload


def _csrf(client, path):
    response = client.get(path)
    assert response.status_code == 200
    marker = 'name="csrf_token" value="'
    body = response.get_data(as_text=True)
    token = body.split(marker, 1)[1].split('"', 1)[0]
    return token


def _login(client):
    user = User(name="Library Staff", email=f"google-staff-{User.query.count()}@example.com", role="librarian", is_active=True)
    user.set_password("AdminPassword123!")
    db.session.add(user)
    db.session.commit()
    token = _csrf(client, "/login")
    response = client.post("/login", data={"email": user.email, "password": "AdminPassword123!", "csrf_token": token})
    assert response.status_code == 302


def _payload():
    return {
        "totalItems": 11,
        "items": [{"volumeInfo": {
            "title": "The Test Library", "authors": ["A. Author"],
            "publisher": "Test Press", "publishedDate": "2024-03-01",
            "description": "A useful description.", "categories": ["Testing"],
            "industryIdentifiers": [{"type": "ISBN_13", "identifier": "9781234567890"}],
            "imageLinks": {"thumbnail": "http://example.com/cover.jpg"},
        }}],
    }


def _open_library_payload(title="Open Library Result"):
    return {
        "numFound": 1,
        "docs": [{
            "title": title, "author_name": ["Open Author"],
            "publisher": ["Open Press"], "first_publish_year": 2022,
            "isbn": ["9780000000000"], "cover_i": 123,
        }],
    }


def test_open_library_is_primary_provider(client, app, monkeypatch):
    _login(client)
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        return FakeResponse(_open_library_payload())

    monkeypatch.setattr(app_module, "urlopen", fake_urlopen)
    response = client.get("/google-books?search=primary")
    assert response.status_code == 200
    assert "Open Library Result" in response.get_data(as_text=True)
    assert "Open Library" in response.get_data(as_text=True)
    assert len(calls) == 1
    assert "openlibrary.org" in calls[0]


def test_google_books_is_secondary_when_open_library_fails(client, app, monkeypatch):
    _login(client)
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        if "openlibrary.org" in request.full_url:
            raise HTTPError(request.full_url, 503, "unavailable", {}, io.BytesIO(b"{}"))
        return FakeResponse(_payload())

    monkeypatch.setattr(app_module, "urlopen", fake_urlopen)
    response = client.get("/google-books?search=secondary")
    assert response.status_code == 200
    assert "The Test Library" in response.get_data(as_text=True)
    assert "Google Books" in response.get_data(as_text=True)
    assert "openlibrary.org" in calls[0]
    assert "googleapis.com" in calls[1]


def test_google_books_search_normalises_realistic_response(client, app, monkeypatch):
    _login(client)
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["timeout"] = timeout
        return FakeResponse(_payload())

    monkeypatch.setattr(app_module, "urlopen", fake_urlopen)
    response = client.get("/google-books?search=author%20name")
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "The Test Library" in body
    assert "Test Press" in body
    assert "9781234567890" in body
    assert "https://example.com/cover.jpg" in body
    assert "q=author+name" in captured["url"]
    assert captured["timeout"] == 10


def test_google_books_uses_configured_key_without_exposing_it(client, app, monkeypatch):
    _login(client)
    sentinel = "key-must-not-be-printed"
    captured = {}
    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", sentinel)

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        return FakeResponse({"totalItems": 0, "items": []})

    monkeypatch.setattr(app_module, "urlopen", fake_urlopen)
    response = client.get("/google-books?search=key-check")
    assert response.status_code == 200
    assert "key=" + sentinel in captured["url"]
    assert sentinel not in response.get_data(as_text=True)


def test_google_books_cache_avoids_repeated_requests(client, app, monkeypatch):
    _login(client)
    calls = {"count": 0}
    monkeypatch.setattr(app_module, "_GOOGLE_BOOKS_CACHE", {})

    def fake_urlopen(request, timeout):
        calls["count"] += 1
        return FakeResponse(_open_library_payload())

    monkeypatch.setattr(app_module, "urlopen", fake_urlopen)
    assert client.get("/google-books?search=cache-check").status_code == 200
    assert client.get("/google-books?search=cache-check").status_code == 200
    assert calls["count"] == 1


def test_google_books_paginates_and_supports_isbn_query(client, app, monkeypatch):
    _login(client)
    monkeypatch.setattr(app_module, "urlopen", lambda request, timeout: FakeResponse({"totalItems": 25, "items": []}))
    response = client.get("/google-books?search=isbn%3A9781234567890&page=2")
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Load more results" in body


def test_google_books_distinguishes_quota_and_service_errors(client, app, monkeypatch):
    _login(client)
    monkeypatch.setattr(app_module.time, "sleep", lambda seconds: None)

    def quota_error(request, timeout):
        raise HTTPError(request.full_url, 429, "quota", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(app_module, "urlopen", quota_error)
    quota = client.get("/google-books?search=quota")
    assert "rate-limiting" in quota.get_data(as_text=True)

    def service_error(request, timeout):
        raise HTTPError(request.full_url, 503, "unavailable", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(app_module, "urlopen", service_error)
    service = client.get("/google-books?search=service")
    assert "temporarily unavailable" in service.get_data(as_text=True)

    def auth_error(request, timeout):
        raise HTTPError(request.full_url, 403, "forbidden", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(app_module, "urlopen", auth_error)
    auth = client.get("/google-books?search=invalid-key")
    assert "rejected the API key" in auth.get_data(as_text=True)

    def bad_request(request, timeout):
        raise HTTPError(request.full_url, 400, "bad request", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(app_module, "urlopen", bad_request)
    bad = client.get("/google-books?search=bad-request")
    assert "returned HTTP 400" in bad.get_data(as_text=True)


def test_google_books_uses_open_library_fallback_after_quota(client, app, monkeypatch):
    _login(client)
    monkeypatch.setattr(app_module.time, "sleep", lambda seconds: None)
    calls = []

    def fallback_response(request, timeout):
        calls.append(request.full_url)
        if "googleapis.com" in request.full_url:
            raise HTTPError(request.full_url, 429, "quota", {}, io.BytesIO(b"{}"))
        return FakeResponse({"numFound": 1, "docs": [{
            "title": "Fallback Book", "author_name": ["Fallback Author"],
            "publisher": ["Open Press"], "first_publish_year": 2020,
            "isbn": ["9780000000000"], "cover_i": 123,
        }]})

    monkeypatch.setattr(app_module, "urlopen", fallback_response)
    response = client.get("/google-books?search=fallback")
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Fallback Book" in body
    assert "Open Library" in body
    assert any("openlibrary.org" in call for call in calls)


def test_google_books_missing_metadata_has_fallbacks(client, app, monkeypatch):
    _login(client)
    monkeypatch.setattr(app_module, "urlopen", lambda request, timeout: FakeResponse({"totalItems": 1, "items": [{"volumeInfo": {}}]}))
    response = client.get("/google-books?search=unknown")
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Untitled book" in body
    assert "Unknown author" in body


def test_google_book_import_prefills_add_book_without_saving(client, app, monkeypatch):
    _login(client)
    monkeypatch.setattr(app_module, "urlopen", lambda request, timeout: FakeResponse(_payload()))
    initial_book_count = Book.query.count()
    response = client.get("/google-books?search=library")
    assert response.status_code == 200
    assert Book.query.count() == initial_book_count
    add_page = client.get("/add-book?title=The%20Test%20Library&author=A.%20Author&isbn=9781234567890&publisher=Test%20Press")
    assert add_page.status_code == 200
    assert "The Test Library" in add_page.get_data(as_text=True)
    assert Book.query.count() == initial_book_count

    token = _csrf(client, "/add-book")
    saved = client.post("/add-book", data={
        "csrf_token": token, "title": "The Test Library", "author": "A. Author",
        "isbn": "9781234567890", "publisher": "Test Press", "copies": "2",
    })
    assert saved.status_code == 302
    assert Book.query.filter_by(isbn="9781234567890").count() == 1


def test_legacy_add_google_book_endpoint_only_prefills_form(client, app):
    _login(client)
    before = Book.query.count()
    token = _csrf(client, "/books")
    response = client.post("/add-google-book", data={
        "csrf_token": token, "title": "Legacy Import", "author": "Legacy Author", "copies": "2",
    })
    assert response.status_code == 302
    assert "/add-book" in response.headers["Location"]
    assert Book.query.count() == before
