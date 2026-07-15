# Deploy and Host Short Links & Analytics with Railway

Deploy Chirp Links as a polished, private routing desk with memorable short
URLs and deliberately bounded traffic analytics. One click provisions the web
application and PostgreSQL with generated credentials and no required form
fields.

## About Hosting Chirp Links

Chirp Links runs as one Chirp web service backed by Railway PostgreSQL. The
database keeps routes, mutable destinations, availability state, click totals,
and bounded aggregates durable across restarts and updates. Railway supplies
the public domain, generated secrets, health checks, private networking, and a
persistent PostgreSQL volume.

## Why Deploy Chirp Links on Railway

- Zero-input deployment with generated owner and signing secrets.
- Private database wiring through Railway service references.
- Root-level redirects with stable slugs and preserved UTM parameters.
- Useful analytics without raw IP storage or visitor fingerprinting.
- Built-in readiness, restart persistence, rollback, and source ejection.
- One focused application service—no Redis, worker, or external account.

## Common Use Cases

- Product-launch and campaign links whose destinations change over time.
- Memorable documentation, support, and community routes.
- Privacy-conscious click totals and referrer summaries for small teams.
- Expiring event links or temporarily disabled announcements.
- A custom-domain-ready short-link service you fully own.

## Dependencies for Chirp Links Hosting

The template uses only the included Chirp application and Railway PostgreSQL.
No third-party analytics, ad network, queue, cache, or SaaS account is needed.

### Deployment Dependencies

- Python 3.14 via Railpack
- Chirp 0.10.x with PostgreSQL and signed-session extras
- Railway PostgreSQL with a persistent data volume
- Generated `CHIRP_SECRET_KEY` and `LINKS_ADMIN_TOKEN`
- Private `${{Postgres.DATABASE_URL}}` service reference
