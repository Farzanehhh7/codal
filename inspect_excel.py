import re
import sys
from html.parser import HTMLParser


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables, self.cur, self.row, self.cell = [], None, None, None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.cur = []
            self.tables.append(self.cur)
        elif tag == "tr" and self.cur is not None:
            self.row = []
            self.cur.append(self.row)
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


path = sys.argv[1]
text = open(path, encoding="utf-8", errors="ignore").read()
print("FILE:", path, "chars:", len(text))
if len(text) < 3000:
    print(text)
    sys.exit()

print("SHEET NAMES:", re.findall(r"<x:Name>(.*?)</x:Name>", text))
p = Tables()
p.feed(text)
print("TABLES:", len(p.tables))
for i, t in enumerate(p.tables[:8]):
    print(f"\n--- table {i}: {len(t)} rows ---")
    shown = 0
    for r in t:
        cells = [c[:30] for c in r if c]
        if cells:
            print(cells[:6])
            shown += 1
        if shown == 5:
            break
