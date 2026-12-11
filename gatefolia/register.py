import json

from .faults import Rejected
from .identity import packet_identity
from .receipts import canonical


def inspect_record(key, blob):
    record = json.loads(blob)
    receipt_id = record.pop("receipt_id", None)
    if receipt_id != key or packet_identity(canonical(record)) != key:
        raise Rejected("archive_integrity", "存档收条未通过摘要核验", status=500)
    return {"receipt_id": receipt_id, **record}


def receipt(vault, key):
    with vault.transaction() as connection:
        row = connection.execute("SELECT record FROM gatefolio_receipts WHERE receipt_id = ?", (key,)).fetchone()
    if not row:
        raise Rejected("receipt_missing", "找不到此收条", status=404)
    return inspect_record(key, row[0])


def recent(vault, wave_id):
    sql = "SELECT receipt_id, record FROM gatefolio_receipts"
    condition, params = (" WHERE wave_id = ?", (wave_id,)) if wave_id else ("", ())
    with vault.transaction() as connection:
        rows = connection.execute(sql + condition + " ORDER BY ordinal DESC LIMIT 30", params).fetchall()
    return {"receipts": [inspect_record(key, blob) for key, blob in rows]}
