#!/usr/bin/env python3
"""The end of a Goose rehearsal run, in plain words (evidence-network/loop#470, #471).

Usage: goose_summary.py --out DIR --state ran|no_tools|failed [--work DIR] [--log FILE] [--results FILE] [--driven "01 02 ..."]
                        [--no-install]

Reads what the rehearsal left in --work (the scripted run and the mock rail's ledger), writes DIR/status.html, and prints the
lines a person reads last: whether a purchase happened, what it was, the page to open, and one closing line,

    DONE: ...       the purchase happened and every step with a Goose input passed
    FAILED: ...     what failed and what to do next (a purchase may still have happened; the line says so)
    NOTHING RAN: ... the tools are missing; the one step that installs them

Exit status: 0 DONE, 3 FAILED, 4 NOTHING RAN. --results is loop.sh's summary, one `NN name RESULT` line per step.

A purchase happened when the deal closed: the rail's ledger holds a final settlement, the seller's payment leg, its delivery
and both closing statements are in the run, and the offer names what was bought. The ledger alone is not enough (it is written
before the buyer's call that records the payment). The run's later work (reports, probes, cards) may still fail; the purchase
is then reported as happened, with what stopped after it. Everything shown is read from files the run wrote; nothing is made
up. Standard library only.
"""
import argparse
import base64
import datetime
import html
import json
import os
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history_cards  # noqa: E402


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def money(minor, currency, decimals):
    """USD amounts only, as a person writes them: 50 minor units at 2 decimals is 0.50 USD."""
    return f"{minor / 10 ** decimals:.{decimals}f} {currency}"


# What a deal that closed leaves in the run: the seller's payment leg, its delivery and each side's closing statement.
CLOSED = ("seller-leg.json", "seller-delivery.json", "buyer-statement.json", "seller-statement.json")


def purchase(work):
    """The receipt of the deal the scripted run completed, or None when it did not reach its end."""
    run = Path(work) / "run"
    if not all((run / f).is_file() for f in CLOSED):
        return None
    ledger = None
    try:
        for line in (Path(work) / "population" / "rail" / "ledger.jsonl").read_text().splitlines():
            row = json.loads(line)
            if row.get("final") is True:
                ledger = row
    except (OSError, ValueError, AttributeError):
        return None
    offer = read_json(run / "offer.json")
    try:
        terms = offer["agent_input"]["body"]["terms"]
        item = terms["item"]
    except (TypeError, KeyError):
        return None
    if ledger is None or not isinstance(item, str):
        return None
    try:
        decimals = int(ledger["decimals"])
        r = {"deal_id": ledger["exchange_id"], "item": item,
             "amount": money(int(ledger["amount_atomic"]), ledger["currency"], decimals),
             "buyer": ledger["payer"], "seller": ledger["payee"], "rail": ledger["rail"],
             "settlement_id": ledger["settlement_id"]}
    except (KeyError, TypeError, ValueError):
        return None
    r["when"] = closed_at(run / "buyer-statement.json")
    return r


def closed_at(path):
    """When the purchase closed, as a person reads it, from the time the buyer's own closing statement states (loop#701);
    None when it states none."""
    try:
        at = read_json(path)["record"]["payload"]["x-deal-v1"]["at"]
        t = datetime.datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, KeyError, ValueError):
        return None
    return f"{t:%b} {t.day}, {t.year} at {t:%H:%M} UTC"


def card(path):
    """The history card a node answered with: derivation, stream, and how many checkpoints it holds."""
    d = read_json(path)
    try:
        reply = d["reply"]
        art = json.loads(base64.urlsafe_b64decode(reply["artifact"] + "=" * (-len(reply["artifact"]) % 4)))
        sizes = [p.get("log_size") for p in history_cards.card_checkpoints(reply) if p]
        sizes = [x for x in sizes if isinstance(x, int) and not isinstance(x, bool)]
        return {"derivation": art["derivation"], "stream": art["evidence_stream"], "checkpoints": len(art["history"]),
                "started": history_cards.card_started(reply), "log_size": max(sizes) if sizes else None,
                "has_history": history_cards.card_has_history(reply),
                "witnesses": history_cards.card_witnesses(reply)}
    except (TypeError, KeyError, ValueError):
        return None


def card_text(c, receipt=True):
    """What the card says, in plain words. The caller says it is the seller's own statement: this run recounts none of it, and
    the card carries no count of deals (only its checkpoints and the log size they cover)."""
    n = c["checkpoints"]
    size = c["log_size"]
    above = "This purchase is shown by the receipt above, not by the card. " if receipt else ""
    try:
        since = datetime.date.fromisoformat(c["started"]).strftime("%b %-d, %Y")
    except (TypeError, ValueError):
        since = c["started"] or "an unknown date"
    witnessed = ("Witness receipts (an outside party's signed note that it saw a summary) from " + ", ".join(c["witnesses"])
                 + ", as the seller sent them; this run did not check them"
                 if c["witnesses"] else "It carries no witness receipt (an outside party's signed note that it saw a summary), "
                                        "so this run has nothing from outside the seller confirming these summaries")
    return (f"since {since} the seller has signed {n} summar{'y' if n == 1 else 'ies'} of its own record book; the latest "
            f"covers {size if size is not None else 'an unknown number of'} {'entry' if size == 1 else 'entries'} (an entry "
            f"is one thing the seller wrote down, not one sale). The card does not say how many sales the seller has made, or "
            f"whether this purchase is one of the entries it covers. {above}{witnessed}")


REPORT = "https://github.com/evidence-network/loop/issues"

CARD_LABEL = "The seller's history card (the seller's own statement)"

# What each step checks, in plain words, for the step list a person reads (loop#549; wording approved by Sherlock2,
# buzz://message?channel=054513b2-0a66-4c1e-885e-2af75c56233c&id=6e8f3444a1d1597a16dbb314ba1354dc9c996916da6fd49e1a1e6ca9bfc187f7).
# A passed step says "checked: <check>", a failed one "failed: <the same check>"; the four steps the Goose run gives no input
# say what that leaves unchecked.
CHECKS = {
    "01": "a record the buyer's node signed checks out in a separate checker",
    "02": "the record sits in the node's log, under a signed summary that checks out",
    "03": "each node's published statement of what it discloses was fetched back and checks out",
    "04": "the buyer recorded its decision to deal before the deal, and the deal kept to it",
    "05": "both sides signed their half of the same deal and each holds the other's",
    "06": "the simulated payment is final, and both sides' payment records name it",
    "07": "each node asked the other for records; each request was recorded before it was sent and answered, refused or "
          "marked unanswered in time",
    "12": "each node joined, and a stranger's request for its history card was answered with a card that checks out",
}
UNCHECKED = {
    "08": "not checked yet: nobody outside this run has re-checked its results from its records alone (not built for Goose yet)",
    "09": "not checked: a Goose node cannot raise a dispute over a deal yet, so none was tried",
    "10": "not checked: no rules were applied to this run's records (not built for Goose yet)",
    "11": "not checked: the public report page is not built from Goose runs yet",
}
# The parts of the run a person asks about, and the steps that must have passed for each to count as checked.
PARTS = (("Purchase", ("05", "06")), ("Seller's history card", ("07", "12")))


# Why a refusal in step 07 is the expected answer (loop#609): printed only when step 07 passed.
STRANGERS = ("Step 07: each side asks the other for a record through a public mailbox. A public mailbox cannot tell who is "
             "asking, so everyone is treated as a stranger, even the other side of this deal. The request was for the asker's own "
             "joining record, not for this purchase. A signed refusal is the expected answer and does not change the receipt.")


def receipt_rows(receipt):
    """The receipt as (label, value): what a person reads first, then the references behind it (loop#608)."""
    rows = [("Bought", bought(receipt["item"])), ("Amount paid", receipt["amount"] + " (simulated)")]
    if receipt.get("when"):
        rows.append(("Bought on", receipt["when"]))
    rows += [("Paid by", f"the buyer, {NODE}"), ("Buyer's key (its exact identifier)", receipt["buyer"]),
             ("Paid to", f"the seller, {NODE}"), ("Seller's key (its exact identifier)", receipt["seller"]),
             ("Payment", "simulated payment, no money moved")]
    technical = [("Payment reference (the payment system's number for this payment)", receipt["settlement_id"]),
                 ("Purchase reference (the number both sides file this purchase under)", receipt["deal_id"])]
    return rows, technical


def details(body):
    return f"<details><summary>Technical details</summary>{body}</details>"


def step_line(nn, name, res, out, not_run=None):
    """One step in plain words; a failed step names its log (the step's own output, else its finding). `not_run` says why
    a step that needed the run never ran, whatever result loop.sh recorded for it."""
    d = Path(out) / f"{nn}-{name}"
    if not_run:
        # loop.sh keeps the stopped run's log beside the finding of each step that needed it.
        log = d / "goose-rehearsal.log"
        what = f"not run, because {not_run}" + (f" \u2014 see {log}" if log.is_file() else "")
    elif res == "PASS":
        what = f"checked: {CHECKS[nn]}" if nn in CHECKS else "checked"
    elif res in ("FAIL", "MALFORMED"):
        log = d / "loop-step.log" if (d / "loop-step.log").is_file() else d / "finding.json"
        what = (f"failed: could not confirm that {CHECKS[nn]}" if nn in CHECKS else "failed: its check did not pass") \
            + f" \u2014 see {log}"
    elif res == "NOT_CHECKED" and nn in UNCHECKED:
        what = UNCHECKED[nn]
    else:
        what = f"not checked in this run (the reason is in {Path(out) / f'{nn}-{name}' / 'finding.json'})"
    return f"{nn} {name}: {what}"


def checked_lines(results):
    """One verdict per part a person asks about (the purchase, the seller's card), from the steps that passed in this run:
    "Purchase (steps 05 and 06): checked." or "...: not checked, step 05 did not pass." """
    have = {nn: res for nn, _, res in results}
    lines = []
    for part, steps in PARTS:
        missing = [nn for nn in steps if have.get(nn) != "PASS"]
        head = f"{part} (steps {steps[0]} and {steps[1]}): "
        if not missing:
            lines.append(head + "checked.")
        else:
            lines.append(head + f"not checked, step{'s' if len(missing) > 1 else ''} {' and '.join(missing)} did not pass.")
    return lines


def why_not_run(state, install_failed, receipt):
    """Why the steps that need the run did not run, or None when the run reached its end."""
    if install_failed:
        return "the install failed, so the purchase never started"
    if state == "no_tools":
        return "the Goose tools are not installed, so the purchase never started"
    if state == "failed":
        return "the run stopped after the purchase" if receipt else "the purchase did not complete"
    return None


def in_order(results):
    return sorted(results, key=lambda r: r[0])


def table(rows):
    return "<table>" + "".join(f"<tr><th>{html.escape(k)}</th><td>{v}</td></tr>" for k, v in rows) + "</table>"


# The rehearsal's two nodes have no name in any record they write; the run only gives them roles, so the receipt names each
# by its role and gives its full key as the exact identifier (loop#548).
NODE = "a Goose node this simulated run started"


def bought(item):
    """The offer's item, in plain words when it is inference by the token."""
    kind, _, amount = item.partition(": ")
    if kind == "inference" and amount.endswith("tokens"):
        return f"{amount} of AI-written text (a token is part of a word)"
    return item


def page(headline, closing, receipt, cards, lines, passed_07=False):
    e = html.escape
    parts = [f"<h1>{e(headline)}</h1>", f"<p class=end>{e(closing)}</p>"]
    if receipt:
        rows, technical = receipt_rows(receipt)
        code = lambda k, v: f"<code>{e(v)}</code>" if "key" in k or "reference" in k else e(v)  # noqa: E731
        parts += ["<h2>Receipt</h2>", table([(k, code(k, v)) for k, v in rows]),
                  details(table([(k, code(k, v)) for k, v in technical]))]
    if cards.get("seller"):
        c = cards["seller"]
        parts += ["<h2>The seller's history card</h2>",
                  "<p>What the buyer's counterparty answered when asked for its history card.</p>",
                  table([("Seller's key (its exact identifier)", f"<code>{e(receipt['seller'])}</code>" if receipt else "?"),
                         ("What it says (the seller's own statement)", e(card_text(c, receipt)))]),
                  details(table([("Card format", e(c["derivation"])),
                                 ("Record book the card summarizes", f"<code>{e(c['stream'])}</code>")]))]
    steps, checked = lines
    if steps:
        parts += ["<h2>Steps</h2>", "".join(f"<p>{e(x)}</p>" for x in checked),
                  "<ul>" + "".join(f"<li>{e(x)}</li>" for x in steps) + "</ul>"]
        if passed_07:
            parts.append(f"<p>{e(STRANGERS)}</p>")
    css = ("body{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem}"
           "th{text-align:left;padding-right:1rem;vertical-align:top}code{word-break:break-all}.end{font-weight:600}")
    return ("<!doctype html><meta charset=utf-8><meta name=viewport content=\"width=device-width,initial-scale=1\">"
            f"<title>Goose loop run</title><style>{css}</style>" + "".join(parts))


def last_line(log):
    try:
        lines = [x.strip() for x in Path(log).read_text().splitlines() if x.strip()]
        return lines[-1] if lines else ""
    except (OSError, TypeError):
        return ""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--state", choices=("ran", "no_tools", "failed"), required=True)
    ap.add_argument("--work", type=Path)
    ap.add_argument("--log", type=Path)
    ap.add_argument("--results", type=Path)
    ap.add_argument("--driven", default="")
    ap.add_argument("--no-install", action="store_true")
    ap.add_argument("--installed", action="store_true", help="the install ran and succeeded")
    ap.add_argument("--install-failed", action="store_true", help="the tools could not be installed, so nothing started")
    ap.add_argument("--checks-failed", action="store_true", help="loop.sh's own check of the findings did not pass")
    a = ap.parse_args(argv)
    results = []
    if a.results and a.results.is_file():
        results = [tuple(x.split(None, 2)) for x in a.results.read_text().splitlines() if len(x.split()) == 3]
    receipt = purchase(a.work) if a.work else None
    cards = {"seller": card(a.work / "run" / "seller-history-card.json") if a.work else None}
    driven = a.driven.split()
    have = {nn: (name, res) for nn, name, res in results}
    red = [(nn, have.get(nn, ("", "MISSING"))[0], have.get(nn, ("", "MISSING"))[1]) for nn in driven
           if have.get(nn, ("", "MISSING"))[1] != "PASS"]
    out = []
    if a.state == "no_tools":
        tools = os.environ.get("LOOP_TOOLS") or "~/.cache/evidence-network-loop"
        if a.installed:
            closing = (f"NOTHING RAN: the install finished but the Goose tools are still missing from {tools}, so no purchase "
                       "was made. Next: run scripts/goose_tools.sh --check to see that nothing is missing (it exits 1 when "
                       "something is), and check that LOOP_TOOLS is the same folder for the install and this command.")
        else:
            why = "the Goose tools are not installed on this machine" + (" and --no-install was given" if a.no_install else "")
            closing = (f"NOTHING RAN: {why}, so no purchase was made. Next: run scripts/goose_tools.sh, then this "
                       "command again.")
        headline, code = "Nothing ran: no purchase was made", 4
    elif a.install_failed:
        detail = last_line(a.log)
        closing = ("FAILED: the Goose tools could not be installed, so the purchase never started and no purchase was made"
                   + (f" ({detail})" if detail else "") + f". Next: read {a.log or 'the install log'}; if it names something "
                   "missing on your computer, install that and run this command again. If not, it is a problem in the demo: "
                   f"report it at {REPORT} and attach that log (remove any keys or passwords from it first).")
        headline, code = "Failed: the Goose tools could not be installed", 3
    elif a.state == "failed" and not receipt:
        detail = last_line(a.log)
        closing = ("FAILED: the simulated purchase did not complete, so no purchase was made"
                   + (f" ({detail})" if detail else "") + f". Next: read {a.log or 'the rehearsal log'}, fix what it names, "
                   "then run this command again.")
        headline, code = "Failed: no purchase was made", 3
    elif a.state == "failed":
        why = last_line(a.log)
        closing = ("FAILED: the purchase happened (receipt above), but the run stopped after it"
                   + (f": {why}" if why else " (its log says nothing more)")
                   + f". Next: read {a.log or 'the rehearsal log'}, then run this command again.")
        headline, code = "Failed after the purchase", 3
    elif not receipt:
        closing = ("FAILED: the run finished but left no receipt, so no purchase is shown. Next: read the step "
                   "findings in the run's index.md.")
        headline, code = "Failed: no receipt", 3
    elif a.checks_failed:
        closing = ("FAILED: the purchase happened (receipt above), but loop.sh's own check of the run's findings did not "
                   "pass (its messages are above). Next: fix what they name, then run this command again.")
        headline, code = "The purchase happened, but the run's findings did not check", 3
    elif not cards["seller"]:
        closing = ("FAILED: the purchase happened (receipt above), but the seller's history card could not be read from "
                   f"{a.work / 'run' / 'seller-history-card.json'}. Next: read the run's log, then run this command again.")
        headline, code = "The purchase happened, but the seller's history card is missing", 3
    elif red:
        names = ", ".join(f"{nn} {name} {res}" for nn, name, res in red)
        closing = (f"FAILED: the purchase happened (receipt above), but a check did not pass: {names}. Next: open the "
                   "steps' findings in the run's index.md; a step marked NOT_CHECKED names the tool it needs "
                   "(scripts/goose_tools.sh installs them).")
        headline, code = "The purchase happened, but a check did not pass", 3
    else:
        if not driven:
            what = "no check was selected (--steps)"
        elif len(results) == 12:
            what = (f"{len(driven)} of the 12 steps passed; the other {12 - len(driven)} are not wired for Goose yet")
        else:
            what = f"all {len(driven)} selected steps passed"
        closing = f"DONE: a simulated purchase happened and {what}."
        headline, code = "The purchase happened", 0
    stopped = why_not_run(a.state, a.install_failed, receipt)
    steps = [step_line(nn, name, res, a.out, stopped if nn in driven else None) for nn, name, res in in_order(results)]
    checked = checked_lines(results) if results else []
    a.out.mkdir(parents=True, exist_ok=True)
    passed_07 = have.get("07", ("", ""))[1] == "PASS" and stopped is None
    (a.out / "status.html").write_text(page(headline, closing, receipt, cards, (steps, checked), passed_07))
    if results:  # loop.sh prints no raw step list for the Goose rehearsal; this is the one a person reads (loop#549)
        out += steps + [""] + checked
        if passed_07:
            out += [STRANGERS]
    if receipt:
        out += ["", f"Purchase: yes (simulated payment, no money moved). Bought: {bought(receipt['item'])} for "
                    f"{receipt['amount']} (simulated). The buyer (key starting {receipt['buyer'][:12]}) paid the seller (key "
                    f"starting {receipt['seller'][:12]}); both are Goose nodes this simulated run started."]
        rows, technical = receipt_rows(receipt)
        out += ["", "Receipt"] + [f"  {k}: {v}" for k, v in rows]
        out += ["  Technical details"] + [f"    {k}: {v}" for k, v in technical]
        c = cards["seller"]
        if c:
            out += ["", f"{CARD_LABEL}: {card_text(c)}."]
    else:
        out += ["", "Purchase: no."]
    status = a.out / "status.html"
    out += [("Status page (receipt and the seller's history card)" if receipt else "Status page")
            + f", a file on the computer that ran this demo: {status}",
            "Open it in a web browser. If that computer has no web browser (a server or a container), copy the file to yours first. "
            "From a Docker container, with CONTAINER replaced by its name (docker ps lists it): "
            f"docker cp {shlex.quote(f'CONTAINER:{status}')} .", closing]
    print("\n".join(out))
    return code


if __name__ == "__main__":
    sys.exit(main())
