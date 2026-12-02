"""PDF технолога к ведомости деталей ВК (25.11.2026): ко всей ведомости или к детали; видят снабжение, склад, ОТК."""
import io

from app.extensions import db
from app.models import VkFile
from tests.conftest import login
from tests.test_partcheck import make_parts

PDF = b"%PDF-1.4\n%test\n"


def test_tech_attaches_pdf_visible_down_the_chain(app):
    p = make_parts()
    a = sorted(p.parts, key=lambda x: x.drawing_no)[0]
    tech = login(app, "tech")
    assert "Прикрепить PDF" in tech.get(f"/coop?project={p.id}").data.decode()
    # не PDF — отказ
    tech.post(f"/projects/{p.id}/vk-files", data={"file": (io.BytesIO(b"hello"), "x.pdf")},
              content_type="multipart/form-data")
    assert VkFile.query.count() == 0
    tech.post(f"/projects/{p.id}/vk-files", data={"file": (io.BytesIO(PDF), "Ведомость ВК.pdf")},
              content_type="multipart/form-data")
    tech.post(f"/projects/{p.id}/vk-files", data={"file": (io.BytesIO(PDF), "VK-1 чертёж.pdf"), "part_id": a.id},
              content_type="multipart/form-data")
    db.session.expire_all()
    whole, one = VkFile.query.order_by(VkFile.id).all()
    assert whole.part_id is None and one.part_id == a.id
    for who, url in (("supply", "/sup?f=all"), ("store", "/acc?f=all"), ("qc", "/qc?f=all")):
        c = login(app, who)
        page = c.get(url).data.decode()
        assert "Ведомость ВК.pdf" in page and "VK-1 чертёж.pdf" in page, who
        assert "Прикрепить PDF" not in page
        r = c.get(f"/vk-files/{whole.id}")
        assert r.status_code == 200 and r.data.startswith(b"%PDF"), who
    # снабженец убрать файл не может, технолог — может
    assert login(app, "supply").post(f"/vk-files/{one.id}/delete").status_code == 403
    tech.post(f"/vk-files/{one.id}/delete")
    assert VkFile.query.count() == 1
