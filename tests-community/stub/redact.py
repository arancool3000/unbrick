"""Stand-in for ScanAndFix/redact.py (built on another branch) so these tests run on their own.
Replaces the lab user name and computer name the way redact.py does: with numbered placeholders."""
import re


def redact(text, extra_terms=None, system=True):
    text = re.sub(r"\balice\b", "[user-1]", text, flags=re.I)
    text = re.sub(r"\blab-laptop\b", "[computer-1]", text, flags=re.I)
    return text
