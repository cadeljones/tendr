import re
from pathlib import Path

docs = [
    Path("README.md"),
    Path("AGENTS.md"),
    *Path("docs").rglob("*.md"),
    *Path(".agents/skills").glob("tendr-*/SKILL.md"),
]
broken = []
for doc in docs:
    for target in re.findall(r"\]\(([^)]+)\)", doc.read_text()):
        if "://" in target or target.startswith(("#", "mailto:")):
            continue
        if not (doc.parent / target.split("#", 1)[0]).exists():
            broken.append(f"{doc}: {target}")

if broken:
    raise SystemExit("Broken local Markdown links:\n" + "\n".join(broken))
print(f"Checked local links in {len(docs)} Markdown files.")
