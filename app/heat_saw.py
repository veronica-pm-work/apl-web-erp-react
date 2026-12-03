"""Плавки пилы из сканов «Ведомости приёма-передачи материалов между складом и цехом» (04.12.2026, папка со сканами).

Лист — рукопись (форма 3-11 / 3-14): Дата, Марка стали, Материал и размер, № заказа, № позиции, № плавки, остатки.
Сканы лежат в папке на сервере (как PDF раскроя у лазера), загружать по одному не нужно: «⟳ Плавки из папки (сканы)».
Текст берётся из текстового слоя PDF, а если его нет — распознаётся (Tesseract / rapidocr, как у труб). Рукопись
распознаётся неточно, поэтому НИЧЕГО не пишется само: программа ищет в тексте номера заказов, которые есть в программе
и у которых есть работа пилы (П), рядом — номер позиции и плавку, и показывает «как прочитано» с галочкой «да».
Записываются только строки, отмеченные человеком (та же запись, что у `heat_pdf.apply`: «; » к другой плавке)."""
import os
import re

DIR_SETTING = "saw.heat_dir"
CACHE_FILE = "heatsaw3_cache.json"  # v3 (05.12.2026): в строках есть «§ размер § выданный остаток»; старый кэш без них не годится
POS_RE = re.compile(r"[\s.,;:|]*(\d{1,3}(?:\s*[,;.]\s*\d{1,3}){0,6})(?!\d)")
# плавка: 5–7 цифр («566448»), буквы+цифры («CH-23457», «E221488», «AB03187», «FA669»)
HEAT_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,3}-?\d{3,7}|\d{5,7})(?![A-Za-z0-9])")
GRADE_RE = re.compile(r"(?<!\d)([17][.,]?4\d{3})(?!\d)")


def folder() -> str:
    from .extensions import db
    from .models import Setting

    s = db.session.get(Setting, DIR_SETTING)
    return (s.value if s else "") or ""


def set_folder(path: str) -> None:
    from .extensions import db
    from .models import Setting

    s = db.session.get(Setting, DIR_SETTING) or Setting(key=DIR_SETTING, value="")
    s.value = path.strip()[:500]
    db.session.add(s)
    db.session.commit()


def scan_paths(root: str) -> list:
    """Все PDF папки (с подпапками), по имени."""
    out = []
    for base, _dirs, files in os.walk(root):
        out += [os.path.join(base, n) for n in sorted(files) if n.lower().endswith(".pdf")]
    return out


def parse_scan(path: str, name: str) -> dict:
    """{name, ocr, lines: [строка], error}: текст скана по строкам (текстовый слой, иначе распознавание)."""
    res = {"name": name, "ocr": False, "lines": [], "error": ""}
    try:
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    except Exception as exc:  # noqa: BLE001 — битый файл: в отчёт
        res["error"] = f"не удалось прочитать PDF ({type(exc).__name__})"[:300]
        return res
    if len(re.sub(r"\s", "", text)) < 40:  # скан-картинка без текста — распознаём
        try:
            from .heat_tube import _ocr

            text, res["ocr"] = _ocr(path), True
        except Exception as exc:  # noqa: BLE001 — нет Tesseract / rapidocr: в отчёт, ничего не пишется
            res["error"] = f"скан без текста, распознать не удалось: {exc}"[:300]
            return res
    res["lines"] = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]
    return res


def _proj_regex(number: str):
    """«25105/1.2» → тот же номер с запасом на ошибки распознавания: «/» читается как 1, l, I, | или пропадает."""
    order, _, frac = number.partition("/")
    if not re.fullmatch(r"\d{5}", order) or not frac:
        return None
    parts = []
    for ch in frac:
        parts.append(r"[.,]?" if ch == "." else re.escape(ch))
    body = r"\s?".join(parts) if "." not in frac else "".join(parts)
    return re.compile(r"(?<!\d)" + order + r"\s*[/\\|1lI!]?\s*" + body + r"(?![\d])")


def known_projects() -> dict:
    """{«25105/1.2»: Project} — части проектов, у которых есть работа пилы (П)."""
    from .models import Component, ComponentOperation, Product, Project

    ids = {pid for (pid,) in (Project.query.session.query(Product.project_id)
                              .join(Component, Component.product_id == Product.id)
                              .join(ComponentOperation, ComponentOperation.component_id == Component.id)
                              .filter(ComponentOperation.code == "П").distinct())}
    return {p.number.split()[0]: p for p in Project.query.filter(Project.id.in_(ids)).all() if p.number}


def candidates(parsed: list, projects: dict) -> list:
    """Строки-кандидаты из текста сканов: {n, file, line, proj, pos, heat, grade, doubt}.
    Позиция — числа сразу после номера заказа («63», «172,194»); плавка — в той же строке после позиции, иначе в одной из
    двух следующих строк (рукопись распознаётся с колонками вперемешку — тогда пометка «плавка на другой строке»)."""
    regs = [(k, r) for k, r in ((k, _proj_regex(k)) for k in projects) if r]
    out, n = [], 0
    for pdf in parsed:
        lines = pdf.get("lines") or []
        for i, line in enumerate(lines):
            for key, rx in regs:
                m = rx.search(line)
                if not m:
                    continue
                rest = line[m.end():]
                pm = POS_RE.match(rest)
                pos = re.sub(r"\s+", "", pm.group(1)).replace(".", ",").replace(";", ",") if pm else ""
                tail = rest[pm.end():] if pm else rest
                hm = HEAT_RE.search(tail)
                doubt = ""
                if not hm:
                    for nxt in lines[i + 1:i + 3]:
                        hm = HEAT_RE.search(nxt)
                        if hm:
                            doubt = "плавка на другой строке"
                            break
                gm = GRADE_RE.search(line[:m.start()]) or (GRADE_RE.search(lines[i - 1]) if i else None)
                grade = ""
                if gm:
                    g = re.sub(r"\D", "", gm.group(1))
                    grade = f"1.{g[1:]}"  # «7.4301» (распознана 1 как 7) → 1.4301
                n += 1
                out.append({"n": n, "file": pdf["name"], "line": line[:160], "proj": key, "pos": pos,
                            "heat": hm.group(1) if hm else "", "grade": grade, "doubt": doubt})
                break
    return out


def plan(parsed: list) -> dict:
    """Кандидаты → строки предпросмотра (сопоставление с позициями пилы — `saw_xls.plan`); все требуют «да» человека."""
    from .saw_xls import plan as xls_plan

    cands = candidates(parsed, known_projects())
    by_n = {c["n"]: c for c in cands}
    rows = xls_plan([{"n": c["n"], "date": "", "grade": c["grade"], "mat": "", "proj": c["proj"], "pos": c["pos"],
                      "heat": c["heat"], "checked": "предпросмотр", "doubt": c["doubt"], "file": c["file"], "page": ""}
                     for c in cands])["rows"]
    out = []
    for r in rows:
        c = by_n.get(r["n"], {})
        extra = {"file": c.get("file", ""), "line": c.get("line", ""), "doubt": c.get("doubt", "")}
        if r["op_id"] and (not r["why"] or r["why"].startswith("марка:")):  # позиция пилы найдена — решает человек
            have = [h.strip() for h in (r["current"] or "").split(";") if h.strip()]
            action = "уже есть" if r["heat"] in have else ("добавить" if have else "записать")
            doubt = "; ".join(x for x in (r["why"], extra["doubt"]) if x)  # марка из скана могла быть распознана неверно
            out.append({**r, **extra, "ok": False, "suggest": True, "track": 0, "action": action, "doubt": doubt,
                        "why": doubt})
        else:
            out.append({**r, **extra, "suggest": False})
    return {"rows": out, "n_cand": len(cands)}
