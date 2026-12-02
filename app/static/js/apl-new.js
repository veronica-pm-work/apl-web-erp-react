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
  function ready() {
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
