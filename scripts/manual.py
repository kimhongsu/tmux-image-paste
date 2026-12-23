"""Turn docs/manual.md into the offline page shipped with the app."""

import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{ color-scheme: light dark; --bg: #fff; --fg: #1c1f23; --muted: #5d6570; --line: #e1e4e8;
  --soft: #f5f6f8; --accent: #1f6f4a; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #16181b; --fg: #e6e8eb; --muted: #a0a8b2;
  --line: #30343a; --soft: #1f2226; --accent: #6fcf9f; }} }}
* {{ box-sizing: border-box; }}
html {{ scroll-padding-top: 24px; }}
body {{ margin: 0; background: var(--bg); color: var(--fg); line-height: 1.7; word-break: keep-all;
  overflow-wrap: anywhere; font: 16px/1.7 Pretendard, "Malgun Gothic", "Apple SD Gothic Neo", sans-serif; }}
.page {{ max-width: 1120px; margin: 0 auto; padding: 48px 32px 96px; display: grid;
  grid-template-columns: 220px minmax(0, 1fr); gap: 56px; }}
nav {{ position: sticky; top: 32px; align-self: start; max-height: calc(100vh - 64px);
  overflow-y: auto; font-size: 14px; }}
nav ul {{ list-style: none; margin: 0; padding: 0; }}
nav ul ul {{ display: none; }}
nav a {{ display: block; padding: 5px 0; color: var(--muted); text-decoration: none; }}
nav a:hover {{ color: var(--fg); }}
h1 {{ margin: 0 0 16px; font-size: 32px; line-height: 1.3; }}
h2 {{ margin: 56px 0 12px; padding-top: 24px; border-top: 1px solid var(--line); font-size: 23px; }}
h3 {{ margin: 32px 0 8px; font-size: 18px; }}
a {{ color: var(--accent); }}
li {{ margin: 4px 0; }}
img {{ display: block; max-width: 100%; margin: 20px 0; border: 1px solid var(--line); border-radius: 8px; }}
table {{ width: 100%; margin: 16px 0; border-collapse: collapse; font-size: 15px; }}
th, td {{ padding: 10px 12px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }}
th {{ color: var(--muted); font-size: 14px; }}
td:first-child {{ min-width: 150px; }}
code {{ padding: 2px 5px; border-radius: 4px; background: var(--soft); font: 0.9em Consolas, monospace; }}
pre {{ padding: 14px 16px; border-radius: 8px; background: var(--soft); white-space: pre-wrap; }}
pre code {{ padding: 0; background: none; }}
blockquote {{ margin: 20px 0; padding: 4px 18px; border-radius: 8px; background: var(--soft); }}
@media (max-width: 860px) {{ .page {{ grid-template-columns: minmax(0, 1fr); gap: 24px; padding: 24px 20px 64px; }}
  nav {{ position: static; max-height: none; }} }}
@media print {{ nav {{ display: none; }} .page {{ display: block; }} }}
</style>
</head>
<body>
<div class="page">
<nav aria-label="목차">{toc}</nav>
<main>
{body}
</main>
</div>
</body>
</html>
"""


def indent_code(match):
    return re.sub(r"^", "    ", match[1], flags=re.MULTILINE).rstrip(" ")


def build(output):
    from markdown import Markdown
    from markdown.extensions.toc import slugify_unicode

    source = ROOT / "docs/manual.md"
    text = source.read_text(encoding="utf-8")
    # Python-Markdown reads fences only at the left margin, not inside list items.
    text = re.sub(r"^ {4}```\w*\n(.*?)^ {4}```$", indent_code, text, flags=re.M | re.S)
    title = re.search(r"^# (.+)$", text, re.MULTILINE)[1]
    converter = Markdown(
        extensions=["tables", "fenced_code", "toc", "sane_lists"],
        extension_configs={"toc": {"toc_depth": "2-3", "slugify": slugify_unicode}},
    )
    body = converter.convert(text)
    output.mkdir(parents=True, exist_ok=True)
    (output / "index.html").write_text(
        PAGE.format(title=title, toc=converter.toc, body=body), encoding="utf-8"
    )
    # A missing picture stops the build instead of shipping a broken page.
    for name in sorted(set(re.findall(r'src="([^"]+)"', body))):
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source.parent / name, target)
    ids = set(re.findall(r'id="([^"]+)"', body))
    broken = [link for link in re.findall(r'href="#([^"]+)"', body) if link not in ids]
    if "```" in body:
        broken.append("```")
    if broken:
        raise SystemExit(f"설명서를 변환하지 못했습니다: {', '.join(broken)}")
