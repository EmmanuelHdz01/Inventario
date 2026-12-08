# Inventario Marina

Aplicación web sencilla para administrar equipos, áreas, proveedores y usuarios. Está hecha con Flask, SQLite, HTML y CSS, con componentes de Bootstrap para adaptarse a teléfonos, tabletas y escritorio.

## Requisitos

- Python 3.10 o posterior
- pip

## Inicio rápido en Windows

En PowerShell, desde la carpeta del proyecto:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SECRET_KEY = "reemplaza-esto-por-una-clave-larga-y-aleatoria"
python app.py
```

Abre `http://127.0.0.1:5000`. La primera vez, la página de configuración permite crear la cuenta administradora. Después, registra primero las áreas y los proveedores para poder dar de alta equipos.

## Organización del código

- `app.py`: configuración de Flask, rutas y funciones que validan y coordinan cada operación.
- `queries.py`: creación y actualización del esquema SQLite, más las consultas de usuarios, equipos, áreas, proveedores, historial y exportación.
- `templates/`: páginas HTML renderizadas por Flask.
- `static/style.css`: estilos y ajustes responsivos.
- `tests/`: pruebas del flujo de inventario y los permisos.

## Roles

- **Administrador:** gestiona usuarios, áreas, proveedores y todos los datos de equipos; puede eliminar equipos.
- **Estándar:** da de alta equipos, solo modifica nombre, área, persona asignada y estatus; puede crear, editar y dar de baja perfiles estándar o de visualización.
- **Visualización:** consulta únicamente equipos activos y sus documentos.

## Notas

- Los equipos se pueden buscar en tiempo real por nombre o número de serie. Cada equipo tiene un QR descargable que incluye todos sus datos; cualquier persona que lo escanee podrá leerlos.
- Los perfiles requieren correo electrónico y contraseña de al menos 8 caracteres; se rechazan secuencias de cuatro números consecutivos.
- Los cambios de perfiles registran quién los hizo. El administrador puede eliminarlos; los usuarios estándar solo pueden darlos de baja.
- El historial de equipos agrupa movimientos por número de serie y muestra el total de movimientos de cada serie.
- El módulo **Administración** reúne las opciones de áreas y proveedores.
- Las altas, modificaciones, bajas y eliminaciones registran fecha, usuario y detalle en el historial. Las eliminaciones conservan una referencia del equipo.
- El historial empieza a registrar movimientos desde esta actualización; los cambios anteriores no se pueden reconstruir.
- Los datos se guardan en `inventario.db`; las órdenes de compra en PDF se guardan en `uploads/`.
- El número de factura se captura como texto; ya no se requiere adjuntar la factura en PDF.
- Las órdenes de compra tienen un límite de 10 MB y deben ser PDF.
- Excel se descarga desde el botón **Descargar Excel** en la vista de equipos.
- Para un despliegue fuera de una computadora de desarrollo, define una clave `SECRET_KEY` privada y ejecuta Flask detrás de un servidor WSGI con HTTPS. No uses el servidor integrado de desarrollo en producción.
- Bootstrap se carga desde CDN, por lo que la interfaz requiere conexión a internet para descargar sus estilos y componentes.
