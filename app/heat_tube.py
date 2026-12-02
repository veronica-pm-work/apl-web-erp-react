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
HEAT_RE = re.compile(r"(?<![A-Za-z0-9])[HНн]\s*-\s*([A-Za-z0-9./]{3,})")
# «25075-01 1,4301 60,3X2,6 H-53398»: заказ-часть, описание трубы (материал, размер), плавка
TITLE_RE = re.compile(r"(\d{5})-(\d+(?:\.\d+)?)\s+(.+?)\s+[HНн]\s*-\s*([A-Za-z0-9./]{3,})\s*$", re.M)
# «25075-01_187   1   92,00mm»: деталь, количество, длина
# длина печатается с двумя знаками («92,00mm»); OCR часто путает «mm» («92,007») — «mm» не требуем
PART_RE = re.compile(r"(\d{5})-(\d+(?:\.\d+)?)[_-](\d+(?:-\d+)*)\s+(\d+)\s+(\d+[.,]\d{2})")
GRADE_RE = re.compile(r"\d[.,]\d{4}")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")


class OcrMissing(RuntimeError):
    pass


def _f(s) -> float:
    return float(str(s).replace(",", "."))


def _tesseract() -> str:
    cmd = os.environ.get("TESSERACT_CMD", "").strip().strip('"') or shutil.which("tesseract") or ""
    if not cmd:
        for guess in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
            if os.path.isfile(guess):
                return guess
    if not cmd:
        raise OcrMissing("для чтения отчётов-картинок нужен Tesseract OCR (на Windows — установщик UB-Mannheim, "
                         "путь можно задать в .env: TESSERACT_CMD=C:\\Program Files\\Tesseract-OCR\\tesseract.exe)")
    return cmd


def _ocr(path: str) -> str:
    import pypdfium2

    cmd = _tesseract()
    pdf = pypdfium2.PdfDocument(path)
    out = []
    with tempfile.TemporaryDirectory() as td:
        for i in range(min(len(pdf), 10)):
            png = os.path.join(td, f"p{i}.png")
            pdf[i].render(scale=300 / 72).to_pil().convert("L").save(png)
            for lang in ("rus+eng", "eng"):  # нет русского языка в установке — достаточно английского
                r = subprocess.run([cmd, png, "stdout", "-l", lang, "--psm", "6"], capture_output=True, text=True,
                                   timeout=90, encoding="utf-8", errors="replace")
                if r.returncode == 0:
                    out.append(r.stdout)
                    break
            else:
                raise OcrMissing("Tesseract не смог прочитать страницу: " + (r.stderr or "").strip()[:200])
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
    heats, cur = [], ""
    for line in text.splitlines():
        line = line.strip(" |[](){}")
        m = TITLE_RE.search(line)
        if m and not PART_RE.search(line):
            if not res["title"]:
                res.update(title=line, proj=f"{m.group(1)}/{m.group(2)}", desc=m.group(3))
            cur = m.group(4)
            if cur not in heats:
                heats.append(cur)
            continue
        pm = PART_RE.search(line)
        if pm:
            res["parts"].append({"raw": f"{pm.group(1)}-{pm.group(2)}_{pm.group(3)}", "proj": f"{pm.group(1)}/{pm.group(2)}",
                                 "nrs": pm.group(3).split("-"), "length": _f(pm.group(5)), "heat": cur})
    if not heats:  # плавка не распозналась в тексте — из имени файла («… H-53398.pdf»)
        m = HEAT_RE.search(name.replace("_", " "))
        if m:
            heats = [m.group(1)]
    res["heats"] = heats
    if not res["title"] and res["parts"]:
        p = res["parts"][0]
        res["proj"] = p["proj"]
    if not res["parts"]:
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
        res["error"] = f"не удалось прочитать PDF ({type(exc).__name__})"
        return res
    res = parse_text(text, name)
    res["ocr"] = ocr
    return res


def _norm_nums(text: str) -> set:
    return {round(_f(x), 2) for x in NUM_RE.findall((text or "").replace(",", "."))}


def _desc_check(desc: str, comp):
    """Материал и размер отчёта есть в материале позиции? → [что не совпало]."""
    mat = " ".join(filter(None, [comp.material, comp.name]))
    mat_n = mat.replace(",", ".")
    why = []
    for g in GRADE_RE.findall(desc):
        if g.replace(",", ".") not in mat_n:
            why.append(f"материал: в PDF {g.replace(',', '.')}, в ведомости «{comp.material or '—'}»")
    rest = GRADE_RE.sub(" ", desc)
    want = _norm_nums(rest)
    have = _norm_nums(re.sub(r"EN\s*\d+(?:[-–]\d+)?", " ", GRADE_RE.sub(" ", mat_n)))  # без марки и номера стандарта
    miss = sorted(x for x in want if x not in have)
    if miss:
        why.append("размер: в PDF " + rest.strip() + f" (нет {', '.join(f'{x:g}' for x in miss)}), в ведомости «{comp.material or '—'}»")
    return why


def plan(project, parsed: list) -> dict:
    """{rows: [{file, raw, nr, op_id, code, heat, current, ok, why, action}], skipped_files: [(файл, причина)]}."""
    from .blanks import _ops

    by_nr = {}
    for op in _ops(("ТЛ",), [project.id]):
        by_nr.setdefault(str(op.component.nr).strip().lstrip("0") or "0", []).append(op)
    pnum = project.number.split()[0]
    rows, skipped, done = [], [], set()
    for pdf in parsed:
        if pdf["error"]:
            skipped.append((pdf["name"], pdf["error"]))
            continue
        mine = [p for p in pdf["parts"] if p["proj"] == pnum]
        other = len(pdf["parts"]) - len(mine)
        if not mine:
            skipped.append((pdf["name"], f"в отчёте {pdf['title'] or pdf['proj']} нет деталей проекта {pnum}"))
            continue
        if other:
            skipped.append((pdf["name"], f"в отчёте ещё {other} дет. других проектов — пропущены"))
        many = len(pdf["heats"]) > 1
        for part in mine:
            heat = "; ".join(pdf["heats"]) if many else (part["heat"] or (pdf["heats"][0] if pdf["heats"] else ""))
            for nr in part["nrs"]:
                ops = by_nr.get(nr.lstrip("0") or "0", [])
                base = {"file": pdf["name"], "raw": part["raw"], "nr": nr, "heat": heat, "op_id": None, "code": "",
                        "ok": False, "action": ""}
                if not ops:
                    rows.append({**base, "why": f"нет позиции Nr ком. {nr} с работой ТЛ в ведомости"})
                    continue
                for op in ops:
                    comp = op.component
                    why = _desc_check(pdf["desc"], comp) if pdf["desc"] else []
                    lens = [_f(x) for x in NUM_RE.findall((comp.blank or "").replace(",", "."))]
                    if lens and not any(abs(x - part["length"]) <= TOL for x in lens):
                        why.append(f"длина: в ведомости «{comp.blank}», в PDF {part['length']:g} мм (допуск {TOL:g} мм)")
                    cur = op.record.heat_no if op.record else ""
                    have = [h.strip() for h in (cur or "").split(";") if h.strip()]
                    action = ""
                    if not why:
                        if (op.id, heat) in done:
                            continue
                        done.add((op.id, heat))
                        action = "уже есть" if all(h in have for h in heat.split("; ")) else ("добавить" if have else "записать")
                    rows.append({**base, "op_id": op.id, "code": comp.code, "current": cur, "ok": not why,
                                 "why": "; ".join(why), "action": action, "many": many})
    return {"rows": rows, "skipped_files": skipped}
