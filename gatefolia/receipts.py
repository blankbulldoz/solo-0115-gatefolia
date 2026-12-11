import json

from .codec import Intake
from .faults import Rejected
from .identity import packet_identity
from .policy import Policy
from .qualification import qualify


def canonical(record: dict) -> bytes:
    return json.dumps(record, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def make(intake: Intake, policy: Policy):
    result = qualify(intake.program, policy)
    if not result["passed"]:
        finding = result["first"]
        raise Rejected("not_qualified", f"第 {finding['tick']} 拍未达到签收条件", status=422)
    payload = {"schema": 1, **intake.view(), "policy": policy.view(), "qualification": result}
    return {"receipt_id": packet_identity(canonical(payload)), **payload}


def validate(intake: Intake, submitted: dict):
    policy = submitted.get("policy")
    if not isinstance(policy, dict):
        raise Rejected("receipt_policy", "收条缺少资格条件")
    expected = make(intake, Policy(policy.get("parallel"), policy.get("dark")))
    if canonical(submitted) != canonical(expected):
        raise Rejected("receipt_mismatch", "交回原件与收条内容不相符", status=422)
    return {"verified": True, "receipt_id": expected["receipt_id"], "packet_id": intake.packet_id}
