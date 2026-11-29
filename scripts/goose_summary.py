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


def short(key):
    return f"{key[:12]}…" if isinstance(key, str) and len(key) > 12 else str(key)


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
    return r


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


def card_text(c):
    """What the card says, in plain words. The caller says it is the seller's own statement: this run recounts none of it, and
    the card carries no count of deals (only its checkpoints and the log size they cover)."""
    n = c["checkpoints"]
    size = c["log_size"]
    try:
        since = datetime.date.fromisoformat(c["started"]).strftime("%b %-d, %Y")
    except (TypeError, ValueError):
        since = c["started"] or "an unknown date"
    return (f"{n} checkpoint{'' if n == 1 else 's'} (signed summaries of its log) since {since}, "
            f"the latest covering {size if size is not None else 'an unknown number of'} log {'entry' if size == 1 else 'entries'}, "
            + ("witnessed by " + ", ".join(c["witnesses"]) if c["witnesses"] else "no witness receipts"))


CARD_LABEL = "The seller's history card (the seller's own statement)"


def table(rows):
    return "<table>" + "".join(f"<tr><th>{html.escape(k)}</th><td>{v}</td></tr>" for k, v in rows) + "</table>"


def page(headline, closing, receipt, cards, results):
    e = html.escape
    parts = [f"<h1>{e(headline)}</h1>", f"<p class=end>{e(closing)}</p>"]
    if receipt:
        parts += ["<h2>Receipt</h2>", table([
            ("Bought", e(receipt["item"])), ("Amount paid", e(receipt["amount"])),
            ("Paid by the buyer (key)", f"<code>{e(receipt['buyer'])}</code>"),
            ("Paid to the seller (key)", f"<code>{e(receipt['seller'])}</code>"),
            ("Payment", "simulated payment, no money moved"),
            ("Settlement", f"<code>{e(receipt['settlement_id'])}</code>"), ("Deal", f"<code>{e(receipt['deal_id'])}</code>")])]
    if cards.get("seller"):
        c = cards["seller"]
        parts += ["<h2>The seller's history card</h2>",
                  "<p>What the buyer's counterparty answered when asked for its history card.</p>",
                  table([("Seller (key)", f"<code>{e(receipt['seller'])}</code>" if receipt else "?"),
                         ("What it says (the seller's own statement)", e(card_text(c))), ("Card", e(c["derivation"])),
                         ("Evidence stream", f"<code>{e(c['stream'])}</code>")])]
    if results:
        parts += ["<h2>Steps</h2>", "<table>" + "".join(
            f"<tr><th>{e(nn)} {e(name)}</th><td>{e(res)}</td></tr>" for nn, name, res in results) + "</table>"]
    css = ("body{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem}"
           "th{text-align:left;padding-right:1rem;vertical-align:top}code{word-break:break-all}.end{font-weight:600}")
    return f"<!doctype html><meta charset=utf-8><title>Goose loop run</title><style>{css}</style>" + "".join(parts)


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
                   + (f" ({detail})" if detail else "") + f". Next: read {a.log or 'the install log'}, fix what it names, "
                   "then run this command again.")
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
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "status.html").write_text(page(headline, closing, receipt, cards, results))
    if receipt:
        out += ["", f"Purchase: yes (simulated payment, no money moved). Bought {receipt['item']} for {receipt['amount']}, "
                    f"paid by the buyer (key {short(receipt['buyer'])}) to the seller (key {short(receipt['seller'])})."]
        c = cards["seller"]
        if c:
            out += [f"{CARD_LABEL}: {card_text(c)}."]
    else:
        out += ["", "Purchase: no."]
    out += [("Open the status page in a browser (receipt and the seller's history card): " if receipt
             else "Status page: ") + str(a.out / "status.html"), closing]
    print("\n".join(out))
    return code


if __name__ == "__main__":
    sys.exit(main())
