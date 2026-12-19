"""Check installation snippets and local Markdown links without network access."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

root = Path(__file__).resolve().parents[1]
guides = [root / name for name in ("README.md", "README.zh-CN.md", "docs/quickstart.md", "docs/pypi.md")]
for page in guides:
    if "pip install resolvelab" not in page.read_text(encoding="utf-8"):
        raise SystemExit(f"Missing installation command in {page.name}")
for page in [*root.glob("*.md"), *(root / "docs").rglob("*.md")]:
    body = page.read_text(encoding="utf-8")
    for href in re.findall(r"\]\(([^)\s]+)\)", body):
        target = urlsplit(href)
        if target.scheme or target.netloc or not target.path:
            continue
        path = (page.parent / unquote(target.path)).resolve()
        if not path.is_relative_to(root) or not path.exists():
            raise SystemExit(f"Broken link in {page.name}: {href}")
print("Checked installation snippets and local links")
