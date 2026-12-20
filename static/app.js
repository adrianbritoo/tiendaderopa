(function () {
  "use strict";

  var KEY = "tienda_carrito_v1";
  var cfg = window.TIENDA || {};

  function $(s, r) { return (r || document).querySelector(s); }
  function $$(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }

  function dinero(n) {
    return (cfg.moneda || "$") + Number(n).toLocaleString("en-US", {
      minimumFractionDigits: 2, maximumFractionDigits: 2
    });
  }

  function normalizar(x) {
    return {
      id: Number(x.id), nombre: String(x.nombre || ""), precio: Number(x.precio),
      talla: String(x.talla || ""), cant: Math.max(1, Math.floor(Number(x.cant) || 1)),
      img: String(x.img || ""), stock: Math.max(0, Math.floor(Number(x.stock) || 0))
    };
  }

  function leer() {
    try {
      var c = JSON.parse(localStorage.getItem(KEY));
      if (!Array.isArray(c)) return [];
      return c.map(normalizar).filter(function (x) {
        return isFinite(x.id) && isFinite(x.precio) && x.precio >= 0 && x.nombre;
      });
    } catch (e) { return []; }
  }

  function guardar() {
    try { localStorage.setItem(KEY, JSON.stringify(carrito)); } catch (e) { /* sin almacenamiento */ }
  }

  var carrito = leer();

  /* ---------- carrito (panel lateral) ---------- */
  function abrir() {
    $("#drawer").classList.add("on");
    $("#overlay").classList.add("on");
    $("#drawer").setAttribute("aria-hidden", "false");
  }
  function cerrar() {
    $("#drawer").classList.remove("on");
    $("#overlay").classList.remove("on");
    $("#drawer").setAttribute("aria-hidden", "true");
  }

  function el(tag, clase, texto) {
    var e = document.createElement(tag);
    if (clase) e.className = clase;
    if (texto !== undefined) e.textContent = texto;
    return e;
  }

  function render() {
    var cont = $("#cartItems");
    cont.textContent = "";
    var total = 0, n = 0;

    if (!carrito.length) cont.appendChild(el("p", "vacio", "Tu carrito está vacío."));

    carrito.forEach(function (it, i) {
      total += it.precio * it.cant;
      n += it.cant;

      var fila = el("div", "item");
      if (it.img) {
        var im = el("img"); im.src = it.img; im.alt = "";
        fila.appendChild(im);
      } else {
        fila.appendChild(el("div", "ph-mini", it.nombre.charAt(0)));
      }

      var info = el("div", "item-info");
      info.appendChild(el("strong", "", it.nombre));
      if (it.talla) info.appendChild(el("span", "", "Talla " + it.talla));
      info.appendChild(el("span", "", dinero(it.precio)));

      var qty = el("div", "qty");
      var menos = el("button", "", "−"); menos.type = "button"; menos.setAttribute("data-act", "menos"); menos.setAttribute("data-i", i);
      var mas = el("button", "", "+"); mas.type = "button"; mas.setAttribute("data-act", "mas"); mas.setAttribute("data-i", i);
      qty.appendChild(menos); qty.appendChild(el("span", "", String(it.cant))); qty.appendChild(mas);
      info.appendChild(qty);
      fila.appendChild(info);

      var quitar = el("button", "quitar", "Quitar"); quitar.type = "button";
      quitar.setAttribute("data-act", "quitar"); quitar.setAttribute("data-i", i);
      fila.appendChild(quitar);

      cont.appendChild(fila);
    });

    $("#cartCount").textContent = String(n);
    $("#cartTotal").textContent = dinero(total);
    $("#checkoutBtn").disabled = !carrito.length;
  }

  function anadir(item) {
    var ex = carrito.filter(function (x) { return x.id === item.id && x.talla === item.talla; })[0];
    if (ex) {
      if (ex.cant < item.stock) ex.cant++;
    } else {
      carrito.push(normalizar({
        id: item.id, nombre: item.nombre, precio: item.precio, talla: item.talla,
        cant: 1, img: item.img, stock: item.stock
      }));
    }
    guardar(); render(); abrir();
  }

  $("#cartItems").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-act]");
    if (!b) return;
    var i = Number(b.getAttribute("data-i")), it = carrito[i];
    if (!it) return;
    var act = b.getAttribute("data-act");
    if (act === "mas" && it.cant < it.stock) it.cant++;
    if (act === "menos") it.cant--;
    if (act === "quitar" || it.cant <= 0) carrito.splice(i, 1);
    guardar(); render();
  });

  $("#cartBtn").addEventListener("click", function () { render(); abrir(); });
  $("#cartClose").addEventListener("click", cerrar);
  $("#overlay").addEventListener("click", cerrar);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") cerrar(); });

  /* ---------- pedido por WhatsApp ---------- */
  $("#checkoutBtn").addEventListener("click", function () {
    var nota = $("#checkoutNote");
    nota.textContent = "";
    if (!carrito.length) return;
    var wa = String(cfg.whatsapp || "").replace(/\D/g, "");
    if (!wa) {
      nota.textContent = "La tienda aún no configuró su WhatsApp. Inténtalo más tarde.";
      return;
    }
    var total = 0;
    var lineas = carrito.map(function (it) {
      total += it.precio * it.cant;
      return "- " + it.cant + "x " + it.nombre + (it.talla ? " (Talla " + it.talla + ")" : "") +
        " — " + dinero(it.precio * it.cant);
    });
    var texto = "Hola! Quiero hacer este pedido en " + (cfg.nombre || "la tienda") + ":\n\n" +
      lineas.join("\n") + "\n\nTotal: " + dinero(total);
    window.open("https://wa.me/" + wa + "?text=" + encodeURIComponent(texto), "_blank", "noopener");
  });

  /* ---------- página de producto ---------- */
  var tallas = $("#tallas");
  if (tallas) {
    tallas.addEventListener("click", function (e) {
      var b = e.target.closest(".talla");
      if (!b) return;
      $$(".talla", tallas).forEach(function (t) { t.classList.remove("sel"); });
      b.classList.add("sel");
      $("#aviso").textContent = "";
    });
  }

  var addBtn = $("#addBtn");
  if (addBtn) {
    addBtn.addEventListener("click", function () {
      var hayTallas = $$(".talla").length > 0;
      var sel = $(".talla.sel");
      if (hayTallas && !sel) {
        $("#aviso").textContent = "Elige una talla para continuar.";
        return;
      }
      anadir({
        id: Number(addBtn.getAttribute("data-id")),
        nombre: addBtn.getAttribute("data-nombre"),
        precio: Number(addBtn.getAttribute("data-precio")),
        stock: Number(addBtn.getAttribute("data-stock")),
        img: addBtn.getAttribute("data-img") || "",
        talla: sel ? sel.getAttribute("data-talla") : ""
      });
    });
  }

  $$(".thumb").forEach(function (t) {
    t.addEventListener("click", function () {
      var main = $("#galMain");
      if (main) main.src = t.getAttribute("data-src");
      $$(".thumb").forEach(function (x) { x.classList.remove("act"); });
      t.classList.add("act");
    });
  });

  /* ---------- menú móvil ---------- */
  var menuBtn = $("#menuBtn");
  if (menuBtn) menuBtn.addEventListener("click", function () { $("#nav").classList.toggle("abierto"); });

  render();
})();
