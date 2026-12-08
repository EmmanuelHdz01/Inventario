import os
import sqlite3
import tempfile
import unittest
import uuid
from io import BytesIO
from pathlib import Path


# Las pruebas usan una base temporal y nunca modifican el inventario real.
TEST_DATA = tempfile.TemporaryDirectory()
os.environ["INVENTORY_DATABASE"] = str(Path(TEST_DATA.name) / "test.db")
os.environ["INVENTORY_UPLOAD_FOLDER"] = str(Path(TEST_DATA.name) / "uploads")
os.environ["SECRET_KEY"] = "test-key"

import app as inventory
from openpyxl import load_workbook


class InventoryFlowTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        # Borra el espacio temporal una vez que termina toda la suite.
        TEST_DATA.cleanup()
        super().tearDownClass()

    def setUp(self):
        # Cada prueba inicia con una base y carpeta de adjuntos independientes.
        inventory.DATABASE = Path(TEST_DATA.name) / f"test-{uuid.uuid4().hex}.db"
        inventory.UPLOAD_FOLDER = Path(TEST_DATA.name) / f"uploads-{uuid.uuid4().hex}"
        inventory.app.config["UPLOAD_FOLDER"] = inventory.UPLOAD_FOLDER
        inventory.initialize_database()
        inventory.app.config.update(TESTING=True)
        self.client = inventory.app.test_client()

    def test_existing_database_is_migrated_without_losing_equipment(self):
        # Simula la versión anterior del esquema y comprueba que la migración conserva el equipo.
        original_database = inventory.DATABASE
        original_upload_folder = inventory.UPLOAD_FOLDER
        original_config_upload_folder = inventory.app.config["UPLOAD_FOLDER"]
        legacy_database = Path(TEST_DATA.name) / f"legacy-{uuid.uuid4().hex}.db"
        inventory.DATABASE = legacy_database
        inventory.UPLOAD_FOLDER = Path(TEST_DATA.name) / f"legacy-uploads-{uuid.uuid4().hex}"
        inventory.app.config["UPLOAD_FOLDER"] = inventory.UPLOAD_FOLDER
        try:
            db = sqlite3.connect(legacy_database)
            try:
                db.executescript(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                        password_hash TEXT NOT NULL, role TEXT NOT NULL
                    );
                    CREATE TABLE areas (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
                    CREATE TABLE providers (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
                    CREATE TABLE equipment (
                        id INTEGER PRIMARY KEY, model TEXT NOT NULL,
                        serial_number TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
                        area_id INTEGER NOT NULL REFERENCES areas(id),
                        warranty_expiration TEXT NOT NULL, invoice_file TEXT,
                        purchase_order_file TEXT,
                        provider_id INTEGER NOT NULL REFERENCES providers(id),
                        assigned_to TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'Activo'
                    );
                    INSERT INTO areas (id, name) VALUES (1, 'Operaciones');
                    INSERT INTO providers (id, name) VALUES (1, 'Proveedor Uno');
                    INSERT INTO equipment
                        (id, model, serial_number, name, area_id, warranty_expiration,
                         invoice_file, purchase_order_file, provider_id, assigned_to, status)
                    VALUES
                        (1, 'Modelo anterior', 'SER-LEGACY', 'Equipo anterior', 1,
                         '2027-12-01', 'factura-anterior.pdf', 'orden-anterior.pdf',
                         1, 'Ana', 'Activo');
                    """
                )
            finally:
                db.close()

            inventory.initialize_database()

            db = sqlite3.connect(legacy_database)
            try:
                columns = {row[1] for row in db.execute("PRAGMA table_info(equipment)")}
                migrated = db.execute(
                    "SELECT model, serial_number, name, invoice_file, invoice_number, "
                    "equipment_type, brand FROM equipment WHERE id=1"
                ).fetchone()
                has_movement_table = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='equipment_movements'"
                ).fetchone()
                user_columns = {row[1] for row in db.execute("PRAGMA table_info(users)")}
            finally:
                db.close()
            self.assertTrue(
                {
                    "invoice_number",
                    "equipment_type",
                    "brand",
                    "ram",
                    "disk_space",
                    "storage_type",
                    "processor",
                    "generation",
                    "operating_system",
                }.issubset(columns)
            )
            self.assertTrue({"email", "is_active"}.issubset(user_columns))
            self.assertTrue(has_movement_table)
            self.assertEqual(
                migrated,
                (
                    "Modelo anterior",
                    "SER-LEGACY",
                    "Equipo anterior",
                    "factura-anterior.pdf",
                    "",
                    "",
                    "",
                ),
            )
        finally:
            inventory.DATABASE = original_database
            inventory.UPLOAD_FOLDER = original_upload_folder
            inventory.app.config["UPLOAD_FOLDER"] = original_config_upload_folder

    def csrf(self):
        # Recupera el token que el servidor exige en cada formulario POST.
        with self.client.session_transaction() as session:
            return session["csrf_token"]

    def post(self, url, data):
        # Envía formularios de prueba con el token de seguridad requerido.
        data["csrf_token"] = self.csrf()
        return self.client.post(url, data=data)

    def login(self, username, password):
        # Inicia una sesión como lo haría una persona desde la página de acceso.
        self.client.get("/login")
        return self.post("/login", {"username": username, "password": password})

    def test_user_profiles_permissions_password_and_history(self):
        self.client.get("/setup")
        self.post(
            "/setup",
            {
                "username": "admin",
                "email": "admin@example.com",
                "password": "secure-password-1",
            },
        )
        self.assertEqual(self.login("admin", "secure-password-1").status_code, 302)
        self.post(
            "/usuarios",
            {
                "username": "standard",
                "email": "standard@example.com",
                "password": "secure-password-2",
                "role": "standard",
            },
        )
        self.post("/logout", {})
        self.assertEqual(self.login("standard", "secure-password-2").status_code, 302)

        self.assertIsNotNone(inventory.password_error("short"))
        self.assertIsNotNone(inventory.password_error("12345678"))
        self.assertIsNotNone(inventory.password_error("Pass1234word"))
        self.assertIsNone(inventory.password_error("Good789x"))

        invalid_admin = self.post(
            "/usuarios",
            {
                "username": "promoted",
                "email": "promoted@example.com",
                "password": "GoodPass88",
                "role": "admin",
            },
        )
        self.assertEqual(invalid_admin.status_code, 200)
        with inventory.app.app_context():
            self.assertIsNone(
                inventory.queries.get_user_by_username(
                    inventory.get_db(), "promoted"
                )
            )
        self.post(
            "/usuarios",
            {
                "username": "sequential-password",
                "email": "sequential@example.com",
                "password": "Pass1234word",
                "role": "viewer",
            },
        )
        with inventory.app.app_context():
            self.assertIsNone(
                inventory.queries.get_user_by_username(
                    inventory.get_db(), "sequential-password"
                )
            )
        self.post(
            "/usuarios",
            {
                "username": "no-email",
                "email": "",
                "password": "GoodPass88",
                "role": "viewer",
            },
        )
        with inventory.app.app_context():
            self.assertIsNone(
                inventory.queries.get_user_by_username(
                    inventory.get_db(), "no-email"
                )
            )

        self.assertEqual(
            self.post(
                "/usuarios",
                {
                    "username": "managed",
                    "email": "managed@example.com",
                    "password": "GoodPass88",
                    "role": "viewer",
                },
            ).status_code,
            302,
        )
        with inventory.app.app_context():
            managed_id = inventory.queries.get_user_by_username(
                inventory.get_db(), "managed"
            )["id"]
        edit_page = self.client.get(f"/usuarios/{managed_id}/editar")
        self.assertEqual(edit_page.status_code, 200)
        self.assertIn(b'name="email"', edit_page.data)

        self.assertEqual(
            self.post(
                f"/usuarios/{managed_id}/editar",
                {
                    "username": "managed-updated",
                    "email": "managed.updated@example.com",
                    "role": "standard",
                    "password": "",
                },
            ).status_code,
            302,
        )
        detail_history = self.client.get(f"/usuarios/{managed_id}/historial")
        self.assertEqual(detail_history.status_code, 200)
        self.assertIn(b"standard", detail_history.data)
        self.assertIn("Permisos: Visualización \u2192 Estándar".encode(), detail_history.data)

        self.assertEqual(
            self.post(
                f"/usuarios/{managed_id}/estado", {"is_active": "0"}
            ).status_code,
            302,
        )
        with inventory.app.app_context():
            managed = inventory.queries.get_user_for_deletion(
                inventory.get_db(), managed_id
            )
        self.assertEqual(managed["is_active"], 0)

        inactive_client = inventory.app.test_client()
        inactive_client.get("/login")
        with inactive_client.session_transaction() as session:
            login_token = session["csrf_token"]
        login_response = inactive_client.post(
            "/login",
            data={
                "csrf_token": login_token,
                "username": "managed-updated",
                "password": "GoodPass88",
            },
        )
        self.assertEqual(login_response.status_code, 200)
        with inactive_client.session_transaction() as session:
            self.assertNotIn("user_id", session)

        self.assertEqual(
            self.post(
                f"/usuarios/{managed_id}/estado", {"is_active": "1"}
            ).status_code,
            302,
        )
        self.assertEqual(
            self.post(f"/usuarios/{managed_id}/eliminar", {}).status_code, 403
        )
        global_history = self.client.get("/usuarios/historial")
        self.assertEqual(global_history.status_code, 200)
        self.assertIn(b"managed-updated", global_history.data)

        self.post("/logout", {})
        self.assertEqual(self.login("admin", "secure-password-1").status_code, 302)
        self.assertEqual(
            self.post(f"/usuarios/{managed_id}/eliminar", {}).status_code, 302
        )
        with inventory.app.app_context():
            deleted_profile = inventory.get_db().execute(
                "SELECT user_id, actor_username FROM user_movements "
                "WHERE action='Eliminaci\u00f3n' AND target_username='managed-updated'"
            ).fetchone()
            admin_id = inventory.queries.get_user_by_username(
                inventory.get_db(), "admin"
            )["id"]
        self.assertIsNone(deleted_profile["user_id"])
        self.assertEqual(deleted_profile["actor_username"], "admin")
        self.assertEqual(
            self.post(f"/usuarios/{admin_id}/eliminar", {}).status_code, 302
        )
        self.assertEqual(self.client.get("/usuarios/historial").status_code, 200)

    def test_setup_permissions_equipment_and_export(self):
        # Recorre el alta, permisos, exportación y auditoría con los tres roles.
        response = self.client.get("/setup")
        self.assertEqual(response.status_code, 200)
        self.post(
            "/setup",
            {
                "username": "admin",
                "email": "admin@example.com",
                "password": "secure-password-1",
            },
        )
        self.assertEqual(self.login("admin", "secure-password-1").status_code, 302)
        self.assertEqual(self.client.get("/administracion").status_code, 200)
        equipment_form = self.client.get("/equipos/nuevo")
        self.assertEqual(equipment_form.status_code, 200)
        self.assertIn(b'name="invoice_number"', equipment_form.data)
        self.assertNotIn(b'name="invoice_file"', equipment_form.data)
        for field in (
            "equipment_type",
            "brand",
            "ram",
            "disk_space",
            "storage_type",
            "processor",
            "generation",
            "operating_system",
        ):
            self.assertIn(f'name="{field}"'.encode(), equipment_form.data)

        self.post("/areas", {"name": "Operaciones"})
        self.post("/proveedores", {"name": "Proveedor Uno"})
        self.assertEqual(self.client.get("/areas").status_code, 200)
        self.assertEqual(self.client.get("/proveedores").status_code, 200)

        equipment_data = {
            "model": "Modelo X",
            "equipment_type": "Laptop",
            "brand": "Marca Uno",
            "ram": "16 GB",
            "disk_space": "512 GB",
            "storage_type": "SSD",
            "processor": "Procesador X",
            "generation": "13",
            "operating_system": "Windows 11",
            "serial_number": "SER-100",
            "name": "Laptop de prueba",
            "area_id": "1",
            "warranty_expiration": "2027-12-01",
            "invoice_number": "FAC-001",
            "provider_id": "1",
            "assigned_to": "Ana",
            "status": "Activo",
            "purchase_order_file": (BytesIO(b"%PDF-1.4 order"), "orden.pdf"),
        }
        missing_required_field = dict(equipment_data)
        missing_required_field.pop("processor")
        missing_required_field.pop("purchase_order_file")
        response = self.post("/equipos/nuevo", missing_required_field)
        self.assertEqual(response.status_code, 200)
        with inventory.app.app_context():
            equipment_count = inventory.get_db().execute(
                "SELECT COUNT(*) FROM equipment"
            ).fetchone()[0]
        self.assertEqual(equipment_count, 0)
        self.assertEqual(len(list(inventory.UPLOAD_FOLDER.iterdir())), 0)

        response = self.post("/equipos/nuevo", equipment_data)
        self.assertEqual(response.status_code, 302)
        with inventory.app.app_context():
            equipment = dict(
                inventory.get_db().execute(
                    "SELECT * FROM equipment WHERE serial_number='SER-100'"
                ).fetchone()
            )
        self.assertIsNotNone(equipment)
        self.assertEqual(equipment["invoice_number"], "FAC-001")
        self.assertIsNone(equipment["invoice_file"])
        self.assertEqual(equipment["equipment_type"], "Laptop")
        self.assertEqual(len(list(inventory.UPLOAD_FOLDER.iterdir())), 1)
        name_search = self.client.get("/?q=Laptop%20de%20prueba").data
        self.assertIn(b'data-name="laptop de prueba"', name_search)
        self.assertIn(b'value="Laptop de prueba"', name_search)
        serial_search = self.client.get("/?q=SER-100").data
        self.assertIn(b'data-serial="ser-100"', serial_search)
        no_match_search = self.client.get("/?q=sin-resultados").data
        self.assertIn(b'data-name="laptop de prueba"', no_match_search)
        self.assertIn(b'id="search-no-results" hidden', no_match_search)
        self.assertIn(b'/static/search.js', no_match_search)
        self.assertEqual(self.client.get("/equipos/1/qr").status_code, 200)
        qr_response = self.client.get("/equipos/1/qr.svg")
        self.assertEqual(qr_response.status_code, 200)
        self.assertEqual(qr_response.mimetype, "image/svg+xml")
        with inventory.app.app_context():
            qr_payload = inventory.equipment_qr_data(inventory.get_equipment(1))
        self.assertIn("Número de serie: SER-100", qr_payload)
        self.assertIn("Persona asignada: Ana", qr_payload)
        self.assertEqual(self.client.get("/areas/1").status_code, 200)
        self.assertEqual(self.client.get("/proveedores/1").status_code, 200)

        workbook_response = self.client.get("/exportar.xlsx")
        workbook = load_workbook(BytesIO(workbook_response.data), read_only=True)
        self.assertEqual(workbook.active["A2"].value, "Laptop")
        self.assertEqual(workbook.active["O1"].value, "Número de factura")
        self.assertEqual(workbook.active["O2"].value, "FAC-001")

        self.post(
            "/usuarios",
            {
                "username": "standard",
                "email": "standard@example.com",
                "password": "secure-password-2",
                "role": "standard",
            },
        )
        self.post(
            "/usuarios",
            {
                "username": "viewer",
                "email": "viewer@example.com",
                "password": "secure-password-3",
                "role": "viewer",
            },
        )
        self.post("/logout", {})
        self.assertEqual(self.login("standard", "secure-password-2").status_code, 302)
        self.assertEqual(self.client.get("/usuarios").status_code, 200)
        self.assertNotIn(b"Administrador: todos los permisos", self.client.get("/usuarios").data)
        self.assertEqual(self.client.get("/administracion").status_code, 403)
        standard_equipment = {
            "model": "Modelo Y",
            "equipment_type": "Laptop",
            "brand": "Marca Dos",
            "ram": "8 GB",
            "disk_space": "256 GB",
            "storage_type": "SSD",
            "processor": "Procesador Y",
            "generation": "12",
            "operating_system": "Windows 10",
            "serial_number": "SER-200",
            "name": "Equipo de usuario estándar",
            "area_id": "1",
            "warranty_expiration": "2028-01-15",
            "invoice_number": "FAC-002",
            "provider_id": "1",
            "assigned_to": "Luis",
            "status": "Activo",
            "purchase_order_file": (BytesIO(b"%PDF-1.4 order"), "orden-estandar.pdf"),
        }
        self.assertEqual(self.post("/equipos/nuevo", standard_equipment).status_code, 302)
        response = self.post(
            "/equipos/1/editar",
            {
                "model": "No debe cambiar",
                "equipment_type": "No debe cambiar",
                "brand": "No debe cambiar",
                "ram": "No debe cambiar",
                "disk_space": "No debe cambiar",
                "storage_type": "No debe cambiar",
                "processor": "No debe cambiar",
                "generation": "No debe cambiar",
                "operating_system": "No debe cambiar",
                "serial_number": "NO-DEBE-CAMBIAR",
                "invoice_number": "NO-DEBE-CAMBIAR",
                "name": "Laptop asignada",
                "area_id": "1",
                "assigned_to": "Luis",
                "status": "Baja",
            },
        )
        self.assertEqual(response.status_code, 302)
        with inventory.app.app_context():
            updated = inventory.get_db().execute(
                "SELECT model, serial_number, name, assigned_to, status FROM equipment WHERE id=1"
            ).fetchone()
        self.assertEqual(updated["model"], "Modelo X")
        self.assertEqual(updated["serial_number"], "SER-100")
        self.assertEqual(updated["name"], "Laptop asignada")
        self.assertEqual(updated["status"], "Baja")
        self.assertEqual(self.post("/equipos/1/eliminar", {}).status_code, 403)
        with inventory.app.app_context():
            unchanged_specs = inventory.get_db().execute(
                "SELECT equipment_type, brand, ram, disk_space, storage_type, processor, "
                "generation, operating_system, invoice_number FROM equipment WHERE id=1"
            ).fetchone()
        self.assertEqual(
            tuple(unchanged_specs),
            ("Laptop", "Marca Uno", "16 GB", "512 GB", "SSD", "Procesador X", "13", "Windows 11", "FAC-001"),
        )
        history_page = self.client.get("/equipos/1/historial")
        self.assertEqual(history_page.status_code, 200)
        self.assertIn(b"admin", history_page.data)
        self.assertIn(b"standard", history_page.data)
        self.assertIn("Nombre: Laptop de prueba \u2192 Laptop asignada".encode(), history_page.data)
        with inventory.app.app_context():
            baja_movement = inventory.get_db().execute(
                "SELECT action, username, details FROM equipment_movements "
                "WHERE equipment_id=1 ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(baja_movement["action"], "Baja")
        self.assertEqual(baja_movement["username"], "standard")
        self.assertIn("Estatus: Activo \u2192 Baja", baja_movement["details"])

        self.post("/logout", {})
        self.assertEqual(self.login("viewer", "secure-password-3").status_code, 302)
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Equipo de usuario est", page.data)
        self.assertNotIn(b"Laptop asignada", page.data)
        self.assertNotIn(b"Descargar Excel", page.data)
        self.assertEqual(self.client.get("/exportar.xlsx").status_code, 403)
        self.assertEqual(self.client.get("/historial").status_code, 403)
        self.assertEqual(self.client.get("/equipos/1/historial").status_code, 403)
        self.assertEqual(self.client.get("/equipos/1/qr").status_code, 404)
        self.assertEqual(self.client.get("/equipos/2/qr").status_code, 200)
        with inventory.app.app_context():
            active_purchase_order = inventory.get_db().execute(
                "SELECT purchase_order_file FROM equipment WHERE serial_number='SER-200'"
            ).fetchone()["purchase_order_file"]
        file_response = self.client.get(f"/archivos/{active_purchase_order}")
        self.assertEqual(file_response.status_code, 200)
        file_response.close()

        self.post("/logout", {})
        self.assertEqual(self.login("admin", "secure-password-1").status_code, 302)
        self.assertEqual(self.post("/equipos/1/eliminar", {}).status_code, 302)
        self.assertEqual(self.client.get("/equipos/1/historial").status_code, 404)
        all_history = self.client.get("/historial")
        self.assertEqual(all_history.status_code, 200)
        self.assertIn(b"SER-100", all_history.data)
        self.assertIn(b"3", all_history.data)
        serial_history = self.client.get("/historial/serie/SER-100")
        self.assertEqual(serial_history.status_code, 200)
        self.assertIn(b"3 movimiento(s)", serial_history.data)
        self.assertIn(b"Eliminaci", serial_history.data)
        with inventory.app.app_context():
            deleted_movement = inventory.get_db().execute(
                "SELECT equipment_id, username, action FROM equipment_movements "
                "WHERE action='Eliminaci\u00f3n'"
            ).fetchone()
        self.assertIsNone(deleted_movement["equipment_id"])
        self.assertEqual(deleted_movement["username"], "admin")


if __name__ == "__main__":
    unittest.main()
