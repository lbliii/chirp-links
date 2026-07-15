CREATE TABLE links (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    destination TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    expires_at TEXT,
    click_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE click_events (
    id TEXT PRIMARY KEY,
    link_id TEXT NOT NULL REFERENCES links(id) ON DELETE CASCADE,
    occurred_at TEXT NOT NULL,
    referrer_host TEXT NOT NULL,
    agent_class TEXT NOT NULL
);

CREATE INDEX idx_links_created ON links(created_at DESC, slug);
CREATE INDEX idx_click_events_link_time ON click_events(link_id, occurred_at DESC);
CREATE INDEX idx_click_events_link_referrer ON click_events(link_id, referrer_host);
CREATE INDEX idx_click_events_link_agent ON click_events(link_id, agent_class);
