
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS listings(
 key TEXT PRIMARY KEY, group_key TEXT NOT NULL, platform TEXT NOT NULL,
 price INTEGER NOT NULL CHECK(price>0), collected_at TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS listing_group ON listings(group_key);
CREATE INDEX IF NOT EXISTS listing_time ON listings(collected_at);
CREATE TABLE IF NOT EXISTS price_history(
 id INTEGER PRIMARY KEY, listing_key TEXT NOT NULL REFERENCES listings(key) ON DELETE CASCADE,
 amount INTEGER NOT NULL, observed_at TEXT NOT NULL, kind TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS history_key ON price_history(listing_key);
CREATE TABLE IF NOT EXISTS samples(
 transaction_key TEXT PRIMARY KEY, listing_key TEXT NOT NULL REFERENCES listings(key) ON DELETE CASCADE,
 group_key TEXT NOT NULL, amount INTEGER NOT NULL, sold_at TEXT NOT NULL,
 evidence TEXT NOT NULL, verifier TEXT NOT NULL, holding_days INTEGER, source_trust INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS sample_group ON samples(group_key,sold_at);
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY,at TEXT NOT NULL,kind TEXT NOT NULL,
 message TEXT NOT NULL,listing_key TEXT,read INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS trades(id TEXT PRIMARY KEY,mode TEXT NOT NULL,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cash_events(id TEXT PRIMARY KEY,at TEXT NOT NULL,kind TEXT NOT NULL,
 amount INTEGER NOT NULL CHECK(amount>=0),note TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS image_checks(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence_events(id INTEGER PRIMARY KEY,at TEXT NOT NULL,listing_key TEXT NOT NULL,
 action TEXT NOT NULL,actor TEXT NOT NULL,reason TEXT NOT NULL,before_payload TEXT NOT NULL,after_payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS evidence_by_listing ON evidence_events(listing_key,id);
CREATE TABLE IF NOT EXISTS sample_revocations(transaction_key TEXT PRIMARY KEY,at TEXT NOT NULL,
 actor TEXT NOT NULL,reason TEXT NOT NULL,event_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS item_check_revocations(listing_key TEXT PRIMARY KEY,at TEXT NOT NULL,
 actor TEXT NOT NULL,reason TEXT NOT NULL,event_id INTEGER NOT NULL);
PRAGMA user_version=3;
