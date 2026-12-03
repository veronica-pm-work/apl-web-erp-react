"""Номера плавок из PDF-отчётов лазерного раскроя → «Номер плавки» в ведомости «Лазерная резка» (мастер, 25.11.2026).

Правила (владелец):
1. Название раскроя вверху слева: «заказ-проект-толщина-материал_ПЛАВКА», например 25097-05-10-1,4462_3VKV
   → заказ 25097, проект 05, толщина 10 мм, материал 1.4462, плавка 3VKV (всё после «_»).
2. Заказ/проект PDF ≠ часть проекта ведомости (25097/05) — PDF пропускается, об этом — в отчёте.
3. Детали в PDF: «25097-05-P168» → Nr ком. 168; «P99-150-154» → компоненты 99, 150, 154. Перенос имени на вторую
   строку склеивается.
4. Каждый компонент (позиция с ЛР): совпадают материал (EN1.4462 = 1,4462), толщина (s10 = 10 мм), габариты
   заготовки (допуск 2 мм; Ø140 = 140×140) → плавка записывается; иначе — ничего, в отчёте — что не совпало.
5. В ячейке уже другая плавка — не затирать, добавить через «; ».
Сначала — предпросмотр (что найдено и что будет записано), запись — кнопкой «Записать».

Отчёты CypNest 2020 (27.11.2026, папка PDF на Google Диске — Plate / Pipe / Pila): основной PDF раскроя и PriceReport
(«…-1.pdf»). Разбор по таблицам: «TaskName» = заказ-часть-толщина-материал (часть может быть «1.1»); плавка = NestName
листа («Plate Info» / «Nest Name»; имя-дата — не плавка); детали — «PartName» / «Part Name» с размером «280*50»:
«26120-01-P-46», «26120-01P171», «26120-01-P-244-KG» (KG — кромка), «25131-2.2-P5-13-21-29» (несколько Nr ком.).
На одном листе бывают детали разных проектов — каждая сравнивается со своим проектом. Несколько листов в отчёте —
плавка детали по странице листа («616034/1» + PartList); не определить — все плавки отчёта через «; ».
"""
import re

TITLE_RE = re.compile(r"(\d{5})-(\d{2})-(\d+(?:[.,]\d+)?)-(\d[.,]\d{4})_([A-Za-z0-9./-]+)")
NAME_RE = re.compile(r"(?<![A-Za-z0-9])(?:(\d{5})-(\d{2})-)?P(\d+(?:-\d+)*)(?![A-Za-z0-9])")
# «915,66mm*110,00mm» (отчёт раскроя), «500,00 x 300,00»
DIMS_X_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:mm|мм)?\s*[xх×X*]\s*(\d+(?:[.,]\d+)?)")
DEC_RE = re.compile(r"^\s*(\d+[.,]\d+)\s*(?:mm|мм)?\s*$")
TOL = 2.0
TOL_NEAR = 10.0  # дорожка 3: размеры шире допуска, но не больше этого — предлагается человеку


def _f(s) -> float:
    return float(str(s).replace(",", "."))


def _join_wraps(text: str) -> str:
    """Имя детали, перенесённое на следующую строку: «P99-150-\\n154» / «25097-05-\\nP168» / «P99-150\\n-154»."""
    text = re.sub(r"-[ \t]*\n[ \t]*(?=[P\d])", "-", text)
    return re.sub(r"(P\d+(?:-\d+)*)[ \t]*\n[ \t]*(?=-\d)", r"\1", text)


def _row_dims(cells):
    """Габариты детали из строки таблицы: «1520,00 x 75,00» или две первые десятичные ячейки (1520,00 | 75,00)."""
    line = " ".join(c for c in cells if c)
    m = DIMS_X_RE.search(line)
    if m:
        return _f(m.group(1)), _f(m.group(2))
    nums = [_f(DEC_RE.match(c).group(1)) for c in cells if c and DEC_RE.match(c)]
    return (nums[0], nums[1]) if len(nums) >= 2 else None


def _names(text: str) -> list:
    out = []
    for m in NAME_RE.finditer(text):
        out.append({"raw": m.group(0), "proj": f"{m.group(1)}/{m.group(2)}" if m.group(1) else None,
                    "nrs": [n for n in m.group(3).split("-") if n]})
    return out


# ---------------------------------------------------------------- CypNest 2020 (отчёт раскроя и PriceReport)

TASK_RE = re.compile(r"^(\d{5})-(\d+(?:\.\d+)?)-(\d+(?:[.,]\d+)?)-(\d[.,]\d{4}|[A-Za-z]{1,3}\d{3}[A-Za-z0-9]*)")
CYP_NAME_RE = re.compile(r"^(?:(\d{5})-(\d+(?:\.\d+)?)-?)?P-?P?(\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)*)(?:-?KG)?$", re.I)
SIZE_RE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*\*\s*(\d+(?:[.,]\d+)?)$")
DATE_RE = re.compile(r"\d{1,2}\.\d{1,2}\.\d{4}")
# Остаток листа CypNest: «5-4307-28.08.2025-524121» (толщина-марка-дата-плавка, иногда « L2») — плавка листа стоит ПОСЛЕ даты
REMNANT_RE = re.compile(r"^\d+(?:[.,]\d+)?-[0-9A-Za-z]+-\d{1,2}\.\d{1,2}\.\d{4}-([A-Za-z0-9]{4,})(?:\s+L\d+)?$")


def plate_heat(name: str) -> str:
    """NestName листа → номер плавки или «». Имя с датой — не плавка, кроме остатка «<толщина>-<марка>-<дата>-<плавка>»:
    раскрой по остатку (03.12.2026) несёт плавку исходного листа после даты."""
    v = (name or "").strip()
    if not v:
        return ""
    m = REMNANT_RE.match(v)
    if m:
        return m.group(1)
    if DATE_RE.search(v) or not re.fullmatch(r"[A-Za-z0-9./-]+", v):
        return ""
    return v
PLATE_PAGE_RE = re.compile(r"^(\S+)/\d+$", re.M)


def same_grade(a: str, b: str) -> bool:
    """Марка из ведомости («S235JR») и из отчёта («S235»): равны или одна — начало другой."""
    a, b = (a or "").replace(",", ".").upper(), (b or "").replace(",", ".").upper()
    return bool(a and b) and (a == b or a.startswith(b) or b.startswith(a))


def _cell(c) -> str:
    return re.sub(r"\s*\n\s*", "", c or "").strip()


def _col(header, *names):
    h = [_cell(x).replace(" ", "").lower() for x in header]
    for n in names:
        if n in h:
            return h.index(n)
    return None


def _free_part(name: str, size: str):
    """Деталь листа без номера заказа в названии (04.12.2026): имя — по размеру («200X144») или любое; Nr ком. не известен «?»,
    позиция ищется по материалу, толщине и размерам. Остаток листа (в имени дата) и итоги (нет размера) — не детали."""
    name = (name or "").strip()
    sm = SIZE_RE.match((size or "").replace(" ", ""))
    if not name or DATE_RE.search(name) or not sm:
        return None
    return {"raw": name, "proj": None, "nrs": ["?"], "dims": (_f(sm.group(1)), _f(sm.group(2)))}


def _cyp_part(name: str, size: str):
    m = CYP_NAME_RE.match(name.replace(" ", ""))
    if not m:
        return None  # остаток листа «5-4307-616034-25.11.2026», итоги — не детали
    sm = SIZE_RE.match(size.replace(" ", ""))
    return {"raw": name, "proj": f"{m.group(1)}/{m.group(2)}" if m.group(1) else None,
            "nrs": [n for n in m.group(3).split("-") if n], "dims": (_f(sm.group(1)), _f(sm.group(2))) if sm else None}


def _parse_cypnest(res: dict, pages_tables: list, pages_text: list, name: str) -> bool:
    """Отчёт CypNest: True, если найдена таблица TaskName (дальше — только этот разбор)."""
    task = None
    free_task, free_parts = None, []  # лист без «заказ-проект-…» в TaskName («-5-1,4307»)
    plates, parts_all, by_plate = [], [], {}
    last_part = None  # (ширина, head) таблицы деталей — её продолжение на следующей странице идёт без заголовка
    for text, tables in zip(pages_text, pages_tables):
        page_plate = None
        pm = PLATE_PAGE_RE.findall(text or "")
        for t in tables:
            if not t or not t[0]:
                continue
            head = t[0]
            if (last_part and _col(head, "partname") is None and len(head) == last_part[0]
                    and _cell(head[0]).isdigit()):
                t = [last_part[1]] + t
                head = t[0]
            if _col(head, "taskname") is not None and len(t) > 1 and task is None:
                m = TASK_RE.match(_cell(t[1][_col(head, "taskname")]).replace(" ", ""))
                if m:
                    task = m
                elif free_task is None:
                    free_task = (head, t[1])
            c = _col(head, "nestname")
            if c is not None:
                for row in t[1:]:
                    v = _cell(row[c]) if c < len(row) else ""
                    hv = plate_heat(v)
                    if hv and hv not in plates:
                        plates.append(hv)
            c = _col(head, "partname")
            last_part = (len(head), head) if c is not None else None
            if c is not None:
                cs = _col(head, "size(mm*mm)")
                per_plate = "useamount" in [_cell(x).replace(" ", "").lower() for x in head]
                if per_plate:
                    page_plate = next((x for x in pm if x in plates), None) or (pm[0] if pm else None)
                for row in t[1:]:
                    pname = _cell(row[c]) if c < len(row) else ""
                    psize = _cell(row[cs]) if cs is not None and cs < len(row) else ""
                    part = _cyp_part(pname, psize)
                    if not part:
                        fp = _free_part(pname, psize)
                        if fp:
                            free_parts.append(fp)
                        continue
                    if per_plate and page_plate:
                        by_plate.setdefault(page_plate, []).append(part)
                    else:
                        parts_all.append(part)
    if task is None and free_task is not None:
        return _finish_free(res, free_task, plates, free_parts)
    if task is None:
        return False
    res.update(title=task.group(0), proj=f"{task.group(1)}/{task.group(2)}", thick=_f(task.group(3)),
               grade=task.group(4).replace(",", "."))
    if not plates:  # плавка из имени файла: «26120-01-5-1,4307-616034.pdf»
        fm = re.match(r"^\d{5}-[\d.]+-[\d.,]+-(?:\d[.,]\d{4}|[A-Za-z]{1,3}\d{3}[A-Za-z0-9]*)-(\d{4,})", name)
        if fm:
            plates = [fm.group(1)]
    if not plates:
        res["error"] = "в отчёте CypNest нет номера плавки (NestName листа — дата или пусто)"
        return True
    res["heat"] = "; ".join(plates)
    seen = set()
    if by_plate and len(plates) > 1:
        src = [(h, p) for h, ps in by_plate.items() for p in ps]
    else:
        full = [p for ps in by_plate.values() for p in ps]  # PartList листа — полный список
        src = [(None, p) for p in (full if len(full) >= len(parts_all) else parts_all)]
    for heat, p in src:
        key = (p["raw"], heat)
        if key in seen:
            continue
        seen.add(key)
        if heat:
            p["heat"] = heat
        res["parts"].append(p)
    if not res["parts"]:
        res["error"] = "в отчёте CypNest не найдено ни одной детали"
    return True


def _finish_free(res: dict, free_task, plates: list, free_parts: list) -> bool:
    """Отчёт CypNest, где в TaskName нет «заказ-проект-…» (ручной раскрой «-5-1,4307», детали «200X144»): материал и толщина
    — из таблицы задания, плавка — NestName листа, детали — по размерам. res["free"] = True: заказ неизвестен, плавка
    только ПРЕДЛАГАЕТСЯ позиции с тем же материалом, толщиной и размерами (подтверждает человек)."""
    head, row = free_task
    mi, ti, ni = _col(head, "materials"), _col(head, "thickness", "thickness(mm)"), _col(head, "taskname")
    if mi is None or ti is None or mi >= len(row) or ti >= len(row):
        return False
    gm = re.fullmatch(r"(\d[.,]\d{4}|[A-Za-z]{1,3}\d{3}[A-Za-z0-9]*)", _cell(row[mi]).replace(" ", ""))
    tm = re.match(r"(\d+(?:[.,]\d+)?)", _cell(row[ti]))
    if not gm or not tm:
        return False
    res.update(title=_cell(row[ni]) if ni is not None and ni < len(row) else "", proj="", thick=_f(tm.group(1)),
               grade=gm.group(1).replace(",", "."), free=True)
    if len(plates) != 1:
        res["error"] = ("в отчёте без номера заказа нет номера плавки (NestName)" if not plates else
                        "в отчёте без номера заказа несколько листов — плавку детали не определить")
        return True
    res["heat"] = plates[0]
    seen = set()
    for p in free_parts:
        key = (p["raw"], p["dims"])
        if key not in seen:
            seen.add(key)
            res["parts"].append(p)
    if not res["parts"]:
        res["error"] = "в отчёте CypNest не найдено ни одной детали"
    return True


def parse_pdf(path: str, name: str) -> dict:
    """{name, title, order, proj, thick, grade, heat, parts: [{raw, proj, nrs, dims[, heat]}], error}."""
    import pdfplumber

    res = {"name": name, "title": "", "proj": "", "thick": None, "grade": "", "heat": "", "parts": [], "error": ""}
    try:
        with pdfplumber.open(path) as pdf:
            pages = list(pdf.pages)
            texts = [(p.extract_text() or "") for p in pages]
            ptables = [(p.extract_tables() or []) for p in pages]
    except Exception as exc:  # noqa: BLE001 — битый файл: в отчёт
        res["error"] = f"не удалось прочитать PDF ({type(exc).__name__}: {exc})"[:400]
        return res
    text = "\n".join(texts)
    tables = [t for ts in ptables for t in ts]
    if not TITLE_RE.search(text.replace(" ", "")) and _parse_cypnest(res, ptables, texts, name):
        return res
    m = TITLE_RE.search(text.replace(" ", ""))
    if not m:
        res["error"] = "не найдено название раскроя вида «заказ-проект-толщина-материал_плавка»"
        return res
    res.update(title=m.group(0), proj=f"{m.group(1)}/{m.group(2)}", thick=_f(m.group(3)),
               grade=m.group(4).replace(",", "."), heat=m.group(5))
    seen = set()
    for t in tables:  # таблица деталей: ячейка — ровно имя детали (перенос внутри ячейки склеивается без пробела:
        for row in t:  # «25097-05-P99-150-15\n4» → P99-150-154), габариты — в той же строке
            cells = [re.sub(r"\s*\n\s*", "", c or "").strip() for c in row]
            for c in cells:
                if not NAME_RE.fullmatch(c):
                    continue  # общий блок текста (вся шапка в одной ячейке) — не деталь
                n = _names(c)[0]
                key = (n["raw"], tuple(n["nrs"]))
                if key in seen:
                    continue
                seen.add(key)
                n["dims"] = _row_dims([x for x in cells if x != c])
                res["parts"].append(n)
    if not res["parts"]:  # таблицы не распознались — по тексту, габариты по строке
        for line in _join_wraps(text.replace(res["title"], "")).splitlines():
            for n in _names(line):
                key = (n["raw"], tuple(n["nrs"]))
                if key not in seen:
                    seen.add(key)
                    n["dims"] = _row_dims(line.split())
                    res["parts"].append(n)
    if not res["parts"]:
        res["error"] = "в PDF не найдено ни одной детали вида «25097-05-P168» / «P99-150-154»"
    return res


# ---------------------------------------------------------------- отчёты плазмы MGM-PLASMA (.oxps, 03.12.2026)

OXPS_TITLE_RE = re.compile(r"(\d{5})-(\d+(?:\.\d+)?)-(\d+(?:[.,]\d+)?)-(\d{4})(?!\d)")
OXPS_PART_RE = re.compile(r"(\d+)\.\s*\|\s*(\d{5}-\d+(?:\.\d+)?-[^|\s]+)\s*\|\s*(\d+(?:[.,]\d+)?)\s*\|\s*(\d+(?:[.,]\d+)?)\s*\|\s*(\d+)\s*\|")


def parse_oxps(path: str, name: str) -> dict:
    """Отчёт раскроя плазмы (печать в OXPS из программы MGM-PLASMA): текст берётся из страниц напрямую, без OCR.
    «APL\\25105-1.1-4-4307 4x2000x7100mm …» → заказ 25105, часть 1.1, толщина 4, материал 1.4307; плавка — в строке
    «Лист-ИД/ИД/сертификат: / 0 / A0403654» (запасной вариант — слово после времени в шапке); деталь — строка таблицы
    «1. | 25105-1.1-4 | 7053,6 | 1980 | 1 | …» (имя без P-номера → Nr ком. не известен «?», позиция ищется по материалу,
    толщине и размерам, предложение подтверждает человек). → тот же словарь, что parse_pdf."""
    import html
    import zipfile

    res = {"name": name, "title": "", "proj": "", "thick": None, "grade": "", "heat": "", "parts": [], "error": "",
           "format": "oxps"}
    try:
        with zipfile.ZipFile(path) as z:
            pages = sorted(n for n in z.namelist() if n.endswith(".fpage"))
            text = " | ".join(" | ".join(html.unescape(t) for t in re.findall(r'UnicodeString="([^"]*)"', z.read(n).decode("utf-8", "ignore")))
                              for n in pages)
    except Exception as exc:  # noqa: BLE001 — не OXPS / битый файл: в отчёт
        res["error"] = f"не удалось прочитать OXPS ({type(exc).__name__})"[:300]
        return res
    m = OXPS_TITLE_RE.search(text) or OXPS_TITLE_RE.search(name)
    if not m:
        res["error"] = "не найдено название раскроя вида «25105-1.1-4-4307» (заказ-часть-толщина-материал)"
        return res
    res.update(title=m.group(0), proj=f"{m.group(1)}/{m.group(2)}", thick=_f(m.group(3)), grade="1." + m.group(4))
    hm = re.search(r"сертификат\s*:\s*\|\s*([^|]*)\|", text, re.I)
    heat = (hm.group(1).split("/")[-1].strip() if hm else "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,}", heat) or re.fullmatch(r"\d{1,2}", heat):
        tm = re.search(r"\d{2}:\d{2}:\d{2}\s+([A-Za-z0-9._-]{4,})", text)
        heat = tm.group(1) if tm else ""
    res["heat"] = heat
    seen = set()
    for pm in OXPS_PART_RE.finditer(text):
        raw = pm.group(2)
        if raw in seen:
            continue
        seen.add(raw)
        nm = _names(raw)
        om = re.match(r"(\d{5})-(\d+(?:\.\d+)?)", raw)
        res["parts"].append({"raw": raw, "proj": f"{om.group(1)}/{om.group(2)}" if om else res["proj"],
                             "nrs": nm[0]["nrs"] if nm and nm[0]["nrs"] else ["?"],
                             "dims": (_f(pm.group(3)), _f(pm.group(4)))})
    if not heat:
        res["error"] = "в отчёте плазмы не найден номер плавки («Лист-ИД/ИД/сертификат»)"
    elif not res["parts"]:
        res["error"] = "в отчёте плазмы не найдено ни одной детали (строка таблицы «1. | 25105-1.1-4 | 7053,6 | 1980 | 1»)"
    return res


# ---------------------------------------------------------------- папка с отчётами раскроя (кнопка «Плавки из папки»)

CACHE_FILE = "heatpdf_cache.json"  # instance/: результат разбора каждого PDF (путь + размер + время) — повторно не читаются
CACHE_VERSION = 2                  # поднимать, когда меняется разбор PDF (старые результаты в кэше не годятся)
SCAN_BUDGET = 60.0                 # секунд на один нажатие «Плавки из папки»; остальное — следующим нажатием


def _cache_path() -> str:
    import os

    from flask import current_app

    return os.path.join(current_app.instance_path, CACHE_FILE)


def parse_many(paths, budget=None, parser=None, cache_file=None):
    """Разбор PDF папки с запоминанием: уже читанные (тот же размер и время) берутся из кэша; новые читаются, пока не
    выйдет `budget` секунд (хотя бы один файл за раз). → (разобранные, сколько ещё не прочитано)."""
    import json
    import os
    import time

    budget = SCAN_BUDGET if budget is None else budget
    parser = parser or parse_pdf
    cpath = os.path.join(os.path.dirname(_cache_path()), cache_file) if cache_file else _cache_path()
    try:
        with open(cpath, encoding="utf-8") as fh:
            cache = json.load(fh)
    except (OSError, ValueError):
        cache = {}
    if cache.get("__v") != CACHE_VERSION:
        cache = {}
    t0, new, left, parsed = time.monotonic(), 0, 0, []
    for p in paths:
        try:
            st = os.stat(p)
            sig = [st.st_size, int(st.st_mtime)]
        except OSError:
            continue
        hit = cache.get(p)
        if hit and hit.get("sig") == sig:
            parsed.append(hit["res"])
            continue
        if new and time.monotonic() - t0 > budget:
            left += 1
            continue
        res = parser(p, os.path.basename(p))
        cache[p] = {"sig": sig, "res": res}
        parsed.append(res)
        new += 1
    if new:
        cache["__v"] = CACHE_VERSION
        try:
            with open(cpath, "w", encoding="utf-8") as fh:
                json.dump(cache, fh, ensure_ascii=False)
        except OSError:
            pass
    return parsed, left

DIR_SETTING = "laser.heat_pdf_dir"
FREE_RE = re.compile(r"^-?(\d+(?:[.,]\d+)?)[-_ ](?:1[.,]?)?(\d{4})(?!\d)")  # «5-14307.pdf», «5-4307-23.05.2025-439040.pdf»
FILE_RE = re.compile(r"^(\d{5})-(\d+(?:\.\d+)?)-(\d+(?:[.,]\d+)?)-(\d[.,]\d{4}|[A-Za-z]{1,3}\d{3}[A-Za-z0-9]*)")


def folder() -> str:
    from .extensions import db
    from .models import Setting

    s = db.session.get(Setting, DIR_SETTING)
    return (s.value if s else "").strip()


def set_folder(path: str) -> None:
    from .extensions import db
    from .models import Setting

    s = db.session.get(Setting, DIR_SETTING) or Setting(key=DIR_SETTING, value="")
    s.value = path.strip()[:500]
    db.session.add(s)
    db.session.commit()


def scan_folder(project, root: str):
    """PDF папки (с подпапками) с именем «заказ-часть-толщина-материал…»: этой части проекта (25097/05 → 25097-05-…) —
    первыми, затем листы других проектов той же толщины и марки (на общем листе бывают наши детали; детали чужих
    проектов отсеивает plan). → (пути PDF, [(имя, причина)] — PDF проекта, листа которого в ведомости нет)."""
    import os

    from .production import _laser_ops, parse_material

    order, _, frac = project.number.split()[0].partition("/")
    sheets = set()
    for op in _laser_ops(project.id):
        _, grade, thick = parse_material(op.component.material)
        if thick is not None and grade:
            sheets.add((round(thick, 2), grade.replace(",", ".")))
    own, shared, free, skipped = [], [], [], []
    for base, _dirs, files in os.walk(root):
        for name in sorted(files):
            m = FILE_RE.match(name)
            if not name.lower().endswith(".pdf"):
                continue
            if not m:  # лист без номера заказа в имени файла (04.12.2026): берём, если толщина и марка есть в ведомости
                fm = FREE_RE.match(name)
                if fm:
                    fkey = (round(_f(fm.group(1)), 2), "1." + fm.group(2))
                    if any(t == fkey[0] and same_grade(g, fkey[1]) for t, g in sheets):
                        free.append(os.path.join(base, name))
                continue
            mine = m.group(1) == order and m.group(2) == frac
            key = (round(_f(m.group(3)), 2), m.group(4).replace(",", "."))
            if any(t == key[0] and same_grade(g, key[1]) for t, g in sheets):  # лист другого проекта тоже: на общем листе бывают и наши детали (27.11.2026)
                (own if mine else shared).append(os.path.join(base, name))
            elif mine:
                skipped.append((name, f"в ведомости нет деталей из листа {key[0]:g} мм {key[1]}"))
    return own + shared + free, skipped


# ---------------------------------------------------------------- сопоставление с ведомостью

def _blank_dims(comp):
    from .production import parse_blank

    a, b = parse_blank(comp.blank)
    if isinstance(a, float) and isinstance(b, float):
        return a, b
    m = re.search(r"[ØøФ⌀]\s*(\d+(?:[.,]\d+)?)", comp.blank or "")
    if m:
        d = _f(m.group(1))
        return d, d
    m = DIMS_X_RE.search(comp.blank or "")  # «916*110 - 1шт» — размер с припиской
    if m:
        return _f(m.group(1)), _f(m.group(2))
    return None


def _dims_ok(x, y, tol: float = None) -> bool:
    tol = TOL if tol is None else tol
    a, b = sorted(x), sorted(y)
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


TRACK_NAMES = {2: "материал чуть не тот", 3: "размеры чуть шире допуска", 4: "Nr не найден, деталь одна подходящая",
               5: "марка соседняя (304 / 304L)",
               6: "расходится с ведомостью — решает оператор"}


def row_key(r) -> str:
    return f"{r['op_id']}|{r['heat']}"


def _ops_of(project, station="laser"):
    """Позиции ведомости участка: лазер (ЛР) или плазма (ПЛА, ПЛР)."""
    if station == "plasma":
        from .blanks import _ops

        return _ops(("ПЛА", "ПЛР"), [project.id])
    from .production import _laser_ops

    return _laser_ops(project.id)


def missing_positions(project, rows, station="laser") -> list:
    """Обратная проверка (03.12.2026): позиции ведомости с лазерной резкой, у которых НЕТ плавки — ни в ячейке, ни среди
    совпавших строк этого прогона. → [{thick, grade, positions: [{nr, code, blank, why}]}] — по толщине (от большей) и марке.
    Причина: «не совпало: …» (PDF с этой деталью был) или «в загруженных PDF этой детали нет»."""
    from .production import parse_material

    ok_ops = {r["op_id"] for r in rows if r.get("ok") and r.get("op_id")}
    bad_by_op = {}
    for r in rows:
        if not r.get("ok") and r.get("op_id"):
            bad_by_op.setdefault(r["op_id"], []).append(r)
    groups = {}
    for op in _ops_of(project, station):
        cur = (op.record.heat_no if op.record else "") or ""
        if cur.strip() or op.id in ok_ops:
            continue
        comp = op.component
        _, grade, thick = parse_material(comp.material)
        bad = bad_by_op.get(op.id)
        sug = next((r for r in (bad or []) if r.get("suggest")), None)
        if sug:
            why = f"есть предложение (дорожка {sug['track']}: {TRACK_NAMES[sug['track']]}) — подтвердите в предпросмотре"
        elif bad:
            why = "не совпало: " + "; ".join(dict.fromkeys(r["why"] for r in bad if r.get("why")))
        else:
            why = "в загруженных PDF этой детали нет"
        key = (thick if thick is not None else -1.0, (grade or "—").replace(",", "."))
        groups.setdefault(key, []).append({"nr": str(comp.nr).strip(), "code": comp.code or "", "blank": comp.blank or "",
                                           "why": why})

    def _nr(it):
        d = re.sub(r"\D", "", it["nr"])
        return (int(d) if d else 10 ** 9, it["nr"])
    return [{"thick": k[0] if k[0] >= 0 else None, "grade": k[1], "positions": sorted(v, key=_nr)}
            for k, v in sorted(groups.items(), key=lambda kv: (-kv[0][0], kv[0][1]))]


def _suggest_by_properties(project, rows, parsed, station="laser") -> None:
    """Дорожка 4: PDF-деталь с Nr, которого нет среди ЛР-позиций, — ищем позицию без плавки с тем же материалом, толщиной
    и размерами. Предлагаем, только если подходит РОВНО одна позиция и эту позицию не претендует взять другая деталь."""
    from .production import parse_material

    taken = {r["op_id"] for r in rows if r.get("op_id") and (r["ok"] or r.get("suggest"))}
    free = []
    for op in _ops_of(project, station):
        cur = (op.record.heat_no if op.record else "") or ""
        if cur.strip() or op.id in taken:
            continue
        _, grade, thick = parse_material(op.component.material)
        free.append((op, grade, thick, _blank_dims(op.component)))
    if not free:
        return
    pdf_by_name = {p["name"]: p for p in parsed if not p.get("error")}
    claims = []  # (row, op)
    for r in rows:
        if r.get("op_id") or not str(r.get("why", "")).startswith("нет позиции"):
            continue
        pdf = pdf_by_name.get(r["file"])
        part = next((p for p in (pdf or {}).get("parts", []) if p["raw"] == r["raw"]), None)
        if not part or part.get("dims") is None:
            continue
        cands = [op for op, grade, thick, bd in free
                 if same_grade(grade, pdf["grade"]) and thick is not None and abs(thick - pdf["thick"]) <= 0.01
                 and bd is not None and _dims_ok(bd, part["dims"])]
        if len(cands) == 1:
            claims.append((r, cands[0]))
    count = {}
    for _, op in claims:
        count[op.id] = count.get(op.id, 0) + 1
    for r, op in claims:
        if count[op.id] != 1:
            continue
        cur = (op.record.heat_no if op.record else "") or ""
        have = [h.strip() for h in cur.split(";") if h.strip()]
        r.update({"op_id": op.id, "code": op.component.code, "current": cur, "track": 4, "suggest": True,
                  "action": "уже есть" if r["heat"] in have else ("добавить" if have else "записать"),
                  "found_nr": str(op.component.nr).strip(),
                  "why": r["why"] + f" → по материалу, толщине и размерам подходит Nr ком. {str(op.component.nr).strip()}"})


def plan(project, parsed: list, quiet_foreign: bool = False, station: str = "laser") -> dict:
    """{rows: [{file, raw, nr, op_id, code, heat, ok, why, action}], skipped_files: [(файл, причина)]}."""
    from .production import LASER, parse_material

    LASER = "ПЛА/ПЛР" if station == "plasma" else LASER
    by_nr = {}
    for op in _ops_of(project, station):
        by_nr.setdefault(str(op.component.nr).strip().lstrip("0") or "0", []).append(op)
    rows, skipped, done, free_seen = [], [], set(), set()
    own_prefix = project.number.split()[0].replace("/", "-") + "-"
    for pdf in parsed:
        if quiet_foreign and pdf["error"] and not pdf["name"].startswith(own_prefix):
            continue
        if pdf["error"]:
            skipped.append((pdf["name"], pdf["error"]))
            continue
        if pdf.get("free"):  # лист без номера заказа: плавку предлагает только _suggest_by_properties (см. ниже)
            for part in pdf["parts"]:
                key = (pdf["heat"], part["raw"], tuple(part["dims"] or ()))
                if key in free_seen:  # раскрой и PriceReport «-1» одного листа — одна строка
                    continue
                free_seen.add(key)
                rows.append({"file": pdf["name"], "raw": part["raw"], "nr": "?", "heat": pdf["heat"], "op_id": None,
                             "code": "", "ok": False, "action": "", "free": True,
                             "why": "нет позиции Nr ком. ? (лист без номера заказа в названии)"})
            continue
        pnum = project.number.split()[0]
        mine = [p for p in pdf["parts"] if (p["proj"] or pdf["proj"]) == pnum]
        other = len(pdf["parts"]) - len(mine)
        oprj = ", ".join(sorted({p["proj"] or pdf["proj"] for p in pdf["parts"]} - {pnum}))
        if not mine:
            if quiet_foreign and pdf["proj"] != pnum:
                continue  # «Плавки из папки»: лист другого проекта без наших деталей — не шуметь в отчёте
            skipped.append((pdf["name"], f"раскрой {pdf['title']} — в нём нет деталей проекта {pnum}"
                            + (f" (детали проектов {oprj})" if oprj else "")))
            continue
        if other:  # общий лист: детали других проектов — в своих ведомостях
            skipped.append((pdf["name"], f"на листе ещё {other} дет. других проектов ({oprj}) — пропущены"))
        for part in mine:
            heat = part.get("heat") or pdf["heat"]
            for nr in part["nrs"]:
                ops = by_nr.get(nr.lstrip("0") or "0", [])
                base = {"file": pdf["name"], "raw": part["raw"], "nr": nr, "heat": heat, "op_id": None,
                        "code": "", "ok": False, "action": ""}
                if not ops:
                    rows.append({**base, "why": f"нет позиции Nr ком. {nr} с работой {LASER} в ведомости"})
                    continue
                for op in ops:
                    comp = op.component
                    _, grade, thick = parse_material(comp.material)
                    why = []
                    if not same_grade(grade, pdf["grade"]):
                        why.append(f"материал: в ведомости {grade or '—'}, в PDF {pdf['grade']}")
                    if thick is None or abs(thick - pdf["thick"]) > 0.01:
                        why.append(f"толщина: в ведомости {thick if thick is not None else '—'}, в PDF {pdf['thick']:g}")
                    bd = _blank_dims(comp)
                    if part["dims"] is None:
                        why.append("габариты детали в PDF не найдены")
                    elif bd is None:
                        why.append(f"габариты заготовки в ведомости не разобраны («{comp.blank or ''}»)")
                    elif not _dims_ok(bd, part["dims"]):
                        why.append(f"габариты: в ведомости {bd[0]:g}×{bd[1]:g}, в PDF "
                                   f"{part['dims'][0]:g}×{part['dims'][1]:g} (допуск {TOL:g} мм)")
                    cur = op.record.heat_no if op.record else ""
                    have = [h.strip() for h in (cur or "").split(";") if h.strip()]
                    action = ""
                    track = 0
                    if why:  # дорожки 2 и 3: ровно одно расхождение — предлагаем, решает человек
                        g_ok = same_grade(grade, pdf["grade"])
                        t_ok = thick is not None and abs(thick - pdf["thick"]) <= 0.01
                        has_d = bd is not None and part["dims"] is not None
                        d_ok = has_d and _dims_ok(bd, part["dims"])
                        d_near = has_d and _dims_ok(bd, part["dims"], TOL_NEAR)
                        if t_ok and d_ok and not g_ok:
                            track = 2
                        elif g_ok and t_ok and has_d and not d_ok and d_near:
                            track = 3
                        if track:
                            action = "уже есть" if heat in have else ("добавить" if have else "записать")
                    if not why:
                        if (op.id, heat) in done:  # тот же лист в двух PDF (раскрой и PriceReport «-1»)
                            continue
                        done.add((op.id, heat))
                        action = "уже есть" if heat in have else ("добавить" if have else "записать")
                    rows.append({**base, "op_id": op.id, "code": comp.code, "current": cur, "ok": not why,
                                 "why": "; ".join(why), "action": action, "track": track, "suggest": bool(track)})
    _suggest_by_properties(project, rows, parsed, station)
    rows[:] = [r for r in rows if not (r.get("free") and not r.get("op_id"))]  # листы без заказа, не нашедшие позицию, — не шум
    miss = missing_positions(project, rows, station)
    return {"rows": rows, "skipped_files": skipped, "missing": miss,
            "missing_n": sum(len(g["positions"]) for g in miss)}


def apply(rows, user, confirmed=()) -> int:
    """Записать плавки строк с ok и предложений, которые человек подтвердил (confirmed — ключи row_key). Одна плавка на ячейку
    один раз; другая — через «; ». → сколько ячеек изменено."""
    from .extensions import db
    from .models import ComponentOperation, OpRecord

    n = 0
    for r in rows:
        if not r.get("op_id") or not (r.get("ok") or (r.get("suggest") and row_key(r) in set(confirmed))):
            continue
        op = db.session.get(ComponentOperation, r["op_id"])
        if op is None:
            continue
        rec = op.record or OpRecord(op=op)
        have = [h.strip() for h in (rec.heat_no or "").split(";") if h.strip()]
        if r["heat"] in have:
            continue
        rec.heat_no = "; ".join(have + [r["heat"]])[:60]
        rec.updated_by = user
        db.session.add(rec)
        n += 1
    db.session.commit()
    return n
