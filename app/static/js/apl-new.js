/* Новое оформление (react-эксперимент): тема, «Картинки: вкл/выкл», комментарий значком. Данные и формы не меняются. */
(function () {
  var root = document.documentElement;
  function get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
  // тема и «картинки» применяем сразу — без мигания
  var th = get("apl.theme");
  if (th === "dark" || th === "light") root.setAttribute("data-theme", th);
  if (get("apl.pics") === "off") root.classList.add("hide-pics");

  function dark() {
    var t = root.getAttribute("data-theme");
    return t ? t === "dark" : (window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
  }
  // «← Назад» (замечание владельца 04.12.2026): на страницах второго уровня — возврат туда, откуда пришли, с тем же
  // фильтром (history.back сохраняет адрес прежней страницы целиком). На страницах из меню слева кнопки нет.
  function backButton() {
    var b = document.getElementById("back-b");
    if (!b || !document.referrer) return;
    var ref; try { ref = new URL(document.referrer); } catch (e) { return; }
    if (ref.origin !== location.origin || ref.pathname + ref.search === location.pathname + location.search) return;
    var top = Array.prototype.some.call(document.querySelectorAll("#side a.it"), function (a) {
      try { return new URL(a.href).pathname === location.pathname; } catch (e) { return false; }
    });
    if (top && !location.search) return;
    b.hidden = false;
    b.onclick = function (e) { e.preventDefault(); history.back(); };
  }
  function ready() {
    backButton();
    var top = document.querySelector(".top");
    var sp = top && top.querySelector(".sp");
    if (top && sp) {
      var pb = document.createElement("button");
      pb.type = "button"; pb.id = "pics-b"; pb.className = "ib"; pb.hidden = true;
      var has = document.querySelector(".dxf-c, [data-pic], .calc-pic, .nest-svg");
      var lab = function () { pb.textContent = "Картинки: " + (root.classList.contains("hide-pics") ? "выкл" : "вкл"); };
      lab(); pb.hidden = !has;
      pb.title = "Показать или скрыть картинки деталей";
      pb.onclick = function () { root.classList.toggle("hide-pics"); set("apl.pics", root.classList.contains("hide-pics") ? "off" : "on"); lab(); };
      var tb = document.createElement("button");
      tb.type = "button"; tb.id = "theme-b"; tb.className = "ib";
      var tl = function () { tb.setAttribute("aria-label", dark() ? "Светлая тема" : "Тёмная тема"); tb.title = tb.getAttribute("aria-label"); };
      tl();
      tb.onclick = function () { var d = !dark(); root.setAttribute("data-theme", d ? "dark" : "light"); set("apl.theme", d ? "dark" : "light"); tl(); };
      top.insertBefore(pb, sp.nextSibling);
      top.insertBefore(tb, pb.nextSibling);
    }
    // кнопки с символом в начале («⬇ Excel», «⇪ Плавки», «⟳ …») — вместо символа маленький значок, как в gm
    var GL = { "⬇": "dl", "⇪": "up", "⟳": "refresh", "✓": "check", "＋": "plus", "+": "plus", "✎": "edit", "→": "arrow" };
    Array.prototype.forEach.call(document.querySelectorAll("a.btn, button.btn, label.btn"), function (el) {
      var n = el.firstChild; if (!n || n.nodeType !== 3) return;
      var t = n.nodeValue.replace(/^\s+/, ""), g = t.charAt(0); if (!GL[g] || t.length < 3 || t.charAt(1) !== " ") return;
      n.nodeValue = t.slice(2); var i = document.createElement("i"); i.className = "gi"; i.style.setProperty("--ic", "var(--i-" + GL[g] + ")"); el.insertBefore(i, n);
    });
    // меньше текста: длинные пояснения прячутся за кнопкой «ⓘ» (текст остаётся, раскрывается по щелчку)
    var mkInfo = function (el, label, inline) {
      var b = document.createElement("button"); b.type = "button"; b.className = "info-b" + (inline ? " in" : ""); b.setAttribute("aria-expanded", "false");
      b.textContent = label; el.classList.add("info-body"); el.hidden = true;
      b.onclick = function () { var open = el.hidden; el.hidden = !open; b.setAttribute("aria-expanded", String(open)); b.classList.toggle("on", open); };
      el.parentNode.insertBefore(b, el); return b;
    };
    Array.prototype.forEach.call(document.querySelectorAll(".pg h1 + span.mu, .ord-head h1 + span.mu, h1 + span.mu"), function (el) {
      if (el.textContent.trim().length > 38 && !el.querySelector("a,button,input,select")) mkInfo(el, "ⓘ", true);
    });
    Array.prototype.forEach.call(document.querySelectorAll("p.mu, p.hint, .note, div.mu.sm, p.sm"), function (el) {
      if (el.classList.contains("keep") || el.classList.contains("warn-t") || el.classList.contains("tm-empty") || el.classList.contains("info-body")) return;
      if (el.closest("table,form,details,.flash,.tw,.info-body,.empty") || el.querySelector("a,button,input,select,textarea")) return;
      if (el.textContent.trim().length > 110) mkInfo(el, "ⓘ Пояснение", false);
    });
    // телефон: нижняя панель из первых разделов меню этой роли + «Меню» (как в gm)
    var side = document.getElementById("side");
    if (side && !document.querySelector(".bnav")) {
      var links = Array.prototype.filter.call(side.querySelectorAll("a.it"), function (a) { return !a.classList.contains("sub"); }).slice(0, 4);
      if (links.length) {
        var nav = document.createElement("nav"); nav.className = "bnav"; nav.setAttribute("aria-label", "Быстрая навигация");
        links.forEach(function (a) {
          var l = document.createElement("a"); l.href = a.getAttribute("href");
          var ic = getComputedStyle(a).getPropertyValue("--ic"); if (ic) l.style.setProperty("--ic", ic.trim());
          if (a.classList.contains("on") || a.getAttribute("aria-current")) l.className = "on";
          var t = a.querySelector(".t"), sp = document.createElement("span"); sp.textContent = t ? t.textContent : a.textContent.trim();
          l.appendChild(sp); nav.appendChild(l);
        });
        var mb = document.createElement("button"); mb.type = "button"; mb.innerHTML = "<span>Меню</span>";
        mb.style.setProperty("--ic", getComputedStyle(document.documentElement).getPropertyValue("--i-list"));
        mb.onclick = function () { side.classList.toggle("open"); }; nav.appendChild(mb);
        document.body.appendChild(nav);
      }
    }
    // «Лазерная резка»: панель как в gm — статус (сегментами), поиск, толщина листа (только показ строк)
    var lz = Array.prototype.slice.call(document.querySelectorAll("table.lz.sheet")).filter(function (t) {
      return t.tHead && Array.prototype.some.call(t.tHead.rows[0].cells, function (c) { return c.textContent.trim() === "Вырезано / отметка"; });
    })[0];
    if (lz) {
      var ti = -1;
      Array.prototype.forEach.call(lz.tHead.rows[0].cells, function (c, i) { if (c.textContent.trim() === "Толщина") ti = i; });
      var rowsT = Array.prototype.slice.call(lz.tBodies[0].rows), vals = {};
      rowsT.forEach(function (r) {
        var c = ti >= 0 ? r.cells[ti] : null, v = c ? c.textContent.trim().replace(",", ".") : "";
        r.setAttribute("data-th", v); if (v) vals[v] = (vals[v] || 0) + 1;
        var st = r.querySelector(".chip.s-d") ? "d" : (r.querySelector(".chip.s-p") ? "p" : "w");
        r.setAttribute("data-st", st); r.setAttribute("data-q", r.textContent.toLowerCase().replace(/\s+/g, " "));
      });
      var fs = { st: "", th: "", q: "" };
      var apply = function () {
        rowsT.forEach(function (r) {
          r.hidden = (fs.st && r.getAttribute("data-st") !== fs.st) || (fs.th && r.getAttribute("data-th") !== fs.th) ||
                     (fs.q && r.getAttribute("data-q").indexOf(fs.q) < 0);
        });
      };
      var mkBtn = function (host, cls, label, title, onpick) {
        var b = document.createElement("button"); b.type = "button"; b.className = cls; b.textContent = label; if (title) b.title = title;
        b.onclick = function () { Array.prototype.forEach.call(host.children, function (x) { x.classList.toggle("on", x === b); }); onpick(); };
        host.appendChild(b); return b;
      };
      var host = lz.closest(".tw") || lz, tools = document.createElement("div"); tools.className = "lz-tools";
      var row1 = document.createElement("div"); row1.className = "lz-row";
      var seg = document.createElement("div"); seg.className = "seg"; seg.setAttribute("role", "group"); seg.setAttribute("aria-label", "Состояние");
      [["Все", ""], ["Ожидает", "w"], ["В работе", "p"], ["Готово", "d"]].forEach(function (a, k) {
        var b = mkBtn(seg, "fl", a[0], "", function () { fs.st = a[1]; apply(); }); if (!k) b.classList.add("on");
      });
      var sw = document.createElement("label"); sw.className = "srch";
      var si = document.createElement("input"); si.type = "search"; si.placeholder = "Чертёж, деталь, материал…"; si.setAttribute("aria-label", "Поиск по ведомости");
      si.oninput = function () { fs.q = si.value.trim().toLowerCase(); apply(); }; sw.appendChild(si);
      var rt = document.createElement("div"); rt.className = "lz-right"; rt.appendChild(sw);
      var matLink = document.querySelector(".stat-pills a.sp-i"); if (matLink) { matLink.classList.add("btn", "sec"); matLink.classList.remove("sp-i"); rt.appendChild(matLink); }
      row1.appendChild(seg); row1.appendChild(rt); tools.appendChild(row1);
      var keys = Object.keys(vals).sort(function (a, b) { return parseFloat(a) - parseFloat(b); });
      if (keys.length > 1) {
        var bar = document.createElement("div"); bar.className = "th-bar"; bar.setAttribute("role", "group"); bar.setAttribute("aria-label", "Толщина листа");
        mkBtn(bar, "fl on", "Все толщины", "Все детали списком", function () { fs.th = ""; apply(); });
        keys.forEach(function (k) { mkBtn(bar, "fl mono", k.replace(".", ",") + " мм", "Деталей: " + vals[k], function () { fs.th = k; apply(); }); });
        tools.appendChild(bar);
      }
      host.parentNode.insertBefore(tools, host);
    }
    // комментарии: значок с подсказкой; щелчок открывает поле / текст. Поле остаётся в форме — отправка прежняя
    function icon(box, getText, onOpen) {
      var b = document.createElement("button");
      b.type = "button"; b.className = "cm-b"; b.setAttribute("aria-label", "Комментарий");
      var upd = function () { var t = getText(); b.classList.toggle("has", !!t); b.title = t || "Комментарий — нажмите, чтобы написать"; };
      upd(); b.onclick = function () { var h = box.hidden; box.hidden = !h; if (h && onOpen) onOpen(); upd(); };
      return { b: b, upd: upd };
    }
    document.querySelectorAll("input.cmt").forEach(function (inp) {
      if (inp.closest(".cm-w")) return;
      var w = document.createElement("span"); w.className = "cm-w";
      inp.parentNode.insertBefore(w, inp); 
      var i = icon(inp, function () { return inp.value.trim(); }, function () { inp.focus(); });
      w.appendChild(i.b); w.appendChild(inp);
      inp.hidden = true; inp.classList.add("cm-h");
      inp.addEventListener("input", i.upd); inp.addEventListener("change", i.upd);
    });
    document.querySelectorAll(".ofield.cmt").forEach(function (f) {
      var inp = f.querySelector("input[type=text]"), lab = f.querySelector("label");
      if (!inp || f.querySelector(".cm-b")) return;
      var wrap = document.createElement("span"); wrap.className = "cm-w";
      while (f.firstChild) wrap.appendChild(f.firstChild);
      var body = document.createElement("span"); body.className = "cm-h"; body.hidden = true;
      body.appendChild(wrap);
      var i = icon(body, function () { return inp.value.trim(); }, function () { inp.focus(); });
      f.appendChild(i.b); f.appendChild(body);
      inp.addEventListener("input", i.upd); inp.addEventListener("change", i.upd);
    });
    document.querySelectorAll('[title="Комментарий работника"]').forEach(function (d) {
      if (d.querySelector(".cm-b")) return;
      var txt = d.textContent.replace(/^\s*💬\s*/, "").trim();
      d.textContent = "";
      var t = document.createElement("span"); t.className = "cm-t cm-h"; t.hidden = true; t.textContent = txt;
      var i = icon(t, function () { return txt; });
      d.appendChild(i.b); d.appendChild(t);
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready); else ready();
})();
