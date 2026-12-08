import hmac
from io import BytesIO
import os
import re
import secrets
import sqlite3
import uuid
from datetime import date, datetime
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from openpyxl import Workbook
import qrcode
from qrcode.image.svg import SvgPathImage
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import queries


# Centralizamos rutas y valores permitidos para que el resto de la app los reutilice.
BASE_DIR = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("INVENTORY_DATABASE", BASE_DIR / "inventario.db"))
UPLOAD_FOLDER = Path(os.environ.get("INVENTORY_UPLOAD_FOLDER", BASE_DIR / "uploads"))
ALLOWED_ROLES = {"admin", "standard", "viewer"}
ROLE_LABELS = {
    "admin": "Administrador",
    "standard": "Estándar",
    "viewer": "Visualización",
}
EQUIPMENT_STATUSES = ("Activo", "En reparación", "Baja")
MIN_PASSWORD_LENGTH = 8

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER


def get_db():
    """Abre una conexión SQLite y la reutiliza durante la solicitud actual."""
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        queries.enable_foreign_keys(g.db)
    return g.db


def initialize_database():
    """Crea las tablas necesarias y agrega columnas sin borrar datos existentes."""
    UPLOAD_FOLDER.mkdir(exist_ok=True)
    db = sqlite3.connect(DATABASE)
    try:
        queries.initialize_schema(db)
        db.commit()
    finally:
        db.close()


@app.before_request
def prepare_request():
    """Valida que cada formulario enviado venga de una sesión legítima."""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)
    if request.method == "POST":
        submitted = request.form.get("csrf_token", "")
        if not hmac.compare_digest(session["csrf_token"], submitted):
            abort(400, description="La solicitud no pasó la validación de seguridad.")


@app.teardown_appcontext
def close_db(_error=None):
    """Cierra la conexión al terminar la solicitud para liberar SQLite."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


@app.context_processor
def template_values():
    """Hace disponible el token CSRF en todos los formularios HTML."""
    return {"csrf_token": session.get("csrf_token", "")}


def login_required(view):
    """Impide que una ruta se use sin iniciar sesión."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def roles_required(*roles):
    """Permite una ruta solo a usuarios autenticados con alguno de estos roles."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


@app.before_request
def load_user():
    """Carga el usuario de la sesión para usar su rol en rutas y plantillas."""
    user_id = session.get("user_id")
    user = queries.get_user_by_id(get_db(), user_id) if user_id else None
    g.user = user if user and user["is_active"] else None


def get_equipment(equipment_id):
    """Obtiene el equipo junto con los nombres legibles de su área y proveedor."""
    return queries.get_equipment(get_db(), equipment_id)


def record_equipment_movement(db, equipment_id, equipment, username, action, details):
    """Guarda el actor y una copia de identificación del equipo para el historial."""
    queries.insert_equipment_movement(
        db,
        equipment_id,
        equipment,
        username,
        action,
        details,
        datetime.now().astimezone().isoformat(timespec="seconds"),
    )


def describe_equipment_changes(item, values):
    """Compara el equipo anterior con el formulario y resume solo los cambios."""
    db = get_db()
    changes = []
    field_labels = (
        ("name", "Nombre"),
        ("model", "Modelo"),
        ("equipment_type", "Tipo de equipo"),
        ("brand", "Marca"),
        ("ram", "RAM"),
        ("disk_space", "Espacio de disco"),
        ("storage_type", "Tipo de almacenamiento"),
        ("processor", "Procesador"),
        ("generation", "Generación"),
        ("operating_system", "Sistema operativo"),
        ("serial_number", "Número de serie"),
        ("warranty_expiration", "Vencimiento de garantía"),
        ("invoice_number", "Número de factura"),
        ("assigned_to", "Persona asignada"),
        ("status", "Estatus"),
    )
    for field, label in field_labels:
        old_value = item[field]
        new_value = values[field]
        if old_value != new_value:
            changes.append(f"{label}: {old_value or '—'} → {new_value or '—'}")

    related_fields = (
        ("area_id", "area_name", "Área", "areas"),
        ("provider_id", "provider_name", "Proveedor", "providers"),
    )
    for field, old_name, label, table in related_fields:
        new_id = values[field]
        if item[field] != new_id:
            new_name = queries.get_catalog_name(db, table, new_id)
            changes.append(f"{label}: {item[old_name]} → {new_name}")

    if item["purchase_order_file"] != values["purchase_order_file"]:
        changes.append("Orden de compra: archivo actualizado")
    return changes


def equipment_choices():
    """Carga las áreas y proveedores que se muestran en los selectores."""
    db = get_db()
    return {
        "areas": queries.list_areas(db),
        "providers": queries.list_providers(db),
    }


def is_valid_email(email):
    """Acepta un correo con una estructura básica y fácil de reconocer."""
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email))


def password_error(password):
    """Devuelve el motivo de rechazo si la contraseña incumple la política."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return "La contraseña debe tener al menos 8 caracteres."
    for index in range(len(password) - 3):
        digits = password[index:index + 4]
        if digits.isdigit():
            values = [int(digit) for digit in digits]
            if all(right - left == 1 for left, right in zip(values, values[1:])):
                return "La contraseña no puede contener 4 números consecutivos."
            if all(left - right == 1 for left, right in zip(values, values[1:])):
                return "La contraseña no puede contener 4 números consecutivos."
    return None


def record_user_movement(db, user_id, target, action, details):
    """Guarda el usuario afectado, quién hizo el cambio y su descripción."""
    queries.insert_user_movement(
        db,
        user_id,
        target,
        g.user["username"] if g.get("user") else target["username"],
        action,
        details,
        datetime.now().astimezone().isoformat(timespec="seconds"),
    )


def user_changes(before, after, password_changed=False):
    """Resume los datos del perfil que realmente se modificaron."""
    changes = []
    for field, label in (("username", "Usuario"), ("email", "Correo"), ("role", "Permisos")):
        old_value = before[field]
        new_value = after[field]
        if old_value != new_value:
            if field == "role":
                old_value = ROLE_LABELS[old_value]
                new_value = ROLE_LABELS[new_value]
            changes.append(f"{label}: {old_value or '—'} → {new_value or '—'}")
    if password_changed:
        changes.append("Contraseña actualizada")
    return changes


def would_remove_last_active_admin(db, target):
    """Evita que una edición o baja deje el sistema sin administrador activo."""
    if target["role"] != "admin":
        return False
    active_admins = queries.count_admins(db)
    return active_admins <= (1 if target["is_active"] else 0)


def save_pdf(field_name, current_file=None):
    """Valida un PDF subido y lo guarda con un nombre generado por la aplicación."""
    uploaded = request.files.get(field_name)
    if not uploaded or not uploaded.filename:
        return current_file
    original_name = secure_filename(uploaded.filename)
    if Path(original_name).suffix.lower() != ".pdf":
        raise ValueError("Solo se permiten archivos PDF.")
    if uploaded.mimetype != "application/pdf" and not original_name.lower().endswith(".pdf"):
        raise ValueError("El archivo debe ser un PDF.")
    if uploaded.stream.read(5) != b"%PDF-":
        raise ValueError("El contenido del archivo no parece ser un PDF válido.")
    uploaded.stream.seek(0)
    stored_name = f"{uuid.uuid4().hex}.pdf"
    uploaded.save(app.config["UPLOAD_FOLDER"] / stored_name)
    return stored_name


def read_equipment_form(existing=None, admin=True):
    """Valida el formulario; estándar solo puede cambiar los campos de asignación."""
    choices = equipment_choices()
    if admin:
        model = request.form.get("model", "").strip()
        equipment_type = request.form.get("equipment_type", "").strip()
        brand = request.form.get("brand", "").strip()
        ram = request.form.get("ram", "").strip()
        disk_space = request.form.get("disk_space", "").strip()
        storage_type = request.form.get("storage_type", "").strip()
        processor = request.form.get("processor", "").strip()
        generation = request.form.get("generation", "").strip()
        operating_system = request.form.get("operating_system", "").strip()
        serial_number = request.form.get("serial_number", "").strip()
        warranty_expiration = request.form.get("warranty_expiration", "").strip()
        invoice_number = request.form.get("invoice_number", "").strip()
        provider_id = request.form.get("provider_id", "")
        invoice_file = existing["invoice_file"] if existing else None
        purchase_order_file = existing["purchase_order_file"] if existing else None
    else:
        model = existing["model"]
        equipment_type = existing["equipment_type"]
        brand = existing["brand"]
        ram = existing["ram"]
        disk_space = existing["disk_space"]
        storage_type = existing["storage_type"]
        processor = existing["processor"]
        generation = existing["generation"]
        operating_system = existing["operating_system"]
        serial_number = existing["serial_number"]
        warranty_expiration = existing["warranty_expiration"]
        invoice_number = existing["invoice_number"]
        provider_id = existing["provider_id"]
        invoice_file = existing["invoice_file"]
        purchase_order_file = existing["purchase_order_file"]

    name = request.form.get("name", "").strip()
    area_id = request.form.get("area_id", "")
    assigned_to = request.form.get("assigned_to", "").strip()
    status = request.form.get("status", "")

    if not name or not area_id or status not in EQUIPMENT_STATUSES:
        raise ValueError("Completa el nombre, el área y un estatus válido.")
    if admin and (
        not model
        or not equipment_type
        or not brand
        or not ram
        or not disk_space
        or not storage_type
        or not processor
        or not generation
        or not operating_system
        or not serial_number
        or not warranty_expiration
        or not invoice_number
        or not provider_id
        or not (
            purchase_order_file
            or (
                request.files.get("purchase_order_file")
                and request.files["purchase_order_file"].filename
            )
        )
    ):
        raise ValueError("Completa todos los campos obligatorios y adjunta la orden de compra en PDF.")

    try:
        area_id = int(area_id)
        provider_id = int(provider_id) if admin else provider_id
    except ValueError:
        raise ValueError("Selecciona un área y proveedor válidos.") from None

    if not any(int(area["id"]) == area_id for area in choices["areas"]):
        raise ValueError("El área seleccionada no existe.")
    if admin and not any(int(provider["id"]) == provider_id for provider in choices["providers"]):
        raise ValueError("El proveedor seleccionado no existe.")
    if admin:
        try:
            date.fromisoformat(warranty_expiration)
        except ValueError:
            raise ValueError("La fecha de garantía no es válida.") from None
        purchase_order_file = save_pdf("purchase_order_file", purchase_order_file)

    return {
        "model": model,
        "equipment_type": equipment_type,
        "brand": brand,
        "ram": ram,
        "disk_space": disk_space,
        "storage_type": storage_type,
        "processor": processor,
        "generation": generation,
        "operating_system": operating_system,
        "serial_number": serial_number,
        "name": name,
        "area_id": area_id,
        "warranty_expiration": warranty_expiration,
        "invoice_number": invoice_number,
        "invoice_file": invoice_file,
        "purchase_order_file": purchase_order_file,
        "provider_id": provider_id,
        "assigned_to": assigned_to,
        "status": status,
    }


@app.route("/setup", methods=["GET", "POST"])
def setup():
    """Permite crear el primer administrador; después la ruta deja de estar disponible."""
    db = get_db()
    if queries.count_users(db):
        return redirect(url_for("login"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        password_problem = password_error(password)
        if not re.fullmatch(r"[\w.@+-]{3,50}", username) or not is_valid_email(email):
            flash("Usa un usuario válido y un correo electrónico válido.", "danger")
        elif password_problem:
            flash(password_problem, "danger")
        else:
            try:
                queries.create_user(
                    db, username, email, generate_password_hash(password), "admin"
                )
                target = queries.get_user_by_username(db, username)
                record_user_movement(
                    db,
                    target["id"],
                    target,
                    "Alta",
                    "Cuenta administradora inicial creada.",
                )
                db.commit()
                flash("Administrador creado. Ya puedes iniciar sesión.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("Ese usuario o correo ya está registrado.", "danger")
    return render_template("setup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    """Comprueba la contraseña y guarda el identificador de usuario en la sesión."""
    db = get_db()
    if queries.count_users(db) == 0:
        return redirect(url_for("setup"))
    if request.method == "POST":
        user = queries.get_user_by_username(
            db, request.form.get("username", "").strip()
        )
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session["user_id"] = user["id"]
            session["csrf_token"] = secrets.token_hex(32)
            return redirect(url_for("index"))
        flash("Usuario o contraseña incorrectos.", "danger")
    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():
    """Termina la sesión actual."""
    session.clear()
    return redirect(url_for("login"))


@app.get("/")
@login_required
def index():
    """Muestra todos los equipos o, para visualización, solo los activos."""
    search_term = request.args.get("q", "").strip()
    equipment = queries.list_equipment(
        get_db(), active_only=g.user["role"] == "viewer"
    )
    return render_template(
        "index.html", equipment=equipment, search_term=search_term
    )


@app.get("/administracion")
@roles_required("admin")
def administration():
    """Agrupa los catálogos de áreas y proveedores bajo Administración."""
    return render_template("administration.html")


@app.get("/historial")
@roles_required("admin", "standard")
def movement_history():
    """Agrupa los movimientos y cuenta cuántos tiene cada número de serie."""
    groups = queries.list_equipment_movement_groups(get_db())
    return render_template(
        "history.html", groups=groups, movements=None, item=None
    )


@app.get("/equipos/<int:equipment_id>/historial")
@roles_required("admin", "standard")
def equipment_history(equipment_id):
    """Muestra los movimientos de un equipo que aún existe en el inventario."""
    item = get_equipment(equipment_id)
    if item is None:
        abort(404)
    movements = queries.list_movements_for_equipment(get_db(), equipment_id)
    return render_template(
        "history.html", groups=None, movements=movements, item=item,
        serial_number=item["serial_number"],
    )


@app.get("/historial/serie/<path:serial_number>")
@roles_required("admin", "standard")
def serial_history(serial_number):
    """Muestra juntos los movimientos que comparten número de serie."""
    movements = queries.list_movements_for_serial(get_db(), serial_number)
    if not movements:
        abort(404)
    return render_template(
        "history.html",
        groups=None,
        movements=movements,
        item=None,
        serial_number=serial_number,
    )


def equipment_qr_data(item):
    """Arma el texto legible que el teléfono obtiene al escanear el QR."""
    fields = (
        ("Equipo", item["name"]),
        ("Tipo de equipo", item["equipment_type"]),
        ("Marca", item["brand"]),
        ("Modelo", item["model"]),
        ("Número de serie", item["serial_number"]),
        ("RAM", item["ram"]),
        ("Espacio de disco", item["disk_space"]),
        ("Tipo de almacenamiento", item["storage_type"]),
        ("Procesador", item["processor"]),
        ("Generación", item["generation"]),
        ("Sistema operativo", item["operating_system"]),
        ("Área", item["area_name"]),
        ("Persona asignada", item["assigned_to"] or "Sin asignar"),
        ("Vencimiento de garantía", item["warranty_expiration"]),
        ("Número de factura", item["invoice_number"]),
        ("Proveedor", item["provider_name"]),
        ("Estatus", item["status"]),
    )
    return "Inventario Marina\n" + "\n".join(
        f"{label}: {value or '—'}" for label, value in fields
    )


@app.get("/equipos/<int:equipment_id>/qr")
@login_required
def equipment_qr(equipment_id):
    """Muestra el código QR y el resumen del equipo seleccionado."""
    item = get_equipment(equipment_id)
    if item is None or (
        g.user["role"] == "viewer" and item["status"] != "Activo"
    ):
        abort(404)
    return render_template("equipment_qr.html", item=item)


@app.get("/equipos/<int:equipment_id>/qr.svg")
@login_required
def equipment_qr_svg(equipment_id):
    """Genera una imagen SVG con los datos del equipo codificados en QR."""
    item = get_equipment(equipment_id)
    if item is None or (
        g.user["role"] == "viewer" and item["status"] != "Activo"
    ):
        abort(404)

    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=4,
    )
    qr.add_data(equipment_qr_data(item))
    qr.make(fit=True)
    image = qr.make_image(image_factory=SvgPathImage)
    output = BytesIO()
    image.save(output)
    output.seek(0)
    return send_file(
        output,
        mimetype="image/svg+xml",
        as_attachment=request.args.get("download") == "1",
        download_name=f"equipo-{secure_filename(item['serial_number'])}-qr.svg",
    )


@app.route("/equipos/nuevo", methods=["GET", "POST"])
@roles_required("admin", "standard")
def equipment_create():
    """Registra un equipo y, en la misma operación, su movimiento de alta."""
    choices = equipment_choices()
    if request.method == "POST":
        try:
            values = read_equipment_form(admin=True)
            db = get_db()
            equipment_id = queries.insert_equipment(db, values)
            record_equipment_movement(
                db,
                equipment_id,
                values,
                g.user["username"],
                "Alta",
                "Equipo dado de alta en el inventario.",
            )
            db.commit()
            flash("Equipo agregado correctamente.", "success")
            return redirect(url_for("index"))
        except (ValueError, sqlite3.IntegrityError) as error:
            flash(str(error) if isinstance(error, ValueError) else "El número de serie ya existe.", "danger")
    return render_template("equipment_form.html", item=None, choices=choices, is_admin=True)


@app.route("/equipos/<int:equipment_id>/editar", methods=["GET", "POST"])
@roles_required("admin", "standard")
def equipment_edit(equipment_id):
    """Actualiza el equipo y registra quién cambió cada dato."""
    item = get_equipment(equipment_id)
    if item is None:
        abort(404)
    is_admin = g.user["role"] == "admin"
    choices = equipment_choices()
    if request.method == "POST":
        try:
            values = read_equipment_form(existing=item, admin=is_admin)
            values["id"] = equipment_id
            db = get_db()
            changes = describe_equipment_changes(item, values)
            if is_admin:
                queries.update_equipment_admin(db, values)
            else:
                queries.update_equipment_standard(db, values)
            if changes:
                action = "Baja" if item["status"] != "Baja" and values["status"] == "Baja" else "Edición"
                record_equipment_movement(
                    db,
                    equipment_id,
                    values,
                    g.user["username"],
                    action,
                    "; ".join(changes),
                )
            db.commit()
            flash("Equipo actualizado.", "success")
            return redirect(url_for("index"))
        except (ValueError, sqlite3.IntegrityError) as error:
            flash(str(error) if isinstance(error, ValueError) else "El número de serie ya existe.", "danger")
    return render_template("equipment_form.html", item=item, choices=choices, is_admin=is_admin)


@app.post("/equipos/<int:equipment_id>/eliminar")
@roles_required("admin")
def equipment_delete(equipment_id):
    """Registra la eliminación antes de borrar el equipo y sus archivos adjuntos."""
    item = get_equipment(equipment_id)
    if item is None:
        abort(404)
    db = get_db()
    record_equipment_movement(
        db,
        equipment_id,
        item,
        g.user["username"],
        "Eliminación",
        (
            f"Equipo eliminado del inventario. Estatus: {item['status']}; "
            f"área: {item['area_name']}; "
            f"persona asignada: {item['assigned_to'] or '—'}."
        ),
    )
    queries.delete_equipment(db, equipment_id)
    db.commit()
    for filename in (item["invoice_file"], item["purchase_order_file"]):
        if filename:
            (UPLOAD_FOLDER / filename).unlink(missing_ok=True)
    flash("Equipo eliminado.", "success")
    return redirect(url_for("index"))


@app.route("/areas", methods=["GET", "POST"])
@roles_required("admin")
def areas():
    """Permite dar de alta áreas y ver cuántos equipos están asignados."""
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("El nombre del área es obligatorio.", "danger")
        else:
            try:
                queries.insert_area(db, name)
                db.commit()
                flash("Área agregada.", "success")
                return redirect(url_for("areas"))
            except sqlite3.IntegrityError:
                flash("Ya existe un área con ese nombre.", "danger")
    rows = queries.list_areas_with_equipment_count(db)
    return render_template("catalog.html", title="Áreas", rows=rows, kind="area")


@app.get("/areas/<int:area_id>")
@roles_required("admin")
def area_detail(area_id):
    """Lista los equipos que pertenecen al área seleccionada."""
    db = get_db()
    area = queries.get_area(db, area_id)
    if area is None:
        abort(404)
    equipment = queries.list_equipment_for_area(db, area_id)
    return render_template("catalog_detail.html", title="Área", entry=area, equipment=equipment)


@app.route("/proveedores", methods=["GET", "POST"])
@roles_required("admin")
def providers():
    """Permite dar de alta proveedores y contar sus equipos."""
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("El nombre del proveedor es obligatorio.", "danger")
        else:
            try:
                queries.insert_provider(db, name)
                db.commit()
                flash("Proveedor agregado.", "success")
                return redirect(url_for("providers"))
            except sqlite3.IntegrityError:
                flash("Ya existe un proveedor con ese nombre.", "danger")
    rows = queries.list_providers_with_equipment_count(db)
    return render_template("catalog.html", title="Proveedores", rows=rows, kind="provider")


@app.get("/proveedores/<int:provider_id>")
@roles_required("admin")
def provider_detail(provider_id):
    """Lista los equipos que fueron comprados a este proveedor."""
    db = get_db()
    provider = queries.get_provider(db, provider_id)
    if provider is None:
        abort(404)
    equipment = queries.list_equipment_for_provider(db, provider_id)
    return render_template("catalog_detail.html", title="Proveedor", entry=provider, equipment=equipment)


@app.route("/usuarios", methods=["GET", "POST"])
@roles_required("admin", "standard")
def users():
    """Permite a admin y estándar dar de alta perfiles con permisos permitidos."""
    db = get_db()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role", "")
        problem = password_error(password)
        if not re.fullmatch(r"[\w.@+-]{3,50}", username) or not is_valid_email(email):
            flash("Ingresa un usuario válido y un correo electrónico válido.", "danger")
        elif problem:
            flash(problem, "danger")
        elif role not in ALLOWED_ROLES:
            flash("Selecciona un perfil de permisos válido.", "danger")
        elif g.user["role"] == "standard" and role == "admin":
            flash("Solo un administrador puede crear otro perfil administrador.", "danger")
        else:
            try:
                queries.create_user(db, username, email, generate_password_hash(password), role)
                target = queries.get_user_by_username(db, username)
                record_user_movement(
                    db,
                    target["id"],
                    target,
                    "Alta",
                    f"Perfil creado con permisos de {ROLE_LABELS[role]}.",
                )
                db.commit()
                flash("Usuario creado.", "success")
                return redirect(url_for("users"))
            except sqlite3.IntegrityError:
                flash("Ese nombre de usuario o correo ya está registrado.", "danger")
    user_rows = queries.list_users(db)
    return render_template(
        "users.html",
        users=user_rows,
        can_create_admin=g.user["role"] == "admin",
    )


@app.route("/usuarios/<int:user_id>/editar", methods=["GET", "POST"])
@roles_required("admin", "standard")
def user_edit(user_id):
    """Actualiza un perfil y guarda en el historial quién hizo el cambio."""
    db = get_db()
    target = queries.get_user_for_deletion(db, user_id)
    if target is None:
        abort(404)
    is_admin = g.user["role"] == "admin"
    if not is_admin and target["role"] == "admin":
        abort(403)

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role", target["role"])
        password = request.form.get("password", "")
        problem = password_error(password) if password else None
        if not re.fullmatch(r"[\w.@+-]{3,50}", username) or not is_valid_email(email):
            flash("Ingresa un usuario válido y un correo electrónico válido.", "danger")
        elif problem:
            flash(problem, "danger")
        elif role not in ALLOWED_ROLES:
            flash("Selecciona un perfil de permisos válido.", "danger")
        elif not is_admin and role == "admin":
            flash("Solo un administrador puede asignar permisos de administrador.", "danger")
        elif role != "admin" and would_remove_last_active_admin(db, target):
            flash("Debe quedar al menos un administrador activo.", "danger")
        else:
            try:
                password_hash = generate_password_hash(password) if password else None
                queries.update_user(
                    db, user_id, username, email, role, password_hash
                )
                updated = queries.get_user_for_deletion(db, user_id)
                changes = user_changes(target, updated, password_changed=bool(password))
                if changes:
                    record_user_movement(
                        db, user_id, updated, "Modificación", "; ".join(changes)
                    )
                db.commit()
                flash("Perfil actualizado.", "success")
                return redirect(url_for("users"))
            except sqlite3.IntegrityError:
                flash("Ese nombre de usuario o correo ya está registrado.", "danger")

    return render_template(
        "user_form.html",
        user=target,
        can_manage_admin=is_admin,
        is_current_user=target["id"] == g.user["id"],
    )


@app.post("/usuarios/<int:user_id>/estado")
@roles_required("admin", "standard")
def user_toggle_status(user_id):
    """Da de baja o reactiva un perfil sin borrar su información histórica."""
    db = get_db()
    target = queries.get_user_for_deletion(db, user_id)
    if target is None:
        abort(404)
    if g.user["role"] == "standard" and target["role"] == "admin":
        abort(403)

    requested_state = request.form.get("is_active", "")
    if requested_state not in {"0", "1"}:
        abort(400)
    is_active = int(requested_state)
    if target["id"] == g.user["id"]:
        flash("No puedes dar de baja o reactivar tu propia cuenta.", "danger")
    elif not is_active and would_remove_last_active_admin(db, target):
        flash("Debe quedar al menos un administrador activo.", "danger")
    elif target["is_active"] != is_active:
        queries.set_user_active(db, user_id, is_active)
        updated = queries.get_user_for_deletion(db, user_id)
        action = "Reactivación" if is_active else "Baja"
        details = "Cuenta reactivada." if is_active else "Cuenta dada de baja."
        record_user_movement(db, user_id, updated, action, details)
        db.commit()
        flash(details, "success")
    else:
        flash("El perfil ya tenía ese estado.", "info")
    return redirect(url_for("users"))


@app.get("/usuarios/historial")
@roles_required("admin", "standard")
def user_movement_history():
    """Muestra el historial de cambios de todos los perfiles."""
    movements = queries.list_user_movements(get_db())
    return render_template("user_history.html", movements=movements, user=None)


@app.get("/usuarios/<int:user_id>/historial")
@roles_required("admin", "standard")
def user_history(user_id):
    """Muestra los movimientos de un perfil concreto."""
    db = get_db()
    target = queries.get_user_for_deletion(db, user_id)
    if target is None:
        abort(404)
    if g.user["role"] == "standard" and target["role"] == "admin":
        abort(403)
    movements = queries.list_movements_for_user(db, user_id)
    return render_template(
        "user_history.html", movements=movements, user=target
    )


@app.post("/usuarios/<int:user_id>/eliminar")
@roles_required("admin")
def user_delete(user_id):
    """El administrador elimina perfiles; la auditoría conserva una copia del perfil."""
    db = get_db()
    target = queries.get_user_for_deletion(db, user_id)
    if target is None:
        abort(404)
    if target["id"] == g.user["id"]:
        flash("No puedes eliminar tu propia cuenta.", "danger")
    elif would_remove_last_active_admin(db, target):
        flash("Debe quedar al menos un administrador activo.", "danger")
    else:
        record_user_movement(
            db,
            user_id,
            target,
            "Eliminación",
            f"Perfil eliminado. Correo: {target['email'] or '—'}; "
            f"permisos: {ROLE_LABELS[target['role']]}.",
        )
        queries.delete_user(db, user_id)
        db.commit()
        flash("Usuario eliminado.", "success")
    return redirect(url_for("users"))


@app.get("/exportar.xlsx")
@roles_required("admin", "standard")
def export_excel():
    """Construye y descarga una hoja Excel con los datos del inventario."""
    from io import BytesIO

    rows = queries.list_equipment_for_export(get_db())
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Inventario"
    sheet.append(
        ["Tipo de equipo", "Marca", "Modelo", "RAM", "Espacio de disco",
         "Tipo de almacenamiento", "Procesador", "Generación", "Sistema operativo",
         "Número de serie", "Nombre del equipo", "Área", "Persona asignada",
         "Vencimiento de garantía", "Número de factura", "Proveedor", "Estatus"]
    )
    for row in rows:
        sheet.append(list(row))
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for column in sheet.columns:
        letter = column[0].column_letter
        sheet.column_dimensions[letter].width = min(
            max(len(str(cell.value or "")) for cell in column) + 2, 32
        )
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    from flask import send_file

    return send_file(
        output,
        as_attachment=True,
        download_name="inventario.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.get("/archivos/<path:filename>")
@login_required
def download_file(filename):
    """Entrega un PDF solo si está asociado a un equipo visible para ese rol."""
    db = get_db()
    match = queries.get_attachment_status(db, filename)
    if match is None or (g.user["role"] == "viewer" and match["status"] != "Activo"):
        abort(404)
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename, as_attachment=True)


@app.errorhandler(403)
def forbidden(_error):
    """Muestra una respuesta clara cuando el rol no tiene permiso."""
    return render_template("error.html", code=403, message="No tienes permisos para acceder a esta sección."), 403


@app.errorhandler(404)
def not_found(_error):
    """Muestra una respuesta clara cuando el registro o la ruta no existen."""
    return render_template("error.html", code=404, message="No encontramos lo que buscas."), 404


# Prepara o actualiza el esquema antes de aceptar solicitudes.
initialize_database()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
