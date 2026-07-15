"""Chirp Links: short links with privacy-conscious aggregate analytics."""

from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from chirp import OOB, App, AppConfig, Fragment, MutationResult, Page, Redirect, Request, Response
from chirp.middleware.security_headers import SecurityHeadersConfig
from chirp.middleware.sessions import get_session
from chirp.middleware.stack import secure_stack

ROOT = Path(__file__).parent
MIGRATIONS = ROOT / "migrations"
MAX_LABEL = 80
MAX_SLUG = 48
MAX_DESTINATION = 2048
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
_RESERVED = {
    "admin",
    "favicon.svg",
    "health",
    "ready",
    "styles.css",
}


@dataclass(frozen=True, slots=True)
class Link:
    id: str
    slug: str
    label: str
    destination: str
    enabled: bool
    expires_at: str | None
    click_count: int
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Aggregate:
    label: str
    clicks: int


SEED_LINKS = (
    (
        "seed-docs",
        "chirp-docs",
        "Chirp documentation",
        "https://lbliii.github.io/chirp/",
    ),
    (
        "seed-railway",
        "railway",
        "Deploy on Railway",
        "https://railway.com/",
    ),
    (
        "seed-source",
        "source",
        "Chirp Links source",
        "https://github.com/lbliii/chirp-links",
    ),
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _valid_destination(value: str) -> bool:
    if not value or len(value) > MAX_DESTINATION or any(ord(char) < 32 for char in value):
        return False
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        return False
    return bool(
        parsed.scheme in {"http", "https"}
        and parsed.netloc
        and parsed.hostname
        and parsed.username is None
        and parsed.password is None
    )


def _expiration(value: str) -> tuple[str | None, str | None]:
    clean = value.strip()
    if not clean:
        return None, None
    try:
        parsed = datetime.strptime(clean, "%Y-%m-%d").replace(
            hour=23, minute=59, second=59, tzinfo=UTC
        )
    except ValueError:
        return None, "Choose a valid expiration date."
    return parsed.isoformat(timespec="seconds"), None


def _is_expired(value: str | None) -> bool:
    if not value:
        return False
    return datetime.fromisoformat(value) < datetime.now(UTC)


def _referrer_host(value: str) -> str:
    if not value:
        return "direct"
    try:
        host = urlsplit(value).hostname
    except ValueError:
        return "other"
    return (host or "other").lower()[:120]


def _agent_class(value: str) -> str:
    lowered = value.lower()
    if any(token in lowered for token in ("bot", "crawler", "spider", "preview", "curl", "wget")):
        return "automated"
    if any(token in lowered for token in ("mobile", "android", "iphone", "ipad")):
        return "mobile"
    return "desktop" if lowered else "unknown"


def create_app(
    database_url: str | None = None,
    *,
    admin_token: str | None = None,
    secret_key: str | None = None,
) -> App:
    """Build an isolated Chirp Links application for production or tests."""

    config = AppConfig.from_env(
        template_dir=ROOT / "templates",
        worker_mode="async",
        workers=1,
        htmx=True,
        csp_nonce_enabled=True,
    )
    if secret_key:
        config = replace(config, secret_key=secret_key)
    if not config.secret_key:
        config = replace(config, secret_key="links-local-signing-key")

    resolved_admin_token = admin_token or os.environ.get("LINKS_ADMIN_TOKEN")
    if not resolved_admin_token:
        if config.env != "development":
            raise RuntimeError("LINKS_ADMIN_TOKEN is required outside development")
        resolved_admin_token = "links-local-admin"

    resolved_database_url = database_url or os.environ.get(
        "DATABASE_URL", f"sqlite:///{ROOT / 'links.db'}"
    )
    application = App(config, db=resolved_database_url, migrations=str(MIGRATIONS))
    for middleware in secure_stack(
        application.config,
        headers=SecurityHeadersConfig(content_security_policy=None),
    ):
        application.add_middleware(middleware)

    @application.on_startup
    async def seed_links() -> None:
        count = int(await application.db.fetch_val("SELECT COUNT(*) FROM links") or 0)
        if count:
            return
        now = _now()
        await application.db.execute_many(
            "INSERT INTO links "
            "(id, slug, label, destination, enabled, expires_at, click_count, "
            "created_at, updated_at) "
            "VALUES (?, ?, ?, ?, TRUE, NULL, 0, ?, ?)",
            [(*link, now, now) for link in SEED_LINKS],
        )

    def is_admin() -> bool:
        return get_session().get("links_admin") is True

    async def all_links() -> list[Link]:
        return await application.db.fetch(
            Link,
            "SELECT id, slug, label, destination, enabled, expires_at, click_count, "
            "created_at, updated_at FROM links ORDER BY created_at DESC, slug ASC",
        )

    async def find_link(slug: str) -> Link | None:
        return await application.db.fetch_one(
            Link,
            "SELECT id, slug, label, destination, enabled, expires_at, click_count, "
            "created_at, updated_at FROM links WHERE slug = ?",
            slug,
        )

    async def aggregates(link_id: str, column: str) -> list[Aggregate]:
        allowed = {
            "day": "SUBSTR(occurred_at, 1, 10)",
            "referrer": "referrer_host",
            "agent": "agent_class",
        }
        expression = allowed[column]
        return await application.db.fetch(
            Aggregate,
            f"SELECT {expression} AS label, COUNT(*) AS clicks FROM click_events "
            "WHERE link_id = ? GROUP BY "
            f"{expression} ORDER BY clicks DESC, label ASC LIMIT 7",
            link_id,
        )

    async def context(*, selected: str = "", notice: str = "") -> dict[str, Any]:
        links = await all_links()
        active = next(
            (link for link in links if link.slug == selected), links[0] if links else None
        )
        return {
            "admin": is_admin(),
            "analytics": {
                "days": await aggregates(active.id, "day") if active else [],
                "referrers": await aggregates(active.id, "referrer") if active else [],
                "agents": await aggregates(active.id, "agent") if active else [],
            },
            "links": links,
            "notice": notice,
            "selected": active,
        }

    async def result(notice: str, *, selected: str = "") -> MutationResult:
        current = await context(selected=selected, notice=notice)
        return MutationResult(
            "/",
            Fragment("index.html", "link_list", **current),
            Fragment("index.html", "owner", target="owner", **current),
            Fragment("index.html", "notice", target="notice", **current),
            Fragment("index.html", "analytics", target="analytics", **current),
            trigger="linksChanged",
        )

    @application.route("/", name="home")
    async def index(request: Request) -> Page | OOB:
        current = await context(selected=request.query.get("link", "") or "")
        if request.is_narrow_fragment:
            return OOB(
                Fragment("index.html", "link_list", **current),
                Fragment("index.html", "analytics", target="analytics", **current),
            )
        return Page("index.html", "link_list", page_block_name="page_root", **current)

    @application.route("/admin/login", methods=["POST"], name="admin.login")
    async def admin_login(request: Request) -> MutationResult:
        form = await request.form()
        if hmac.compare_digest(str(form.get("token") or ""), resolved_admin_token):
            get_session()["links_admin"] = True
            return await result("Owner controls unlocked for this browser.")
        return await result("That owner token was not accepted.")

    @application.route("/admin/logout", methods=["POST"], name="admin.logout")
    async def admin_logout() -> MutationResult:
        get_session().pop("links_admin", None)
        return await result("Owner controls locked.")

    def validate(form: Any, *, include_slug: bool) -> tuple[dict[str, str], str | None]:
        fields = {
            "label": str(form.get("label") or "").strip(),
            "slug": str(form.get("slug") or "").strip().lower(),
            "destination": str(form.get("destination") or "").strip(),
            "expires": str(form.get("expires") or "").strip(),
        }
        if len(fields["label"]) < 2 or len(fields["label"]) > MAX_LABEL:
            return fields, f"Use a label between 2 and {MAX_LABEL} characters."
        if include_slug and (not _SLUG_RE.fullmatch(fields["slug"]) or fields["slug"] in _RESERVED):
            return fields, "Use 2-48 lowercase letters, numbers, or hyphens for the slug."
        if not _valid_destination(fields["destination"]):
            return fields, "Destination must be a complete HTTP or HTTPS URL without credentials."
        _, expiration_error = _expiration(fields["expires"])
        return fields, expiration_error

    @application.route("/admin/links", methods=["POST"], name="admin.links.create")
    async def create_link(request: Request) -> MutationResult:
        if not is_admin():
            return await result("Unlock owner controls before creating a short link.")
        form = await request.form()
        fields, error = validate(form, include_slug=True)
        if error:
            return await result(error)
        if await find_link(fields["slug"]):
            return await result("That slug is already in use.", selected=fields["slug"])
        expires_at, _ = _expiration(fields["expires"])
        now = _now()
        await application.db.execute(
            "INSERT INTO links "
            "(id, slug, label, destination, enabled, expires_at, click_count, "
            "created_at, updated_at) "
            "VALUES (?, ?, ?, ?, TRUE, ?, 0, ?, ?)",
            uuid4().hex,
            fields["slug"],
            fields["label"],
            fields["destination"],
            expires_at,
            now,
            now,
        )
        return await result("Short link created.", selected=fields["slug"])

    @application.route("/admin/links/{link_id}/edit", methods=["POST"], name="admin.links.edit")
    async def edit_link(request: Request, link_id: str) -> MutationResult:
        if not is_admin():
            return await result("Unlock owner controls before editing links.")
        form = await request.form()
        fields, error = validate(form, include_slug=False)
        selected = str(form.get("current_slug") or "")
        if error:
            return await result(error, selected=selected)
        expires_at, _ = _expiration(fields["expires"])
        changed = await application.db.execute(
            "UPDATE links SET label = ?, destination = ?, expires_at = ?, updated_at = ? "
            "WHERE id = ?",
            fields["label"],
            fields["destination"],
            expires_at,
            _now(),
            link_id,
        )
        return await result(
            "Link updated; its short URL stayed the same."
            if changed
            else "That link is no longer available.",
            selected=selected,
        )

    @application.route("/admin/links/{link_id}/toggle", methods=["POST"], name="admin.links.toggle")
    async def toggle_link(request: Request, link_id: str) -> MutationResult:
        if not is_admin():
            return await result("Unlock owner controls before changing link availability.")
        form = await request.form()
        selected = str(form.get("current_slug") or "")
        changed = await application.db.execute(
            "UPDATE links SET enabled = CASE WHEN enabled THEN FALSE ELSE TRUE END, updated_at = ? "
            "WHERE id = ?",
            _now(),
            link_id,
        )
        return await result(
            "Link availability changed." if changed else "That link is no longer available.",
            selected=selected,
        )

    @application.route("/admin/links/{link_id}/delete", methods=["POST"], name="admin.links.delete")
    async def delete_link(link_id: str) -> MutationResult:
        if not is_admin():
            return await result("Unlock owner controls before deleting links.")
        deleted = await application.db.execute("DELETE FROM links WHERE id = ?", link_id)
        return await result("Link deleted." if deleted else "That link is no longer available.")

    @application.route("/styles.css", referenced=True)
    def styles(request: Request) -> Response:
        return Response(
            (ROOT / "styles.css").read_text(encoding="utf-8"),
            content_type="text/css; charset=utf-8",
        )

    @application.route("/favicon.svg", referenced=True)
    def favicon(request: Request) -> Response:
        return Response(
            (ROOT / "favicon.svg").read_text(encoding="utf-8"),
            content_type="image/svg+xml",
        )

    @application.route("/{slug}", name="links.follow")
    async def follow(request: Request, slug: str) -> Redirect | Response:
        link = await find_link(slug)
        if link is None:
            return Response("Short link not found", status=404, content_type="text/plain")
        if not link.enabled:
            return Response("This short link is disabled", status=410, content_type="text/plain")
        if _is_expired(link.expires_at):
            return Response("This short link has expired", status=410, content_type="text/plain")
        occurred_at = _now()
        async with application.db.transaction():
            await application.db.execute(
                "UPDATE links SET click_count = click_count + 1 WHERE id = ?", link.id
            )
            await application.db.execute(
                "INSERT INTO click_events "
                "(id, link_id, occurred_at, referrer_host, agent_class) VALUES (?, ?, ?, ?, ?)",
                uuid4().hex,
                link.id,
                occurred_at,
                _referrer_host(request.headers.get("referer", "")),
                _agent_class(request.headers.get("user-agent", "")),
            )
        return Redirect(
            link.destination,
            status=302,
            headers=(("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer")),
        )

    return application


app = create_app()


if __name__ == "__main__":
    app.run()
