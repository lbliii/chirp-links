# Chirp Links

A focused, self-hosted short-link service with privacy-conscious aggregate
analytics, built with [Chirp](https://lbliii.github.io/chirp/) and PostgreSQL.

Chirp Links gives one owner a durable routing desk: create memorable slugs,
change destinations without breaking short URLs, disable or expire links, and
see useful daily, referrer-host, and broad device-class summaries. It does not
store raw IP addresses, cookies, or cross-link visitor identifiers.

## Deploy on Railway

[Deploy Chirp Links](https://railway.com/deploy/chirp-links) with the public,
zero-input template.

The public Railway template provisions one `web` service and official Railway
PostgreSQL. Deployment is zero-input: Railway generates `CHIRP_SECRET_KEY` and
`LINKS_ADMIN_TOKEN`, then wires the private `${{Postgres.DATABASE_URL}}`
reference automatically.

After deployment, copy `LINKS_ADMIN_TOKEN` from the `web` service variables and
use **Owner access** on the home page. Never expose the token in screenshots,
logs, or public support requests.

## Local development

Chirp Links requires Python 3.14.

```bash
uv sync
uv run python app.py
```

Development defaults to SQLite and a local owner token of
`links-local-admin`. Production fails loudly unless Railway supplies the owner
token, signing key, and database connection.

## Contracts

- Root-level `302` redirects preserve destination query parameters.
- Disabled and expired links return `410` and do not increment analytics.
- Click totals increment atomically with their aggregate event.
- Analytics retain only day, referrer host, and broad agent class.
- Full-page and HTMX flows share the same handlers and template blocks.
- `/health`, `/ready`, CSS, and the linked SVG favicon are deployment gates.

Run the issue-tagged suite and manifest validation with:

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format . --check
```

## Support

Open an issue at <https://github.com/lbliii/chirp-links/issues>. Include the
failing route, deployment timestamp, and redacted logs; never include owner
tokens, session cookies, or database URLs.

## License

MIT
