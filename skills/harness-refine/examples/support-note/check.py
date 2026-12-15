"""Checker for the support-note example suite.
Usage: check.py <output_file> <task_id>
Prints JSON {"score": 0..1, "notes": [...]} as its last line.
Each rule is worth one point; score = points earned / rules.
Start every note with a stable rule name, then details after a ":" or "(".
"""
import json, re, sys
from pathlib import Path

# word or phrase -> what to say instead
BANNED = {
    r"\butili[sz](e|es|ed|ing)\b": "say 'use', not 'utilize'",
    r"\bleverag(e|es|ed|ing)\b": "say 'use', not 'leverage'",
    r"\brobust\b|\bbest-in-class\b|\bgame-?chang(er|ing)\b|\bseamless(ly)?\b": "empty hype words",
    r"\bsynergy\b|\bparadigm\b|\brevolution(ary)?\b": "empty hype words",
}
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
NOT_X_ITS_Y = re.compile(r"\b(it'?s|this is|that'?s|it is)\s+not\b[^.!?]{0,80}?[,;:]\s*(it'?s|this is|that'?s|it is)\b", re.I)


def main():
    text = Path(sys.argv[1]).read_text(encoding="utf-8").strip()
    tid = sys.argv[2]
    suite = json.loads((Path(__file__).parent / "suite.json").read_text(encoding="utf-8"))
    task = next(t for t in suite["tasks"] if t["id"] == tid)
    notes, rules = [], 0

    def rule(ok, note):
        nonlocal rules
        rules += 1
        if not ok:
            notes.append(note)

    low = text.lower()
    hits = [msg for pat, msg in BANNED.items() if re.search(pat, low)]
    rule(not hits, "banned words: " + "; ".join(hits))
    rule("\u2014" not in text and "\u2013" not in text and " - " not in text, "no em/en dashes")
    rule(not EMOJI.search(text), "no emojis")
    rule(not NOT_X_ITS_Y.search(text), "no \"it's not X, it's Y\" line")
    words = len(re.findall(r"[A-Za-z0-9']+", text))
    rule(words >= 50, f"too short ({words} words, need 50+)")
    rule(len(re.findall(r"#\w+", text)) <= 3, "max 3 hashtags")
    body = re.sub(r"#\w+", "", text).strip()
    sents = [s for s in re.split(r"(?<=[.!?])\s+", body) if s]
    rule(bool(sents) and all(s[0].isupper() or s[0].isdigit() or s[0] in "\"'(" for s in sents)
         and body[-1:] in ".!?", "proper grammar: capitalized sentences ending in . ! or ?")
    lines = [l for l in text.splitlines() if l.strip()]
    short = sum(1 for l in lines if len(l.split()) < 8 and not l.strip().startswith("#"))
    rule(short <= 2, "no chopped lines (too many one-line sentences)")
    for group in task.get("must", []):
        rule(any(g.lower() in low for g in group), f"should use one of: {group}")
    print(json.dumps({"score": round((rules - len(notes)) / rules, 4), "notes": notes}))


if __name__ == "__main__":
    main()
