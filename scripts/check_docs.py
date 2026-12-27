"""Check release badges, installation snippets and Markdown links offline."""

import argparse
import re
import tomllib
from pathlib import Path
from urllib.parse import unquote, urlsplit


def badge(label, value):
    """Render short ASCII labels with system fonts."""
    left, right = (14 + 7 * len(text) for text in (label, value))
    width = left + right
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20"
     role="img" aria-label="{label} {value}">
  <title>{label} {value}</title>
  <clipPath id="round"><rect width="{width}" height="20" rx="3"/></clipPath>
  <g clip-path="url(#round)">
    <rect width="{left}" height="20" fill="#49545f"/>
    <rect x="{left}" width="{right}" height="20" fill="#176c9a"/>
  </g>
  <g fill="white" font-family="Verdana,DejaVu Sans,sans-serif" font-size="11" text-anchor="middle">
    <text x="{left / 2:g}" y="14">{label}</text>
    <text x="{left + right / 2:g}" y="14">{value}</text>
  </g>
</svg>
"""


def check_badges(root, write):
    # The example follows the last verified PyPI release, even on a development branch.
    workflow = (root / "examples/github-actions.yml").read_text(encoding="utf-8")
    pins = re.findall(
        r"^\s*-\s+run:\s+(?:python -m )?pip install resolvelab==([0-9]+\.[0-9]+\.[0-9]+)\s*$",
        workflow,
        re.M,
    )
    if len(pins) != 1:
        raise SystemExit("Expected one stable ResolveLab pin in the consumer workflow")
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    minimum = re.fullmatch(r">=([0-9]+\.[0-9]+)", project["requires-python"])
    if not minimum:
        raise SystemExit("Update the Python badge for the new requires-python constraint")
    for label, value in (("PyPI", "v" + pins[0]), ("Python", minimum[1] + "+")):
        path = root / "docs/assets" / (label.lower() + ".svg")
        expected = badge(label, value)
        if write:
            path.write_text(expected, encoding="utf-8", newline="\n")
        if not path.is_file() or path.read_text(encoding="utf-8") != expected:
            raise SystemExit(f"Stale {label} badge. Run python scripts/check_docs.py --write-badges")


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--write-badges", action="store_true", help="Refresh the local release badges")
root = Path(__file__).resolve().parents[1]
check_badges(root, parser.parse_args().write_badges)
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
print("Checked release badges, installation snippets and local links")
