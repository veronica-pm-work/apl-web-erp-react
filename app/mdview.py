"""Простой показ документов docs/*.md в программе (раздел IT «Документация»), без внешних библиотек.

Поддерживается то, что используется в документации: заголовки #..####, абзацы, списки (* - 1.), таблицы |..|,
блоки кода ``` (в т.ч. mermaid — показываются как текст схемы), цитаты >, **жирный**, `код`, ~~зачёркнутый~~.
Весь текст экранируется: HTML из файла не выполняется.
"""
import re
from html import escape

from markupsafe import Markup

_INLINE = [
    (re.compile(r"`([^`]+)`"), r"<code>\1</code>"),
    (re.compile(r"\*\*([^*]+)\*\*"), r"<b>\1</b>"),
    (re.compile(r"~~([^~]+)~~"), r"<s>\1</s>"),
    (re.compile(r"\[([^\]]+)\]\([^)]+\)"), r"\1"),  # ссылки — только текст
]


def _inline(text: str) -> str:
    out = escape(text, quote=False)
    for rx, repl in _INLINE:
        out = rx.sub(repl, out)
    return out


def _cells(line: str) -> list:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", line)]


def render(md: str) -> Markup:
    lines = md.replace("\r\n", "\n").split("\n")
    html, i, para = [], 0, []

    def flush():
        if para:
            html.append("<p>" + _inline(" ".join(para)) + "</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            flush()
            lang = s[3:].strip()
            block = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            label = '<div class="mu">Схема (текстовое описание)</div>' if lang == "mermaid" else ""
            html.append(label + "<pre>" + escape("\n".join(block)) + "</pre>")
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", s)
        if m:
            flush()
            n = len(m.group(1))
            html.append(f"<h{n + 1}>{_inline(m.group(2))}</h{n + 1}>")
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            flush()
            head = _cells(s)
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            html.append('<div class="tw scroll"><table><thead><tr>' + "".join(f"<th>{_inline(c)}</th>" for c in head)
                        + "</tr></thead><tbody>" + "".join(
                            "<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in rows)
                        + "</tbody></table></div>")
            continue
        if re.match(r"^\s*([*-]|\d+\.)\s+", line):
            flush()
            ordered = bool(re.match(r"^\s*\d+\.", line))
            items = []
            while i < len(lines) and (re.match(r"^\s*([*-]|\d+\.)\s+", lines[i])
                                      or (lines[i].startswith("  ") and lines[i].strip() and items)):
                cur = lines[i]
                mm = re.match(r"^(\s*)([*-]|\d+\.)\s+(.*)$", cur)
                if mm:
                    items.append([len(mm.group(1)), mm.group(3)])
                else:
                    items[-1][1] += " " + cur.strip()
                i += 1
            tag = "ol" if ordered else "ul"
            html.append(f"<{tag}>" + "".join(
                f'<li style="margin-left:{indent * 8}px">{_inline(text)}</li>' for indent, text in items) + f"</{tag}>")
            continue
        if s.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            html.append('<div class="note">' + _inline(" ".join(quote)) + "</div>")
            continue
        if not s or s == "---":
            flush()
            i += 1
            continue
        para.append(s)
        i += 1
    flush()
    return Markup("\n".join(html))
