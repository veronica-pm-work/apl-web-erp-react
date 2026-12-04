"""Сводные цифры по проектам (как «Сводная по проектам» в каркасе): считаются запросами к БД.

Колонки каркаса: лазерная резка (ЛР), остальные операции (кроме ЛР и ОТК), приёмка с кооперации,
входной контроль. «Работы выполнены» (work_done) — все работы и детали кооперации проверены; «завершён» (completed,
в архиве) — отгружено или закрыто кнопкой (решение владельца 24.11.2026).
"""
from dataclasses import dataclass, field

from sqlalchemy import and_, case, func, or_, select

from .excel_import import QC_NORM, norm
from .extensions import db
from .models import (Component, ComponentOperation, ComponentOperationMark, Operation, OperationDept, Part, PartIssue,
                     PartOrder, Product, Project)

LASER = norm("ЛР")


@dataclass
class Stats:
    laser: list = field(default_factory=lambda: [0, 0])   # [выполнено, всего]
    other: list = field(default_factory=lambda: [0, 0])
    ord: list = field(default_factory=lambda: [0, 0])     # снабжение: [заказано, деталей кооперации]
    rec: list = field(default_factory=lambda: [0, 0])     # приёмка: [принято, деталей кооперации]
    qc: list = field(default_factory=lambda: [0, 0])      # входной контроль: [проверено, деталей]
    iss: list = field(default_factory=lambda: [0, 0])     # выдача в бригаду: [отдано, деталей]
    components: int = 0
    closed: bool = False                                  # закрыт кнопкой (ProjectClosed: IT или «Закрыть заказ»)
    shipped: bool = False                                 # «Отгружено» (project_shipment.shipped_on)
    bom_archived: bool = False                            # BOM в архиве загрузившего (предварительный расчёт) — не в работе

    def add(self, other: "Stats") -> None:
        for name in ("laser", "other", "ord", "rec", "qc", "iss"):
            a, b = getattr(self, name), getattr(other, name)
            a[0] += b[0]
            a[1] += b[1]
        self.components += other.components

    @property
    def work(self) -> list:
        return [self.laser[0] + self.other[0], self.laser[1] + self.other[1]]

    @property
    def coop_ready(self) -> bool:
        """Все детали кооперации прошли входной контроль — мастер может брать их в работу."""
        return self.qc[1] > 0 and self.qc[0] == self.qc[1]

    @property
    def coop_issued(self) -> bool:
        """Все детали кооперации отданы мастером в бригаду."""
        return self.iss[1] > 0 and self.iss[0] == self.iss[1]

    @property
    def completed(self) -> bool:
        """В архиве (решение владельца 24.11.2026): отгружено или закрыто кнопкой (с сообщением). Пока не отгружено —
        изделие в работе, даже если все работы выполнены (оно ждёт отгрузки)."""
        return self.closed or self.shipped or self.bom_archived

    @property
    def work_done(self) -> bool:
        """Все работы маршрута выполнены и детали ВК приняты и проверены — готово к отгрузке."""
        if self.closed:
            return True
        total = self.laser[1] + self.other[1] + self.qc[1]
        return total > 0 and self.laser[0] == self.laser[1] and self.other[0] == self.other[1] \
            and self.qc[0] == self.qc[1] and self.rec[0] == self.rec[1]


def project_stats() -> dict:
    """{project_id: Stats} для всех проектов — четыре группирующих запроса, без перебора строк в Python."""
    op = ComponentOperation
    # Отметки отделов (например СБО у слесаря, ВИК у сварщика и ОТК): выполнено, когда отметили ВСЕ отделы операции
    marks_n = (select(func.count(func.distinct(ComponentOperationMark.dept_code)))
               .where(ComponentOperationMark.component_operation_id == op.id).scalar_subquery())
    need_n = (select(func.count(OperationDept.id)).join(Operation, Operation.id == OperationDept.operation_id)
              .where(Operation.code == op.code).scalar_subquery())
    done = case((or_(op.done_at.isnot(None), and_(op.qty_plan > 0, op.qty_fact >= op.qty_plan),
                     and_(need_n > 0, marks_n >= need_n)), 1), else_=0)
    is_laser = op.code == LASER
    is_other = and_(op.code != LASER, op.code.notin_(list(QC_NORM)))
    stats = {pid: Stats() for (pid,) in db.session.query(Project.id)}

    rows = (db.session.query(Product.project_id,
                             func.sum(case((is_laser, done), else_=0)), func.sum(case((is_laser, 1), else_=0)),
                             func.sum(case((is_other, done), else_=0)), func.sum(case((is_other, 1), else_=0)))
            .select_from(op).join(Component, Component.id == op.component_id)
            .join(Product, Product.id == Component.product_id).group_by(Product.project_id))
    for pid, ld, lt, od, ot in rows:
        stats[pid].laser, stats[pid].other = [ld or 0, lt or 0], [od or 0, ot or 0]

    for pid, n in (db.session.query(Product.project_id, func.count(Component.id))
                   .join(Component, Component.product_id == Product.id).group_by(Product.project_id)):
        stats[pid].components = n

    for pid, total, rec, insp in (db.session.query(Part.project_id, func.count(Part.id), func.count(Part.received_at),
                                                   func.count(Part.inspected_at)).group_by(Part.project_id)):
        stats[pid].rec, stats[pid].qc = [rec, total], [insp, total]
    for pid, n in (db.session.query(Part.project_id, func.count(PartOrder.part_id))
                   .join(PartOrder, PartOrder.part_id == Part.id).group_by(Part.project_id)):
        stats[pid].ord[0] = n
    for pid, n in (db.session.query(Part.project_id, func.count(PartIssue.part_id))
                   .join(PartIssue, PartIssue.part_id == Part.id).group_by(Part.project_id)):
        stats[pid].iss[0] = n
    for s in stats.values():
        s.ord[1] = s.iss[1] = s.rec[1]  # всего деталей кооперации
    from .models import ProjectClosed

    for (pid,) in db.session.query(ProjectClosed.project_id):
        if pid in stats:
            stats[pid].closed = True
    from .models import ProjectShipment

    from .models import BomArchive

    for (pid,) in db.session.query(BomArchive.project_id):  # BOM в архиве загрузившего — нигде не «в работе» (24.11.2026)
        if pid in stats:
            stats[pid].bom_archived = True
    for (pid,) in db.session.query(ProjectShipment.project_id).filter(ProjectShipment.shipped_on.isnot(None)):
        if pid in stats:
            stats[pid].shipped = True
    return stats


def open_ops(p, include_qc: bool = True) -> list:
    """ЕДИНЫЙ список «что не закрыто» у части проекта (04.12.2026): «СБО S-1» по каждой невыполненной работе маршрута и
    «детали ВК: проверено k из n». include_qc=False — без работ ОТК / ОТК(ВК) (их закрывает журнал ОТК и контроль ВК).
    Им пользуются отгрузка, «отгрузка не нужна», закрытие заказа и «Спорное»; `work_done` в сводной считает без ОТК."""
    out = []
    for pr in p.products:
        for c in pr.components:
            out += [f"{o.code} {c.code}" for o in c.ops if o.state != "d" and (include_qc or o.code not in QC_NORM)]
    parts = db.session.query(func.count(Part.id), func.count(Part.inspected_at)).filter(Part.project_id == p.id).one()
    if parts[0] and parts[1] < parts[0]:
        out.append(f"детали ВК: проверено {parts[1]} из {parts[0]}")
    return out


def archive_kind(p) -> str:
    """Почему изделие в архиве: ship — отгружено на самом деле; noship — «отгрузка не нужна»; auto — авто-архив IT
    (отгрузка НЕ была); closed — закрыто кнопкой; "" — не в архиве. Отчёты считают отгрузкой только ship."""
    from .autoarch import AUTO_DOC
    from .shipping import SKIP_DOC

    sh = p.shipment
    if sh is not None and sh.shipped_on:
        return "auto" if sh.doc_no == AUTO_DOC else ("noship" if sh.doc_no == SKIP_DOC else "ship")
    return "closed" if p.closed is not None else ""


def order_of(number: str) -> str:
    """26120/03.1 -> заказ 26120."""
    return number.split("/")[0]


def grouped(projects, stats):
    """[(заказ, Stats по заказу, [(проект, Stats), ...]), ...] — строки «Сводной»."""
    orders = {}
    for p in projects:
        orders.setdefault(order_of(p.number), []).append(p)
    result = []
    for order, items in orders.items():
        total = Stats()
        for p in items:
            total.add(stats[p.id])
        result.append((order, total, [(p, stats[p.id]) for p in sorted(items, key=lambda x: x.number)]))
    return result
