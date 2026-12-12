DDL = """
CREATE TABLE IF NOT EXISTS gatefolio_packets (
    packet_id TEXT PRIMARY KEY,
    raw BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS gatefolio_receipts (
    ordinal INTEGER PRIMARY KEY,
    receipt_id TEXT UNIQUE NOT NULL,
    packet_id TEXT NOT NULL REFERENCES gatefolio_packets(packet_id),
    wave_id TEXT NOT NULL,
    record BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS gatefolio_wave ON gatefolio_receipts(wave_id, ordinal DESC);
"""

READBACKS = """
CREATE TABLE IF NOT EXISTS gatefolio_readbacks (
    readback_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    parent INTEGER NOT NULL,
    plan_packet_id TEXT NOT NULL,
    plan_wave_id TEXT NOT NULL,
    document BLOB NOT NULL,
    verdict BLOB NOT NULL,
    evidence TEXT NOT NULL,
    eligible INTEGER NOT NULL,
    PRIMARY KEY (readback_id, revision)
);
CREATE INDEX IF NOT EXISTS gatefolio_readback_plan ON gatefolio_readbacks(plan_packet_id, readback_id);
"""

DDL = DDL + READBACKS
