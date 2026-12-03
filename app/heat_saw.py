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
CACHE_FILE = "heatsaw3_cache.json"  # v3 (05.12.2026): в строках есть «§ размер § выданный остаток» (подбор позиции по длине); кэш v2 без них не годится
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
    """Все PDF и фото листов (jpg, png …) папки (с подпапками), по имени."""
    out = []
    for base, _dirs, files in os.walk(root):
        out += [os.path.join(base, n) for n in sorted(files) if n.lower().endswith((".pdf",) + IMAGE_EXT)]
    return out


def parse_scan(path: str, name: str) -> dict:
    """{name, ocr, lines: [строка], error}: текст скана по строкам (текстовый слой, иначе распознавание)."""
    res = {"name": name, "ocr": False, "lines": [], "error": ""}
    if name.lower().endswith(IMAGE_EXT):  # фото листа в конце смены (05.12.2026)
        try:
            res["lines"], res["ocr"] = photo_lines(path), True
        except ImportError:
            res["error"] = "фото читается библиотекой rapidocr: pip install rapidocr-onnxruntime"
        except Exception as exc:  # noqa: BLE001 — битое фото / HEIC без поддержки: в отчёт
            res["error"] = f"не удалось прочитать фото: {exc}"[:300]
        if not res["error"] and not res["lines"]:
            res["error"] = "на фото не найдена таблица с номерами заказов (снимите лист целиком, ровно, при хорошем свете)"
        return res
    try:
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    except Exception as exc:  # noqa: BLE001 — битый файл: в отчёт
        res["error"] = f"не удалось прочитать PDF ({type(exc).__name__})"[:300]
        return res
    if len(re.sub(r"\s", "", text)) < 40:  # скан-картинка без текста — распознаём
        try:
            rows = _rapid_lines(path)
        except Exception:  # noqa: BLE001 — сбой rapidocr: пробуем Tesseract
            rows = None
        if rows:
            res["lines"], res["ocr"] = rows, True
            return res
        try:
            from .heat_tube import _ocr

            text, res["ocr"] = _ocr(path), True
        except Exception as exc:  # noqa: BLE001 — нет Tesseract / rapidocr: в отчёт, ничего не пишется
            res["error"] = f"скан без текста, распознать не удалось: {exc}"[:300]
            return res
    res["lines"] = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]
    return res


_RAPID = None
_ORDER_CELL = re.compile(r"^\s*[1-9]?\d{4}\s*[/\\|1lI!7]?\s*\d{1,2}\s*$")


def _rapid_engine():
    global _RAPID
    if _RAPID is None:
        from rapidocr_onnxruntime import RapidOCR

        _RAPID = RapidOCR()
    return _RAPID


def table_lines(items: list, width: float, height: float, photo: bool = False) -> list:
    """Рукописная таблица ведомости по рамкам распознавания [(текст, x0, y0, x1, y1)] → строки «марка размер заказ позиции
    плавка» (05.12.2026). Колонки берутся по положению: № заказа — по ячейкам вида «25075/01», справа от неё —
    «№ позиции» и «№ плавки» (доли ширины листа). Ячейка, склеившая позиции и плавку («112152758EK467»), делится по
    переходу цифры в буквы. Строки без ячейки заказа не нужны. photo — фото листа: масштаб колонок и шаг строк берутся
    из самих ячеек заказа (лист занимает не весь кадр)."""
    sure = [it for it in items if _ORDER_CELL.match(it[0]) and len(re.sub(r"\D", "", it[0])) >= 6
            and (photo or width * 0.2 < it[1] < width * 0.42)]
    if len(sure) < 2:
        return []
    ox = sorted(it[1] for it in sure)[len(sure) // 2]  # левая граница колонки заказа (медиана)
    # заказ неточно прочитанный («85075707», «5075101») тоже строка: берём все ячейки в колонке заказа, где 5+ цифр
    orders = [it for it in items if abs(it[1] - ox) < (it[3] - it[1]) * 0.35 and len(re.sub(r"\D", "", it[0])) >= 5]
    if photo:
        wd = sorted(it[3] - it[1] for it in sure)[len(sure) // 2]  # ширина ячейки заказа ≈ 0,094 ширины листа
        width = wd / 0.094
        ys = sorted((it[2] + it[4]) / 2 for it in sure)
        gaps = sorted(b - a for a, b in zip(ys, ys[1:]) if b - a > wd * 0.12)
        pitch = gaps[len(gaps) // 4] if gaps else wd * 0.25
    else:
        pitch = height * 0.0335
    pos0, heat0, heat1 = ox + width * 0.075, ox + width * 0.17, ox + width * 0.345

    def cy(it):
        return (it[2] + it[4]) / 2

    out = []
    for o in sorted(orders, key=cy):
        row = [it for it in items if abs(cy(it) - cy(o)) < pitch * 0.6]
        left = " ".join(t[0] for t in sorted((i for i in row if i[3] < ox - width * 0.005), key=lambda i: i[1]))
        pos, heat = [], []
        otext = o[0].strip()
        mo = re.match(r"(\d{5}\s*[/\\|1lI!7]\s*\d{2})\s*(\d.*)$", otext) if len(re.sub(r"\D", "", otext)) >= 9 else None
        if mo:  # на фото позиции слились с заказом в одну рамку: «25075/0122 113»
            otext = mo.group(1)
            pos.append(mo.group(2))
        for t, x0, _y0, x1, _y1 in sorted(row, key=lambda i: i[1]):
            if x0 < pos0 - width * 0.03 or x0 >= heat1:
                continue
            m = re.fullmatch(r"([\d\s,.]*\d)\s*([A-Za-z]{1,3}-?\d{2,7})", t.strip())
            if m and x0 < heat0:  # «112152758EK467»: позиции и плавка в одной ячейке
                pos.append(m.group(1))
                heat.append(m.group(2))
            elif x0 < heat0:
                pos.append(t)
            else:
                heat.append(t)
        pos = [",".join(t.strip()[k:k + 3] for k in range(0, len(t.strip()), 3)) if re.fullmatch(r"(?:\d{3}){2,4}", t.strip()) else t
               for t in pos]  # «153159» — запятая не прочитана
        pos_s = re.sub(r"[\s.]+", ",", " ".join(pos).strip()).strip(",")
        pos_s = re.sub(r",+", ",", pos_s)
        size = " ".join(t[0] for t in sorted((i for i in row if ox - width * 0.125 < i[1] and i[3] < ox - width * 0.005),
                                             key=lambda i: i[1]))
        issued = next((t[0] for t in sorted(row, key=lambda i: i[1]) if heat1 <= t[1] < heat1 + width * 0.115), "")
        extra = f" § {size} § {issued}" if size or issued else ""  # размер материала и «Выданный остаток» — для подбора позиции
        out.append(f"{left} {otext} {pos_s} {' '.join(heat).strip()}{extra}".strip())
    return out


IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic")


def _open_image(path: str):
    """Фото листа → RGB-картинка: поворот по EXIF, не шире ~3500 px (снимок телефона бывает 4000+)."""
    from PIL import Image, ImageOps

    if path.lower().endswith(".heic"):
        try:
            import pillow_heif

            pillow_heif.register_heif_opener()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("HEIC не читается — снимите/сохраните как JPG") from exc
    img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    if img.width > 3500:
        img = img.resize((3500, round(img.height * 3500 / img.width)))
    return img


def _image_items(engine, img):
    import numpy as np

    res, _ = engine(np.array(img))
    return [(t, min(p[0] for p in b), min(p[1] for p in b), max(p[0] for p in b), max(p[1] for p in b))
            for b, t, _c in (res or [])], res or []


def _skew_deg(res) -> float:
    """Наклон строк на фото: медиана углов верхних кромок рамок текста."""
    import math

    ang = sorted(math.degrees(math.atan2(b[1][1] - b[0][1], b[1][0] - b[0][0])) for b, _t, _c in res
                 if b[1][0] - b[0][0] > 60)
    return ang[len(ang) // 2] if ang else 0.0


def photo_lines(path: str):
    """Строки таблицы с фото листа (jpg / png …): распознавание, при наклоне больше 1° — поворот и повторное чтение."""
    engine = _rapid_engine()
    img = _open_image(path)
    items, res = _image_items(engine, img)
    a = _skew_deg(res)
    if abs(a) > 1.0:
        img = img.rotate(a, expand=True, fillcolor=(255, 255, 255))
        items, res = _image_items(engine, img)
    return table_lines(items, img.width, img.height, photo=True)


def _rapid_lines(path: str):
    """Строки таблицы из скана через rapidocr (рамки с координатами). None — rapidocr не установлен."""
    try:
        engine = _rapid_engine()
    except Exception:  # noqa: BLE001 — не установлен
        return None
    import numpy as np
    import pypdfium2

    pdf, lines = pypdfium2.PdfDocument(path), []
    for i in range(min(len(pdf), 10)):
        img = pdf[i].render(scale=300 / 72).to_pil().convert("RGB")
        res, _ = engine(np.array(img))
        items = [(t, min(p[0] for p in b), min(p[1] for p in b), max(p[0] for p in b), max(p[1] for p in b))
                 for b, t, _c in (res or [])]
        lines += table_lines(items, img.width, img.height)
    return lines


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


def _ed(a: str, b: str) -> int:
    """Расстояние Левенштейна (короткие строки)."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _fuzzy_order(line: str, key: str):
    """Номер заказа, прочитанный с ошибками («25075707», «25296101» вместо «25075/01»): (конец токена) или None.
    Только в режиме одного проекта: цифры заказа и части — не более двух ошибок вместе, косая могла стать цифрой."""
    order, _, frac = key.partition("/")
    fd = re.sub(r"\D", "", frac)
    for m in re.finditer(r"\S+", line):
        d = re.sub(r"\D", "", m.group(0))
        if len(d) < 6 or len(d) > len(order) + len(fd) + 1:
            continue
        tail = d[5:]
        best = min((_ed(tail, fd), _ed(tail[1:], fd) if len(tail) > len(fd) else 9))
        if _ed(d[:5], order) + best <= 2 and _ed(d[:5], order) <= 1:
            return m.end()
    return None


def known_projects() -> dict:
    """{«25105/1.2»: Project} — части проектов, у которых есть работа пилы (П)."""
    from .models import Component, ComponentOperation, Product, Project

    ids = {pid for (pid,) in (Project.query.session.query(Product.project_id)
                              .join(Component, Component.product_id == Product.id)
                              .join(ComponentOperation, ComponentOperation.component_id == Component.id)
                              .filter(ComponentOperation.code == "П").distinct())}
    return {p.number.split()[0]: p for p in Project.query.filter(Project.id.in_(ids)).all() if p.number}


def candidates(parsed: list, projects: dict, fuzzy: bool = False) -> list:
    """Строки-кандидаты из текста сканов: {n, file, line, proj, pos, heat, grade, doubt}.
    Позиция — числа сразу после номера заказа («63», «172,194»); плавка — в той же строке после позиции, иначе в одной из
    двух следующих строк (рукопись распознаётся с колонками вперемешку — тогда пометка «плавка на другой строке»)."""
    regs = [(k, r) for k, r in ((k, _proj_regex(k)) for k in projects) if r]
    out, n = [], 0
    for pdf in parsed:
        lines = pdf.get("lines") or []
        for i, line in enumerate(lines):
            line, _, extra = line.partition(" § ")
            size, _, issued = extra.partition(" § ")
            for key, rx in regs:
                m = rx.search(line)
                end, start, fz = (m.end(), m.start(), "") if m else (None, 0, "")
                if m is None and fuzzy:  # режим одного проекта: заказ, прочитанный с ошибками
                    end = _fuzzy_order(line, key)
                    start, fz = (end or 0) - 8, "заказ в скане распознан неточно"
                if end is None:
                    continue
                rest = line[end:]
                pm = POS_RE.match(rest)
                pos = re.sub(r"\s+", "", pm.group(1)).replace(".", ",").replace(";", ",") if pm else ""
                tail = rest[pm.end():] if pm else rest
                hm = HEAT_RE.search(tail)
                doubt = fz
                if not hm:
                    for nxt in lines[i + 1:i + 3]:
                        hm = HEAT_RE.search(nxt)
                        if hm:
                            doubt = "; ".join(x for x in (fz, "плавка на другой строке") if x)
                            break
                gm = GRADE_RE.search(line[:max(start, 0)]) or (GRADE_RE.search(lines[i - 1]) if i else None)
                grade = ""
                if gm:
                    g = re.sub(r"\D", "", gm.group(1))
                    grade = f"1.{g[1:]}"  # «7.4301» (распознана 1 как 7) → 1.4301
                n += 1
                out.append({"n": n, "file": pdf["name"], "line": line[:160], "proj": key, "pos": pos,
                            "heat": hm.group(1) if hm else "", "grade": grade, "doubt": doubt,
                            "size": size.strip(), "issued": issued.strip()})
                break
    return out


def _fix_positions(rows: list, by_n: dict, xls_plan) -> list:
    """Позиция из скана, которой нет в проекте («413», «758» — рукопись: 1 прочитана как 4 или 7, запятая потеряна):
    подбираем позиции пилы с отличием в одну цифру, у которых сходится диаметр из «Материал, размер» листа и длина детали
    не больше «Выданного остатка» (решение владельца 05.12.2026: сравнивать с длиной). Подобранные — с пометкой, решает человек."""
    from .models import Component, ComponentOperation, Product
    from .production import parse_blank

    out = []
    for r in rows:
        m = re.match(r"нет позиции Nr ком\. (\d+)$", r.get("why") or "")
        c = by_n.get(r["n"], {})
        if not (m and r.get("project_id")):
            out.append(r)
            continue
        nr = m.group(1)
        d = next((int(x) for x in re.findall(r"\d+", c.get("size", "")) if 4 <= int(x) <= 200), None)
        iss = next((float(x) for x in re.findall(r"\d+", c.get("issued", "")) if int(x) >= 50), None)
        ops = (ComponentOperation.query.join(Component).join(Product)
               .filter(Product.project_id == r["project_id"], ComponentOperation.code == "П").all())
        alts = []
        for o in ops:
            cn = str(o.component.nr).strip()
            if cn == nr or _ed(cn, nr) != 1 or len(cn) != len(nr):
                continue
            mat = o.component.material or ""
            if d is not None and not re.search(r"(?<!\d)%d(?!\d)" % d, mat):
                continue
            ln = parse_blank(o.component.blank)[0]
            if iss is not None and isinstance(ln, float) and ln > iss:
                continue
            alts.append(cn)
        if not alts:
            out.append(r)
            continue
        why = f"позиция {nr} в скане → {{}} (подобрана: одна цифра иначе, диаметр {d or '?'}, длина детали не больше остатка {int(iss) if iss else '?'})"
        for a in alts:
            for rr in xls_plan([{"n": r["n"], "date": "", "grade": r["grade"], "mat": "", "proj": r["proj"], "pos": a,
                                  "heat": r["heat"], "checked": "предпросмотр", "doubt": "", "file": "", "page": ""}])["rows"]:
                rr["why"] = (rr.get("why") + "; " if rr.get("why") else "") + why.format(a)
                out.append(rr)
    return out


def plan(parsed: list, only: str = None) -> dict:
    """Кандидаты → строки предпросмотра (сопоставление с позициями пилы — `saw_xls.plan`); все требуют «да» человека.
    only — номер части проекта («25075/01»): искать только его (кнопка в карточке проекта)."""
    from .saw_xls import plan as xls_plan

    projs = known_projects()
    if only:
        projs = {k: v for k, v in projs.items() if k == only}
    cands = candidates(parsed, projs, fuzzy=bool(only))
    by_n = {c["n"]: c for c in cands}
    rows = xls_plan([{"n": c["n"], "date": "", "grade": c["grade"], "mat": "", "proj": c["proj"], "pos": c["pos"],
                      "heat": c["heat"], "checked": "предпросмотр", "doubt": c["doubt"], "file": c["file"], "page": ""}
                     for c in cands])["rows"]
    rows = _fix_positions(rows, by_n, xls_plan)
    out = []
    for r in rows:
        c = by_n.get(r["n"], {})
        extra = {"file": c.get("file", ""), "line": c.get("line", ""), "doubt": c.get("doubt", "")}
        if r["op_id"] and (not r["why"] or r["why"].startswith("марка:") or "подобрана" in r["why"]):  # позиция пилы найдена — решает человек
            have = [h.strip() for h in (r["current"] or "").split(";") if h.strip()]
            action = "уже есть" if r["heat"] in have else ("добавить" if have else "записать")
            doubt = "; ".join(x for x in (r["why"], extra["doubt"]) if x)  # марка из скана могла быть распознана неверно
            out.append({**r, **extra, "ok": False, "suggest": True, "track": 0, "action": action, "doubt": doubt,
                        "why": doubt})
        else:
            out.append({**r, **extra, "suggest": False})
    return {"rows": out, "n_cand": len(cands)}
