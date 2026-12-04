"""«Progress report» — отчёт заказчику о ходе изготовления по ITP (23.11.2026), по образцу progress-report-blank.

* Один отчёт на ITP (заказ). Позиции — привязанные к ITP маршрутные карты (части проекта 26120-01, -02…).
* Лист отчёта — по заказчику ITP: ANDRITZ (шаги LMS), VALMET (Appendix 14.1) или общий (GENERIC); другие листы не
  показываются. Языки отчёта: английский, русский, эстонский (интерфейс страницы — русский).
* Факт каждого шага по возможности берётся из базы (AUTO): конструктор и передача чертежей (ITP), заказ / приход деталей
  ВК, выполненные работы маршрута, журнал ОТК, пункты ITP и Q-Docu, «Упаковано» / «Отгружено». Плановые даты — из
  «Плановых дат». Всё можно поправить вручную (поправка сильнее данных из базы, отмечается «вручную»).
* Выгрузка — НОВЫЙ файл Excel по образцу Progress_Report_Template_blank (лист Report, лист заказчика, S-curve).
Права: модуль `prg`; правка — колонка `prg.edit` шаблона модуля.
"""
import io
import json
import re
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from .extensions import db
from .fields import can_edit
from .menu import module_required
from .models import Itp, ProgressReport
from .timeutil import to_local

bp = Blueprint("prg", __name__)

# шаги листов: (ключ источника в базе, название EN, вес %)
SHEETS = {
    "andritz": [("design", "Design", 10), ("purchase", "Material Purchasing", 5), ("received", "Materials Received", 5),
                ("manuf", "Manufacturing", 60), ("finish", "Finishing Works", 5), ("final", "Final Inspection", 5),
                ("release", "Release note", 3), ("packing", "Packing", 2),
                ("delivery", "Delivery according delivery term", 5)],
    "valmet": [("pm", "Project management (documentation before manufacturing)", 10),
               ("design", "Engineering (basic / detail)", 10),
               ("purchase", "Purchase of main materials and components", 10),
               ("manuf", "Manufacturing and assembly of main items / stages", 25),
               ("itp", "Quality control / FAT tests / inspections (ITP)", 15),
               ("hold", "ITP hold / witness points", 5), ("final", "Final inspection", 5),
               ("packdel", "Packing and delivery", 10), ("docs", "Documentation deliveries", 10),
               ("erection", "Erection and commissioning (if applicable)", 0)],
    "generic": [("pm", "Project management & pre-manufacturing documents", 5), ("design", "Engineering / design", 10),
                ("purchase", "Material purchasing", 5), ("received", "Materials received", 5),
                ("manuf", "Manufacturing & assembly", 50),
                ("finish", "Finishing works (surface treatment, trial assembly)", 5),
                ("itp", "Quality control / FAT / inspections (ITP)", 5), ("final", "Final inspection", 5),
                ("packing", "Packing", 2), ("delivery", "Delivery acc. to delivery term (Incoterms)", 3),
                ("docs", "Documentation deliveries (QA dossier, IOM)", 5)],
}
SHEET_TITLE = {"andritz": "ANDRITZ — manufacturing progress (LMS Progress tab)",
               "valmet": "VALMET — Supplier Progress Report (Appendix 14.1)",
               "generic": "GENERIC — common progress template"}
LANGS = [("en", "EN"), ("ru", "RU"), ("et", "ET")]
CYCLES = ["Monthly", "Bi-weekly", "Weekly"]

# Переводы шагов и подписей отчёта: EN — ключ; RU и ET — значения
STEP_TR = {
    "Design": ("Проектирование", "Projekteerimine"),
    "Material Purchasing": ("Закупка материалов", "Materjalide hange"),
    "Materials Received": ("Поступление материалов", "Materjalid saabunud"),
    "Manufacturing": ("Изготовление", "Valmistamine"),
    "Finishing Works": ("Финишные работы", "Viimistlustööd"),
    "Final Inspection": ("Финальная инспекция", "Lõppkontroll"),
    "Release note": ("Release note (разрешение на отгрузку)", "Release note (saatmisluba)"),
    "Packing": ("Упаковка и маркировка", "Pakkimine ja märgistus"),
    "Delivery according delivery term": ("Отгрузка по условиям поставки", "Tarne vastavalt tarnetingimusele"),
    "Project management (documentation before manufacturing)": ("Управление проектом (документация до изготовления)",
                                                                "Projektijuhtimine (dokumentatsioon enne valmistamist)"),
    "Engineering (basic / detail)": ("Проектирование (базовое / рабочее)", "Inseneritööd (põhi- / tööprojekt)"),
    "Purchase of main materials and components": ("Закупка основных материалов и комплектующих",
                                                  "Põhimaterjalide ja komponentide hange"),
    "Manufacturing and assembly of main items / stages": ("Изготовление и сборка основных узлов",
                                                          "Põhisõlmede valmistamine ja koostamine"),
    "Quality control / FAT tests / inspections (ITP)": ("Контроль качества / FAT / инспекции (ITP)",
                                                        "Kvaliteedikontroll / FAT / inspektsioonid (ITP)"),
    "ITP hold / witness points": ("Точки Hold / Witness по ITP", "ITP Hold / Witness punktid"),
    "Final inspection": ("Финальная инспекция", "Lõppkontroll"),
    "Packing and delivery": ("Упаковка и отгрузка", "Pakkimine ja tarne"),
    "Documentation deliveries": ("Передача документации", "Dokumentatsiooni üleandmine"),
    "Erection and commissioning (if applicable)": ("Монтаж и ПНР (если применимо)",
                                                   "Paigaldus ja kasutuselevõtt (kui kohaldub)"),
    "Project management & pre-manufacturing documents": ("Управление проектом, документация до изготовления",
                                                         "Projektijuhtimine, dokumendid enne valmistamist"),
    "Engineering / design": ("Проектирование / КД", "Inseneritööd / projekteerimine"),
    "Material purchasing": ("Закупка материалов", "Materjalide hange"),
    "Materials received": ("Материалы получены", "Materjalid saabunud"),
    "Manufacturing & assembly": ("Изготовление и сборка", "Valmistamine ja koostamine"),
    "Finishing works (surface treatment, trial assembly)": ("Финишные работы (покраска, контрольная сборка)",
                                                            "Viimistlus (pinnatöötlus, proovikoostamine)"),
    "Quality control / FAT / inspections (ITP)": ("Контроль качества / FAT / инспекции по ITP",
                                                  "Kvaliteedikontroll / FAT / inspektsioonid (ITP)"),
    "Packing": ("Упаковка", "Pakkimine"),
    "Delivery acc. to delivery term (Incoterms)": ("Отгрузка по условиям поставки", "Tarne vastavalt Incoterms"),
    "Documentation deliveries (QA dossier, IOM)": ("Документация (досье качества, IOM)",
                                                   "Dokumentatsioon (kvaliteedidosjee, IOM)"),
}
TR = {
    "ANDRITZ — manufacturing progress (LMS Progress tab)": ("ANDRITZ — ход изготовления (вкладка Progress в LMS)",
                                                            "ANDRITZ — valmistamise edenemine (LMS Progress)"),
    "VALMET — Supplier Progress Report (Appendix 14.1)": ("VALMET — отчёт поставщика о ходе работ (приложение 14.1)",
                                                          "VALMET — tarnija edenemisaruanne (lisa 14.1)"),
    "GENERIC — common progress template": ("Общий отчёт о ходе работ", "Üldine edenemisaruanne"),
    "p.p.": ("п.п.", "p.p."),
    "Progress report": ("Отчёт о ходе работ", "Edenemisaruanne"),
    "Actual": ("Факт", "Tegelik"), "Planned": ("План", "Plaan"), "Variance": ("Отклонение", "Kõrvalekalle"),
    "Delivery vs contract": ("Поставка к контракту", "Tarne vs leping"),
    "Positions late": ("Позиции с опозданием", "Hilinevad positsioonid"),
    "Report due": ("Срок отчёта", "Aruande tähtaeg"), "Cut-off": ("Отсечка", "Seisuga"),
    "Project": ("Проект", "Projekt"), "Supplier": ("Поставщик", "Tarnija"), "PO No.": ("№ PO", "Tellimuse nr"),
    "Report No.": ("№ отчёта", "Aruande nr"), "Item": ("Позиция", "Positsioon"),
    "Description": ("Описание", "Kirjeldus"), "Weight in PO": ("Вес в PO", "Kaal tellimuses"),
    "Contract delivery": ("Поставка по контракту", "Lepinguline tarne"),
    "Forecast delivery": ("Прогноз поставки", "Prognoositav tarne"), "Delay": ("Задержка", "Viivitus"),
    "Status": ("Статус", "Staatus"), "Step": ("Шаг", "Etapp"), "Weight %": ("Вес, %", "Kaal, %"),
    "Planned start": ("План. начало", "Plan. algus"), "Planned finish": ("План. окончание", "Plan. lõpp"),
    "Actual %": ("Факт %", "Tegelik %"), "Forecast / actual finish": ("Прогноз / факт окончания",
                                                                       "Prognoos / tegelik lõpp"),
    "Planned % today": ("План % на сегодня", "Plaan % täna"), "Comment": ("Комментарий", "Kommentaar"),
    "Done this period": ("Сделано за период", "Perioodil tehtud"),
    "Next period": ("План на следующий период", "Järgmise perioodi plaan"),
    "Problems and actions": ("Проблемы и меры", "Probleemid ja meetmed"), "Total": ("Итого", "Kokku"),
    "on plan": ("по плану", "plaanipäraselt"), "behind plan": ("отставание от плана", "plaanist maas"),
    "ahead of plan": ("опережение плана", "plaanist ees"), "days late": ("дн. позже контракта", "päeva hiljem"),
    "days to spare": ("дн. запаса до контракта", "päeva varu"), "forecast": ("прогноз", "prognoos"),
    "S-curve": ("S-кривая", "S-kõver"), "plan": ("план", "plaan"), "actual": ("факт", "tegelik"),
    "Planned Start": ("План. начало", "Plan. algus"),
    "Monday after cut-off": ("понедельник после отсечки", "esmaspäev pärast seisu"),
    "enter in LMS by the 25th": ("внести в LMS до 25-го", "sisestada LMS-i 25. kuupäevaks"),
    "as agreed": ("по договорённости", "kokkuleppel"),
}


def tr(text: str, lang: str) -> str:
    if lang == "en":
        return text
    pair = TR.get(text) or STEP_TR.get(text)
    return pair[0 if lang == "ru" else 1] if pair else text


def _d(v):
    if not v:
        return None
    if isinstance(v, date):
        return v if not isinstance(v, datetime) else to_local(v).date()
    for f in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(str(v).strip(), f).date()
        except ValueError:
            pass
    return None


def _ratio(a):
    return a[0] / a[1] if a and a[1] else None


def auto_values(itp, project, stats, itp_counts, qdoc):
    """{ключ шага: доля 0..1 или None (нет данных — заполнить вручную)} — факт из базы по части проекта."""
    from .production import _otk_progress

    st = stats[project.id]
    design = 1.0 if itp.tech_open else (0.5 if itp.member("design") else 0.0)
    sh = project.shipment
    from .summary import archive_kind

    kind = archive_kind(project)
    packed = 1.0 if sh is not None and sh.packed_at and kind != "auto" else 0.0
    # отгрузка — последняя работа изделия; считается только НАСТОЯЩАЯ (04.12.2026). «Отгрузка не нужна» — последней работой
    # становится финальная сборка 1 уровня; авто-архив IT отгрузкой не считается вовсе.
    shipped = 1.0 if kind == "ship" else 0.0
    if kind == "noship":
        packed = shipped = final_assembly(project, st)
    otk = _ratio(_otk_progress(project))
    work = _ratio(st.work)
    # отделка (24.11.2026, прогон 4 заказов — без неё отгруженный заказ оставался 95 %, AMBER): покраска / цинкование
    # по договору — доля отмеченных «выполнено»; отделки по договору нет — вместе с завершением изделия
    fin = itp.finish
    need = [k for k in ("paint", "galv") if fin is not None and getattr(fin, k)]
    if need:
        done_ms = {s.milestone for s in project.stages_done}
        finish = sum(1 for k in need if k in done_ms) / len(need)
    else:
        finish = 1.0 if st.work_done or shipped else None
    return {
        "pm": 1.0 if itp.handed_to else 0.0,
        "design": design,
        "purchase": _ratio(st.ord) if st.ord[1] else (1.0 if project.launch else None),
        "received": _ratio(st.rec) if st.rec[1] else (1.0 if project.launch else None),
        "manuf": work,
        "finish": finish,
        "final": otk if otk is not None else (1.0 if st.work_done else None),
        "release": shipped if shipped else None,
        "packing": packed,
        "delivery": shipped,
        "packdel": (packed + shipped) / 2,
        "itp": itp_counts["pct"] / 100 if itp_counts["total"] else None,
        "hold": None if not itp_counts["total"] else (1.0 if not (itp_counts["h"] or itp_counts["w"]) else
                                                       None),
        "docs": qdoc,
        "erection": None,
    }


def final_assembly(project, st=None) -> float:
    """Доля выполнения финальной сборки 1 уровня (СБО позиций верхнего уровня; нет уровней — самой тяжёлой позиции).
    Нет работ СБО — по готовности всех работ изделия."""
    comps = [c for pr in project.products for c in pr.components]
    levels = [c.level for c in comps if c.level]
    if levels:
        top = [c for c in comps if c.level == min(levels)]
    else:
        top = [max(comps, key=lambda c: c.weight or 0)] if comps else []
    asm = [o for c in top for o in c.ops if o.code == "СБО"]
    if asm:
        return sum(1 for o in asm if o.state == "d") / len(asm)
    return 1.0 if st is not None and st.work_done else 0.0


def product_weight(project) -> float:
    """Вес изделия из маршрутки, кг: сумма «вес × кол-во» позиций верхнего уровня (сама сборка изделия); без уровней —
    самая тяжёлая позиция. 0 — веса нет."""
    comps = [c for pr in project.products for c in pr.components if c.weight]
    if not comps:
        return 0.0
    levels = [c.level for c in comps if c.level]
    if levels:
        top = min(levels)
        return sum((c.weight or 0) * (c.qty or 1) for c in comps if c.level == top)
    return max(c.weight or 0 for c in comps)


def plan_dates(project) -> dict:
    """Плановые даты из «Плановых дат» части проекта и срок отгрузки из файла: {веха: date}."""
    out = {p.milestone: p.plan_date for p in project.plans}
    pr = project.products[0] if project.products else None
    if "ship" not in out and pr is not None and _d(pr.ship_date):
        out["ship"] = _d(pr.ship_date)
    return out


def default_dates(key, plans, created):
    """Базовые даты шага по плановым датам: (начало, окончание)."""
    start = plans.get("launch") or created
    ship = plans.get("ship")
    asm = plans.get("assembly") or plans.get("otk") or ship
    m = {"pm": (created, plans.get("launch")), "design": (created, plans.get("launch")),
         "purchase": (created, plans.get("blanks") or plans.get("launch")),
         "received": (start, plans.get("coop") or plans.get("blanks")),
         "manuf": (start, asm), "finish": (asm, plans.get("otk") or ship), "final": (asm, plans.get("otk") or ship),
         "itp": (start, plans.get("otk") or ship), "hold": (start, plans.get("otk") or ship),
         "release": (plans.get("otk"), ship), "packing": (plans.get("otk"), ship), "delivery": (ship, ship),
         "packdel": (plans.get("otk"), ship), "docs": (plans.get("otk"), ship), "erection": (None, None)}
    return m.get(key, (None, None))


def load(itp) -> dict:
    rep = itp.progress
    try:
        d = json.loads(rep.data) if rep and rep.data else {}
    except ValueError:
        d = {}
    d.setdefault("setup", {})
    d.setdefault("steps", {})
    d.setdefault("items", {})
    d.setdefault("text", {})
    d.setdefault("hist", {})
    return d


def _lin(d, b, f):
    if b is None or f is None:
        return None
    if d >= f:
        return 1.0
    if d <= b:
        return 0.0
    return (d - b).days / max(1, (f - b).days)


def _rag(act, var, delay):
    if act >= 0.999:
        return "DONE"
    if var < -0.10 or (delay is not None and delay > 0):
        return "RED"
    if var < -0.05 or (delay is not None and delay > -7):
        return "AMBER"
    return "GREEN"


def compute(itp, lang="en", cutoff=None):
    """Расчёт отчёта: позиции, шаги, план / факт / отклонение, прогноз, статус, S-кривая."""
    from .itp import counts, load_data, per_product, product_data
    from .summary import project_stats

    def _itp_facts(idata):
        qitems = [it for sec in idata["sections"] for it in sec["items"] if it.get("q") and (it.get("act") or "").strip()]
        q_na = sum(1 for it in qitems if idata["q"].get(it["id"], {}).get("rcv") == "Н/П")
        q_got = sum(1 for it in qitems if idata["q"].get(it["id"], {}).get("rcv") == "Получен")
        return counts(idata), (q_got / (len(qitems) - q_na) if len(qitems) - q_na > 0 else None)

    d = load(itp)
    s = d["setup"]
    cut = cutoff or _d(s.get("cutoff")) or date.today()
    kind = itp.cust_kind if itp.cust_kind in SHEETS else "generic"
    stats = project_stats()
    idata = load_data(itp)
    ic = counts(idata)
    qitems = [it for sec in idata["sections"] for it in sec["items"] if it.get("q") and (it.get("act") or "").strip()]
    q_na = sum(1 for it in qitems if idata["q"].get(it["id"], {}).get("rcv") == "Н/П")
    q_got = sum(1 for it in qitems if idata["q"].get(it["id"], {}).get("rcv") == "Получен")
    qdoc = q_got / (len(qitems) - q_na) if len(qitems) - q_na > 0 else None
    created = to_local(itp.created_at).date()
    projects = itp.projects
    items = []
    for p in projects:
        pr = p.products[0] if p.products else None
        o = d["items"].get(str(p.id), {})
        plans = plan_dates(p)
        p_ic, p_q = _itp_facts(product_data(p)) if per_product(itp) else (ic, qdoc)  # ITP изделия
        auto = auto_values(itp, p, stats, p_ic, p_q)
        steps = []
        for key, name, w in SHEETS[kind]:
            ov = d["steps"].get(f"{p.id}|{key}", {})
            bs0, bf0 = default_dates(key, plans, created)
            a_auto = auto.get(key)
            act = ov.get("act")
            manual = act not in (None, "")
            a = (float(act) / 100 if manual else (a_auto or 0.0))
            a = max(0.0, min(1.0, a))
            bs, bf = _d(ov.get("bs")) or bs0, _d(ov.get("bf")) or bf0
            ff = _d(ov.get("ff")) or (bf if a >= 0.999 else None)
            wt = float(ov["w"]) if ov.get("w") not in (None, "") else w
            steps.append({"key": key, "name": name, "label": tr(name, lang), "w": wt, "act": a, "auto": a_auto,
                          "manual": manual, "bs": bs, "bf": bf, "ff": ff, "plan": _lin(cut, bs, bf),
                          "delay": (ff - bf).days if ff and bf else None, "note": ov.get("note", "")})
        tw = sum(x["w"] for x in steps) or 1
        for x in steps:
            x["norm"] = x["w"] / tw
        plan = sum(x["norm"] * (x["plan"] or 0) for x in steps)
        act = sum(x["norm"] * x["act"] for x in steps)
        contract = _d(o.get("contract")) or plans.get("ship") or (itp.order.contract_date if itp.order else None)
        fcs = [x["ff"] for x in steps if x["ff"]]
        fc = _d(o.get("forecast")) or (max(fcs) if fcs else None)
        delay = (fc - contract).days if fc and contract else None
        kg = product_weight(p)
        items.append({"p": p, "id": p.number, "desc": o.get("desc") or ((pr.name or pr.code) if pr else ""),
                      # вес дроби в заказе: вручную, иначе — вес изделия из маршрутки (кг), иначе поровну
                      "wt": float(o["wt"]) if o.get("wt") not in (None, "") else (kg or 1.0), "kg": kg,
                      "contract": contract,
                      "fc": fc, "delay": delay, "plan": plan, "act": act, "steps": steps,
                      "rag": _rag(act, act - plan, delay)})
    tw = sum(i["wt"] for i in items) or 1
    for i in items:
        i["wpo"] = i["wt"] / tw
    t_plan = sum(i["wpo"] * i["plan"] for i in items)
    t_act = sum(i["wpo"] * i["act"] for i in items)
    delays = [i["delay"] for i in items if i["delay"] is not None]
    delay = max(delays) if delays else None
    contract = max((i["contract"] for i in items if i["contract"]), default=None)
    fc_end = max((i["fc"] for i in items if i["fc"]), default=None)
    # S-кривая: план по датам шагов (раз в неделю), факт — сохранённая история + текущая точка
    all_b = [x["bs"] for i in items for x in i["steps"] if x["bs"]]
    all_f = [x["bf"] for i in items for x in i["steps"] if x["bf"]]
    curve = []
    if all_b and all_f:
        d0, d1 = min(all_b), max(all_f + [cut])
        day = d0
        while day <= d1 + timedelta(days=6):
            pv = sum(i["wpo"] * sum(x["norm"] * (_lin(day, x["bs"], x["bf"]) or 0) for x in i["steps"]) for i in items)
            curve.append({"d": day, "plan": pv, "act": d["hist"].get(day.isoformat())})
            day += timedelta(days=7)
    cust = {"andritz": "ANDRITZ", "valmet": "VALMET"}.get(kind, "GENERIC")
    due = cut + timedelta(days=1) if kind == "valmet" else cut
    return {"itp": itp, "kind": kind, "cust": cust, "lang": lang, "cut": cut, "pos": items, "t_plan": t_plan,
            "t_act": t_act, "delay": delay, "contract": contract, "fc_end": fc_end, "curve": curve, "setup": s,
            "text": d["text"], "status": _rag(t_act, t_act - t_plan, delay) if items else "—",
            "late": sum(1 for i in items if (i["delay"] or 0) > 0), "due": due,
            "due_note": {"valmet": "Monday after cut-off", "andritz": "enter in LMS by the 25th"}.get(kind, "as agreed"),
            "title": tr(SHEET_TITLE[kind], lang), "hist": d["hist"]}


def headline(r) -> str:
    """Строка-вывод вверху отчёта на языке отчёта."""
    lang, v = r["lang"], r["t_act"] - r["t_plan"]
    pp = f"{abs(v) * 100:.1f}"
    unit = {"en": " p.p.", "ru": " п.п.", "et": " p.p."}[lang]
    s = tr("on plan", lang) if abs(v) < 0.005 else f"{tr('behind plan' if v < 0 else 'ahead of plan', lang)} {pp}{unit}"
    if r["delay"] is not None:
        s += f", {tr('forecast', lang)}: {r['delay']} {tr('days late', lang)}" if r["delay"] > 0 else \
            f", {-r['delay']} {tr('days to spare', lang)}"
    return f"{r['itp'].number}: {s}"


def svg_curve(r, lang) -> str:
    """S-кривая (SVG на сервере, цвета — токены дизайн-системы)."""
    cv = r["curve"]
    if len(cv) < 2:
        return ""
    W, H, ml, mr, mt, mb = 760, 240, 44, 12, 14, 30
    x0, x1 = cv[0]["d"].toordinal(), cv[-1]["d"].toordinal()
    X = lambda dd: ml + (W - ml - mr) * ((dd.toordinal() - x0) / max(1, x1 - x0))  # noqa: E731
    Y = lambda v: H - mb - (H - mt - mb) * v  # noqa: E731
    g = []
    for v in (0, .25, .5, .75, 1):
        g.append(f'<line x1="{ml}" x2="{W - mr}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="var(--bd)"/>'
                 f'<text x="{ml - 6}" y="{Y(v) + 4:.1f}" text-anchor="end">{int(v * 100)}%</text>')
    step = max(1, len(cv) // 6)
    for p in cv[::step]:
        g.append(f'<text x="{X(p["d"]):.1f}" y="{H - 8}" text-anchor="middle">{p["d"]:%d.%m.%y}</text>')
    plan = " ".join(f"{'M' if i == 0 else 'L'}{X(p['d']):.1f},{Y(p['plan']):.1f}" for i, p in enumerate(cv))
    g.append(f'<path d="{plan}" fill="none" stroke="var(--mu)" stroke-width="2.5"/>')
    pts = [(p["d"], p["act"]) for p in cv if p["act"] is not None] + [(r["cut"], r["t_act"])]
    pts.sort()
    act = " ".join(f"{'M' if i == 0 else 'L'}{X(dd):.1f},{Y(v):.1f}" for i, (dd, v) in enumerate(pts))
    g.append(f'<path d="{act}" fill="none" stroke="var(--pr)" stroke-width="3.5"/>')
    cx = X(r["cut"])
    g.append(f'<line x1="{cx:.1f}" x2="{cx:.1f}" y1="{mt}" y2="{H - mb}" stroke="var(--tx)" stroke-dasharray="2 3"/>'
             f'<circle cx="{cx:.1f}" cy="{Y(r["t_act"]):.1f}" r="5" fill="var(--bg)" stroke="var(--pr)" stroke-width="3"/>')
    if r["contract"] and cv[0]["d"] <= r["contract"] <= cv[-1]["d"]:
        px = X(r["contract"])
        g.append(f'<line x1="{px:.1f}" x2="{px:.1f}" y1="{mt}" y2="{H - mb}" stroke="var(--st-late)" stroke-width="2"/>')
    g.append(f'<g transform="translate({ml + 8},{mt + 4})"><line x2="18" y1="6" y2="6" stroke="var(--mu)" stroke-width="3"/>'
             f'<text x="24" y="10">{tr("plan", lang)}</text><line x1="90" x2="108" y1="6" y2="6" stroke="var(--pr)" '
             f'stroke-width="3.5"/><text x="114" y="10">{tr("actual", lang)}</text></g>')
    return (f'<svg viewBox="0 0 {W} {H}" class="prg-svg" role="img" aria-label="S-curve" '
            f'font-size="11" fill="var(--mu)">{"".join(g)}</svg>')


def _visible_itps():
    from .itp import visible

    return visible(current_user)


def _get(itp_id):
    i = db.get_or_404(Itp, itp_id)
    if i not in _visible_itps():
        abort(403)
    return i


@bp.get("/progress")
@module_required("prg")
def index():
    """Сводная Progress report: заказы в работе; ?f=closed — закрытые (архив: отчёт и Excel по выполненному заказу)."""
    from .itp import archived_template

    closed = request.args.get("f") == "closed"
    items = [i for i in _visible_itps() if not archived_template(i)]
    rows = [{"itp": i, "r": compute(i)} for i in items if bool(i.closed_at) == closed]
    n_closed = sum(1 for i in items if i.closed_at)
    return render_template("progress_list.html", rows=rows, closed=closed, n_closed=n_closed,
                           n_work=len(items) - n_closed)


@bp.get("/progress/<int:itp_id>")
@module_required("prg")
def view(itp_id):
    i = _get(itp_id)
    lang = request.args.get("lang") or load(i)["setup"].get("lang") or "en"
    lang = lang if lang in dict(LANGS) else "en"
    r = compute(i, lang)
    return render_template("progress.html", r=r, itp=i, lang=lang, langs=LANGS, tr=tr, headline=headline(r),
                           svg=svg_curve(r, lang), can_edit=can_edit("prg", "edit"), cycles=CYCLES,
                           edit=request.args.get("edit") == "1" and can_edit("prg", "edit"))


def _pct(raw):
    raw = (raw or "").strip().replace(",", ".").rstrip("%")
    if raw == "":
        return ""
    try:
        return str(max(0.0, min(100.0, float(raw))))
    except ValueError:
        return ""


def _date(raw):
    v = _d(raw)
    return v.isoformat() if v else ""


@bp.post("/progress/<int:itp_id>")
@module_required("prg")
def save(itp_id):
    """Сохранить поправки отчёта: шапка, позиции, шаги (факт %, даты, комментарий), тексты на языке отчёта."""
    if not can_edit("prg", "edit"):
        abort(403)
    i = _get(itp_id)
    d = load(i)
    f = request.form
    lang = f.get("lang", "en") if f.get("lang") in dict(LANGS) else "en"
    for k in ("repno", "po", "supplier", "cutoff", "cycle", "first", "contact"):
        if k in f:
            d["setup"][k] = _date(f[k]) if k in ("cutoff", "first") else f[k].strip()[:120]
    d["setup"]["lang"] = lang
    for name, raw in f.items():
        m = re.match(r"^(it|st)-(\d+)(?:-(\w+))?-(\w+)$", name)
        if not m:
            continue
        kind, pid, key, field = m.groups()
        if kind == "it":
            box = d["items"].setdefault(pid, {})
            if field in ("contract", "forecast"):
                box[field] = _date(raw)
            elif field == "wt":
                box[field] = _pct(raw)
            elif field == "desc":
                box[field] = raw.strip()[:200]
        else:
            box = d["steps"].setdefault(f"{pid}|{key}", {})
            if field == "act":
                box["act"] = _pct(raw)
            elif field == "w":
                box["w"] = _pct(raw)
            elif field in ("bs", "bf", "ff"):
                box[field] = _date(raw)
            elif field == "note":
                box["note"] = raw.strip()[:300]
    for k in ("done", "next", "prob"):
        if f"txt-{k}" in f:
            d["text"].setdefault(lang, {})[k] = f[f"txt-{k}"].strip()[:3000]
    if f.get("hist") == "1":  # сохранить текущий факт в историю S-кривой
        r = compute(i, lang)
        d["hist"][r["cut"].isoformat()] = round(r["t_act"], 4)
    rep = i.progress or ProgressReport(itp=i)
    rep.data, rep.updated_by = json.dumps(d, ensure_ascii=False), current_user
    db.session.add(rep)
    db.session.commit()
    flash(f"Progress report {i.number}: сохранено.", "success")
    return redirect(url_for("prg.view", itp_id=i.id, lang=lang))


@bp.get("/progress/<int:itp_id>/xlsx")
@module_required("prg")
def export_xlsx(itp_id):
    from .xl_progress import build_progress_workbook

    i = _get(itp_id)
    lang = request.args.get("lang", "en")
    lang = lang if lang in dict(LANGS) else "en"
    r = compute(i, lang)
    wb = build_progress_workbook(r, lang)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = re.sub(r"[^\w\-]+", "_", f"Progress_Report_{i.number}_{r['cust']}").strip("_")
    return send_file(buf, as_attachment=True, download_name=f"{name}_{r['cut']:%Y-%m-%d}_{lang.upper()}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def progress_tasks(now=None) -> int:
    """Автозадачи (23.11.2026): у ITP с руководителем проекта отчёт RED — задача «ITP …: отставание N п.п. — разобраться»
    в его списке дел (срок +3 дня, важная); отчёт в норме — задача закрывается сама. → новых / вновь открытых."""
    from datetime import timedelta

    from .models import ItpAutoTask, WsTask
    from .timeutil import now_utc, to_local

    now = now or now_utc()
    today = to_local(now).date()
    n = 0
    for i in Itp.query.filter(Itp.closed_at.is_(None)).all():
        pm = i.member("pm")
        if pm is None or not i.links:
            continue
        r = compute(i, "ru", today)
        red = bool(r["pos"]) and r["status"] == "RED"
        gap = (r["t_plan"] - r["t_act"]) * 100
        title = (f"ITP {i.number}: отставание {gap:.1f} п.п. — разобраться" +
                 (f", прогноз на {r['delay']} дн. позже контракта" if r["delay"] and r["delay"] > 0 else ""))[:300]
        a = i.auto_task
        if red:
            if a is None or a.task is None:
                t = WsTask(owner_id=pm.user_id, title=title, status="next", priority=1, due=today + timedelta(days=3),
                           project_id=i.projects[0].id if i.projects else None,
                           notes=f"Создано автоматически: Progress report ITP {i.number} — RED (факт "
                                 f"{r['t_act'] * 100:.1f}% при плане {r['t_plan'] * 100:.1f}%). Закроется само, когда "
                                 f"отчёт будет в норме.")
                db.session.add(t)
                db.session.flush()
                if a is None:
                    db.session.add(ItpAutoTask(itp_id=i.id, task_id=t.id))
                else:
                    a.task_id = t.id
                n += 1
            else:
                a.task.title = title
                if a.task.status == "done":  # снова отставание — задача открывается
                    a.task.status, a.task.done_at, a.task.due = "next", None, today + timedelta(days=3)
                    n += 1
        elif a is not None and a.task is not None and a.task.status != "done":
            a.task.status, a.task.done_at = "done", now
            a.task.notes = (a.task.notes or "") + f"\nЗакрыто само {today:%d.%m.%Y}: отчёт в норме."
    db.session.commit()
    return n


def order_tasks(now=None) -> int:
    """Канбан руководителя проекта заказа (23.11.2026): «Заказ N: заполнить ITP» (ITP нужен, а пунктов нет) и
    «Заказ N / изделие: поставить плановые даты» (изделие выдано в производство, плановых дат нет). Причина ушла —
    задача закрывается сама. → новых задач."""
    from datetime import timedelta

    from .itp import counts, load_data, not_needed
    from .models import OrderAutoTask, WsTask
    from .timeutil import now_utc, to_local

    now = now or now_utc()
    today = to_local(now).date()
    want = {}
    for i in Itp.query.filter(Itp.closed_at.is_(None)).all():
        pm = i.member("pm")
        if pm is None:
            continue
        if not not_needed(i) and counts(load_data(i))["total"] == 0:
            want[f"fill:{i.id}"] = (pm.user_id, f"Заказ {i.number}: заполнить ITP (пунктов контроля нет)",
                                    i.projects[0].id if i.projects else None)
        for p in i.projects:
            if p.release is not None and not p.plans:
                want[f"dates:{p.id}"] = (pm.user_id, f"Заказ {i.number}, {p.number}: поставить плановые даты", p.id)
    have = {a.key: a for a in OrderAutoTask.query.all()}
    n = 0
    for key, (uid, title, pid) in want.items():
        a = have.get(key)
        if a is None or a.task is None:
            t = WsTask(owner_id=uid, title=title[:300], status="next", priority=1, due=today + timedelta(days=2),
                       project_id=pid, notes="Создано автоматически из карточки заказа; закроется само, когда будет "
                                             "сделано.")
            db.session.add(t)
            db.session.flush()
            if a is None:
                db.session.add(OrderAutoTask(key=key, task_id=t.id))
            else:
                a.task_id = t.id
            n += 1
        elif a.task.status == "done":
            a.task.status, a.task.done_at = "next", None
            n += 1
    for key, a in have.items():
        if key not in want and a.task is not None and a.task.status != "done":
            a.task.status, a.task.done_at = "done", now
    db.session.commit()
    return n
