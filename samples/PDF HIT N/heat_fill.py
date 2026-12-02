#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
heat_fill.py — подстановка номеров плавки из PDF-отчётов раскроя в маршрутку Excel.

Что делает:
  1. Берёт все PDF из папки (отчёты лазера «单个报告单»).
  2. В каждом PDF читает строку-название раскроя вида
         25097-05-10-1,4462_3VKV
         заказ-проект-толщина-материал_ПЛАВКА
     и таблицу деталей (25097-05-P168, размеры, количество).
  3. В маршрутке находит строки по «Nr ком.»:
         P168          -> Nr ком. 168
         P99-150-154   -> Nr ком. 99, 150 и 154
  4. Сверяет материал, толщину и габариты и только тогда пишет плавку
     в столбец «Сертификат» (можно сменить через --column).
  5. Сохраняет НОВЫЙ файл (исходный не трогает) и печатает отчёт.

Установка:   pip install pdfplumber openpyxl
Запуск:      python heat_fill.py --pdf-dir "C:\\AI\\APL\\pdf" --xlsx "Infotec.xlsx"
Проверка без записи:  добавить --dry-run
"""
import argparse
import re
import sys
from pathlib import Path

import openpyxl
import pdfplumber
from openpyxl.utils import get_column_letter

DIM_TOL = 2.0  # допуск по габаритам, мм (916 в маршрутке и 915,66 в PDF)

# ---------------------------------------------------------------- PDF --------
TITLE_RE = re.compile(r"(\d{5})-(\d{2})-(\d+(?:[.,]\d+)?)-(\d),(\d{4})_([A-Za-z0-9]+)")
ROW_RE = re.compile(
    r"^(?P<idx>\d+)\s+(?P<name>\d{5}-\d{2}-P\S+)\s+"
    r"(?P<w>\d+,\d+)mm\*(?P<h>\d+,\d+)(?:\s*m){0,2}\s+"
    r"(?P<kg>\d+,\d+)\s*Kg\s+(?P<got>\d+)\s*/\s*(?P<need>\d+)\s*$"
)
CONT_RE = re.compile(r"^(\d+)\s*(?:m{1,2})?$")  # хвост имени, перенесённый на след. строку


def num(s):
    return float(s.replace(",", "."))


def parse_pdf(path):
    """Возвращает dict: order, project, thickness, material, heat, parts[]"""
    lines = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            lines += (page.extract_text() or "").splitlines()

    info = None
    for ln in lines:
        m = TITLE_RE.search(ln)
        if m:
            info = dict(order=m[1], project=m[2], thickness=num(m[3]),
                        material=f"{m[4]}.{m[5]}", heat=m[6], parts=[])
            break
    if not info:
        return None

    for i, ln in enumerate(lines):
        ln = ln.strip()
        # имя детали могло перенестись: "…-P99-150-15 …" + следующая строка "4 m"
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        row = ROW_RE.match(ln)
        if not row:
            continue
        name = row["name"]
        c = CONT_RE.match(nxt)
        if c and re.search(r"\d$", name):
            name += c[1]
        nums = [int(x) for x in re.findall(r"\d+", name.split("-P", 1)[1])]
        info["parts"].append(dict(
            name=name, nrs=nums, w=num(row["w"]), h=num(row["h"]),
            qty=int(row["need"])))
    return info


# -------------------------------------------------------------- Excel --------
def read_project(ws):
    for r in range(1, 15):
        v = ws.cell(r, 1).value
        if isinstance(v, str):
            m = re.search(r"Проект:\s*(\d{5})/(\d{2})", v)
            if m:
                return m[1], m[2]
    return None, None


def find_header(ws, title):
    for r in range(1, 20):
        for c in range(1, ws.max_column + 1):
            if str(ws.cell(r, c).value).strip() == title:
                return r, c
    raise SystemExit(f"Не найден столбец «{title}» в шапке Excel")


def excel_material(text):
    m = re.search(r"EN\s*(\d\.\d{4})", text or "")
    return m[1] if m else None


def excel_thickness(text):
    m = re.search(r"\bs(\d+(?:[.,]\d+)?)\b", text or "")
    return num(m[1]) if m else None


def excel_dims(text):
    """'215*180' -> (215,180);  'Ø140' -> (140,140);  '916*110 - 1шт' -> (916,110)"""
    t = (text or "").replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)\s*\*\s*(\d+(?:\.\d+)?)", t)
    if m:
        return float(m[1]), float(m[2])
    m = re.search(r"[Ø⌀]\s*(\d+(?:\.\d+)?)", t)
    if m:
        return float(m[1]), float(m[1])
    return None


def dims_match(pdf_w, pdf_h, xl):
    if not xl:
        return False
    a, b = sorted((pdf_w, pdf_h))
    c, d = sorted(xl)
    return abs(a - c) <= DIM_TOL and abs(b - d) <= DIM_TOL


# --------------------------------------------------------------- main --------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdf-dir", required=True, help="папка с PDF отчётами раскроя")
    ap.add_argument("--xlsx", required=True, help="маршрутка Excel")
    ap.add_argument("--out", help="куда сохранить (по умолчанию <имя>_плавки.xlsx рядом с исходным)")
    ap.add_argument("--column", default="Сертификат", help="столбец для плавки (по заголовку)")
    ap.add_argument("--dry-run", action="store_true", help="только отчёт, файл не сохранять")
    a = ap.parse_args()

    xlsx = Path(a.xlsx)
    wb = openpyxl.load_workbook(xlsx)
    ws = wb.active
    order, proj = read_project(ws)
    hdr_row, col = find_header(ws, a.column)
    nr_col = find_header(ws, "Nr ком.")[1]
    mat_col = find_header(ws, "Наименование мат.")[1]
    blank_col = find_header(ws, "Заготовка")[1]
    print(f"Маршрутка: проект {order}/{proj}; плавка -> столбец {get_column_letter(col)} «{a.column}»\n")

    rows_by_nr = {}
    for r in range(hdr_row + 1, ws.max_row + 1):
        v = ws.cell(r, nr_col).value
        if isinstance(v, int):
            rows_by_nr.setdefault(v, []).append(r)

    written = skipped = 0
    pdfs = sorted(Path(a.pdf_dir).glob("*.pdf"))
    if not pdfs:
        sys.exit("В папке нет PDF")

    for pdf in pdfs:
        info = parse_pdf(pdf)
        print(f"== {pdf.name}")
        if not info:
            print("   не распознан (нет строки вида 25097-05-10-1,4462_ПЛАВКА)\n")
            continue
        print(f"   {info['order']}/{info['project']}  s{info['thickness']:g}  "
              f"{info['material']}  плавка: {info['heat']}")
        if (info["order"], info["project"]) != (order, proj):
            print(f"   ПРОПУСК: PDF относится к {info['order']}/{info['project']}, "
                  f"а маршрутка к {order}/{proj}\n")
            continue

        for p in info["parts"]:
            for nr in p["nrs"]:
                rows = rows_by_nr.get(nr)
                tag = f"{p['name']} -> Nr {nr}"
                if not rows:
                    print(f"   ✗ {tag}: компонента с таким номером нет в маршрутке")
                    skipped += 1
                    continue
                r = rows[-1]
                mat_txt = ws.cell(r, mat_col).value
                blank = ws.cell(r, blank_col).value
                problems = []
                if excel_material(mat_txt) != info["material"]:
                    problems.append(f"материал {excel_material(mat_txt)} ≠ {info['material']}")
                if excel_thickness(mat_txt) != info["thickness"]:
                    problems.append(f"толщина s{excel_thickness(mat_txt)} ≠ s{info['thickness']:g}")
                if not dims_match(p["w"], p["h"], excel_dims(blank)):
                    problems.append(f"габариты {blank} ≠ {p['w']:g}*{p['h']:g}")
                if problems:
                    print(f"   ✗ {tag} (строка {r}): не совпало — " + "; ".join(problems))
                    skipped += 1
                    continue

                cell = ws.cell(r, col)
                old = str(cell.value).strip() if cell.value else ""
                if info["heat"] in old.split("; "):
                    print(f"   = {tag} (строка {r}): плавка уже стоит")
                    continue
                cell.value = f"{old}; {info['heat']}" if old else info["heat"]
                ref = ws.cell(r, col - 1)
                from copy import copy
                cell.font, cell.alignment = copy(ref.font), copy(ref.alignment)
                cell.border, cell.number_format = copy(ref.border), ref.number_format
                note = " (добавлена к существующей)" if old else ""
                print(f"   ✓ {tag} (строка {r}): {mat_txt.split(' EN')[0]}, {blank} -> {info['heat']}{note}")
                written += 1
        print()

    print(f"Итого: записано {written}, не подставлено {skipped}")
    if not a.dry_run and written:
        out = Path(a.out) if a.out else xlsx.with_name(xlsx.stem + "_плавки.xlsx")
        wb.save(out)
        print(f"Сохранено: {out}")


if __name__ == "__main__":
    main()
