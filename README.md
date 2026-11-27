# Condes Corporación — Sistema de Inventario y Kardex de Obra

Sistema web orientado a la gestión logística, control de inventario de materiales, herramientas, EPP y maquinaria de construcción, y administración de Kardex de almacén y obra para **Condes Corporación**, con cálculo automático de saldos y generación de reportes oficiales en PDF.

---

### Flujo de Control de Inventario y Kardex

```mermaid
flowchart TD
    subgraph Registro de Movimientos
        E[Entrada / Compra / Recepción en Almacén] --> M[Módulo de Kardex]
        S[Salida / Despacho a Frente de Obra] --> M
    end

    subgraph Procesamiento en Backend Flask
        M --> K[Actualización de Saldo y Kardex]
        K --> DB[(Base de Datos SQLite / PostgreSQL)]
        K --> ST{Evaluación de Stock Mínimo}
        ST -->|Stock <= Mínimo| AL[Alerta de Reposición Crítica]
        ST -->|Stock Óptimo| OK[Saldo Disponible Actualizado]
    end

    subgraph Visualización y Reportes
        DB --> DSH[Dashboard de Almacén y Obras]
        DB --> KG[Kardex General e Individual]
        DB --> REP[Generador de Reportes PDF con ReportLab]
    end
```

---

### Características Principales

| Módulo | Capacidad Operativa |
| :--- | :--- |
| **Catálogo de Constructora** | Registro de materiales de construcción, herramientas, equipos, maquinaria, EPP, instalaciones eléctricas/sanitarias y consumibles con unidad de medida, stock mínimo y costo referencial. |
| **Kardex Individual y General** | Bitácora cronológica con trazabilidad de fecha, N° de guía/factura, obra o proyecto, responsable, motivo, entrada, salida y saldo resultante. |
| **Alertas de Reposición** | Panel de monitoreo con avisos automáticos cuando un material alcanza o cae por debajo de su stock mínimo configurado. |
| **Reportes Oficiales PDF** | Exportación de inventario valorizado/filtrado, kardex consolidado y tarjetas de kardex individuales con membrete de **Condes Corporación**. |
| **Estructura Modular (Blueprints)** | Separación limpia de responsabilidades mediante rutas (`main`, `inventory`, `reports`) y modelos SQLAlchemy. |

---

### Stack Tecnológico

- **Backend:** Python 3.10+, Flask, Flask-SQLAlchemy, Gunicorn.
- **Base de Datos:** SQLite (desarrollo local) o PostgreSQL (`DATABASE_URL` con `psycopg2-binary`).
- **Generador de Reportes:** ReportLab (creación programática de documentos PDF).
- **Frontend:** Plantillas Jinja2, HTML5, Bootstrap 5.3 y Bootstrap Icons.

---

### Estructura del Código

```text
mining-inventory-system/
├── app.py                  # Fábrica de la aplicación, migración ligera y registro de blueprints
├── config.py               # Configuración de Condes Corporación y conexión a base de datos
├── models/
│   └── insumo.py           # Modelos Insumo, Movimiento y catálogos de constructora
├── routes/
│   ├── main.py             # Dashboard operativo y alertas de stock
│   ├── inventory.py        # Inventario, movimientos, kardex general/individual y PDF
│   └── reports.py          # Reportes PDF de existencias y kardex consolidado
├── templates/
│   ├── base.html
│   ├── dashboard.html
│   ├── inventario.html
│   ├── agregar.html
│   ├── kardex.html
│   ├── kardex_general.html
│   └── reportes.html
├── requirements.txt
└── Procfile
```

---

### Ejecución Local

```bash
# 1. Activar entorno virtual
# Windows: .\.venv\Scripts\activate | Linux: source .venv/bin/activate

# 2. Instalar dependencias (si aún no están instaladas)
pip install -r requirements.txt

# 3. Ejecutar la aplicación
python app.py
```

Acceder a la plataforma en `http://localhost:5000`.
