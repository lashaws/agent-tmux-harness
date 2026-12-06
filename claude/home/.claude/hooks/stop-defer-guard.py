#!/usr/bin/env python3
"""stop-defer-guard.py — Stop hook, both accounts.

Lashaw kept asking "can we not start any of that now without waiting?" after replies like
"Phone-width fixes: implementer starts after lw-vtlu.10 merges". Asked, the agent found no real
dependency and started the work at once (life-wiki, 2026-12-05). This blocks such a reply once:
each line that puts work off until something else finishes must either name what the work
needs from it ("needs the deploy", "blocked by: …", "uses its output") or the work starts now.
The second stop passes (stop_hook_active), as with stop-handback-guard.py.
Skipped lines: the `Next:` line (a summary), hand-overs, code and quotes.
"""
import json, re, sys

FOCUS = 'Lashaw uses focus mode and sees only your final message, so the reply you end with next must be your complete answer: restate everything from the blocked reply (findings, answers, links, hand-overs), not just a note about this check.'

# A line that defers work until something else happens.
DEFER = [
    r"\b(?:starts?|begins?|kicks? off|launch(?:es)?|spawns?|runs?|goes|go)\b[^.\n]{0,40}\b(?:after|once|when|as soon as)\b",
    r"\b(?:once|after|when|as soon as)\b[^.\n]{0,80}\b(?:merges?|merged|lands?|landed|finish(?:es|ed)?|completes?|completed|pass(?:es|ed)?|reports?|is done|are done|deploys?|deployed|ships?|shipped|returns?|clears?)\b[^.\n]{0,40}\b(?:i'll|i will|we'll|we will|then|it'll|it will)\b",
    r"\b(?:queued|held|holding|parked|waits?|waiting)\s+(?:behind|until|for|on)\b",
    r"\b(?:after|until)\b[^.\n]{0,60}\b(?:merges?|lands?|finishes|deploys?|ships?)\b[^.\n]{0,20}$",
]
# Words that say what the deferred work actually needs; a line with one is a stated blocker.
REASON = re.compile(
    r"\b(?:needs?|requires?|depends? on|blocked by|uses?|builds? on|runs? on|has to run on|"
    r"reads?|consumes?|because|since|so that|otherwise|would (?:clash|conflict|break)|"
    r"conflicts?|same files?|its output|the output|lock|can't|cannot|nothing else)\b", re.I)

def body(msg):
    msg = re.sub(r"```.*?```", " ", msg, flags=re.S)          # code blocks
    msg = re.sub(r"`[^`\n]*`", " ", msg)                       # inline code
    msg = re.sub(r"[\"“][^\"”\n]{0,200}[\"”]", " ", msg)       # quoted phrases
    msg = msg.split("**Still waiting on you**")[0]             # hand-over repeat
    keep = []
    for line in msg.splitlines():
        if re.match(r"\s*(?:\*\*)?Next:", line):               # the summary line
            continue
        keep.append(line)
    return keep

def main():
    try:
        data = json.load(sys.stdin)
    except ValueError as e:
        print(f"stop-defer-guard: bad hook input: {e}", file=sys.stderr)
        sys.exit(1)
    if data.get("stop_hook_active"):
        return                                                  # second stop: let it end
    msg = data.get("last_assistant_message") or ""
    if not msg:
        return                                                  # nothing to check
    hits = []
    for line in body(msg):
        for sentence in re.split(r"(?<=[.;])\s+", line):
            if any(re.search(p, sentence, re.I) for p in DEFER) and not REASON.search(sentence):
                hits.append(sentence.strip(" -*")[:110])
                break
    if hits:
        listed = "; ".join(f"\"{h}\"" for h in hits[:3])
        print(json.dumps({"decision": "block", "reason":
            f"Your reply puts work off without saying what it needs: {listed}. Lashaw's rule: start "
            "now everything that isn't truly blocked. For each item, check whether it really needs "
            "the other thing's output, files or state. If it doesn't, start it now (in parallel, in "
            "this turn). If it does, name the blocker in that line (\"blocked by: the deploy, which "
            "the live check reads\"). Then end again; this check runs once per stop. " + FOCUS}))

main()
