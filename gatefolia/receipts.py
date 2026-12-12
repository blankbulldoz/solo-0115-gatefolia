import json

from .codec import Intake
from .faults import Rejected
from .identity import packet_identity
from .phase import deterministic, report
from .policy import Policy


def canonical(record: dict) -> bytes:
    return json.dumps(record, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def legacy(intake: Intake, policy: Policy) -> dict:
    """Sealed receipt in the pre-offset form (schema 1, deterministic clock only)."""
    result = deterministic(intake.program, policy)
    payload = {"schema": 1, **intake.view(), "policy": policy.view(), "qualification": result}
    return {"receipt_id": packet_identity(canonical(payload)), **payload}


def make(intake: Intake, policy: Policy):
    verdict = report(intake.program, policy)
    if verdict["verdict"] != "signable":
        raise Rejected("not_qualified", _first_finding(verdict), status=422)
    return _seal(intake, policy, verdict)


def _seal(intake: Intake, policy: Policy, verdict: dict):
    phase = {"verdict": verdict["verdict"], "label": verdict["label"],
             "counts": verdict["counts"], "combinations": verdict["combinations"],
             "order": verdict["order"], "allowed_offsets": verdict["allowed_offsets"],
             "verification_beats": verdict["verification_beats"],
             "coverage_digest": verdict["coverage"]["digest"],
             "witness": _brief(verdict["witnesses"][0]) if verdict["witnesses"] else None,
             "extensions": verdict["extensions"]}
    payload = {"schema": 2, **intake.view(), "policy": policy.view(),
               "qualification": verdict["reference"], "phase": phase}
    return {"receipt_id": packet_identity(canonical(payload)), **payload}


def _brief(witness):
    return {"offsets": witness["offsets"], "passed": witness["passed"],
            "first": witness["first"], "extensions": witness["extensions"]}


def _first_finding(verdict):
    if verdict["verdict"] == "must-violate":
        example = verdict["coverage"]["examples"][0]
        return f"第 {example['tick']} 拍在所有偏移组合下均未达到签收条件"
    witness = next(item for item in verdict["witnesses"] if not item["passed"])
    return (f"待复验：偏移 {witness['offsets']} 时第 {witness['first']['tick']} 拍未达到签收条件"
            f"（{verdict['counts']['passing']} 个组合通过、{verdict['counts']['violating']} 个违规）")


def validate(intake: Intake, submitted: dict):
    policy = submitted.get("policy")
    if not isinstance(policy, dict):
        raise Rejected("receipt_policy", "收条缺少资格条件")
    rules = Policy(policy.get("parallel"), policy.get("dark"))
    old = legacy(intake, rules)
    if canonical(submitted) == canonical(old):
        return {"verified": True, "receipt_id": old["receipt_id"],
                "packet_id": intake.packet_id, "phase": "legacy"}
    expected = _seal(intake, rules, report(intake.program, rules))
    if canonical(submitted) != canonical(expected):
        raise Rejected("receipt_mismatch", "交回原件与收条内容不相符", status=422)
    return {"verified": True, "receipt_id": expected["receipt_id"],
            "packet_id": intake.packet_id, "phase": expected["phase"]["verdict"]}
