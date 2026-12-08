"""Consultas SQLite separadas de las funciones de las rutas web."""


def enable_foreign_keys(db):
    """Activa las relaciones entre tablas en esta conexión SQLite."""
    db.execute("PRAGMA foreign_keys = ON")


def initialize_schema(db):
    """Crea las tablas y agrega las columnas que faltan en bases antiguas."""
    db.executescript(
        """
        PRAGMA foreign_keys = ON;
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            email TEXT NOT NULL DEFAULT '',
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'standard', 'viewer')),
            is_active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS areas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS providers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS equipment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            model TEXT NOT NULL,
            equipment_type TEXT NOT NULL DEFAULT '',
            brand TEXT NOT NULL DEFAULT '',
            ram TEXT NOT NULL DEFAULT '',
            disk_space TEXT NOT NULL DEFAULT '',
            storage_type TEXT NOT NULL DEFAULT '',
            processor TEXT NOT NULL DEFAULT '',
            generation TEXT NOT NULL DEFAULT '',
            operating_system TEXT NOT NULL DEFAULT '',
            serial_number TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            area_id INTEGER NOT NULL REFERENCES areas(id),
            warranty_expiration TEXT NOT NULL,
            invoice_number TEXT NOT NULL DEFAULT '',
            invoice_file TEXT,
            purchase_order_file TEXT,
            provider_id INTEGER NOT NULL REFERENCES providers(id),
            assigned_to TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Activo'
        );
        CREATE TABLE IF NOT EXISTS equipment_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            equipment_id INTEGER REFERENCES equipment(id) ON DELETE SET NULL,
            equipment_name TEXT NOT NULL,
            equipment_model TEXT NOT NULL,
            equipment_serial_number TEXT NOT NULL,
            username TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_equipment_movements_equipment
            ON equipment_movements (equipment_id, id DESC);
        CREATE TABLE IF NOT EXISTS user_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            target_username TEXT NOT NULL,
            target_email TEXT NOT NULL,
            actor_username TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_user_movements_user
            ON user_movements (user_id, id DESC);
        """
    )

    existing_user_columns = {
        row[1] for row in db.execute("PRAGMA table_info(users)").fetchall()
    }
    if "email" not in existing_user_columns:
        db.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
    if "is_active" not in existing_user_columns:
        db.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
    db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_unique
        ON users (email COLLATE NOCASE) WHERE email != ''
        """
    )

    # Los valores vacíos permiten actualizar una base existente sin borrar equipos.
    existing_columns = {
        row[1] for row in db.execute("PRAGMA table_info(equipment)").fetchall()
    }
    new_columns = {
        "equipment_type": "TEXT NOT NULL DEFAULT ''",
        "brand": "TEXT NOT NULL DEFAULT ''",
        "ram": "TEXT NOT NULL DEFAULT ''",
        "disk_space": "TEXT NOT NULL DEFAULT ''",
        "storage_type": "TEXT NOT NULL DEFAULT ''",
        "processor": "TEXT NOT NULL DEFAULT ''",
        "generation": "TEXT NOT NULL DEFAULT ''",
        "operating_system": "TEXT NOT NULL DEFAULT ''",
        "invoice_number": "TEXT NOT NULL DEFAULT ''",
    }
    for column, definition in new_columns.items():
        if column not in existing_columns:
            db.execute(f"ALTER TABLE equipment ADD COLUMN {column} {definition}")


# Usuarios
def count_users(db):
    return db.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def get_user_by_id(db, user_id):
    return db.execute(
        "SELECT id, username, email, role, is_active FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()


def get_user_by_username(db, username):
    return db.execute(
        "SELECT * FROM users WHERE username = ? AND is_active = 1", (username,)
    ).fetchone()


def create_user(db, username, email, password_hash, role):
    db.execute(
        """
        INSERT INTO users (username, email, password_hash, role)
        VALUES (?, ?, ?, ?)
        """,
        (username, email, password_hash, role),
    )


def list_users(db):
    return db.execute(
        "SELECT id, username, email, role, is_active FROM users ORDER BY username"
    ).fetchall()


def get_user_for_deletion(db, user_id):
    return db.execute(
        "SELECT id, username, email, role, is_active FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()


def count_admins(db):
    return db.execute(
        "SELECT COUNT(*) FROM users WHERE role = ? AND is_active = 1", ("admin",)
    ).fetchone()[0]


def update_user(db, user_id, username, email, role, password_hash=None):
    db.execute(
        """
        UPDATE users
        SET username = ?, email = ?, role = ?,
            password_hash = COALESCE(?, password_hash)
        WHERE id = ?
        """,
        (username, email, role, password_hash, user_id),
    )


def set_user_active(db, user_id, is_active):
    db.execute("UPDATE users SET is_active = ? WHERE id = ?", (is_active, user_id))


def delete_user(db, user_id):
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))


# Equipos
def get_equipment(db, equipment_id):
    return db.execute(
        """
        SELECT e.*, a.name AS area_name, p.name AS provider_name
        FROM equipment e
        JOIN areas a ON a.id = e.area_id
        JOIN providers p ON p.id = e.provider_id
        WHERE e.id = ?
        """,
        (equipment_id,),
    ).fetchone()


def list_equipment(db, active_only=False):
    query = """
        SELECT e.*, a.name AS area_name, p.name AS provider_name
        FROM equipment e
        JOIN areas a ON a.id = e.area_id
        JOIN providers p ON p.id = e.provider_id
    """
    conditions = []
    parameters = []
    if active_only:
        conditions.append("e.status = ?")
        parameters.append("Activo")
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    return db.execute(query + " ORDER BY e.name", parameters).fetchall()


def insert_equipment(db, values):
    cursor = db.execute(
        """
        INSERT INTO equipment
            (model, equipment_type, brand, ram, disk_space, storage_type,
             processor, generation, operating_system, serial_number, name, area_id,
             warranty_expiration, invoice_number, invoice_file, purchase_order_file,
             provider_id, assigned_to, status)
        VALUES
            (:model, :equipment_type, :brand, :ram, :disk_space, :storage_type,
             :processor, :generation, :operating_system, :serial_number, :name, :area_id,
             :warranty_expiration, :invoice_number, :invoice_file, :purchase_order_file,
             :provider_id, :assigned_to, :status)
        """,
        values,
    )
    return cursor.lastrowid


def update_equipment_admin(db, values):
    db.execute(
        """
        UPDATE equipment SET model=:model, equipment_type=:equipment_type,
            brand=:brand, ram=:ram, disk_space=:disk_space, storage_type=:storage_type,
            processor=:processor, generation=:generation,
            operating_system=:operating_system, serial_number=:serial_number, name=:name,
            area_id=:area_id, warranty_expiration=:warranty_expiration,
            invoice_number=:invoice_number, purchase_order_file=:purchase_order_file,
            provider_id=:provider_id, assigned_to=:assigned_to, status=:status
        WHERE id=:id
        """,
        values,
    )


def update_equipment_standard(db, values):
    db.execute(
        """
        UPDATE equipment
        SET name=:name, area_id=:area_id, assigned_to=:assigned_to, status=:status
        WHERE id=:id
        """,
        values,
    )


def delete_equipment(db, equipment_id):
    db.execute("DELETE FROM equipment WHERE id = ?", (equipment_id,))


def get_catalog_name(db, table, record_id):
    # El nombre de tabla solo llega desde una lista fija dentro de la aplicación.
    return db.execute(
        f"SELECT name FROM {table} WHERE id = ?", (record_id,)
    ).fetchone()["name"]


# Historial de movimientos
def insert_equipment_movement(
    db, equipment_id, equipment, username, action, details, created_at
):
    db.execute(
        """
        INSERT INTO equipment_movements
            (equipment_id, equipment_name, equipment_model, equipment_serial_number,
             username, action, details, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            equipment_id,
            equipment["name"],
            equipment["model"],
            equipment["serial_number"],
            username,
            action,
            details,
            created_at,
        ),
    )


def list_equipment_movements(db):
    return db.execute(
        "SELECT * FROM equipment_movements ORDER BY id DESC"
    ).fetchall()


def list_movements_for_equipment(db, equipment_id):
    return db.execute(
        "SELECT * FROM equipment_movements WHERE equipment_id = ? ORDER BY id DESC",
        (equipment_id,),
    ).fetchall()


def list_equipment_movement_groups(db):
    return db.execute(
        """
        SELECT movement.equipment_serial_number AS serial_number,
               movement.equipment_name,
               movement.equipment_model,
               (
                   SELECT COUNT(*)
                   FROM equipment_movements AS counted
                   WHERE counted.equipment_serial_number = movement.equipment_serial_number
               ) AS movement_count
        FROM equipment_movements AS movement
        WHERE movement.id = (
            SELECT MAX(latest.id)
            FROM equipment_movements AS latest
            WHERE latest.equipment_serial_number = movement.equipment_serial_number
        )
        ORDER BY movement.id DESC
        """
    ).fetchall()


def list_movements_for_serial(db, serial_number):
    return db.execute(
        """
        SELECT * FROM equipment_movements
        WHERE equipment_serial_number = ?
        ORDER BY id DESC
        """,
        (serial_number,),
    ).fetchall()


# Historial de perfiles de usuario
def insert_user_movement(
    db, user_id, target, actor_username, action, details, created_at
):
    db.execute(
        """
        INSERT INTO user_movements
            (user_id, target_username, target_email, actor_username,
             action, details, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            target["username"],
            target["email"],
            actor_username,
            action,
            details,
            created_at,
        ),
    )


def list_user_movements(db):
    return db.execute("SELECT * FROM user_movements ORDER BY id DESC").fetchall()


def list_movements_for_user(db, user_id):
    return db.execute(
        "SELECT * FROM user_movements WHERE user_id = ? ORDER BY id DESC",
        (user_id,),
    ).fetchall()


# Áreas
def list_areas(db):
    return db.execute("SELECT id, name FROM areas ORDER BY name").fetchall()


def insert_area(db, name):
    db.execute("INSERT INTO areas (name) VALUES (?)", (name,))


def list_areas_with_equipment_count(db):
    return db.execute(
        """
        SELECT a.id, a.name, COUNT(e.id) AS equipment_count
        FROM areas a LEFT JOIN equipment e ON e.area_id = a.id
        GROUP BY a.id ORDER BY a.name
        """
    ).fetchall()


def get_area(db, area_id):
    return db.execute("SELECT * FROM areas WHERE id = ?", (area_id,)).fetchone()


def list_equipment_for_area(db, area_id):
    return db.execute(
        """
        SELECT e.*, p.name AS provider_name FROM equipment e
        JOIN providers p ON p.id = e.provider_id
        WHERE e.area_id = ? ORDER BY e.name
        """,
        (area_id,),
    ).fetchall()


# Proveedores
def list_providers(db):
    return db.execute("SELECT id, name FROM providers ORDER BY name").fetchall()


def insert_provider(db, name):
    db.execute("INSERT INTO providers (name) VALUES (?)", (name,))


def list_providers_with_equipment_count(db):
    return db.execute(
        """
        SELECT p.id, p.name, COUNT(e.id) AS equipment_count
        FROM providers p LEFT JOIN equipment e ON e.provider_id = p.id
        GROUP BY p.id ORDER BY p.name
        """
    ).fetchall()


def get_provider(db, provider_id):
    return db.execute(
        "SELECT * FROM providers WHERE id = ?", (provider_id,)
    ).fetchone()


def list_equipment_for_provider(db, provider_id):
    return db.execute(
        """
        SELECT e.*, a.name AS area_name FROM equipment e
        JOIN areas a ON a.id = e.area_id
        WHERE e.provider_id = ? ORDER BY e.name
        """,
        (provider_id,),
    ).fetchall()


# Exportación y descarga de archivos
def list_equipment_for_export(db):
    return db.execute(
        """
        SELECT e.equipment_type, e.brand, e.model, e.ram, e.disk_space,
               e.storage_type, e.processor, e.generation, e.operating_system,
               e.serial_number, e.name, a.name AS area, e.assigned_to,
               e.warranty_expiration, e.invoice_number, p.name AS provider, e.status
        FROM equipment e
        JOIN areas a ON a.id = e.area_id
        JOIN providers p ON p.id = e.provider_id
        ORDER BY e.name
        """
    ).fetchall()


def get_attachment_status(db, filename):
    return db.execute(
        "SELECT status FROM equipment WHERE invoice_file = ? OR purchase_order_file = ?",
        (filename, filename),
    ).fetchone()
