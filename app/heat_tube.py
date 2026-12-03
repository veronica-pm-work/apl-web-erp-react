"""Номера плавок из отчётов трубного лазера (PDF) → «Номер плавки» в ведомости участка «Трубный лазер» (02.12.2026).

Отчёт CypNest «Информация о вложении» сохранён КАРТИНКОЙ (текста в PDF нет), поэтому читаем его распознаванием
текста (Tesseract OCR, rus+eng, 300 dpi). Если Tesseract не установлен — файл попадает в отчёт «не прочитан» с
подсказкой, ничего не записывается. Текстовый PDF (если такой появится) читается без OCR.

Правила:
1. Название раскроя вверху: «заказ-часть материал размер H-плавка», например «25075-01 1,4301 60,3X2,6 H-53398»
   → часть 25075/01, материал 1.4301, размер 60,3×2,6, плавка 53398 (после «H-»; кириллическая «Н» — тоже).
2. Детали под таблицей: «25075-01_187 | 1 | 92,00mm» → Nr ком. 187, длина 92 мм (имя может быть «26086-02-42»).
3. Плавка детали — плавка её трубы. В отчёте несколько разных плавок — трубу детали по распознанному тексту не
   определить надёжно: деталям пишутся все плавки отчёта через «; » (в предпросмотре это видно).
4. Позиция ведомости (работа ТЛ, тот же Nr ком.) совпадает, если в её материале есть материал и все числа размера
   отчёта, а длина «L=…» заготовки равна длине детали (допуск 2 мм); иначе — не записывается, в отчёте — почему.
5. В ячейке уже другая плавка — не затирать, добавить через «; ». Сначала предпросмотр, запись — кнопкой «Записать».
Записывает та же функция, что и для листа: app.heat_pdf.apply.
"""
import os
import re
import shutil
import subprocess
import tempfile

TOL = 2.0
TOL_NEAR = 10.0  # длина шире допуска, но не больше — предлагается человеку (03.12.2026)
HEAT_RE = re.compile(r"(?<![A-Za-z0-9])[HНн]\s*-\s*([A-Za-z0-9./]{3,})")
# «25075-01 1,4301 60,3X2,6 H-53398»: заказ-часть, описание трубы (материал, размер), плавка
# в отчётах с несколькими трубами после плавки в той же строке идут длина трубы, остаток, % использования — конец строки не требуем
TITLE_RE = re.compile(r"(\d{5})-(\d+(?:\.\d+)?)\s+(.+?)\s+[HНн]\s*-\s*([A-Za-z0-9./]{3,}?)\.?(?=\s|$)", re.M)
# «25075-01_187   1   92,00mm»: деталь, количество, длина
# длина печатается с двумя знаками («92,00mm»); OCR часто путает «mm» («92,007») — «mm» не требуем
# количество OCR иногда теряет («25075-01_187 92.00mm») — тогда оно необязательно
# OCR: пробел после «_» («25075-01_ 180»), «+» между номерами («39+47»), потерянная запятая длины («197 00mm»)
PART_RE = re.compile(r"(\d{5})-(\d+(?:\.\d+)?)[_-]\s?(\d+(?:[-+]\d+)*)(?:\s+(\d+))?\s+(\d+[.,]\d{2}|\d+\s\d{2}(?=\s*(?:mm|тт|мм)))")
# «25075-01250 1 955,00mm» — OCR потерял разделитель после части (две цифры части + номер)
PART_GLUE_RE = re.compile(r"^(\d{5})-(\d{2})(\d{1,3})\s+(\d+)\s+(\d+[.,]\d{2})")
GRADE_RE = re.compile(r"\d[.,]\d{4}")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")


class OcrMissing(RuntimeError):
    pass


def _f(s) -> float:
    return float(str(s).replace(",", "."))


def _tesseract() -> str:
    cmd = os.environ.get("TESSERACT_CMD", "").strip().strip('"')
    if cmd and not (os.path.isfile(cmd) or shutil.which(cmd)):
        cmd = ""  # 03.12.2026: путь из .env неверный — раньше это давало «FileNotFoundError: [WinError 2]»
    cmd = cmd or shutil.which("tesseract") or ""
    if not cmd:
        for guess in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
            if os.path.isfile(guess):
                return guess
    if not cmd:
        raise OcrMissing("для чтения отчётов-картинок нужен Tesseract OCR (на Windows — установщик UB-Mannheim, "
                         "путь можно задать в .env: TESSERACT_CMD=C:\\Program Files\\Tesseract-OCR\\tesseract.exe)")
    return cmd


_RAPID = None


def _rapid_text(png_path: str):
    """Запасное распознавание без Tesseract: библиотека rapidocr-onnxruntime (pip install -r requirements-ocr.txt).
    Читает цифры и латиницу (для номеров плавок и деталей достаточно). None — библиотеки нет."""
    global _RAPID
    try:
        if _RAPID is None:
            from rapidocr_onnxruntime import RapidOCR

            _RAPID = RapidOCR()
    except Exception:  # noqa: BLE001 — не установлена
        return None
    res, _ = _RAPID(png_path)
    items = sorted(res or [], key=lambda r: (r[0][0][1], r[0][0][0]))
    lines, cur, y = [], [], None
    for box, txt, _conf in items:
        yy, h = (box[0][1] + box[2][1]) / 2, abs(box[2][1] - box[0][1])
        if y is None or abs(yy - y) > h * 0.6:
            if cur:
                lines.append(cur)
            cur, y = [(box[0][0], txt)], yy
        else:
            cur.append((box[0][0], txt))
    if cur:
        lines.append(cur)
    return "\n".join(" ".join(t for _, t in sorted(line)) for line in lines)


def _ocr(path: str) -> str:
    import pypdfium2

    try:
        cmd = _tesseract()
    except OcrMissing as exc:
        return _ocr_rapid(path, exc)
    pdf = pypdfium2.PdfDocument(path)
    out = []
    with tempfile.TemporaryDirectory() as td:
        for i in range(min(len(pdf), 10)):
            png = os.path.join(td, f"p{i}.png")
            pdf[i].render(scale=300 / 72).to_pil().convert("L").save(png)
            for lang in ("rus+eng", "eng"):  # нет русского языка в установке — достаточно английского
                try:
                    r = subprocess.run([cmd, png, "stdout", "-l", lang, "--psm", "6"], capture_output=True, text=True,
                                       timeout=90, encoding="utf-8", errors="replace")
                except OSError as exc:  # Tesseract не запускается — пробуем rapidocr
                    return _ocr_rapid(path, OcrMissing(f"Tesseract не запускается ({exc})"))
                if r.returncode == 0:
                    out.append(r.stdout)
                    break
            else:
                raise OcrMissing("Tesseract не смог прочитать страницу: " + (r.stderr or "").strip()[:200])
    return "\n".join(out)


def _ocr_rapid(path: str, missing: OcrMissing) -> str:
    import pypdfium2

    pdf = pypdfium2.PdfDocument(path)
    out = []
    with tempfile.TemporaryDirectory() as td:
        for i in range(min(len(pdf), 10)):
            png = os.path.join(td, f"p{i}.png")
            pdf[i].render(scale=200 / 72).to_pil().convert("RGB").save(png)
            text = _rapid_text(png)
            if text is None:
                raise OcrMissing(str(missing) + ". Или без Tesseract: pip install -r requirements-ocr.txt")
            out.append(text)
    return "\n".join(out)


def _text(path: str) -> tuple:
    """(текст, из_ocr). Сначала текстовый слой PDF, если пуст — OCR."""
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    if TITLE_RE.search(text) or PART_RE.search(text):
        return text, False
    return _ocr(path), True


def parse_text(text: str, name: str) -> dict:
    """{name, title, proj, desc, heats, parts: [{raw, proj, nrs, length, heat}], error} из текста отчёта."""
    res = {"name": name, "title": "", "proj": "", "desc": "", "heats": [], "parts": [], "error": ""}
    text = text.replace("\u00a0", " ")
    heats, cur, cur_desc = [], "", ""
    for line in text.splitlines():
        line = line.strip(" |[](){}")
        m = TITLE_RE.search(line)
        if m and not PART_RE.search(line):
            if not res["title"]:
                res.update(title=line, proj=f"{m.group(1)}/{m.group(2)}", desc=m.group(3))
            cur, cur_desc = m.group(4), m.group(3)  # у каждой трубы отчёта свой материал и размер (03.12.2026)
            if cur not in heats:
                heats.append(cur)
            continue
        line = re.sub(r"^(\d{3}) (\d{2}-\d{2})", r"\1\2", line)  # «250 75-01-61» — OCR вставил пробел в номер заказа
        pm = PART_RE.search(line)
        gm = None if pm else PART_GLUE_RE.match(line)
        if pm:
            res["parts"].append({"raw": f"{pm.group(1)}-{pm.group(2)}_{pm.group(3)}", "proj": f"{pm.group(1)}/{pm.group(2)}",
                                 "nrs": re.split(r"[-+]", pm.group(3)), "length": _f(pm.group(5).replace(" ", ",")), "heat": cur,
                                 "desc": cur_desc})
        elif gm:
            res["parts"].append({"raw": f"{gm.group(1)}-{gm.group(2)}_{gm.group(3)}", "proj": f"{gm.group(1)}/{gm.group(2)}",
                                 "nrs": [gm.group(3)], "length": _f(gm.group(5)), "heat": cur, "desc": cur_desc})
    # OCR путает символы: плавка со строчными буквами внутри («2Add4») — не плавка, лучше впишут вручную, чем запишем чужую
    bad = [h for h in heats if re.search(r"[a-z]", h)]
    heats = [h for h in heats if h not in bad]
    if bad:  # детали трубы с сомнительной плавкой не записываем, но говорим об этом в отчёте
        res["warn"] = (f"плавка прочитана неуверенно ({', '.join(bad)}) — детали этой трубы пропущены: "
                       + ", ".join(p["raw"] for p in res["parts"] if p["heat"] in bad) + "; впишите вручную, сверив с бумагой")
        res["parts"] = [p for p in res["parts"] if p["heat"] not in bad]
    if not heats and not bad:  # плавка не распозналась в тексте — из имени файла («… H-53398.pdf»)
        m = HEAT_RE.search(os.path.splitext(name)[0].replace("_", " "))
        if m:
            heats = [m.group(1)]
    res["heats"] = heats
    if not res["title"] and res["parts"]:
        p = res["parts"][0]
        res["proj"] = p["proj"]
    if not res["parts"] and res.get("warn"):
        res["error"] = res.pop("warn")
    elif not res["parts"]:
        res["error"] = "в отчёте не найдено ни одной детали вида «25075-01_187 … 92,00mm»"
    elif not heats:
        res["error"] = "не найдена плавка (после «H-» в названии раскроя)"
    return res


def parse_pdf(path: str, name: str) -> dict:
    res = {"name": name, "title": "", "proj": "", "desc": "", "heats": [], "parts": [], "error": ""}
    try:
        text, ocr = _text(path)
    except OcrMissing as exc:
        res["error"] = str(exc)
        return res
    except Exception as exc:  # noqa: BLE001 — битый файл: в отчёт
        res["error"] = f"не удалось прочитать PDF ({type(exc).__name__}: {exc})"[:400]
        return res
    res = parse_text(text, name)
    res["ocr"] = ocr
    return res


def _yxy_xml(data: bytes) -> bytes:
    """CypTube пишет теги-номера (`<0 Handle="1805"/>`) — для XML это ошибка; переименовываем `<0` в `<n0`."""
    return re.sub(r"<(/?)(\d)", r"<\1n\2", data.decode("utf-8", "replace")).encode("utf-8")


def parse_yxy(path: str, name: str) -> dict:
    """Файл раскроя CypTube (.yxy — zip с XML, 03.12.2026): трубы с плавками и детали с Nr ком. читаются из самого файла,
    без распознавания. Труба — «25097-01 1.4462 60.33x3.91 H-277375», деталь — «25097-01-9». Длина детали лежит в двоичной
    части файла и не читается (length=None, длина в ведомости не сверяется). Деталь → трубы той же толщины стенки; если труб
    такого размера несколько (две плавки) — плавки через «; », в предпросмотре это видно. Если у одной толщины разные
    размеры труб — деталь пропускается с пояснением."""
    import xml.etree.ElementTree as ET
    import zipfile

    res = {"name": name, "title": "", "proj": "", "desc": "", "heats": [], "parts": [], "error": "", "format": "yxy"}
    try:
        with zipfile.ZipFile(path) as z:
            por = ET.fromstring(_yxy_xml(z.read("Portions/content.xml")))
            seg = ET.fromstring(_yxy_xml(z.read("Segments/content.xml")))
    except Exception as exc:  # noqa: BLE001 — не CypTube / битый файл: в отчёт
        res["error"] = f"не удалось прочитать файл CypTube ({type(exc).__name__})"[:300]
        return res
    wall_of = {}
    for ts in seg.iter("TubeSegment"):
        cs = ts.find("CrossSection")
        if cs is not None and ts.get("Handle") and cs.get("ThickNess"):
            wall_of[ts.get("Handle")] = _f(cs.get("ThickNess"))
    tubes = []
    for nt in por.iter("NestedTube"):
        m = TITLE_RE.search(nt.get("Name", ""))
        if not m:
            continue
        desc = m.group(3)
        nums = NUM_RE.findall(GRADE_RE.sub(" ", desc).replace(",", "."))
        tubes.append({"desc": desc, "heat": m.group(4), "wall": _f(nums[-1]) if nums else None,
                      "proj": f"{m.group(1)}/{m.group(2)}"})
    if not tubes:
        res["error"] = "в файле CypTube не найдено ни одной трубы вида «25097-01 1.4462 60.33x3.91 H-277375»"
        return res
    res.update(title=f"{tubes[0]['proj'].replace('/', '-')} (CypTube)", proj=tubes[0]["proj"],
               heats=list(dict.fromkeys(t["heat"] for t in tubes)))
    warns, seen = [], set()
    for np_ in por.iter("NestPart"):
        pm = re.fullmatch(r"(\d{5})-(\d+(?:\.\d+)?)[_-](\d+(?:[-+]\d+)*)(?:_.*)?", (np_.get("Name") or "").strip())  # «…_已编辑» — «изменено» из CypTube
        if not pm or pm.group(0) in seen:
            continue
        seen.add(pm.group(0))
        walls = {wall_of[s.get("Handle")] for s in np_.iter("Seg") if s.get("Handle") in wall_of}
        cand = [t for t in tubes if t["wall"] is not None and any(abs(t["wall"] - w) <= 0.01 for w in walls)]
        if not cand and len({t["desc"] for t in tubes}) == 1:  # профиль без стенки («UPN80 1.4307»): труба в файле одна
            cand = list(tubes)
        descs = list(dict.fromkeys(t["desc"] for t in cand))
        raw = f"{pm.group(1)}-{pm.group(2)}_{pm.group(3)}"
        if len(descs) != 1:
            warns.append(f"{raw}: " + ("труба с такой стенкой не найдена" if not descs else "трубы разных размеров с одной стенкой — не определить"))
            continue
        res["parts"].append({"raw": raw, "proj": f"{pm.group(1)}/{pm.group(2)}", "nrs": re.split(r"[-+]", pm.group(3)),
                             "length": None, "desc": descs[0],
                             "heat": "; ".join(dict.fromkeys(t["heat"] for t in cand))})
    if warns:
        res["warn"] = "не определена труба детали: " + "; ".join(warns)
    if not res["parts"]:
        res["error"] = res.pop("warn", "") or "в файле CypTube не найдено ни одной детали вида «25097-01-9»"
    return res


def _norm_nums(text: str) -> set:
    return {round(_f(x), 2) for x in NUM_RE.findall((text or "").replace(",", "."))}


def _desc_check(desc: str, comp):
    """Материал и размер отчёта есть в материале позиции? → [что не совпало]."""
    mat = " ".join(filter(None, [comp.material, comp.name, getattr(comp, "mat_note", "")]))
    mat_n = mat.replace(",", ".").replace("×", "*").replace("х", "x").replace("Х", "X")  # 03.12.2026: «60,3X2,6» = «60.3*2.6»
    why = []
    for g in GRADE_RE.findall(desc):
        if g.replace(",", ".") not in mat_n:
            why.append(f"материал: в PDF {g.replace(',', '.')}, в ведомости «{comp.material or '—'}»")
    rest = GRADE_RE.sub(" ", desc)
    want = _norm_nums(rest)
    have = _norm_nums(re.sub(r"EN\s*\d+(?:[-–]\d+)?", " ", GRADE_RE.sub(" G ", mat_n)))  # без марки и номера стандарта («EN1.4462 33.4*3.38» — размер не съедается)
    miss = sorted(x for x in want if x not in have)
    if miss:
        why.append("размер: в PDF " + rest.strip() + f" (нет {', '.join(f'{x:g}' for x in miss)}), в ведомости «{comp.material or '—'}»")
    return why


# соседние марки (03.12.2026): 304 / 304L, 316 / 316L — отличаются одной буквой, трубу часто путают
NEAR_GRADES = ({"1.4301", "1.4306", "1.4307"}, {"1.4401", "1.4404"})


def _only_near_grade(desc: str, comp) -> bool:
    """Марка из PDF не найдена в материале позиции, но в материале есть СОСЕДНЯЯ марка (304 ↔ 304L, 316 ↔ 316L)."""
    mat = " ".join(filter(None, [comp.material, comp.name, getattr(comp, "mat_note", "")])).replace(",", ".")
    have = {g.replace(",", ".") for g in GRADE_RE.findall(mat)}
    miss = [g.replace(",", ".") for g in GRADE_RE.findall(desc) if g.replace(",", ".") not in mat]
    return bool(miss) and all(any(g in grp and have & grp for grp in NEAR_GRADES) for g in miss)


def _only_wall_differs(desc: str, comp) -> bool:
    """В размере отчёта не хватает не больше одного числа и это не диаметр (наибольшее число размера): обычно толщина стенки."""
    rest = re.sub(r"[A-Za-z]+\d+[A-Za-z0-9]*", " ", GRADE_RE.sub(" ", desc))  # без марок вида 1,4301 и P235GH
    want = _norm_nums(rest)
    if not want:
        return True
    mat = " ".join(filter(None, [comp.material, comp.name, getattr(comp, "mat_note", "")]))
    mat = mat.replace(",", ".").replace("×", "*")
    have = _norm_nums(re.sub(r"EN\s*\d+(?:[-–]\d+)?", " ", re.sub(r"[A-Za-z]+\d+[A-Za-z0-9]*", " ", GRADE_RE.sub(" ", mat))))
    miss = [x for x in want if x not in have]
    return len(miss) <= 1 and max(want) not in miss


DIR_SETTING = "tube.heat_dir"
CACHE_FILE = "heattube_cache.json"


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


def scan_paths(root: str, project) -> list:
    """Файлы раскроя труб (.yxy и PDF) папки и подпапок для части проекта (05.12.2026, «Плавки из папки» трубного лазера):
    те, в имени которых есть номер заказа («25075-01», «25075_01», «25075/01», «2507501»); если по имени нет ничего —
    все .yxy (они читаются быстро, без распознавания)."""
    import os

    order, _, frac = project.number.split()[0].partition("/")
    rx = re.compile(r"(?<!\d)" + re.escape(order) + r"\D?" + re.escape(frac or "") + r"(?!\d)")
    allp = []
    for base, _dirs, files in os.walk(root):
        allp += [os.path.join(base, n) for n in sorted(files) if n.lower().endswith((".pdf", ".yxy"))]
    named = [x for x in allp if rx.search(os.path.basename(x))]
    return named or [x for x in allp if x.lower().endswith(".yxy")]


def parse_any(path: str, name: str) -> dict:
    """Разбор файла папки по расширению: .yxy — CypTube без распознавания, остальное — PDF (текст или распознавание)."""
    return parse_yxy(path, name) if name.lower().endswith(".yxy") else parse_pdf(path, name)


def plan(project, parsed: list) -> dict:
    """{rows: [{file, raw, nr, op_id, code, heat, current, ok, why, action}], skipped_files: [(файл, причина)]}."""
    from .blanks import _ops

    by_nr = {}
    for op in _ops(("ТЛ",), [project.id]):
        by_nr.setdefault(str(op.component.nr).strip().lstrip("0") or "0", []).append(op)
    pnum = project.number.split()[0]
    rows, skipped, done, read = [], [], set(), []
    for pdf in parsed:
        if pdf["error"]:
            skipped.append((pdf["name"], pdf["error"]))
            continue
        read.append({"name": pdf["name"], "title": pdf["title"] or "—", "desc": ", ".join(dict.fromkeys(p.get("desc") or pdf.get("desc") or "—" for p in pdf["parts"])) or "—",
                     "heats": ", ".join(pdf["heats"]) or "—", "parts": ", ".join(f"{p['raw']} ({p['length']:g} мм)" if p.get("length") is not None else p["raw"] for p in pdf["parts"])})
        mine = [p for p in pdf["parts"] if p["proj"] == pnum]
        other = len(pdf["parts"]) - len(mine)
        if not mine:
            skipped.append((pdf["name"], f"в отчёте {pdf['title'] or pdf['proj']} нет деталей проекта {pnum}"))
            continue
        if other:
            skipped.append((pdf["name"], f"в отчёте ещё {other} дет. других проектов — пропущены"))
        if pdf.get("warn"):
            skipped.append((pdf["name"], pdf["warn"]))
        many = len(pdf["heats"]) > 1
        for part in mine:
            # у каждой трубы в отчёте своя плавка, детали идут под её строкой; общий список — только если связь не распознана
            heat = part["heat"] or ("; ".join(pdf["heats"]) if many else (pdf["heats"][0] if pdf["heats"] else ""))
            for nr in part["nrs"]:
                ops = by_nr.get(nr.lstrip("0") or "0", [])
                base = {"file": pdf["name"], "raw": part["raw"], "nr": nr, "heat": heat, "op_id": None, "code": "",
                        "ok": False, "action": ""}
                if not ops:
                    rows.append({**base, "why": f"нет позиции Nr ком. {nr} с работой ТЛ в ведомости"})
                    continue
                for op in ops:
                    comp = op.component
                    desc = part.get("desc") or pdf["desc"]
                    why = _desc_check(desc, comp) if desc else []
                    lens = [_f(x) for x in NUM_RE.findall((comp.blank or "").replace(",", "."))]
                    plen = part.get("length")  # из файла CypTube (.yxy) длина не читается — не сверяем
                    len_bad = plen is not None and bool(lens) and not any(abs(x - plen) <= TOL for x in lens)
                    len_near = plen is not None and bool(lens) and any(abs(x - plen) <= TOL_NEAR for x in lens)
                    if len_bad:
                        why.append(f"длина: в ведомости «{comp.blank}», в PDF {part['length']:g} мм (допуск {TOL:g} мм)")
                    track = 0
                    if (why and desc and any(w.startswith("материал") for w in why) and not any(w.startswith("размер") for w in why)
                            and (not len_bad or len_near) and _only_near_grade(desc, comp)):
                        track = 5  # размер и длина те же, марка соседняя (304/304L) — предлагаем, решает человек
                    elif why and desc and not any(w.startswith("материал") for w in why) and (not len_bad or len_near):
                        # материал (марка) совпал, Nr совпал; расходятся размер (одно число, но не диаметр) и/или длина чуть шире допуска
                        if _only_wall_differs(desc, comp):
                            track = 2 if any(w.startswith("размер") for w in why) else 3
                    if why and not track:
                        track = 6  # позиция по Nr есть, но материал / размер / длина расходятся с ведомостью — решает оператор
                    cur = op.record.heat_no if op.record else ""
                    have = [h.strip() for h in (cur or "").split(";") if h.strip()]
                    action = ""
                    if not why:
                        if (op.id, heat) in done:
                            continue
                        done.add((op.id, heat))
                        action = "уже есть" if all(h in have for h in heat.split("; ")) else ("добавить" if have else "записать")
                    elif track:
                        action = "уже есть" if all(h in have for h in heat.split("; ")) else ("добавить" if have else "записать")
                    rows.append({**base, "op_id": op.id, "code": comp.code, "current": cur, "ok": not why,
                                 "why": "; ".join(why), "action": action, "many": many, "track": track, "suggest": bool(track)})
    return {"rows": rows, "skipped_files": skipped, "read": read}
