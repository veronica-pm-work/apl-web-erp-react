"""Уведомления по почте (SMTP через SSL) и их журнал.

Цепочка по деталям ВК (любая работа ВК в маршруте, 24.11.2026):
  технолог «Чертежи выданы в производство» -> ведомость уходит сама, снабженцу письмо «есть детали ВК, технолог
  пришлёт чертежи» -> снабженец «Заказано» с датой прихода -> когда заказаны все -> кладовщику «принять» ->
  каждая приёмка (можно частями) -> ОТК -> каждая проверка «пройден» (можно частями) -> мастеру; «не пройден» (акт
  ОТК) -> снабженцу; «заказано повторно» -> кладовщику.

Правила:
* на каждый этап проекта уходит одно письмо (уникальность — в БД: проект + вид + раунд);
* сбой отправки не роняет приложение: ошибка пишется в лог и в журнал, виден в интерфейсе;
* неудачное письмо можно повторить вручную (кнопка у технолога).
"""
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage

from flask import current_app, request
from sqlalchemy.exc import IntegrityError

from .extensions import db
from .models import KIND_DISPATCH, KIND_IT, KIND_RECEIVE, KIND_SUPPLY, Notification, Setting
from .timeutil import fmt, now_utc

log = logging.getLogger(__name__)

# Адресаты по шагам цепочки. IT вписывает адреса в «Администрирование → Почта уведомлений» (Setting «mail.<ключ>»);
# пустое поле — берётся значение из .env. Можно несколько адресов через запятую.
RECIPIENTS = [
    ("NOTIFY_SUPPLY", "Снабженец", "Чертежи выданы в производство — в проекте есть детали ВК; брак ОТК — заказать замену"),
    ("NOTIFY_STOREKEEPER", "Кладовщик", "Снабжение заказало все детали части проекта / замену брака — принять"),
    ("NOTIFY_QC", "ОТК", "Склад принял детали ВК (в т.ч. часть) — требуется входной контроль"),
    ("NOTIFY_MASTER", "Мастер заготовительного участка", "ОТК проверил детали ВК (в т.ч. часть) — можно отдать в бригаду"),
    ("NOTIFY_IT", "IT", "Технолог загрузил проект, а в нём работы, которых нет в справочнике или у них нет отдела"),
    ("NOTIFY_PM", "Руководитель проекта",
     "ОТК 4 дня не проверил предъявленную позицию журнала предъявления (нет протокола)"),
    ("NOTIFY_DESIGN", "Конструктор", "Слесарь задал вопрос по чертежу (из «Маршрутной карты»)"),
    ("NOTIFY_TECH", "Технолог", "Слесарь задал вопрос по чертежу / маршруту (из «Маршрутной карты»)"),
    ("NOTIFY_LEAD", "Руководитель производства",
     "ОТК 4 дня не проверил предъявленную позицию журнала предъявления (нет протокола)"),
    ("NOTIFY_MARKETING", "Маркетинг",
     "У части проекта в работе не заданы плановые даты этапов (раз в неделю; то же — руководителю проекта)"),
    # цепочка ITP (23.11.2026)
    ("NOTIFY_DESIGN_HEAD", "Руководитель конструкторского отдела",
     "ITP: чертежи переданы в конструкторский отдел — назначить конструктора"),
    ("NOTIFY_TECHHEAD", "Главный технолог (руководитель технологического отдела)",
     "ITP: чертежи переданы в технологический отдел — назначить технолога"),
    ("NOTIFY_SVAR", "Сварочный отдел",
     "ITP: новый проект в технологическом отделе — записать инженера по сварке; напоминания «нужен журнал WPS»"),
    ("NOTIFY_LOGIST", "Логист деталей",
     "Мастер дал задание переместить детали с участка в бригаду (плюс личный e-mail и Telegram логиста)"),
]
# Повторные письма (решение владельца 23.11.2026): через сколько дней повторять; IT меняет в «Почте уведомлений»
# (Setting «remind.<ключ>»); 0 — не отправлять. (ключ, что, по умолчанию дней)
REMINDERS = [
    ("wps", "Инженеру по сварке: заготовка запущена, бригада назначена, а журнала WPS нет (повтор)", 3),
    ("svar", "Сварочному отделу: у заказа нет инженера по сварке (повтор, пока кто-то не запишется)", 4),
    ("pm", "Маркетингу: у заказа не назначен руководитель проекта (повтор)", 4),
    ("release", "Технологу и главному технологу: маршрутка загружена, а «Чертежи выданы в производство» не нажато", 6),
    ("stall1", "«Сторож шагов», уровень 1: ответственному за шаг, который не сделан (дней)", 2),
    ("stall2", "«Сторож шагов», уровень 2: ему повторно и руководителю его отдела (дней)", 4),
    ("stall3", "«Сторож шагов», уровень 3: руководителю производства и руководителю проекта; шаг на странице «Зависшие» (дней)", 7),
    ("empty", "Маркетингу: шаблон заказа без решения руководителя ТО — заполнить заказ (один раз, через N дней)", 1),
]


def remind_days(key: str) -> int:
    """Дней до повторного письма (0 — повторы выключены)."""
    s = db.session.get(Setting, f"remind.{key}")
    try:
        return max(0, int(s.value)) if s and s.value.strip() != "" else dict((k, d) for k, _, d in REMINDERS)[key]
    except ValueError:
        return dict((k, d) for k, _, d in REMINDERS)[key]


EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


def split_addresses(raw: str) -> list:
    return [a.strip() for a in re.split(r"[,;\s]+", raw or "") if a.strip()]


def recipient(key: str) -> str:
    """Адрес(а) для письма: из настроек IT, иначе из .env."""
    s = db.session.get(Setting, f"mail.{key}")
    if s and s.value.strip():
        return s.value.strip()
    return current_app.config.get(key, "") or ""


def _qty(value: float) -> str:
    return f"{value:g}"


def _link(project) -> str:
    base = current_app.config["BASE_URL"] or request.host_url.rstrip("/")
    return f"{base}/projects/{project.id}"


def _span(times) -> str:
    first, last = fmt(min(times)), fmt(max(times))
    return first if first == last else f"{first} — {last}"


# ---------- Тексты писем ----------

# Тексты — шаблоны «Системы → Рассылка» (app/mailtpl.py): IT может изменить тему и текст, подстановки {имя}.

def _body_supply(project, parts) -> tuple[str, str]:
    from .mailtpl import render

    more = project.cycle > 1
    times = [p.sheet.sent_at for p in parts if p.sheet]
    return render("supply", project=project.number, addon=" (дополнение)" if more else "",
                  items_title="Состав проекта дополнен, новые позиции:" if more else "Позиции:",
                  items="\n".join(f"  • {p.drawing_no} — количество: {_qty(p.qty_plan)}" for p in parts),
                  link=_link(project), sent_time=_span(times) if times else fmt(now_utc()))


def _body_receive(project, parts, letter="receive") -> tuple[str, str]:
    from .mailtpl import render

    more = project.cycle > 1
    lines = []
    for p in parts:
        o = p.order
        extra = f"; заказано {fmt(o.ordered_at)}" if o else ""
        extra += f", ожидается {o.expected_text}" if o and o.expected_text else ""
        lines.append(f"  • {p.drawing_no} — количество: {_qty(p.qty_plan)}{extra}")
    times = [p.order.ordered_at for p in parts if p.order]
    return render(letter, project=project.number, addon=" (дополнение)" if more else "",
                  items_title=("Состав проекта дополнен, новые позиции" if more else "Позиции")
                  + (" к отправке:" if letter == "dispatch" else " к приёмке:"),
                  items="\n".join(lines), order_time=f"Время заказа: {_span(times)}\n" if times else "",
                  link=_link(project), now=fmt(now_utc()))


def _who(user) -> str:
    return user.display_name if user else ""


# ---------- Отправка ----------

def _send_smtp(to_addr: str, subject: str, body: str) -> None:
    cfg = current_app.config
    if not to_addr:
        raise RuntimeError("Не задан адрес получателя (NOTIFY_... в .env)")
    if not (cfg["SMTP_USER"] and cfg["SMTP_PASSWORD"]):
        raise RuntimeError("SMTP не настроен: заполните SMTP_USER и SMTP_PASSWORD в .env")
    msg = EmailMessage()
    msg["From"] = cfg["SMTP_FROM"] or cfg["SMTP_USER"]
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP_SSL(
        cfg["SMTP_HOST"], cfg["SMTP_PORT"], context=ssl.create_default_context(), timeout=cfg["SMTP_TIMEOUT"]
    ) as smtp:
        smtp.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        smtp.send_message(msg)


def send_telegram(chat_id: str, text: str) -> None:
    """Сообщение через Telegram-бота (Bot API sendMessage). Без токена (TELEGRAM_BOT_TOKEN) или chat id — ошибка;
    вызывающий пишет её в журнал, страница работает."""
    import urllib.parse
    import urllib.request

    token = current_app.config.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise RuntimeError("Telegram не настроен: TELEGRAM_BOT_TOKEN в .env пуст")
    if not (chat_id or "").strip():
        raise RuntimeError("У пользователя не указан Telegram (chat id)")
    data = urllib.parse.urlencode({"chat_id": chat_id.strip(), "text": text[:4000]}).encode()
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data,
                                timeout=current_app.config["SMTP_TIMEOUT"]) as r:
        r.read()


def telegram_copy(to_addr: str, subject: str, body: str) -> int:
    """Копия письма в Telegram: адресаты «Почты уведомлений», чьи адреса есть в to_addr, и у которых IT указал
    Telegram (Setting mail.tg.<KEY>). Без токена бота — ничего. Ошибки — только в лог. Возвращает, сколько ушло."""
    if not current_app.config.get("TELEGRAM_BOT_TOKEN"):
        return 0
    addrs = {a.lower() for a in split_addresses(to_addr)}
    chats = []
    for key, _, _ in RECIPIENTS:
        s = db.session.get(Setting, f"mail.tg.{key}")
        if s and s.value.strip() and addrs & {a.lower() for a in split_addresses(recipient(key))}:
            chats += [c for c in split_addresses(s.value) if c not in chats]
    sent = 0
    for chat in chats:
        try:
            send_telegram(chat, f"{subject}\n\n{body}")
            sent += 1
        except Exception:  # noqa: BLE001
            log.exception("Telegram: не отправлено в %s", chat)
    return sent


def _attempt(n: Notification) -> Notification:
    """Одна попытка отправки; результат записывается в журнал, исключения наружу не уходят.
    При первой попытке — копия в Telegram адресатам, у которых он указан."""
    if n.attempts == 0:
        try:
            telegram_copy(n.to_addr, n.subject, n.body)
        except Exception:  # noqa: BLE001
            log.exception("Telegram: копия письма не отправлена")
    n.attempts += 1
    try:
        _send_smtp(n.to_addr, n.subject, n.body)
        n.status, n.error, n.sent_at = "sent", "", now_utc()
        log.info("Письмо отправлено: проект %s, %s -> %s", n.project_id, n.kind, n.to_addr)
    except Exception as exc:  # noqa: BLE001 — любая ошибка сети/SMTP не должна ронять приложение
        n.status, n.error = "error", f"{type(exc).__name__}: {exc}"[:500]
        log.exception("Не удалось отправить письмо: проект %s, %s -> %s", n.project_id, n.kind, n.to_addr)
    db.session.commit()
    return n


def _send_once(project, kind: str, to_addr: str, subject: str, body: str):
    """Создаёт запись и отправляет письмо, если для (проект, вид, раунд) его ещё не было."""
    n = Notification(project_id=project.id, kind=kind, cycle=project.cycle, to_addr=to_addr, subject=subject, body=body)
    db.session.add(n)
    try:
        db.session.commit()  # уникальный индекс не даст создать дубль при параллельных запросах
    except IntegrityError:
        db.session.rollback()
        return None
    return _attempt(n)


# ---------- Публичный интерфейс ----------

def notify_parts_added(project, new_parts) -> list:
    """Вызывать после добавления деталей (импорт или вручную). Писем не отправляет: детали ждут, пока технолог
    отметит «Ведомость отправлена». Если в этом раунде снабженца или кладовщика уже уведомляли — новый раунд."""
    if not new_parts:
        return []
    already = any((n.kind in (KIND_SUPPLY, KIND_DISPATCH) or n.kind.startswith(KIND_RECEIVE)) and n.cycle == project.cycle
                  for n in project.notifications)
    if already:
        project.cycle += 1
        db.session.commit()
    return []


def notify_sheet_sent(project, parts) -> list:
    """Технолог отправил ведомость в снабжение — письмо снабженцу (один раз на раунд)."""
    if not parts:
        return []
    subject, body = _body_supply(project, parts)
    sent = _send_once(project, KIND_SUPPLY, recipient("NOTIFY_SUPPLY"), subject, body)
    return [sent] if sent else []


def evaluate(project) -> list:
    """Когда снабжение заказало все детали ВК части проекта — письмо МАСТЕРУ: отправить детали на ВК (один раз на
    раунд; решение владельца 02.12.2026). Кладовщику письмо уходит после «Отправлено на ВК» (notify_dispatched).
    ОТК и мастеру письма идут на каждую приёмку / проверку (notify_received, notify_passed) — можно частями."""
    results = []
    parts = project.parts
    if not parts:
        return results
    if all(p.order for p in parts):  # снабжение заказало всё -> мастер отправляет на ВК
        subject, body = _body_receive(project, [p for p in parts if not p.received_at] or parts, "dispatch")
        r = _send_once(project, KIND_DISPATCH, recipient("NOTIFY_MASTER"), subject, body)
        if r:
            results.append(r)
    return results


def notify_dispatched(project, parts) -> list:
    """Мастер отметил «Отправлено на ВК» — письмо кладовщику: детали придут с кооперации, принять по приходу."""
    if not parts:
        return []
    subject, body = _body_receive(project, parts)
    sent = _send_once(project, f"{KIND_RECEIVE}:{min(p.id for p in parts)}", recipient("NOTIFY_STOREKEEPER"),
                      subject, body)
    return [sent] if sent else []


def notify_received(project, receipts) -> list:
    """Склад принял детали ВК (одно действие, одна или несколько деталей) — письмо ОТК: проверить. Если принята
    только часть количества — так и написано (решение владельца 24.11.2026)."""
    if not receipts:
        return []
    from .mailtpl import render

    partial = any(r.part.qty_received - r.part.qty_failed < r.part.qty_plan for r in receipts)
    items = "\n".join(f"  • {r.part.label} — принято сейчас {_qty(r.qty)} шт; всего принято "
                      f"{_qty(r.part.qty_received - r.part.qty_failed)} из {_qty(r.part.qty_plan)}" for r in receipts)
    subject, body = render("qc", project=project.number, partial=" (только часть деталей)" if partial else "",
                           received_at=fmt(receipts[0].received_at), receiver=_who(receipts[0].received_by),
                           items=items, link=_link(project))
    sent = _send_once(project, f"qc_recv:{receipts[0].id}", recipient("NOTIFY_QC"), subject, body)
    return [sent] if sent else []


def notify_passed(project, checks) -> list:
    """ОТК: «Контроль пройден» (одна или несколько деталей, можно часть количества) — письмо мастеру: можно отдать
    в бригаду."""
    if not checks:
        return []
    from .mailtpl import render

    items = "\n".join(f"  • {c.part.label} — проверено сейчас {_qty(c.qty_n)} шт; всего прошло контроль "
                      f"{_qty(c.part.qty_passed)} из {_qty(c.part.qty_plan)}" for c in checks)
    subject, body = render("done", project=project.number, checked_at=fmt(checks[0].checked_at),
                           qc_by=_who(checks[0].checked_by), items=items, link=_link(project))
    sent = _send_once(project, f"qc_pass:{checks[0].id}", recipient("NOTIFY_MASTER"), subject, body)
    return [sent] if sent else []


def notify_reorder(project, reorders) -> list:
    """Снабжение заказало замену брака — письмо кладовщику: замену принять, когда придёт."""
    if not reorders:
        return []
    from .mailtpl import render

    items = "\n".join(f"  • {r.check.part.label} — {_qty(r.check.qty_n)} шт"
                      + (f", ожидается {r.expected_text}" if r.expected_text else "") for r in reorders)
    subject, body = render("reorder", project=project.number, items=items, link=_link(project))
    sent = _send_once(project, f"reorder:{reorders[0].id}", recipient("NOTIFY_STOREKEEPER"), subject, body)
    return [sent] if sent else []


def retry(notification: Notification) -> Notification:
    """Повторная отправка неудачного письма (отправленные повторно не уходят)."""
    if notification.status == "sent":
        return notification
    return _attempt(notification)


def notify_qc_reject(part, check) -> list:
    """ОТК: деталь ВК не прошла входной контроль — письмо снабженцу: брак, вернуть поставщику (на каждую проверку)."""
    from .models import KIND_REJECT

    from .mailtpl import render

    project = part.project
    who = check.checked_by.display_name if check.checked_by else ""
    subject, body = render("qc_reject", project=project.number, drawing=part.label, qty=_qty(check.qty_n),
                           note=check.note, qc_by=who, qc_at=fmt(check.checked_at), link=_link(project))
    sent = _send_once(project, f"{KIND_REJECT}:{check.id}", recipient("NOTIFY_SUPPLY"), subject, body)
    return [sent] if sent else []


# ---------- журнал предъявления ОТК: предъявлено → письмо ОТК; не проверено 2 дня → повторно; 4 дня → РП ----------

OTK_REMIND_DAYS = 2   # не проверено столько дней после предъявления — повторное письмо ОТК
OTK_ESCALATE_DAYS = 4  # … а столько — письмо руководителю проекта


def _otk_line(e) -> str:
    c = e.component
    return f"{c.code} (поз. {c.nr}{' — ' + c.name if c.name else ''}), {_qty(e.qty_shown or 0)} шт"


def notify_otk_presented(e) -> list:
    """Позиция журнала предъявлена — письмо ОТК: можно проводить контроль (на каждое предъявление)."""
    from .mailtpl import render

    project = e.component.product.project
    who = e.presented_by.display_name if e.presented_by else ""
    n = len(e.attempts) + 1
    # проверки по видам (24.11.2026): письмо — на каждое новое предъявление (в т.ч. ещё части проверок)
    pres = [c for c in e.checks if c.presented_at and c.removed_at is None]
    kinds = ", ".join(dict.fromkeys(c.code for c in pres if c.code))
    item = _otk_line(e) + (f"; контроль: {kinds}" if kinds else "")
    subject, body = render("otk_present", project=project.number, code=e.component.code, item=item,
                           presented=f"{who}, {fmt(e.presented_at)}" + (f" (повторно, {n}-я проверка)" if n > 1 else ""),
                           link=_link(project))
    sent = _send_once(project, f"otk_present:{e.id}:{n}:{len(pres)}", recipient("NOTIFY_QC"), subject, body)
    return [sent] if sent else []


def otk_reminders(now=None) -> list:
    """Повторные письма по журналу: не проверено OTK_REMIND_DAYS дней — ОТК ещё раз; OTK_ESCALATE_DAYS — руководителю
    проекта. Каждое письмо — один раз на предъявление. Без адреса получателя письмо не создаётся."""
    from datetime import timedelta

    from .mailtpl import render
    from .models import OtkEntry

    now = now or now_utc()
    out = []
    for e in OtkEntry.query.filter(OtkEntry.presented_at.isnot(None), OtkEntry.qc_at.is_(None)):
        age = now - e.presented_at
        project = e.component.product.project
        n = len(e.attempts) + 1
        days = age.days
        if age >= timedelta(days=OTK_REMIND_DAYS) and recipient("NOTIFY_QC"):
            subject, body = render("otk_remind", project=project.number, code=e.component.code, days=days,
                                   item=_otk_line(e), presented_at=fmt(e.presented_at), escalate_days=OTK_ESCALATE_DAYS,
                                   link=_link(project))
            r = _send_once(project, f"otk_remind:{e.id}:{n}", recipient("NOTIFY_QC"), subject, body)
            out += [r] if r else []
        if age >= timedelta(days=OTK_ESCALATE_DAYS):
            subject, body = render("otk_late", project=project.number, code=e.component.code, days=days,
                                   item=_otk_line(e), link=_link(project),
                                   presented=f"{e.presented_by.display_name if e.presented_by else ''}, {fmt(e.presented_at)}")
            # руководитель проекта, руководитель производства, мастер — адреса отделов из «Почты уведомлений»
            for key, tag in (("NOTIFY_PM", "pm"), ("NOTIFY_LEAD", "lead"), ("NOTIFY_MASTER", "master")):
                if recipient(key):
                    r = _send_once(project, f"otk_late:{e.id}:{n}:{tag}", recipient(key), subject, body)
                    out += [r] if r else []
    return out


def notify_drawing_question(comp, who: str, comment) -> list:
    """Вопрос по чертежу из «Маршрутной карты» — письмо конструктору или технологу (адрес отдела из «Почты
    уведомлений»; личной почты у сотрудников пока нет). who: "design" | "tech". Одно письмо на вопрос."""
    pr = comp.product
    project = pr.project
    key, role, name = (("NOTIFY_DESIGN", "конструктору", pr.designer_name) if who == "design"
                       else ("NOTIFY_TECH", "технологу", pr.technologist_name))
    from .mailtpl import render

    asker = comment.user.display_name if comment.user else ""
    subject, body = render("question", project=project.number, role=role, name=f" ({name})" if name else "",
                           code=comp.code, position=f"№ компонента {comp.nr}{' — ' + comp.name if comp.name else ''}",
                           product=pr.name or pr.code, asker=f"{asker}, {fmt(comment.created_at)}",
                           question=comment.text, link=_link(project))
    sent = _send_once(project, f"q:{comment.id}", recipient(key), subject, body)
    return [sent] if sent else []


def run_otk_reminders_if_due() -> None:
    """Запуск напоминаний не чаще раза в час — из обычных запросов к серверу (отдельного планировщика нет;
    для гарантии — `flask --app wsgi send-reminders` в Планировщике заданий Windows раз в день)."""
    from datetime import datetime, timedelta

    s = db.session.get(Setting, "otk_reminders_at")
    now = now_utc()
    try:
        last = datetime.fromisoformat(s.value) if s and s.value else None
    except ValueError:
        last = None
    if last is not None and now - last < timedelta(hours=1):
        return
    if s is None:
        s = Setting(key="otk_reminders_at", value="")
        db.session.add(s)
    s.value = now.isoformat()
    db.session.commit()
    try:
        otk_reminders(now)
        from .planning import plan_reminders

        plan_reminders(now)
        from .shipping import photo_reminders

        photo_reminders(now)

        from .workspace import task_reminders


        task_reminders(now)  # задачи «Рабочего пространства» — на личный e-mail
        from .workspace import auto_risks

        auto_risks(now)  # автоматические риски проектов
        from .itp import wps_reminders

        from .stall import run as stall_run

        stall_run(now)  # «сторож шагов» (04.12.2026)
        from .substitute import tick as subst_tick

        subst_tick(now)  # замещения: начать наступившие, закончить истёкшие (04.12.2026)
        wps_reminders(now)  # ITP: заготовка запущена, бригада назначена, а журнала WPS нет — раз в 3 дня
        from .itp import empty_reminders

        empty_reminders(now)  # пустой ITP: маркетингу — через сутки (или кнопкой «Заполнить ITP»)
        from .progress import progress_tasks

        progress_tasks(now)  # Progress report RED — задача руководителю проекта (закрывается сама)
        from .progress import order_tasks

        order_tasks(now)  # карточка заказа: «заполнить ITP», «поставить плановые даты» — в канбан РП
        from .itp import auto_close_orders, pm_reminders, release_reminders, svar_reminders

        svar_reminders(now)  # сварочному отделу — нет инженера по сварке (повтор)
        pm_reminders(now)  # маркетингу — не назначен руководитель проекта (повтор)
        release_reminders(now)  # технологу и главному технологу — чертежи не выданы в производство
        auto_close_orders(now)  # все изделия отгружены — заказ в архив
        from .order_add import tick as order_add_tick

        order_add_tick(now)  # «Добавить в заказ»: напоминание через N дней; неотправленный BOM — в архив через 30 дней
    except Exception:  # noqa: BLE001 — напоминания не должны ломать открытие страниц
        db.session.rollback()
        log.exception("Напоминания журнала ОТК: ошибка")
    try:
        from .autoarch import tick as autoarch_tick

        autoarch_tick(now)  # автоархивирование запущенных проектов: предупреждение, через 2 дня — закрытие (25.11.2026)
    except Exception:  # noqa: BLE001
        db.session.rollback()
        log.exception("Автоархивирование: ошибка")


def notify_unknown_ops(project, unknown: list, no_dept: list) -> list:
    """Письмо IT (один раз на раунд проекта): в загруженном проекте работы, которых нет в справочнике
    («Операции и отделы») или у которых не назначен отдел — их некому отметить, проект не закроется."""
    if (not unknown and not no_dept) or not recipient("NOTIFY_IT"):
        return []  # адрес IT не задан в «Почте уведомлений» — только сообщение технологу на экране
    from .mailtpl import render

    block_u = ("Нет в справочнике работ (добавьте как новую работу или попросите технолога заменить на существующую):\n"
               + "\n".join(f"  • {c}" for c in unknown) + "\n\n") if unknown else ""
    block_d = ("Есть в справочнике, но не назначен отдел:\n" + "\n".join(f"  • {c}" for c in no_dept) + "\n\n"
               ) if no_dept else ""
    subject, body = render("it_unknown", project=project.number, unknown=block_u, no_dept=block_d, link=_link(project))
    sent = _send_once(project, KIND_IT, recipient("NOTIFY_IT"), subject, body)
    return [sent] if sent else []
