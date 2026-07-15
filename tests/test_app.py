from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import pytest
from chirp.data import DataError, MigrationError, QueryError
from chirp.testing import TestClient

import app as links_app
from app import create_app

pytestmark = pytest.mark.issue(812)
_CSRF_RE = re.compile(r'name="_csrf_token" value="([^"]+)"')


def _cookie(response) -> str:
    value = response.header("set-cookie", "")
    assert value.startswith("chirp_session=")
    return value.split(";", 1)[0]


async def _page_context(client: TestClient) -> tuple[str, str]:
    response = await client.get("/")
    match = _CSRF_RE.search(response.text)
    assert match is not None
    return match.group(1), _cookie(response)


async def _login(client: TestClient) -> tuple[str, str]:
    token, cookie = await _page_context(client)
    login = await client.post(
        "/admin/login",
        body=urlencode({"token": "test-owner-token", "_csrf_token": token}).encode(),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Cookie": cookie,
            "HX-Request": "true",
            "HX-Target": "link-list",
        },
    )
    assert "Owner controls unlocked" in login.text
    owner_cookie = login.header("set-cookie", "").split(";", 1)[0] or cookie
    page = await client.get("/", headers={"Cookie": owner_cookie})
    token_match = _CSRF_RE.search(page.text)
    assert token_match is not None
    return token_match.group(1), owner_cookie


def _application(database: Path):
    return create_app(
        f"sqlite:///{database}",
        admin_token="test-owner-token",
        secret_key="test-signing-key-with-enough-entropy",
    )


def _link_body(token: str, **changes: str) -> bytes:
    values = {
        "label": "Launch campaign",
        "slug": "launch",
        "destination": "https://example.com/product?utm_source=chirp-links",
        "expires": "",
        "_csrf_token": token,
    }
    values.update(changes)
    return urlencode(values).encode()


def _form_headers(cookie: str, *, htmx: bool = True) -> dict[str, str]:
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Cookie": cookie}
    if htmx:
        headers.update({"HX-Request": "true", "HX-Target": "link-list"})
    return headers


async def test_full_page_health_readiness_assets_and_privacy_contract(tmp_path: Path) -> None:
    application = _application(tmp_path / "links.db")
    async with TestClient(application) as client:
        page = await client.get("/")
        health = await client.get("/health")
        ready = await client.get("/ready")
        css = await client.get("/styles.css")
        favicon = await client.get("/favicon.svg")

    assert page.status == health.status == ready.status == css.status == favicon.status == 200
    assert favicon.content_type == "image/svg+xml"
    assert '<link rel="icon" href="/favicon.svg" type="image/svg+xml">' in page.text
    assert '<meta name="htmx-config" content=\'{"includeIndicatorStyles": false}\'>' in page.text
    assert page.text.count('data-chirp="htmx"') == 1
    csp = page.header("content-security-policy", "")
    assert "'unsafe-inline'" not in csp
    nonce_match = re.search(r"'nonce-([^']+)'", csp)
    assert nonce_match is not None
    assert f'nonce="{nonce_match.group(1)}"' in page.text
    assert "Short links." in page.text
    assert "No raw IPs stored" in page.text
    assert "Chirp documentation" in page.text
    assert "--signal:" in css.text


async def test_invalid_owner_token_and_locked_mutation_fail_closed(tmp_path: Path) -> None:
    application = _application(tmp_path / "locked.db")
    async with TestClient(application) as client:
        token, cookie = await _page_context(client)
        invalid = await client.post(
            "/admin/login",
            body=urlencode({"token": "wrong", "_csrf_token": token}).encode(),
            headers=_form_headers(cookie),
        )
        token_match = _CSRF_RE.search(invalid.text)
        assert token_match is not None
        locked = await client.post(
            "/admin/links",
            body=_link_body(token_match.group(1)),
            headers=_form_headers(cookie),
        )

    assert "owner token was not accepted" in invalid.text
    assert "Unlock owner controls" in locked.text
    assert (
        await application.db.fetch_val("SELECT COUNT(*) FROM links WHERE slug = ?", "launch") == 0
    )


async def test_create_redirect_and_aggregate_without_raw_identifiers(tmp_path: Path) -> None:
    application = _application(tmp_path / "create.db")
    async with TestClient(application) as client:
        token, owner_cookie = await _login(client)
        created = await client.post(
            "/admin/links",
            body=_link_body(token),
            headers=_form_headers(owner_cookie),
        )
        followed = await client.get(
            "/launch",
            headers={
                "Referer": "https://news.example/story/42",
                "User-Agent": "Mozilla/5.0 (iPhone; Mobile)",
                "X-Forwarded-For": "203.0.113.99",
            },
        )
        dashboard = await client.get("/?link=launch")

    assert "Short link created" in created.text
    assert followed.status == 302
    assert followed.header("location") == "https://example.com/product?utm_source=chirp-links"
    assert followed.header("cache-control") == "no-store"
    assert "news.example" in dashboard.text
    assert "mobile" in dashboard.text
    assert ">1<" in dashboard.text
    assert await application.db.fetch_val("SELECT COUNT(*) FROM click_events") == 1
    assert (
        await application.db.fetch_val("SELECT referrer_host FROM click_events") == "news.example"
    )
    assert await application.db.fetch_val("SELECT agent_class FROM click_events") == "mobile"
    assert "203.0.113.99" not in (
        ROOT_MIGRATION := (links_app.MIGRATIONS / "001_initial.sql").read_text()
    )
    assert "ip_address" not in ROOT_MIGRATION


async def test_slug_collision_and_unsafe_destinations_are_rejected(tmp_path: Path) -> None:
    application = _application(tmp_path / "validation.db")
    async with TestClient(application) as client:
        token, owner_cookie = await _login(client)
        unsafe = await client.post(
            "/admin/links",
            body=_link_body(token, slug="javascript", destination="javascript:alert(1)"),
            headers=_form_headers(owner_cookie),
        )
        page = await client.get("/", headers={"Cookie": owner_cookie})
        next_token = _CSRF_RE.search(page.text)
        assert next_token is not None
        malformed = await client.post(
            "/admin/links",
            body=_link_body(next_token.group(1), slug="Bad Slug"),
            headers=_form_headers(owner_cookie),
        )
        page = await client.get("/", headers={"Cookie": owner_cookie})
        next_token = _CSRF_RE.search(page.text)
        assert next_token is not None
        first = await client.post(
            "/admin/links",
            body=_link_body(next_token.group(1)),
            headers=_form_headers(owner_cookie),
        )
        page = await client.get("/", headers={"Cookie": owner_cookie})
        next_token = _CSRF_RE.search(page.text)
        assert next_token is not None
        collision = await client.post(
            "/admin/links",
            body=_link_body(next_token.group(1), label="Another launch"),
            headers=_form_headers(owner_cookie),
        )

    assert "complete HTTP or HTTPS URL" in unsafe.text
    assert "lowercase letters" in malformed.text
    assert "Short link created" in first.text
    assert "already in use" in collision.text


async def test_disabled_and_expired_links_do_not_count_clicks(tmp_path: Path) -> None:
    application = _application(tmp_path / "availability.db")
    async with TestClient(application) as client:
        token, owner_cookie = await _login(client)
        await client.post(
            "/admin/links",
            body=_link_body(token),
            headers=_form_headers(owner_cookie),
        )
        link_id = await application.db.fetch_val("SELECT id FROM links WHERE slug = ?", "launch")
        page = await client.get("/", headers={"Cookie": owner_cookie})
        next_token = _CSRF_RE.search(page.text)
        assert next_token is not None
        await client.post(
            f"/admin/links/{link_id}/toggle",
            body=urlencode({"current_slug": "launch", "_csrf_token": next_token.group(1)}).encode(),
            headers=_form_headers(owner_cookie),
        )
        disabled = await client.get("/launch")
        await application.db.execute(
            "UPDATE links SET enabled = TRUE, expires_at = ? WHERE id = ?",
            (datetime.now(UTC) - timedelta(days=1)).isoformat(timespec="seconds"),
            link_id,
        )
        expired = await client.get("/launch")

    assert disabled.status == expired.status == 410
    assert "disabled" in disabled.text
    assert "expired" in expired.text
    assert (
        await application.db.fetch_val("SELECT click_count FROM links WHERE id = ?", link_id) == 0
    )


async def test_edit_preserves_slug_and_delete_removes_redirect(tmp_path: Path) -> None:
    application = _application(tmp_path / "edit.db")
    async with TestClient(application) as client:
        token, owner_cookie = await _login(client)
        await client.post(
            "/admin/links", body=_link_body(token), headers=_form_headers(owner_cookie)
        )
        link_id = await application.db.fetch_val("SELECT id FROM links WHERE slug = ?", "launch")
        page = await client.get("/", headers={"Cookie": owner_cookie})
        next_token = _CSRF_RE.search(page.text)
        assert next_token is not None
        edited = await client.post(
            f"/admin/links/{link_id}/edit",
            body=_link_body(
                next_token.group(1),
                current_slug="launch",
                label="Launch destination",
                destination="https://example.org/new-path?utm_medium=short",
            ),
            headers=_form_headers(owner_cookie),
        )
        redirect = await client.get("/launch")
        page = await client.get("/", headers={"Cookie": owner_cookie})
        next_token = _CSRF_RE.search(page.text)
        assert next_token is not None
        deleted = await client.post(
            f"/admin/links/{link_id}/delete",
            body=urlencode({"_csrf_token": next_token.group(1)}).encode(),
            headers=_form_headers(owner_cookie),
        )
        gone = await client.get("/launch")

    assert "short URL stayed the same" in edited.text
    assert redirect.header("location") == "https://example.org/new-path?utm_medium=short"
    assert "Link deleted" in deleted.text
    assert gone.status == 404


async def test_htmx_selection_returns_fragments_and_plain_create_redirects(tmp_path: Path) -> None:
    application = _application(tmp_path / "hypermedia.db")
    async with TestClient(application) as client:
        fragment = await client.get(
            "/?link=railway", headers={"HX-Request": "true", "HX-Target": "link-list"}
        )
        token, owner_cookie = await _login(client)
        plain = await client.post(
            "/admin/links",
            body=_link_body(token, slug="plain-link"),
            headers=_form_headers(owner_cookie, htmx=False),
        )

    assert "<!doctype html>" not in fragment.text.lower()
    assert fragment.text.count('id="link-list"') == 1
    assert 'id="analytics"' in fragment.text
    assert "hx-swap-oob" in fragment.text
    assert plain.status == 303
    assert plain.header("location") == "/"


async def test_atomic_click_count_classifies_automated_traffic(tmp_path: Path) -> None:
    application = _application(tmp_path / "concurrency.db")
    async with TestClient(application) as client:
        responses = await asyncio.gather(
            *(
                client.get("/chirp-docs", headers={"User-Agent": "ExampleBot/1.0"})
                for _ in range(16)
            )
        )

    assert all(response.status == 302 for response in responses)
    assert (
        await application.db.fetch_val("SELECT click_count FROM links WHERE slug = ?", "chirp-docs")
        == 16
    )
    assert (
        await application.db.fetch_val(
            "SELECT COUNT(*) FROM click_events WHERE agent_class = ?", "automated"
        )
        == 16
    )


async def test_restart_preserves_links_clicks_and_aggregates(tmp_path: Path) -> None:
    database = tmp_path / "persistent.db"
    first = _application(database)
    async with TestClient(first) as client:
        token, owner_cookie = await _login(client)
        await client.post(
            "/admin/links", body=_link_body(token), headers=_form_headers(owner_cookie)
        )
        await client.get("/launch", headers={"Referer": "https://journal.example/article"})

    second = _application(database)
    async with TestClient(second) as client:
        page = await client.get("/?link=launch")
        redirect = await client.get("/launch")

    assert "Launch campaign" in page.text
    assert "journal.example" in page.text
    assert redirect.status == 302
    assert await second.db.fetch_val("SELECT click_count FROM links WHERE slug = ?", "launch") == 2


async def test_database_unavailable_at_startup_is_actionable() -> None:
    application = create_app(
        "postgresql://postgres:postgres@127.0.0.1:1/railway",
        admin_token="test-owner-token",
        secret_key="test-signing-key-with-enough-entropy",
    )
    with pytest.raises(DataError, match=r"could not connect to 127\.0\.0\.1:1"):
        async with TestClient(application):
            pass


async def test_migration_failure_names_broken_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_broken.sql").write_text("CREATE TABL broken (", encoding="utf-8")
    monkeypatch.setattr(links_app, "MIGRATIONS", migrations)
    application = _application(tmp_path / "broken.db")
    with pytest.raises(MigrationError, match="Migration 001_broken failed"):
        async with TestClient(application):
            pass


async def test_schema_mismatch_fails_loud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_wrong.sql").write_text(
        "CREATE TABLE links (id TEXT PRIMARY KEY);", encoding="utf-8"
    )
    monkeypatch.setattr(links_app, "MIGRATIONS", migrations)
    application = _application(tmp_path / "wrong.db")
    with pytest.raises(QueryError, match="no column named slug"):
        async with TestClient(application):
            pass


def test_app_contracts_pass(tmp_path: Path) -> None:
    application = _application(tmp_path / "contracts.db")
    assert application.config.workers == 1
    application.freeze()
    assert any(check.name == "database" for check in application._mutable_state.health_checks)
    application.check()
