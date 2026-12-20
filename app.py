import hmac
import os
import re
import secrets
import time
from datetime import datetime
from functools import wraps

from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
EN_RENDER = bool(os.environ.get("RENDER"))

app = Flask(__name__)
# Si no defines SECRET_KEY se usa una clave aleatoria (las sesiones se reinician
# al reiniciar el servidor). En Render define SECRET_KEY para que sea estable.
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    MAX_CONTENT_LENGTH=12 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=EN_RENDER,
    PERMANENT_SESSION_LIFETIME=60 * 60 * 12,
)

# Contraseña del dueño. En Render es OBLIGATORIO definir ADMIN_PASSWORD.
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
CLAVE_LOCAL = False
if not ADMIN_PASSWORD and not EN_RENDER:
    ADMIN_PASSWORD = "admin123"  # solo para pruebas en tu computadora
    CLAVE_LOCAL = True

# --- Base de datos: PostgreSQL si existe DATABASE_URL, si no SQLite local ---
database_url = os.environ.get("DATABASE_URL")
if database_url:
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql://", 1)
    # SQLAlchemy 2.1 usa por defecto el driver "psycopg" (v3); forzamos psycopg2
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg2://", 1)
else:
    database_url = "sqlite:///" + os.path.join(BASE_DIR, "tienda.db")

app.config["SQLALCHEMY_DATABASE_URI"] = database_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}

db = SQLAlchemy(app)

CATEGORIAS_SUGERIDAS = ["Camisetas", "Sudaderas", "Pantalones", "Gorras", "Accesorios"]
MAX_IMG = 4 * 1024 * 1024  # 4 MB por imagen

AJUSTES_DEFECTO = {
    "nombre_tienda": os.environ.get("STORE_NAME", "MI TIENDA"),
    "anuncio": "NUEVA COLECCIÓN YA DISPONIBLE · PEDIDOS POR WHATSAPP",
    "hero_titulo": "Nueva colección",
    "hero_subtitulo": "Ropa hecha para quienes no siguen la corriente.",
    "hero_boton": "Comprar ahora",
    "hero_img_id": "",
    "whatsapp": "",
    "instagram": "",
    "moneda": "$",
    "pie": "Todos los derechos reservados.",
}
CAMPOS_TEXTO = {
    "nombre_tienda": 40, "anuncio": 160, "hero_titulo": 60, "hero_subtitulo": 200,
    "hero_boton": 30, "pie": 120,
}


# ----------------------------- Modelos -----------------------------
class Imagen(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.LargeBinary, nullable=False)
    mime = db.Column(db.String(30), nullable=False)


class Producto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    descripcion = db.Column(db.Text, default="")
    precio = db.Column(db.Float, nullable=False)
    precio_antes = db.Column(db.Float, nullable=True)
    categoria = db.Column(db.String(50), nullable=False, default="Otros")
    tallas = db.Column(db.String(120), nullable=False, default="ÚNICA")
    stock = db.Column(db.Integer, nullable=False, default=0)
    visible = db.Column(db.Boolean, nullable=False, default=True)
    destacado = db.Column(db.Boolean, nullable=False, default=False)
    imagen_id = db.Column(db.Integer, nullable=True)
    imagen2_id = db.Column(db.Integer, nullable=True)
    creado = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def lista_tallas(self):
        return [t for t in (self.tallas or "").split(",") if t]

    @property
    def agotado(self):
        return self.stock <= 0

    @property
    def en_oferta(self):
        return bool(self.precio_antes) and self.precio_antes > self.precio

    @property
    def descuento(self):
        if not self.en_oferta:
            return 0
        return round((1 - self.precio / self.precio_antes) * 100)


class Ajuste(db.Model):
    clave = db.Column(db.String(50), primary_key=True)
    valor = db.Column(db.Text, nullable=False, default="")


with app.app_context():
    db.create_all()


# ----------------------------- Utilidades -----------------------------
def a_numero(texto):
    try:
        v = float(str(texto).strip().replace(",", "."))
    except (ValueError, TypeError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def a_entero(texto):
    try:
        return int(str(texto).strip())
    except (ValueError, TypeError):
        return None


def ajustes():
    if "cfg" not in g:
        datos = dict(AJUSTES_DEFECTO)
        try:
            for a in Ajuste.query.all():
                datos[a.clave] = a.valor
        except Exception:
            db.session.rollback()
        g.cfg = datos
    return g.cfg


def set_ajuste(clave, valor):
    a = db.session.get(Ajuste, clave)
    if a:
        a.valor = valor
    else:
        db.session.add(Ajuste(clave=clave, valor=valor))


def categorias_publicas():
    if "cats" not in g:
        try:
            filas = (db.session.query(Producto.categoria, func.count(Producto.id))
                     .filter(Producto.visible.is_(True))
                     .group_by(Producto.categoria)
                     .order_by(Producto.categoria).all())
            g.cats = [(c, n) for c, n in filas]
        except Exception:
            db.session.rollback()
            g.cats = []
    return g.cats


def todas_categorias():
    existentes = {c for (c,) in db.session.query(Producto.categoria).distinct()}
    return sorted(set(CATEGORIAS_SUGERIDAS) | existentes)


def detectar_imagen(b):
    if b.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def guardar_imagen(archivo):
    """Devuelve (id_imagen, error). Valida el contenido real del archivo."""
    if not archivo or not archivo.filename:
        return None, None
    data = archivo.read()
    if not data:
        return None, None
    if len(data) > MAX_IMG:
        return None, "Cada imagen debe pesar menos de 4 MB."
    mime = detectar_imagen(data)
    if not mime:
        return None, "Formato de imagen no válido. Usa JPG, PNG, WEBP o GIF."
    img = Imagen(data=data, mime=mime)
    db.session.add(img)
    db.session.flush()
    return img.id, None


def borrar_imagen(iid):
    if iid:
        img = db.session.get(Imagen, iid)
        if img:
            db.session.delete(img)


def normalizar_tallas(texto):
    vistas = []
    for t in re.split(r"[,;/\n]+", texto or ""):
        t = t.strip().upper()[:10]
        if t and t not in vistas:
            vistas.append(t)
    return ",".join(vistas[:12]) or "ÚNICA"


# ----------------------------- Seguridad -----------------------------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.before_request
def proteger_formularios():
    if request.method == "POST":
        esperado = session.get("csrf")
        recibido = request.form.get("csrf_token", "")
        if not esperado or not hmac.compare_digest(recibido, esperado):
            abort(400)


def login_required(f):
    @wraps(f)
    def envoltura(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login", next=request.path))
        return f(*args, **kwargs)
    return envoltura


INTENTOS = {}


def ip_cliente():
    return (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()


def bloqueado(ip):
    n, t = INTENTOS.get(ip, (0, 0))
    if n >= 5 and time.time() - t < 600:
        return True
    if n >= 5:
        INTENTOS.pop(ip, None)
    return False


def registrar_fallo(ip):
    n, _ = INTENTOS.get(ip, (0, 0))
    INTENTOS[ip] = (n + 1, time.time())


@app.after_request
def cabeceras(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.path.startswith("/admin"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ----------------------------- Plantillas -----------------------------
@app.template_filter("dinero")
def filtro_dinero(valor):
    try:
        return f"{ajustes()['moneda']}{float(valor):,.2f}"
    except (ValueError, TypeError):
        return ""


@app.context_processor
def inyectar():
    cfg = ajustes()
    wa = re.sub(r"\D", "", cfg.get("whatsapp", ""))
    return dict(
        cfg=cfg,
        wa=wa,
        es_admin=bool(session.get("admin")),
        csrf_token=csrf_token,
        cats_nav=categorias_publicas()[:6],
        anio=datetime.utcnow().year,
        js_cfg={"nombre": cfg["nombre_tienda"], "whatsapp": wa, "moneda": cfg["moneda"]},
    )


@app.errorhandler(404)
def no_encontrado(e):
    return render_template("404.html"), 404


@app.errorhandler(413)
def muy_grande(e):
    flash("Las imágenes son demasiado grandes (máximo 4 MB cada una).", "error")
    return redirect(request.referrer or url_for("admin"))


# ----------------------------- Tienda pública -----------------------------
@app.route("/")
def index():
    base = Producto.query.filter(Producto.visible.is_(True))
    destacados = (base.filter(Producto.destacado.is_(True))
                  .order_by(Producto.id.desc()).limit(8).all())
    nuevos = base.order_by(Producto.id.desc()).limit(8).all()
    return render_template("index.html", destacados=destacados, nuevos=nuevos,
                           total=base.count(), categorias=categorias_publicas())


@app.route("/tienda")
def tienda():
    cat = request.args.get("cat", "").strip()
    q = request.args.get("q", "").strip()[:60]
    orden = request.args.get("orden", "nuevo")
    consulta = Producto.query.filter(Producto.visible.is_(True))
    if cat:
        consulta = consulta.filter(Producto.categoria == cat)
    if q:
        consulta = consulta.filter(Producto.nombre.ilike(f"%{q}%"))
    if orden == "precio_asc":
        consulta = consulta.order_by(Producto.precio.asc(), Producto.id.desc())
    elif orden == "precio_desc":
        consulta = consulta.order_by(Producto.precio.desc(), Producto.id.desc())
    else:
        orden = "nuevo"
        consulta = consulta.order_by(Producto.id.desc())
    return render_template("tienda.html", productos=consulta.all(), cat=cat, q=q,
                           orden=orden, categorias=categorias_publicas())


@app.route("/producto/<int:pid>")
def producto(pid):
    p = db.session.get(Producto, pid)
    if not p or (not p.visible and not session.get("admin")):
        abort(404)
    relacionados = (Producto.query
                    .filter(Producto.visible.is_(True), Producto.categoria == p.categoria,
                            Producto.id != p.id)
                    .order_by(Producto.id.desc()).limit(4).all())
    return render_template("producto.html", p=p, relacionados=relacionados)


@app.route("/img/<int:iid>")
def imagen(iid):
    img = db.session.get(Imagen, iid)
    if not img:
        abort(404)
    resp = Response(bytes(img.data), mimetype=img.mime)
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


# ----------------------------- Acceso del dueño -----------------------------
@app.route("/admin/login", methods=["GET", "POST"])
def login():
    if session.get("admin"):
        return redirect(url_for("admin"))
    if request.method == "POST":
        ip = ip_cliente()
        if bloqueado(ip):
            flash("Demasiados intentos. Espera unos minutos e inténtalo de nuevo.", "error")
        elif not ADMIN_PASSWORD:
            flash("Falta configurar la variable ADMIN_PASSWORD en Render.", "error")
        elif hmac.compare_digest(request.form.get("password", "").encode(),
                                 ADMIN_PASSWORD.encode()):
            session.clear()
            session["admin"] = True
            session.permanent = True
            INTENTOS.pop(ip, None)
            destino = request.form.get("next", "")
            if not destino.startswith("/") or destino.startswith("//") or "\\" in destino:
                destino = url_for("admin")
            return redirect(destino)
        else:
            registrar_fallo(ip)
            flash("Contraseña incorrecta.", "error")
    return render_template("login.html", next=request.args.get("next", request.form.get("next", "")),
                           local=CLAVE_LOCAL)


@app.route("/admin/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


# ----------------------------- Panel del dueño -----------------------------
@app.route("/admin")
@login_required
def admin():
    productos = Producto.query.order_by(Producto.id.desc()).all()
    stats = {
        "total": len(productos),
        "visibles": sum(1 for p in productos if p.visible),
        "agotados": sum(1 for p in productos if p.agotado),
    }
    return render_template("admin.html", productos=productos, stats=stats)


def valores_de(p):
    if not p:
        return {"nombre": "", "descripcion": "", "precio": "", "precio_antes": "",
                "categoria": "", "tallas": "S, M, L, XL", "stock": "10",
                "visible": True, "destacado": False}
    return {"nombre": p.nombre, "descripcion": p.descripcion or "",
            "precio": f"{p.precio:.2f}",
            "precio_antes": f"{p.precio_antes:.2f}" if p.precio_antes else "",
            "categoria": p.categoria, "tallas": p.tallas.replace(",", ", "),
            "stock": str(p.stock), "visible": p.visible, "destacado": p.destacado}


def leer_formulario():
    f = request.form
    v = {
        "nombre": f.get("nombre", "").strip(),
        "descripcion": f.get("descripcion", "").strip(),
        "precio": f.get("precio", "").strip(),
        "precio_antes": f.get("precio_antes", "").strip(),
        "categoria": f.get("categoria", "").strip(),
        "tallas": f.get("tallas", "").strip(),
        "stock": f.get("stock", "").strip(),
        "visible": f.get("visible") == "on",
        "destacado": f.get("destacado") == "on",
    }
    errores = []
    if not v["nombre"]:
        errores.append("Escribe el nombre del producto.")
    elif len(v["nombre"]) > 120:
        errores.append("El nombre es demasiado largo (máximo 120 caracteres).")
    if len(v["descripcion"]) > 2000:
        errores.append("La descripción es demasiado larga (máximo 2000 caracteres).")
    precio = a_numero(v["precio"])
    if precio is None or precio <= 0 or precio >= 1_000_000:
        errores.append("El precio debe ser un número mayor a cero.")
        precio = None
    antes = None
    if v["precio_antes"]:
        antes = a_numero(v["precio_antes"])
        if antes is None or (precio is not None and antes <= precio):
            errores.append("El precio anterior debe ser mayor al precio actual.")
            antes = None
    stock = a_entero(v["stock"])
    if stock is None or stock < 0 or stock > 100000:
        errores.append("El stock debe ser un número entero de 0 en adelante.")
    datos = {
        "nombre": v["nombre"], "descripcion": v["descripcion"],
        "precio": round(precio, 2) if precio is not None else None,
        "precio_antes": round(antes, 2) if antes is not None else None,
        "categoria": (v["categoria"][:50] or "Otros"),
        "tallas": normalizar_tallas(v["tallas"]),
        "stock": stock, "visible": v["visible"], "destacado": v["destacado"],
    }
    datos["categoria"] = datos["categoria"][:1].upper() + datos["categoria"][1:]
    return v, datos, errores


@app.route("/admin/nuevo", methods=["GET", "POST"], defaults={"pid": None})
@app.route("/admin/editar/<int:pid>", methods=["GET", "POST"])
@login_required
def admin_producto(pid):
    p = db.session.get(Producto, pid) if pid else None
    if pid and not p:
        abort(404)
    if request.method == "POST":
        v, datos, errores = leer_formulario()
        img1, err1 = guardar_imagen(request.files.get("imagen1"))
        img2, err2 = guardar_imagen(request.files.get("imagen2"))
        errores += [e for e in (err1, err2) if e]
        if errores:
            db.session.rollback()
            for e in errores:
                flash(e, "error")
            return render_template("admin_form.html", p=p, v=v, categorias=todas_categorias())
        if not p:
            p = Producto()
            db.session.add(p)
        for campo, valor in datos.items():
            setattr(p, campo, valor)
        if img1:
            borrar_imagen(p.imagen_id)
            p.imagen_id = img1
        if img2:
            borrar_imagen(p.imagen2_id)
            p.imagen2_id = img2
        elif request.form.get("quitar2") == "on":
            borrar_imagen(p.imagen2_id)
            p.imagen2_id = None
        db.session.commit()
        flash("Producto guardado correctamente.", "ok")
        return redirect(url_for("admin"))
    return render_template("admin_form.html", p=p, v=valores_de(p), categorias=todas_categorias())


@app.route("/admin/visible/<int:pid>", methods=["POST"])
@login_required
def admin_visible(pid):
    p = db.session.get(Producto, pid)
    if not p:
        abort(404)
    p.visible = not p.visible
    db.session.commit()
    flash("Producto " + ("visible" if p.visible else "oculto") + " en la tienda.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/eliminar/<int:pid>", methods=["POST"])
@login_required
def admin_eliminar(pid):
    p = db.session.get(Producto, pid)
    if not p:
        abort(404)
    borrar_imagen(p.imagen_id)
    borrar_imagen(p.imagen2_id)
    db.session.delete(p)
    db.session.commit()
    flash("Producto eliminado.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/ajustes", methods=["GET", "POST"])
@login_required
def admin_ajustes():
    if request.method == "POST":
        f = request.form
        v = {**ajustes(), **{k: f.get(k, "").strip() for k in
                             list(CAMPOS_TEXTO) + ["whatsapp", "instagram", "moneda"]}}
        errores = []
        if not v["nombre_tienda"]:
            errores.append("Escribe el nombre de la tienda.")
        wa = re.sub(r"\D", "", v["whatsapp"])
        if wa and not 8 <= len(wa) <= 15:
            errores.append("WhatsApp: escribe el número completo con código de país, solo números "
                           "(ejemplo: 593991234567).")
        ig = v["instagram"].rstrip("/").split("/")[-1].split("?")[0].lstrip("@")
        if ig and not re.fullmatch(r"[A-Za-z0-9._]{1,30}", ig):
            errores.append("Instagram: escribe solo tu usuario (ejemplo: mitienda).")
        hero_id, err = guardar_imagen(request.files.get("hero_img"))
        if err:
            errores.append(err)
        if errores:
            db.session.rollback()
            for e in errores:
                flash(e, "error")
            return render_template("admin_ajustes.html", v=v)
        for campo, limite in CAMPOS_TEXTO.items():
            set_ajuste(campo, v[campo][:limite])
        set_ajuste("whatsapp", wa)
        set_ajuste("instagram", ig)
        set_ajuste("moneda", v["moneda"][:4] or "$")
        actual = ajustes().get("hero_img_id", "")
        if hero_id or f.get("quitar_hero") == "on":
            if str(actual).isdigit():
                borrar_imagen(int(actual))
            set_ajuste("hero_img_id", str(hero_id) if hero_id else "")
        db.session.commit()
        flash("Ajustes guardados.", "ok")
        return redirect(url_for("admin_ajustes"))
    return render_template("admin_ajustes.html", v=ajustes())


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    # 127.0.0.1: solo tu computadora puede entrar al probar en local
    app.run(host="127.0.0.1", port=port, debug=False)
