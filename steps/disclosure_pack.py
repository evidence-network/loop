"""Reading a `disclosure-pack/0` member: the `policy` member of a node's signed disclosure-policy/0 file.

evidencebook docs/disclosure-pack-profile-v0.md. `refusal` refuses what schemas/disclosure-pack.schema.json refuses,
checked against its shared vectors (tests/fixtures/disclosure-pack/members.json), and an integer past the profile's
±(2^53-1) anywhere in the member, which the schema cannot say of `settings`; loop installs no schema validator.
A member with no `profile` is one of the earlier shapes, which each reader reads as before. Nothing here decides a
refusal: the policy check is the stores' PolicyCheck, whose result step 07 reads.
"""
import re

PROFILE = "disclosure-pack/0"
BASELINE = "disclosure-baseline@1"
PRIVATE = ("amounts", "counterparty_identities", "exact_timestamps", "free_text", "other_customers",
           "payload_content", "reasoning")
STRANGER = ("checkpoints", "checkpoint_range", "history_card/1", "history_card/2")
IDENTIFIED = (*STRANGER, "standard_history/5")
COUNTERPARTY = (*IDENTIFIED, "record", "exchange", "correlation", "deal_half", "adjudication")
UNDER_CONTRACT = ("range", "full_history")
# Derivations a tier lists by the SHA-256 of their definition document's JCS form (Mesh-LLM/capsules-plugin
# derivations/, as evidencebook testdata/disclosure-pack/generate.py names them).
EXCHANGE_CORROBORATION = "c545ac977a0bb17f297a5fb4857909d3d81aa63ea7127ab149caa00e470feeb8"
SERVICE_HISTORY = ("1021d0c12dbea1c1ff288edc30d4f05197c64e7615796f41d17ade7467ea5780",  # service_history/3
                   "33321827c0e8678cc16cd41f54e9e6bcb0f9d9dcd71e4d4019c39ecbdf6a3d3b")  # service_history/4
MAX_INT = 2**53 - 1
# Why a refusal a stranger-tier answer would otherwise fail is not checked, and where that is tracked.
JUDGED_ROWS = "the policy has judged rows, which may refuse this request, and the step runs none"
ISSUE = "action-state-group/evidencebook#1138"
HEX64 = re.compile(r"[0-9a-f]{64}")
CLASS = re.compile(r"[a-z][a-z0-9_]*")
PER = re.compile(r"P(?:[0-9]+D(?:T(?:[0-9]+H(?:[0-9]+M)?(?:[0-9]+S)?|[0-9]+M(?:[0-9]+S)?|[0-9]+S))?"
                 r"|T(?:[0-9]+H(?:[0-9]+M)?(?:[0-9]+S)?|[0-9]+M(?:[0-9]+S)?|[0-9]+S))")


def is_pack(member):
    """Whether a `policy` member names a profile. Another profile than disclosure-pack/0 is one `refusal` refuses."""
    return isinstance(member, dict) and "profile" in member


def _keys(value, required, optional=()):
    return isinstance(value, dict) and set(required) <= set(value) <= {*required, *optional}


def _int(value, least):
    return isinstance(value, int) and not isinstance(value, bool) and least <= value <= MAX_INT


def _list(value, allowed):
    """Whether `value` is a list of distinct strings, each one `allowed` accepts."""
    return (isinstance(value, list) and all(isinstance(x, str) and allowed(x) for x in value)
            and len(set(value)) == len(value))


def _budget(budget, stranger):
    if not (_keys(budget, ("asks", "per", "placeholder"), ("shared",) if stranger else ())
            and budget["placeholder"] is True and budget.get("shared", True) is True):
        return False
    asks, per = budget["asks"], budget["per"]
    if asks is not None and not _int(asks, 0):
        return False
    if stranger and asks is not None and "shared" not in budget:
        return False
    return isinstance(per, str) and bool(PER.fullmatch(per)) and any(c in "123456789" for c in per)


def _unsafe_integer(value):
    """Whether `value` holds an integer with no JCS form (profile section 1)."""
    if isinstance(value, dict):
        return any(_unsafe_integer(v) for v in value.values())
    if isinstance(value, list):
        return any(_unsafe_integer(v) for v in value)
    return isinstance(value, int) and abs(value) > MAX_INT


def refusal(member):
    """None for a disclosure-pack/0 member the schema admits, else the part of it that is refused."""
    if not _keys(member, ("profile", "baseline", "private", "tiers", "judged", "max_request_bytes"), ("settings",)):
        return "its members"
    if member["profile"] != PROFILE:
        return "profile"
    if member["baseline"] != BASELINE:
        return "baseline"
    private = member["private"]
    if not (_list(private, CLASS.fullmatch) and set(PRIVATE) <= set(private)):
        return "private"
    tiers = member["tiers"]
    if not _keys(tiers, ("stranger", "identified", "counterparty", "under_contract")):
        return "tiers"
    allowed = {"stranger": lambda a: a in STRANGER,
               "identified": lambda a: a in IDENTIFIED or HEX64.fullmatch(a),
               "counterparty": lambda a: a in COUNTERPARTY or HEX64.fullmatch(a),
               "under_contract": lambda a: a in UNDER_CONTRACT}
    for name, ok in allowed.items():
        tier = tiers[name]
        contract = name == "under_contract"
        if not (_keys(tier, ("answers",) if contract else ("answers", "budget"), ("budget",) if contract else ())
                and _list(tier["answers"], ok)):
            return f"tiers/{name}"
        if "budget" not in tier:
            if tier["answers"]:
                return f"tiers/{name}"
        elif not _budget(tier["budget"], name == "stranger"):
            return f"tiers/{name}/budget"
    judged = member["judged"]
    if not (isinstance(judged, list) and all(
            _keys(row, ("id", "pack", "version", "digest"))
            and all(isinstance(v, str) and v for v in row.values()) and HEX64.fullmatch(row["digest"])
            for row in judged)):
        return "judged"
    if not _int(member["max_request_bytes"], 1):
        return "max_request_bytes"
    if not isinstance(member.get("settings", {}), dict) or _unsafe_integer(member.get("settings")):
        return "settings"
    return None


def stranger_answers(member):
    """What a member `refusal` admits answers to a stranger."""
    return member["tiers"]["stranger"]["answers"]
