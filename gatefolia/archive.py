
from .codec import decode
from .faults import Rejected
from .identity import packet_identity
from .receipts import canonical, make


def publish(vault, raw, policy):
    intake = decode(raw)
    record = make(intake, policy)
    with vault.transaction() as connection:
        connection.execute("INSERT OR IGNORE INTO gatefolio_packets VALUES (?, ?)", (intake.packet_id, raw))
        connection.execute(
            "INSERT OR IGNORE INTO gatefolio_receipts(receipt_id, packet_id, wave_id, record) VALUES (?, ?, ?, ?)",
            (record["receipt_id"], intake.packet_id, intake.wave_id, canonical(record)),
        )
    return record


def original(vault, key):
    with vault.transaction() as connection:
        row = connection.execute("SELECT raw FROM gatefolio_packets WHERE packet_id = ?", (key,)).fetchone()
    if not row:
        raise Rejected("packet_missing", "找不到已交接的谱件", status=404)
    if packet_identity(row[0]) != key:
        raise Rejected("archive_integrity", "存档原件未通过摘要核验", status=500)
    return row[0]
