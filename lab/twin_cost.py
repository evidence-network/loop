#!/usr/bin/env python3
"""What today's twin pair cost the asking node's wallet (loop#767), as one sentence, or nothing when it cannot be told.

  twin_cost.py NODE POLICY_BEFORE POLICY_AFTER BALANCE

The last three are the pay-lightning plugin's own `policy` and `balance` replies, read before and after the pair. The
sentence is published with the findings, so a wallet that lasts longer than FAR days is not counted out: the exact
number would give its balance away."""
import json
import sys


FAR = 30


def line(node, before, after, balance):
    try:
        spent = json.loads(after)["spent_today_msat"] - json.loads(before)["spent_today_msat"]
        left = json.loads(balance)["spendable_msat"]
        if spent < 0:  # the UTC day rolled over between the two reads
            return None
        if not spent:
            return f"the pair cost {node}'s wallet nothing"
        days = left // spent
        lasts = f"more than {FAR}" if days > FAR else str(days)
        return f"the pair cost {node}'s wallet {spent} msat; at one pair a day its wallet covers {lasts} days of them"
    except (ValueError, KeyError, TypeError):
        return None


if __name__ == "__main__":
    said = line(*sys.argv[1:5])
    if said:
        print(said)
