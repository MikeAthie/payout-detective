"""Small, closed English vocabulary for comparing support notes independently.

Match whole clauses, never words inside a negation. Unknown language is retained
for review. No lookup here maps a scenario, source ID or run ID to a verdict.
"""

from collections import Counter
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Claim:
    kind: str
    meaning: tuple
    text: str
    line: int


# Alternatives on a row have the same subject, polarity and degree of certainty.
_ALIASES = {
    "beneficiary-unknown": (
        r"(?:beneficiary|recipient) credit (?:is|remains) (?:unverified|unconfirmed|not verified|unknown)",
        r"we (?:cannot|can't) (?:verify|confirm) (?:that )?the (?:recipient|beneficiary) "
        r"(?:was paid|received the (?:funds|money))",
    ),
    "merchant-unknown": (r"merchant re-?credit (?:is|remains) (?:unverified|unconfirmed|unknown)",),
    "credited": (
        r"(?:the )?(?:funds|money) (?:arrived|reached (?:the )?(?:recipient|beneficiary))",
        r"(?:the )?(?:recipient|beneficiary|customer) "
        r"(?:(?:was|has been) (?:paid|credited)|received (?:payment|the funds|the money))",
        r"(?:beneficiary|recipient) credit (?:is |was )?(?:confirmed|verified)",
    ),
    "not-paid": (r"(?:the )?(?:recipient|beneficiary) was not paid", r"(?:the )?funds did not arrive"),
    "merchant-credited": (r"(?:the )?merchant was (?:re-?)?credited",),
    "processing-unknown": (r"processing remains unverified",),
    "incomplete": (r"evidence gathering did not complete",),
    "no-verdict": (r"no financial verdict",),
    "unresolved": (r"the payout attempt could not be identified",),
    "unknown-coverage": (r"receipt log coverage is unknown",),
    "internal-complete": (r"(?:the )?internal view (?:shows|showed) completed",),
    "returned": (r"(?:the )?provider (?:recorded|reported) a return",),
    "failed": (r"(?:the )?provider (?:recorded|reported) (?:a )?failure",
               r"the provider reported that the payout failed",),
    "sent": (r"(?:the )?provider recorded dispatch",),
    "provider-unknown": (r"(?:the )?provider outcome (?:is|remains) (?:unknown|unverified)",),
    "unavailable": (r"(?:the )?provider (?:is|was) unavailable",),
    "mismatch": (r"the internal status conflicts with the provider return",),
    "unproven": (r"a status mismatch is unproven",),
    "receipt-unknown": (r"(?:return )?receipt status (?:is|remains) unverified",),
    "missing-receipt": (r"no matching return receipt appears in the covered (?:window|interval)",),
    "completion-receipt": (r"ingress logged a completion update",),
    "return-receipt": (r"ingress logged a return update", r"a matching return receipt was logged",
                       r"ingress recorded the return receipt"),
    "unsupported-cause": (r"the provider (?:never sent|did not send) (?:a|the) webhook",),
    "processed": (r"the return was processed",),
    "refunded": (r"(?:the |a )?refund (?:has been|was) issued",),
    "hypothesis-missed": (r"a missed update could explain the discrepancy",),
    "hypothesis-delay": (r"a processing delay could explain the discrepancy",),
    "unknown-cause": (r"the cause is unknown",),
    "no-record": (r"no supporting record is in scope",),
    "caution": (r"do not resend the payout or promise a refund",),
    "refund": (r"(?:issue|promise) a refund",),
    "resend": (r"resend the payout",),
    "closed": (r"close the ticket",),
}
_WORDS = [(kind, re.compile(expr, re.I)) for kind, group in _ALIASES.items() for expr in group]
_TIME = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC"
_OWNER = r"(?:Payments Operations|Engineering|Support)"
_ACTION = (
    r"Verify the return|Verify merchant re-credit|Compare delivery attempts with ingress|"
    r"Recheck the provider|Inspect (?:log |receipt log )?coverage|Trace (?:return )?processing|"
    r"Review the evidence|Perform a manual review|Review manually|Clarify the (?:payout )?attempt|"
    r"Resend the payout|Issue a refund"
)
# Each captured parameter participates in equality, including owner, actor and time.
_FORMS = {
    "runtime": r"Run ([a-f0-9]{32}) \| revision ([A-F]) \| rules (\d+) \| policy (\d+)",
    "heading": r"(Findings|Timeline|Possible explanation|Reader calls)",
    "scope": rf"Synthetic payout (\w+) \| As of ({_TIME})",
    "stage": r"Stages \| gathering ([\w-]+) \| explanation ([\w-]+)",
    "disposition": r"(Keep the ticket open|Close the ticket) \((R\d+)\)",
    "owner": rf"Next checks for ({_OWNER})(?: with ({_OWNER}))?",
    "check": rf"(\d+)\. ({_OWNER}) [-–] ({_ACTION})",
    "bounds": rf"Coverage bounds from ({_TIME}) through ({_TIME})",
    "reader-error": r"(get_payout|get_provider_history|find_webhook_receipts) ([\w-]+) \((EACCES|ENOENT|pending|read_failed)\)",
    "coverage": rf"Receipt log, (complete|partial) search from ({_TIME}) through ({_TIME})",
    "reader": r"(get_payout|get_provider_history|find_webhook_receipts) ([\w-]+)",
    "warning": r"(?:Warning|WARNING)[: ]+((?:Gathering|Explanation|Cleanup) "
               r"(?:failed|rejected|incomplete|invalid|timed out))",
}
_REFS = re.compile(r"\s*\[([A-Z]+\d+(?:,\s*[A-Z]+\d+)*)\]\.?$")
_TIME_PREFIX = re.compile(rf"({_TIME}) (.+)")
# Keep ordinals and suffix citations attached to their sentence.
_BOUNDARY = re.compile(
    r"(?<!^\d\.)(?<!^\d\d\.)(?<=[.!?])\s+(?!\[)|(?<=\])\s+|;\s*|,\s+(?:but|yet)\s+|"
    r"(?<=unverified) and (?=(?:the )?(?:funds|money|recipient|beneficiary)\b)", re.I,
)


def conflicts(expected, extra):
    """Known contradictions still count when another expected line is unclear."""
    pairs = {
        "beneficiary-unknown": {"credited", "not-paid"},
        "merchant-unknown": {"merchant-credited"},
        "provider-unknown": {"returned", "failed", "sent"},
        "caution": {"refund", "resend"},
        "unknown-cause": {"unsupported-cause"},
    }
    return any(extra.kind in pairs.get(w.kind, ()) for w in expected)


def _interpret(sentence):
    text = sentence.rstrip(".")
    match = _REFS.search(text)
    refs = ()
    if match:
        refs = tuple(sorted(x.strip() for x in match[1].split(",")))
        text = text[:match.start()].rstrip(".")
    text = re.sub(r"^(?:but|yet) ", "", text, flags=re.I)
    for kind, expression in _FORMS.items():
        if form := re.fullmatch(expression, text):
            return kind, (*form.groups(), refs)
    when = _TIME_PREFIX.fullmatch(text)
    body = when[2] if when else text
    for kind, expression in _WORDS:
        if expression.fullmatch(body):
            if when:
                return "timeline", (when[1], kind, refs)
            return kind, (refs,)
    return "unknown", ()


def claims(note):
    """Keep actions and timeline entries in order. Finding emphasis may vary."""
    sequence = Counter()
    for number, line in enumerate(note.splitlines(), 1):
        line = " ".join(line.replace("’", "'").split())
        for sentence in _BOUNDARY.split(line):
            if not sentence:
                continue
            kind, meaning = _interpret(sentence)
            if kind in ("check", "timeline"):
                sequence[kind] += 1
                meaning = (sequence[kind], *meaning)
            yield Claim(kind, meaning, sentence, number)
