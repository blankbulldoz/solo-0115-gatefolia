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
