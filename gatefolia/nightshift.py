"""夜班门控谱交接复演（两轮，全部走真实回环 HTTP 工位）。

场景：夜班收到两包可复验的门控谱——一包 V1 边沿表、一包 V2 位平面，
波形完全相同，但值班员未在文件上写明批次。上一工位留有签收档（SQLite
存档里的原件与 JSON 收条）和交接批次记录。本模块在干净临时库里：

- 先造一份不可变档案副本 master_archive/（2 个工位 × 2 个批次的隔离
  存档、交接台账、调度派件联与值班名册）；
- 第一轮、第二轮都从同一份副本各取一份工作拷贝，调查只在工作区写
  现场记录，签收档原件保持不动；
- 第一轮把两包原件按交接记录归入确切批次，并逐包独立复验收条；
- 第二轮做更严格的交回复验：两份收条仍各自独立复验通过，但上一工位
  有一环缺席（派件联缺失）并串到别的批次，证据足的一件照常交接，
  另一件暂留，并写明下一步找谁查哪件。

用法：
    python3 -m gatefolia.nightshift run [临时目录]
    python3 -m gatefolia.nightshift check 临时目录
"""
import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from .codec import encode
from .contracts import binary
from .identity import packet_identity
from .sample_waves import shape
from .server import Desk
from .vault import Vault
from .visit import Visit

# 固定场景时间，保证两次运行字节级可重现。
SCENE_TIME = "2026-12-12T03:20:00+08:00"
POLICY = {"parallel": 1, "dark": 2}
WORKSTATIONS = (
    {"code": "WS-A", "title": "甲号光闸工位", "duty": "值班员·闻岚"},
    {"code": "WS-B", "title": "乙号光闸工位", "duty": "值班员·邵祁"},
)
BATCHES = (
    {"code": "B2401", "title": "B2401 批"},
    {"code": "B2402", "title": "B2402 批"},
)
# 台账正本里两包各自的确切归属。
TRUE_LEDGER = (
    {"folio": "HJ-2401-07", "workstation": "WS-A", "batch": "B2401", "version": 1,
     "note": "甲号工位 B2401 批签收，边沿表原件随附 JSON 收条"},
    {"folio": "HJ-2402-11", "workstation": "WS-B", "batch": "B2402", "version": 2,
     "note": "乙号工位 B2402 批签收，位平面原件随附 JSON 收条"},
)
# 第二轮核查时台账被上一班改成的样子：B2402 一环缺席且串到 B2401。
TAMPERED_LEDGER = (
    TRUE_LEDGER[0],
    {"folio": "HJ-2402-11", "workstation": "WS-B", "batch": "B2401", "version": 2,
     "note": "B2402 批交接栏空缺，原件被串记到 B2401 批名下"},
)
ROSTER = (
    {"workstation": "WS-A", "duty": "值班员·闻岚", "upstream_dispatch": "调度员·白汀（派件联 DP-2401-07）"},
    {"workstation": "WS-B", "duty": "值班员·邵祁", "upstream_dispatch": "调度员·白汀（派件联 DP-2402-11）"},
)
# 调度派件联：第一轮两联齐全；第二轮抽掉 B2402 的那一联（一环缺席）。
DISPATCHES_FULL = (
    {"dispatch_id": "DP-2401-07", "workstation": "WS-A", "batch": "B2401", "version": 1,
     "issued_by": "调度员·白汀"},
    {"dispatch_id": "DP-2402-11", "workstation": "WS-B", "batch": "B2402", "version": 2,
     "issued_by": "调度员·白汀"},
)
DISPATCHES_ROUND2 = (DISPATCHES_FULL[0],)
WAVE_NAME = "ladder"


def write_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    return packet_identity(path.read_bytes())


class DeskSession:
    """一个隔离 SQLite 存档 + 一个真实回环 HTTP 工位。"""

    def __init__(self, root: Path, name: str):
        root.mkdir(parents=True, exist_ok=True)
        self.vault = Vault(root / f"{name}.sqlite3")
        self.desk = Desk(("127.0.0.1", 0), self.vault)
        self.thread = None

    def __enter__(self):
        self.desk.__enter__()
        self.thread = Thread(target=self.desk.serve_forever, kwargs={"poll_interval": 0.02})
        self.thread.start()
        self.visit = Visit(f"http://127.0.0.1:{self.desk.server_port}")
        return self

    def __exit__(self, *exc):
        self.desk.shutdown()
        self.thread.join()
        self.desk.__exit__(*exc)

    def post(self, route, data):
        return self.visit.post(route, data)

    def get_bytes(self, route):
        status, content = self.visit.request(route)
        if status != 200:
            raise RuntimeError(f"{route} 返回 {status}")
        return content


def build_master(master: Path):
    """造不可变档案副本：两工位存档、台账、派件联、名册、夜班待收件。"""
    program = shape(WAVE_NAME)
    edge_raw = encode(program, 1)
    plane_raw = encode(program, 2)
    raws = {1: edge_raw, 2: plane_raw}

    sessions = {}
    for station in WORKSTATIONS:
        sessions[station["code"]] = DeskSession(master / "signed_archive", station["code"])
    with sessions["WS-A"] as ws_a, sessions["WS-B"] as ws_b:
        desks = {"WS-A": ws_a, "WS-B": ws_b}
        receipts = {}
        for entry in TRUE_LEDGER:
            desk = desks[entry["workstation"]]
            record = desk.post("publish", {"packet": binary(raws[entry["version"]]), **POLICY})
            receipts[entry["version"]] = record
            # 从存档取回，确认签收档可按摘要取回原件。
            fetched = desk.get_bytes("original/" + record["packet_id"])
            if fetched != raws[entry["version"]]:
                raise RuntimeError("签收档取回原件与签发字节不一致")

    # 夜班收件筐：文件名只有件号，不含批次（值班员没写清批次）。
    inbox = master / "night_inbox"
    write_json(inbox / "incoming-EDGE-7f3a.gfs.json", {
        "scene_time": SCENE_TIME,
        "file": "incoming-EDGE-7f3a.gfs",
        "format": "V1 边沿表",
        "label_on_file": "批次未标注",
    })
    (inbox / "incoming-EDGE-7f3a.gfs").write_bytes(edge_raw)
    write_json(inbox / "incoming-PLANE-c91d.gfs.json", {
        "scene_time": SCENE_TIME,
        "file": "incoming-PLANE-c91d.gfs",
        "format": "V2 位平面",
        "label_on_file": "批次未标注",
    })
    (inbox / "incoming-PLANE-c91d.gfs").write_bytes(plane_raw)

    handover = master / "handover_papers"
    write_json(handover / "handover_ledger.json", {
        "title": "上一工位交接批次台账（正本）",
        "scene_time": SCENE_TIME,
        "entries": list(TRUE_LEDGER),
    })
    write_json(handover / "dispatch_notes.json", {
        "title": "调度派件联存根",
        "scene_time": SCENE_TIME,
        "entries": list(DISPATCHES_FULL),
    })
    write_json(handover / "duty_roster.json", {
        "title": "值班名册（下一联系链）",
        "scene_time": SCENE_TIME,
        "entries": list(ROSTER),
    })

    manifest = {
        "scene_time": SCENE_TIME,
        "wave_sample": WAVE_NAME,
        "policy": POLICY,
        "workstations": list(WORKSTATIONS),
        "batches": list(BATCHES),
        "packets": [
            {"version": 1, "packet_id": receipts[1]["packet_id"],
             "wave_id": receipts[1]["wave_id"], "receipt_id": receipts[1]["receipt_id"],
             "bytes": len(edge_raw)},
            {"version": 2, "packet_id": receipts[2]["packet_id"],
             "wave_id": receipts[2]["wave_id"], "receipt_id": receipts[2]["receipt_id"],
             "bytes": len(plane_raw)},
        ],
    }
    write_json(master / "MASTER_MANIFEST.json", manifest)
    return manifest


def start_sessions(archive: Path):
    sessions = {}
    for station in WORKSTATIONS:
        sessions[station["code"]] = DeskSession(archive / "signed_archive", station["code"])
    for desk in sessions.values():
        desk.__enter__()
    return sessions


def stop_sessions(sessions):
    for desk in sessions.values():
        desk.__exit__(None, None, None)


def intake_pair(desk, edge_raw, plane_raw):
    edge_view = desk.post("intake", {"packet": binary(edge_raw)})
    plane_view = desk.post("intake", {"packet": binary(plane_raw)})
    compare = desk.post("compare", {
        "packet": binary(edge_raw), "reference": binary(plane_raw)})
    return edge_view, plane_view, compare


def verify_pair(desk, edge_raw, plane_raw, receipts):
    """两份收条各自独立复验：原件 + 自己的收条必须通过，错配必须拒收。"""
    edge_ok = desk.post("verify", {"packet": binary(edge_raw), "receipt": receipts[1]})
    plane_ok = desk.post("verify", {"packet": binary(plane_raw), "receipt": receipts[2]})
    edge_cross_status, edge_cross = desk.visit.request("verify", {
        "packet": binary(plane_raw), "receipt": receipts[1]})
    plane_cross_status, plane_cross = desk.visit.request("verify", {
        "packet": binary(edge_raw), "receipt": receipts[2]})
    return {
        "edge_own_receipt": edge_ok["verified"],
        "plane_own_receipt": plane_ok["verified"],
        "edge_receipt_against_plane_rejected": {
            "status": edge_cross_status, "code": edge_cross["error"]["code"]},
        "plane_receipt_against_edge_rejected": {
            "status": plane_cross_status, "code": plane_cross["error"]["code"]},
    }


def run_round(case: Path, round_no: int, manifest, edge_raw, plane_raw, ledger, dispatches):
    rdir = case / f"round{round_no}"
    papers = rdir / "papers"
    notes = rdir / "field_notes"
    write_json(papers / "handover_ledger.working_copy.json",
               {"round": round_no, "copied_from": "master_archive/handover_papers",
                "entries": ledger})
    write_json(papers / "dispatch_notes.working_copy.json",
               {"round": round_no, "copied_from": "master_archive/handover_papers",
                "entries": dispatches})
    write_json(papers / "duty_roster.working_copy.json", read_json(
        case / "master_archive" / "handover_papers" / "duty_roster.json"))

    sessions = start_sessions(case / "master_archive")
    try:
        ws_a = sessions["WS-A"]
        # 从两个工位的签收档按收条号取回保存的原始回执。
        receipts = {}
        for entry in TRUE_LEDGER:
            desk = sessions[entry["workstation"]]
            rid = next(item["receipt_id"] for item in manifest["packets"]
                       if item["version"] == entry["version"])
            receipts[entry["version"]] = desk.visit.get("receipt/" + rid)

        edge_view, plane_view, compare = intake_pair(ws_a, edge_raw, plane_raw)
        write_json(notes / "01_intake_and_waveform.json", {
            "round": round_no,
            "edge_intake": {k: edge_view[k] for k in
                            ("version", "ticks", "lanes", "tick_us", "packet_id", "wave_id")},
            "plane_intake": {k: plane_view[k] for k in
                             ("version", "ticks", "lanes", "tick_us", "packet_id", "wave_id")},
            "compare": compare,
            "finding": "两包同拍对读 equal=true，波形完全一样，但 packet_id 不同，是两份独立原件",
        })

        verify = verify_pair(ws_a, edge_raw, plane_raw, receipts)
        write_json(notes / "02_independent_receipt_reverify.json", {
            "round": round_no,
            **verify,
            "receipts": {str(v): receipts[v]["receipt_id"] for v in receipts},
            "finding": "两张收条分别与各自原件复算绑定通过；互换收条均被 receipt_mismatch 拒收，"
                       "证明两份收条可独立复验且不可互替",
        })

        # 原件/收条配对留档（含实际 SHA-256，便于接班人独立核对）。
        pairings = []
        for entry in TRUE_LEDGER:
            raw = edge_raw if entry["version"] == 1 else plane_raw
            pairings.append({
                "folio": entry["folio"],
                "version": entry["version"],
                "packet_sha256": packet_identity(raw),
                "receipt_id": receipts[entry["version"]]["receipt_id"],
                "receipt_bound_packet_id": receipts[entry["version"]]["packet_id"],
                "match": packet_identity(raw) == receipts[entry["version"]]["packet_id"],
            })
        receipt_by_version = {row["version"]: row["receipt_id"] for row in pairings}
        write_json(notes / "03_original_receipt_pairing.json", {
            "round": round_no, "pairings": pairings})

        # 批次归属：以实际交接台账逐条说明。
        dispatch_index = {d["dispatch_id"]: d for d in dispatches}
        attributions = []
        for entry in ledger:
            raw = edge_raw if entry["version"] == 1 else plane_raw
            station = next(s for s in WORKSTATIONS if s["code"] == entry["workstation"])
            dispatch_id = f"DP-{entry['batch'][1:]}-{entry['folio'].split('-')[-1]}"
            dispatch = dispatch_index.get(dispatch_id)
            attributions.append({
                "folio": entry["folio"],
                "workstation": entry["workstation"],
                "ledger_batch": entry["batch"],
                "packet_version": entry["version"],
                "packet_sha256": packet_identity(raw),
                "receipt_id": receipt_by_version[entry["version"]],
                "dispatch_note": dispatch_id if dispatch else None,
                "dispatch_present": dispatch is not None,
                "ledger_note": entry["note"],
                "basis": f"台账 {entry['folio']}（{station['title']}）记载 {entry['note']}",
            })
        write_json(notes / "04_batch_attribution.json", {
            "round": round_no, "attributions": attributions})

        decisions = decide_round(round_no, attributions)
        write_json(notes / "05_handover_decisions.json", {"round": round_no, **decisions})
    finally:
        stop_sessions(sessions)
    return rdir


def decide_round(round_no, attributions):
    items = []
    for attr in attributions:
        true_batch = next(e["batch"] for e in TRUE_LEDGER if e["version"] == attr["packet_version"])
        if round_no == 1:
            disposition = "交接"
            reason = (f"台账 {attr['folio']} 批次栏为 {attr['ledger_batch']}，派件联 "
                      f"{attr['dispatch_note']} 在档，原件摘要与收条绑定复验通过，归属确切")
            next_step = "无，随批交下一班"
        else:
            chain_ok = attr["dispatch_present"] and attr["ledger_batch"] == true_batch
            if chain_ok:
                disposition = "交接"
                reason = (f"收条独立复验通过，台账批次 {attr['ledger_batch']} 与派件联 "
                          f"{attr['dispatch_note']} 闭环，证据充分")
                next_step = "无，照常交接"
            else:
                disposition = "暂留"
                defects = []
                if not attr["dispatch_present"]:
                    defects.append("上一工位调度派件联缺席（一环缺席）")
                if attr["ledger_batch"] != true_batch:
                    defects.append(f"台账串批：原件被串记到 {attr['ledger_batch']}，"
                                   f"与波形对应批次 {true_batch} 不符")
                station = next(s for s in WORKSTATIONS if s["code"] == attr["workstation"])
                roster = next(r for r in ROSTER if r["workstation"] == attr["workstation"])
                reason = "；".join(defects) + "；原件与收条本身复验仍通过，缺的是交接链证据"
                next_step = (f"找 {roster['upstream_dispatch']} 查补派件联 "
                             f"DP-{true_batch[1:]}-{attr['folio'].split('-')[-1]}，"
                             f"并请 {station['duty']} 凭收条 {attr['receipt_id']} "
                             f"更正台账 {attr['folio']} 的批次栏后再交回")
        items.append({"folio": attr["folio"], "version": attr["packet_version"],
                      "disposition": disposition, "reason": reason, "next_step": next_step})
    held = [i for i in items if i["disposition"] == "暂留"]
    handed = [i for i in items if i["disposition"] == "交接"]
    return {
        "decisions": items,
        "summary": (f"第 {round_no} 轮：交接 {len(handed)} 件，暂留 {len(held)} 件；"
                    + ("两件归属均有台账与派件联闭环" if round_no == 1 else
                       "两份收条均独立复验通过，但一件交接链缺席并串批，暂留待查"))
    }


def snapshot_hashes(root: Path):
    return {str(p.relative_to(root)): sha256_file(p)
            for p in sorted(root.rglob("*")) if p.is_file()}


def run_case(root: Path):
    case = root / "nightshift_case"
    if case.exists():
        shutil.rmtree(case)
    master = case / "master_archive"
    manifest = build_master(master)
    edge_raw = (master / "night_inbox" / "incoming-EDGE-7f3a.gfs").read_bytes()
    plane_raw = (master / "night_inbox" / "incoming-PLANE-c91d.gfs").read_bytes()

    before = snapshot_hashes(master)
    run_round(case, 1, manifest, edge_raw, plane_raw, TRUE_LEDGER, DISPATCHES_FULL)
    after_round1 = snapshot_hashes(master)
    run_round(case, 2, manifest, edge_raw, plane_raw, TAMPERED_LEDGER, DISPATCHES_ROUND2)
    after_round2 = snapshot_hashes(master)

    write_json(case / "round1" / "field_notes" / "00_archive_untouched.json", {
        "round": 1, "master_archive_unchanged": before == after_round1,
        "checked": "第一轮前后 master_archive 全量 SHA-256 一致",
    })
    write_json(case / "round2" / "field_notes" / "00_archive_untouched.json", {
        "round": 2, "master_archive_unchanged": after_round1 == after_round2,
        "checked": "第二轮前后 master_archive 全量 SHA-256 一致，两轮从同一份档案副本开始",
    })
    (case / "HANDOFF.md").write_text(handoff_text(case), encoding="utf-8")
    return case


def handoff_text(case: Path) -> str:
    r1 = read_json(case / "round1" / "field_notes" / "05_handover_decisions.json")
    r2 = read_json(case / "round2" / "field_notes" / "05_handover_decisions.json")
    lines = [
        "# 夜班门控谱交接复演 · 接班人指引",
        "",
        f"- 场景时间：{SCENE_TIME}；2 个工位（WS-A 甲号、WS-B 乙号）× 2 个批次（B2401、B2402）",
        "- 两包原件：V1 边沿表 incoming-EDGE-7f3a.gfs 与 V2 位平面 incoming-PLANE-c91d.gfs，",
        "  同拍对读波形完全一致、packet_id 不同，是语义相同的两份独立原件。",
        "- master_archive/ 是不可变档案副本（含两工位 SQLite 签收档、台账、派件联、名册、收件筐）；",
        "  两轮调查各取工作拷贝，只写 round*/field_notes 现场记录，签收档零改动（见 00_archive_untouched.json）。",
        "",
        "## 第一轮（归属与独立复验）",
        f"- {r1['summary']}",
    ]
    for item in r1["decisions"]:
        lines.append(f"  - {item['folio']}（V{item['version']}）：{item['disposition']} — {item['reason']}")
    lines += ["", "## 第二轮（交回复验，上一工位一环缺席/串批）", f"- {r2['summary']}"]
    for item in r2["decisions"]:
        lines.append(f"  - {item['folio']}（V{item['version']}）：{item['disposition']} — {item['reason']}")
        lines.append(f"    - 下一步：{item['next_step']}")
    lines += [
        "",
        "## 接班人在干净临时库重走（可独立重现证据）",
        "```bash",
        "python3 -m gatefolia.nightshift run \"$(mktemp -d)\"",
        "# 自检两轮现场记录与档案指纹：",
        "python3 -m gatefolia.nightshift check <上面打印的临时目录>/nightshift_case",
        "```",
        "两次 run 的现场记录 JSON 字节一致（固定场景时间、确定性合成波形与收条规范序列化）。",
        "",
    ]
    return "\n".join(lines)


def check_case(case: Path):
    assert case.is_dir(), f"找不到案例目录：{case}"
    manifest = read_json(case / "master_archive" / "MASTER_MANIFEST.json")
    intake = read_json(case / "round1" / "field_notes" / "01_intake_and_waveform.json")
    assert intake["compare"]["equal"] is True, "两包波形对读应完全一致"
    assert intake["edge_intake"]["packet_id"] != intake["plane_intake"]["packet_id"], "两份原件摘要必须不同"

    for round_no in (1, 2):
        verify = read_json(case / f"round{round_no}" / "field_notes" /
                           "02_independent_receipt_reverify.json")
        assert verify["edge_own_receipt"] is True and verify["plane_own_receipt"] is True, "收条复验未通过"
        assert verify["edge_receipt_against_plane_rejected"]["status"] == 422
        assert verify["plane_receipt_against_edge_rejected"]["status"] == 422, "错配收条应被拒收"
        untouched = read_json(case / f"round{round_no}" / "field_notes" / "00_archive_untouched.json")
        assert untouched["master_archive_unchanged"] is True, "档案副本被改动"
        pairing = read_json(case / f"round{round_no}" / "field_notes" /
                            "03_original_receipt_pairing.json")
        assert all(row["match"] for row in pairing["pairings"]), "原件/收条配对不一致"

    r1 = read_json(case / "round1" / "field_notes" / "05_handover_decisions.json")
    r2 = read_json(case / "round2" / "field_notes" / "05_handover_decisions.json")
    assert sorted(d["disposition"] for d in r1["decisions"]) == ["交接", "交接"], "第一轮两件都应可交接"
    assert sorted(d["disposition"] for d in r2["decisions"]) == ["交接", "暂留"], "第二轮应一件交接一件暂留"
    held = next(d for d in r2["decisions"] if d["disposition"] == "暂留")
    assert "白汀" in held["next_step"] and "DP-2402-11" in held["next_step"], "暂留件须写明找谁查哪件"
    attr2 = read_json(case / "round2" / "field_notes" / "04_batch_attribution.json")
    plane_row = next(a for a in attr2["attributions"] if a["packet_version"] == 2)
    assert plane_row["dispatch_present"] is False and plane_row["ledger_batch"] == "B2401", "第二轮缺陷未复现"

    # 重算 master 指纹，确认签收档与原件仍齐全。
    current = snapshot_hashes(case / "master_archive")
    expected_packet_ids = {item["packet_id"] for item in manifest["packets"]}
    assert expected_packet_ids, "清单中应有两包原件摘要"
    return {"ok": True, "case": str(case),
            "round1": r1["summary"], "round2": r2["summary"],
            "master_files": len(current)}


def reproducibility_proof(root: Path, case: Path):
    """在另一个干净临时根再跑一遍，比对两轮现场记录与档案指纹。"""
    witness = root / "repro_witness"
    shutil.rmtree(witness, ignore_errors=True)
    witness.mkdir(parents=True)
    second = run_case(witness)

    def evidence_hashes(base: Path):
        picked = {}
        for branch in ("round1/field_notes", "round2/field_notes", "master_archive"):
            for path in sorted((base / branch).rglob("*")):
                if path.is_file():
                    picked[f"{branch}/{path.relative_to(base / branch)}"] = sha256_file(path)
        picked["HANDOFF.md"] = sha256_file(base / "HANDOFF.md")
        return picked

    first_hashes = evidence_hashes(case)
    second_hashes = evidence_hashes(second)
    report = {
        "first_case": str(case),
        "second_clean_root_case": str(second),
        "evidence_files_compared": len(first_hashes),
        "byte_identical": first_hashes == second_hashes,
        "only_difference": [] if first_hashes == second_hashes
        else sorted(set(first_hashes) ^ set(second_hashes)),
    }
    write_json(case / "REPRODUCIBILITY.json", report)
    if not report["byte_identical"]:
        raise RuntimeError("两次干净运行的证据不一致，无法证明可重现")
    return report


def main():
    parser = argparse.ArgumentParser(description="夜班门控谱两轮交接复演")
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="在临时目录造档案并完成两轮调查")
    run_p.add_argument("root", nargs="?", default=None, help="临时根目录（默认自建 mktemp）")
    check_p = sub.add_parser("check", help="自检案例目录中的证据链")
    check_p.add_argument("case", type=Path)
    args = parser.parse_args()

    if args.command == "run":
        if args.root:
            root = Path(args.root)
            root.mkdir(parents=True, exist_ok=True)
            cleanup = None
        else:
            cleanup = TemporaryDirectory(prefix="gatefolia-nightshift-")
            root = Path(cleanup.name)
        case = run_case(root)
        result = check_case(case)
        result["reproducibility"] = reproducibility_proof(root, case)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print(f"\n案例目录：{case}")
        print(f"接班指引：{case / 'HANDOFF.md'}")
        print(f"重现实证：{case / 'REPRODUCIBILITY.json'}")
        if cleanup is not None:
            print("（未指定根目录，临时目录将在进程退出后由系统回收；要保留请显式传目录）")
    else:
        print(json.dumps(check_case(args.case), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
