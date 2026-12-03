"""Print text around matches in a saved Codal HTML-Excel file (e.g. to find where the money unit is written).

Usage:  python tools/find_text.py media/excel/1650348.xlsx            (default pattern: واحد|ریال)
        python tools/find_text.py media/excel/1650348.xlsx "pattern"
"""
import re
import sys

path = sys.argv[1]
pattern = sys.argv[2] if len(sys.argv) > 2 else "واحد|ریال"
text = open(path, encoding="utf-8", errors="replace").read()
text = re.sub(r"<style.*?</style>", " ", text, flags=re.S)
plain = re.sub(r"<[^>]+>", "\u00a6", text)          # keep tag boundaries visible as ¦
plain = re.sub(r"\s+", " ", plain)
matches = list(re.finditer(pattern, plain))
print(f"{len(matches)} matches (showing up to 15)")
for m in matches[:15]:
    print("...", plain[max(0, m.start() - 70): m.end() + 70], "...")
