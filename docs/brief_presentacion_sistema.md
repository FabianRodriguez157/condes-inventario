# Brief: presentación del Sistema de Inventario y Kardex de Obras

> **Para el chat que hará la presentación.** Este documento describe el sistema completo. Con él tienes que armar una presentación (diapositivas) que explique qué es, para qué sirve, cómo funciona y qué hace cada módulo. Todo lo que pongas debe salir de este documento: no inventes funciones, cifras ni clientes. Si algo no está aquí, déjalo fuera o márcalo como «[completar]».

---

## 1. Qué tienes que entregar

| Punto | Detalle |
|---|---|
| **Formato** | Presentación de diapositivas (PowerPoint .pptx o deck equivalente), en **español**. |
| **Extensión** | Entre **22 y 28 diapositivas** (la estructura sugerida está en la sección 6). |
| **Duración de la exposición** | 25–35 minutos, más preguntas. |
| **Público** | Mixto: gerencia y jefatura (quieren control, trazabilidad y costos), residentes de obra y almaceneros (quieren saber cómo se usa en el día a día) y el equipo de TI (quiere saber cómo está montado). |
| **Tono** | Profesional, claro y directo. Frases cortas. Nada de jerga técnica en las diapositivas de uso; la parte técnica va al final y aparte. |
| **Notas del presentador** | Cada diapositiva lleva notas del orador (2–5 frases) con lo que hay que decir y, cuando aplique, qué mostrar en la demo en vivo. |
| **Entregables extra** | Un guion de demo en vivo (sección 8) y una diapositiva de preguntas frecuentes (sección 9). |

### Reglas de contenido
- **No incluir** usuarios, contraseñas, claves, direcciones de servidor, IPs ni URLs internas. Si una diapositiva necesita una URL, poner «[URL del sistema]».
- No poner el nombre de la empresa en capturas inventadas; los logos se agregan aparte (sección 5).
- Las capturas de pantalla las pondrá el usuario: deja **recuadros marcados** «[Captura: …]» con la descripción exacta de qué pantalla va (la sección 6 dice cuál en cada diapositiva).
- El módulo de **Patrimonio** está en construcción: se presenta solo como «próximamente».

---

## 2. Resumen del sistema en una frase

Una aplicación web, accesible desde la computadora, la tablet o el celular, que controla **qué materiales, herramientas y equipos hay en cada obra y almacén**, **quién los ingresó o los sacó, cuándo, a qué costo y con qué documento de respaldo**, y que deja todo registrado en un **kardex** que no se puede borrar a escondidas.

### El problema que resuelve (para la diapositiva de contexto)
- Control de almacén en hojas de cálculo o cuadernos: datos dispersos, versiones distintas, errores de tipeo.
- No se sabe con certeza cuánto hay en cada obra ni cuánto vale lo almacenado.
- Las salidas de material no siempre tienen un documento firmado; es difícil saber quién retiró qué.
- Los pedidos de material desde obra llegan por WhatsApp o llamada, sin seguimiento.
- Faltantes que se descubren tarde (no hay alerta de stock mínimo).
- Si alguien borra una fila, se pierde la historia.

### Lo que aporta (beneficios)
1. **Una sola fuente de verdad** para todas las obras y almacenes.
2. **Trazabilidad completa**: cada entrada y salida queda en el kardex con fecha, responsable, cantidad, costo y documento de conformidad.
3. **Inventario valorizado** en soles (S/), con costo promedio ponderado e IGV incluido.
4. **Respaldo documental obligatorio**: no se registra un ingreso sin su comprobante, ni una salida sin su vale firmado.
5. **Vales de salida verificables** con código único (difíciles de falsificar).
6. **Solicitudes de material** desde obra con estados y seguimiento.
7. **Alertas de reposición** por stock mínimo.
8. **Permisos por rol**: cada persona ve y hace solo lo que le corresponde.
9. **Reportes PDF** listos para imprimir o enviar.
10. **Funciona en el celular** (diseño adaptado a pantallas pequeñas).

---

## 3. Roles y permisos

El sistema tiene 7 roles. Esta es la tabla para la diapositiva de roles (simplifícala visualmente con íconos ✓ / ✗ o colores):

| Rol (nombre en pantalla) | Qué hace | Alcance |
|---|---|---|
| **Super Administrador** | Crea, edita, activa o desactiva usuarios, restablece contraseñas. Es el único que puede borrar también el historial del kardex de un ítem eliminado. | Todo el sistema |
| **Administrador** | Todo lo del Jefe de Inventario, más la gestión de **Residentes de obra**. | Todas las obras |
| **Jefe de Inventario (Obras)** | Supervisa todas las obras, asigna almaceneros a cada obra, gestiona obras y almacenes, puede eliminar registros del inventario. | Todas las obras |
| **Almacenero** | Registra ingresos y salidas, atiende solicitudes, mantiene el inventario. | **Solo su obra asignada** |
| **Residente de Obra** | Consulta el inventario de su obra y **hace solicitudes de material** al almacén. | **Solo su obra asignada** |
| **Visualizador** | Solo consulta el inventario. No modifica nada. | Lectura |
| **Logística (Patrimonio)** | Destinado al futuro módulo de Patrimonio (en construcción). | — |

### Matriz de permisos (para una diapositiva tipo tabla)

| Acción | Super Admin | Admin | Jefe Inv. | Almacenero | Residente | Visualizador |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| Ver inventario | ✓ | ✓ | ✓ | ✓ (su obra) | ✓ (su obra) | ✓ |
| Registrar ingresos y salidas | ✓ | ✓ | ✓ | ✓ | ✗ | ✗ |
| Crear ítems nuevos | ✓ | ✓ | ✓ | ✓ | ✗ | ✗ |
| Hacer solicitudes de material | — | — | — | — | ✓ | ✗ |
| Responder solicitudes | ✓ | ✓ | ✓ | ✓ | ✗ | ✗ |
| Ver kardex y reportes | ✓ | ✓ | ✓ | ✓ | ✗ | ✗ |
| Gestión (obras, almacenes, almaceneros) | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ |
| Gestión de residentes | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ |
| Eliminar registros del inventario | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ |
| Borrar historial del kardex | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ |
| Gestionar usuarios | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ |

> Nota para ti: si un dato de esta matriz te parece dudoso al diseñar, mantenlo tal cual; el usuario lo revisará.

---

## 4. Módulos y funciones (el contenido principal)

### 4.1 Acceso al sistema
- **Inicio de sesión** con usuario y contraseña. Cada persona tiene su propio usuario (no se comparten cuentas).
- En el **primer ingreso**, el sistema obliga a cambiar la contraseña inicial.
- Opción de **cambiar contraseña** cuando el usuario quiera.
- **Selector de inventarios** (portal): los perfiles con acceso amplio eligen entre «Inventario de Obras» e «Inventario de Patrimonio» (este último, en construcción).
- Cierre de sesión seguro.

### 4.2 Dashboard (panel principal)
- **Inventario valorizado**: valor total en soles de lo almacenado.
- Accesos por **categoría** (botón por cada categoría de material).
- **Alertas de reposición**: lista de ítems por debajo de su stock mínimo, con un botón de información «i» que explica qué es y por qué importa.
- **Últimos movimientos** (entradas y salidas recientes), con enlace al ítem en el inventario.
- El almacenero y el residente ven solo los datos de su obra.

### 4.3 Inventario
- Dividido en dos pestañas: **Materiales** y **Equipos y Herramientas**.
- Dos vistas:
  - **Resumen**: una fila por ítem con código (ID), nombre, marca, ubicaciones, categoría, cantidad total, stock mínimo y valor.
  - **Detallada**: una fila por cada combinación de **marca + estado + ubicación** (por ejemplo: 3 taladros «Bosch, Operativo, Almacén Central» y 1 taladro «Bosch, En mantenimiento, Obra X»).
- **Código único** por ítem y nombre enlazado a su ficha de detalle.
- **Ubicación**: cada ingreso queda ligado a una obra o almacén; el ítem puede estar repartido en varias ubicaciones.
- **Estados**: los equipos y herramientas tienen estados (por ejemplo operativo, en mantenimiento, malogrado…); se puede cambiar el estado de una parte de las unidades.
- **Stock mínimo** (solo materiales): cantidad debajo de la cual el ítem aparece en alertas. Los equipos y herramientas no llevan stock mínimo y usan la unidad «Und».
- **Topes de cantidad** para evitar errores de tipeo: hasta 99 999 en materiales y 999 en herramientas y equipos.
- **Detección de duplicados**: al crear un ítem, el sistema sugiere ítems con nombres parecidos para no registrar dos veces lo mismo.
- Filtros por obra, categoría y búsqueda por texto.
- **En el celular**: la vista resumen muestra solo nombre, ubicación y cantidad; una **flechita** despliega el resto de la información y los botones. Así la lista no se vuelve interminable.

### 4.4 Ingreso de material (entrada)
Pasos que hace el almacenero:
1. Elige el ítem (o crea uno nuevo), la ubicación, la marca y el estado.
2. Indica la cantidad y el **valor unitario sin IGV**; el sistema **suma automáticamente el 18 % de IGV** y guarda el costo con IGV.
3. El sistema recalcula el **costo promedio ponderado** del ítem.
4. Sección **Conformidad** (obligatoria): número de comprobante con formato **000-000000** (guía o factura) y **archivo o foto** del documento. Se puede tomar la foto directamente desde el celular.
5. Se guarda el movimiento en el kardex.

### 4.5 Salida de material
1. Elige el ítem, la ubicación de origen, la cantidad, el destino y el responsable que recibe.
2. El sistema genera el **vale de salida en PDF**, con espacio para firmas y un **código de verificación único** (generado criptográficamente a partir de los datos del vale; si alguien altera el vale, el código deja de coincidir).
3. Se imprime, se firma y se **adjunta el vale firmado** (archivo o foto). Sin el vale firmado no se registra la salida.
4. **Salida desde una solicitud**: si la salida atiende una solicitud de un residente, se **importa** la solicitud y los datos (ítem, cantidad, solicitante, obra) quedan **bloqueados**: no se pueden cambiar ni en pantalla ni en el servidor. Así lo que sale es exactamente lo que se aprobó.
5. No se puede sacar más de lo que hay en stock.

### 4.6 Solicitudes de material (residente → almacén)
- El **residente** pide material desde el inventario de su obra, indicando cantidad y **motivo**.
- El almacenero (o jefatura) responde: **Aceptada**, **En espera** o **Negada** (con comentario).
- Cuando se entrega el material, la solicitud pasa a **Atendida** al registrar la salida asociada.
- Bandeja separada de solicitudes pendientes e historial.
- Flujo de estados: `Pendiente → Aceptada / En espera / Negada → Atendida`.

### 4.7 Kardex
- **Kardex general**: todos los movimientos (entradas y salidas) con fecha, ítem, ubicación, cantidad, costo unitario, saldo y responsable.
- **Filtros**: rango de fechas, obra o almacén, tipo de movimiento, categoría, búsqueda.
- A la derecha de cada movimiento, un botón para **ver el documento de conformidad** (comprobante de ingreso o vale de salida firmado).
- **PDFs del kardex** que respetan los filtros aplicados (lo que ves es lo que se imprime).
- **Kardex por ítem**: historial completo de un solo ítem.
- Tarjeta de **ítems eliminados** (visible para el Super Administrador), con su historial conservado.

### 4.8 Ficha de detalle del ítem
- Datos generales: código, nombre, categoría, unidad, stock mínimo.
- **Existencias** desglosadas por marca, estado y ubicación.
- **Valorización**: costo unitario y valor total.
- Kardex del ítem.
- Botones para descargar **PDF de existencias** y **PDF de kardex** del ítem.

### 4.9 Gestión (catálogos)
Sección para jefatura y administración, con tres bloques:
- **Obras y Almacenes**: alta y baja de ubicaciones.
- **Almaceneros**: asignar cada almacenero a su obra.
- **Residentes** (solo Administrador y Super Administrador): asignar cada residente a su obra.
- También categorías y demás listas desplegables editables.

### 4.10 Reportes
- **Reporte de existencias e inventario de obra** (PDF).
- **Reporte consolidado de movimientos (kardex general)** (PDF).
- Filtros: categoría, estado, obra o almacén, y opción **«solo críticos»** (ítems bajo stock mínimo).
- Los PDF llevan logo, fecha y hora en el nombre del archivo, listos para imprimir o enviar.

### 4.11 Eliminación segura (borrado lógico)
- Solo **Super Administrador, Administrador y Jefe de Inventario** pueden eliminar un ítem del inventario. Ni el almacenero ni otros roles.
- Al pulsar eliminar aparece una **pantalla de confirmación** que avisa que se borrará todo el registro del ítem.
- **El kardex no se borra**: las entradas y salidas del ítem se conservan para auditoría.
- Solo el **Super Administrador** puede, además, borrar el historial del kardex de un ítem eliminado.

### 4.12 Administración de usuarios (Super Administrador)
- Crear usuarios con su rol y nombre del responsable.
- Editar datos, cambiar rol, cambiar el usuario de inicio de sesión.
- Restablecer contraseña (el usuario la cambia en su siguiente ingreso).
- Activar o desactivar cuentas (sin borrarlas).

### 4.13 Uso en celular y tablet
- Diseño **responsive**: las tablas se convierten en **tarjetas** en el celular; el kardex también en tablet.
- Filtros plegables y ventanas a pantalla completa en celular.
- Se puede **tomar la foto del comprobante o del vale firmado** directamente con la cámara.
- Ícono propio para agregar el sistema a la pantalla de inicio del celular.

### 4.14 Módulo de Patrimonio (próximamente)
- Inventario de activos de la empresa (fuera de obra). Está en construcción; presentarlo como hoja de ruta.

---

## 5. Identidad visual de la presentación

Usa la misma estética del sistema: **oscura, sobria y verde**.

| Uso | Color |
|---|---|
| Fondo oscuro principal | `#0e1a16` (verde casi negro) |
| Fondo oscuro secundario / tarjetas | `#17291f` |
| Verde de acento (botones, títulos destacados) | `#2f6b4f` |
| Verde claro (detalles, líneas, íconos sobre fondo oscuro) | `#a7c9b7` |
| Fondos claros de contenido | blanco `#ffffff` o gris muy claro `#f4f6f5` |
| Alertas (stock bajo, negado) | rojo sobrio, usar con moderación |

- **Sin amarillo** (se quitó del sistema a propósito).
- Tipografía sans-serif limpia (por ejemplo Inter, Segoe UI o similar). Títulos en negrita, texto de cuerpo regular.
- Íconos de línea simples (estilo Bootstrap Icons: caja, camión, documento, escudo, usuario, gráfico).
- **Logos** (los pone el usuario):
  - `logo_kardex_blanco.png`: logo del sistema en blanco, para portada y diapositivas de fondo oscuro.
  - `logo_kardex_verde.png`: logo del sistema en verde, para fondos claros.
  - Deja el espacio reservado «[Logo]» en portada y cierre, y uno pequeño en una esquina del pie de las demás.
- Diapositivas de sección (separadores) en fondo oscuro; diapositivas de contenido en fondo claro con barra superior oscura.
- Poco texto por diapositiva: máximo 5–6 viñetas cortas. Lo demás va a las notas del presentador.
- Para los flujos (ingreso, salida, solicitudes) usa **diagramas de pasos con flechas**, no párrafos.

---

## 6. Estructura sugerida, diapositiva por diapositiva

| # | Título | Contenido | Visual |
|---|---|---|---|
| 1 | **Portada**: «Sistema de Inventario y Kardex de Obras» | Subtítulo: «Control de materiales, herramientas y equipos en todas las obras». Fecha y área: «[Área de TI] · [fecha]». | Fondo oscuro, [Logo] blanco grande. |
| 2 | Agenda | Problema · Solución · Roles · Módulos · Flujos · Seguridad · Tecnología · Próximos pasos · Demo. | Lista con íconos. |
| 3 | El problema | Viñetas de la sección 2 «El problema que resuelve». | Íconos de alerta; tono neutro, sin culpar a nadie. |
| 4 | La solución | Frase resumen de la sección 2 + 4 pilares: **Control · Trazabilidad · Respaldo documental · Acceso desde cualquier lugar**. | 4 tarjetas con ícono. |
| 5 | Beneficios clave | Los 10 beneficios resumidos en 6 tarjetas. | Cuadrícula 3×2. |
| 6 | Separador: «Quién usa el sistema» | — | Fondo oscuro. |
| 7 | Roles | Tabla de roles (sección 3), versión resumida. | Tarjeta por rol con ícono. |
| 8 | Matriz de permisos | Matriz ✓/✗ de la sección 3. | Tabla con colores. |
| 9 | Acceso al sistema | Login, cambio obligatorio de contraseña, selector de inventarios. | [Captura: pantalla de login]. |
| 10 | Separador: «Módulos» | — | Fondo oscuro. |
| 11 | Dashboard | Valor del inventario, categorías, alertas de reposición, últimos movimientos. | [Captura: dashboard en computadora]. |
| 12 | Inventario | Materiales vs. Equipos, vista resumen y detallada, marca + estado + ubicación, stock mínimo. | [Captura: inventario, vista resumen]. |
| 13 | Inventario detallado y estados | Ejemplo de un ítem repartido en varias ubicaciones y estados. | [Captura: vista detallada] + mini ejemplo en tabla. |
| 14 | Flujo de ingreso | Pasos 1–5 de la sección 4.4. Destacar **IGV automático** y **conformidad obligatoria**. | Diagrama de 5 pasos + ejemplo: valor S/ 100,00 sin IGV → se guarda S/ 118,00. |
| 15 | Flujo de salida y vale verificable | Pasos de la sección 4.5. Destacar **código de verificación** y **vale firmado obligatorio**. | Diagrama + [Captura: vale de salida en PDF]. |
| 16 | Solicitudes de material | Flujo residente → almacén, estados. Salida importada con datos bloqueados. | Diagrama de estados (Pendiente → Aceptada / En espera / Negada → Atendida). |
| 17 | Kardex | Filtros, botón de conformidad por movimiento, PDF con filtros. | [Captura: kardex general con filtros]. |
| 18 | Ficha del ítem | Existencias, valorización, kardex del ítem, PDFs. | [Captura: detalle de un ítem]. |
| 19 | Gestión | Obras y almacenes, almaceneros, residentes. | [Captura: sección Gestión]. |
| 20 | Reportes | Los dos reportes, filtros, «solo críticos». | [Captura: un PDF de reporte]. |
| 21 | Eliminación segura | Quién puede eliminar, confirmación, kardex conservado, solo el Super Admin borra historial. | Ícono de escudo; esquema «se borra / se conserva». |
| 22 | En el celular | Tarjetas, vista plegable, foto del comprobante con la cámara. | [Captura: inventario en celular, cerrado y desplegado] dentro de un marco de teléfono. |
| 23 | Seguridad | Ver sección 7.1. | Íconos: candado, escudo, llave, ojo. |
| 24 | Tecnología y despliegue | Ver sección 7.2 (versión para no técnicos arriba, detalle abajo en letra pequeña o en notas). | Diagrama de arquitectura (sección 7.3). |
| 25 | Próximos pasos | Módulo de Patrimonio · capacitación de usuarios por rol · carga inicial de inventario por obra · [completar con lo que el área decida]. | Línea de tiempo simple, sin fechas inventadas («[fecha]»). |
| 26 | Demo en vivo | Título y lista corta de lo que se mostrará. | Fondo oscuro. |
| 27 | Preguntas frecuentes | Las de la sección 9 (4–6 elegidas). | Formato pregunta / respuesta corta. |
| 28 | Cierre / Gracias | «Gracias» + contacto: «[Área de TI · contacto]». | Fondo oscuro, [Logo] blanco. |

Si necesitas recortar, fusiona 12 y 13, 17 y 18, y 26 y 27.

---

## 7. Parte técnica

### 7.1 Seguridad (para la diapositiva 23, en lenguaje sencillo)
- Cada persona entra con **su propio usuario**; las contraseñas se guardan **cifradas** (hash), nunca en texto plano.
- **Cambio de contraseña obligatorio** en el primer ingreso y tras un restablecimiento.
- **Permisos por rol** verificados en el servidor (no solo ocultando botones).
- Almaceneros y residentes **solo ven su obra**.
- Protección contra envíos falsos de formularios (tokens **CSRF**).
- Conexión cifrada **HTTPS** a través de Cloudflare Tunnel; el servidor no expone puertos directamente a internet.
- **Vales con código de verificación** (firma HMAC) para detectar alteraciones.
- **Borrado lógico**: nada desaparece del kardex sin que el Super Administrador lo decida.
- Comprobantes y vales guardados en un volumen persistente del servidor.
- Los secretos (claves, contraseñas de base de datos) viven en un archivo de configuración del servidor que **no se sube al repositorio**.

### 7.2 Tecnología

| Capa | Tecnología |
|---|---|
| Aplicación web | Python 3 + **Flask 3** (organizado en módulos: acceso, panel, inventario, reportes, solicitudes) |
| Base de datos | **PostgreSQL 16** (vía SQLAlchemy) |
| Interfaz | HTML + **Bootstrap 5** + Bootstrap Icons, tema oscuro propio, responsive |
| PDFs | **ReportLab** (vales, kardex, reportes, existencias) |
| Servidor de aplicación | **Gunicorn** |
| Contenedores | **Docker Compose**: 3 servicios (base de datos, aplicación web, túnel Cloudflare) |
| Acceso externo | **Cloudflare Tunnel** (HTTPS, sin abrir puertos) |
| Servidor | Ubuntu |
| Código fuente | Repositorio Git (GitHub), con historial de cambios |
| Actualización | Se descarga la última versión del repositorio y se reconstruyen los contenedores; la base de datos y los comprobantes se conservan. |

### 7.3 Diagrama de arquitectura (dibújalo así)

```
[Usuarios: PC / tablet / celular]
            │  HTTPS
            ▼
     [Cloudflare Tunnel]
            │
            ▼
┌──────────── Servidor Ubuntu (Docker Compose) ────────────┐
│  [cloudflared] ──► [Aplicación web: Flask + Gunicorn]    │
│                         │                 │              │
│                         ▼                 ▼              │
│               [PostgreSQL 16]   [Volumen de comprobantes]│
└──────────────────────────────────────────────────────────┘
```

### 7.4 Modelo de datos simplificado (opcional, para notas o anexo)
- **Ítem (Insumo)**: código, nombre, categoría, unidad, stock mínimo, tipo (material / equipo), costo promedio.
- **Existencia**: cantidad de un ítem para una combinación única de marca + estado + ubicación.
- **Movimiento**: entrada o salida, fecha, cantidad, costo unitario, responsable, comprobante y código de verificación.
- **Solicitud**: ítem, cantidad, motivo, solicitante, obra y estado.
- **Usuario**: nombre, rol, obra asignada y estado (activo / inactivo).

---

## 8. Guion de demo en vivo (8–10 minutos)

Prepara una diapositiva con estos pasos y ponlos también en las notas:

1. **Login** con un usuario de almacenero de prueba → aparece el dashboard de su obra.
2. **Dashboard**: señalar el valor del inventario y una alerta de reposición (abrir el botón «i»).
3. **Inventario**: cambiar entre Materiales y Equipos; pasar de vista resumen a detallada.
4. **Ingreso**: registrar 10 unidades de un material con valor S/ 50,00 sin IGV → mostrar que se guarda S/ 59,00; cargar la foto del comprobante con N° 001-000123.
5. **Solicitud**: entrar como residente de prueba y pedir material con un motivo.
6. **Responder**: volver como almacenero, aceptar la solicitud e importarla en la salida → mostrar que los campos quedan bloqueados.
7. **Vale de salida**: generar el PDF, enseñar el código de verificación, adjuntar el vale firmado.
8. **Kardex**: filtrar por fecha y obra, abrir el documento de conformidad de un movimiento, descargar el PDF.
9. **Celular**: abrir el inventario en el teléfono y desplegar una fila con la flechita.
10. **Reportes**: generar el reporte «solo críticos».

> Recomendación para la nota del presentador: hacer la demo con datos de prueba, no con datos reales de obra, y tener capturas de respaldo por si falla la conexión.

---

## 9. Preguntas frecuentes (para la diapositiva 27 y para preparar al presentador)

| Pregunta | Respuesta |
|---|---|
| ¿Puedo usarlo desde el celular en obra? | Sí. Funciona en el navegador del celular y se puede tomar la foto del comprobante con la cámara. |
| ¿Qué pasa si se borra un ítem por error? | El borrado es lógico: el historial del kardex se conserva. Solo el Super Administrador puede borrar ese historial. |
| ¿Un almacenero puede ver otras obras? | No. Solo ve y opera su obra asignada. |
| ¿Cómo sé que un vale de salida es auténtico? | Cada vale lleva un código de verificación generado a partir de sus datos; si se altera, no coincide. |
| ¿El costo incluye IGV? | Sí. Se ingresa el valor sin IGV y el sistema le suma el 18 % automáticamente. |
| ¿Cómo se calcula el valor del inventario? | Con costo promedio ponderado: cada ingreso actualiza el costo unitario según cantidades y precios. |
| ¿Qué es el stock mínimo? | La cantidad mínima que debe haber de un material; por debajo de ella aparece en las alertas de reposición. |
| ¿Se puede registrar una salida sin firma? | No. Hay que adjuntar el vale firmado. |
| ¿Quién crea los usuarios? | El Super Administrador (área de TI). |
| ¿Qué pasa con Patrimonio? | Es el siguiente módulo; está en construcción. |

---

## 10. Glosario (para una diapositiva anexo o para las notas)

- **Kardex**: registro cronológico de todas las entradas y salidas de un ítem, con su saldo y costo.
- **Existencia**: cantidad disponible de un ítem en una ubicación, con una marca y un estado determinados.
- **Stock mínimo**: umbral que dispara la alerta de reposición.
- **Costo promedio ponderado**: costo unitario que promedia los ingresos según la cantidad de cada uno.
- **IGV**: Impuesto General a las Ventas (18 %).
- **Conformidad**: documento que respalda un movimiento (guía o factura en el ingreso; vale firmado en la salida).
- **Vale de salida**: documento PDF que acredita la entrega de material, con firmas y código de verificación.
- **Borrado lógico**: el registro se marca como eliminado y deja de verse, pero su historia se conserva.
- **Residente de obra**: ingeniero responsable de la obra; solicita material al almacén.
- **Almacenero**: responsable del almacén de una obra; registra ingresos y salidas.

---

## 11. Checklist antes de entregar

- [ ] Todo en español, sin faltas de ortografía.
- [ ] Ninguna contraseña, usuario real, IP ni URL interna.
- [ ] Paleta oscura y verde, sin amarillo.
- [ ] Recuadros «[Captura: …]» y «[Logo]» donde corresponda.
- [ ] Notas del presentador en todas las diapositivas.
- [ ] Diagramas de flujo para ingreso, salida y solicitudes.
- [ ] Matriz de permisos legible desde el fondo de una sala.
- [ ] Patrimonio presentado solo como «próximamente».
- [ ] Guion de demo y preguntas frecuentes incluidos.
