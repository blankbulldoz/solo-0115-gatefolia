from .phase import deterministic, replay, report
from .policy import Policy
from .program import Program


def qualify(program: Program, policy: Policy, offsets=None):
    """Judge the whole spectrum, either over all offsets or one replayed set."""
    policy.validate(program.clock)
    if offsets is not None:
        return replay(program, policy, offsets)
    return report(program, policy)
