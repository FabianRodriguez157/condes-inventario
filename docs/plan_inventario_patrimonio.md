# Plan: Inventario de Patrimonio

Propuesta para revisar antes de programar. Lo marcado como **[decidir]** depende de ustedes; en cada caso indico qué haría yo si no hay otra preferencia. Las decisiones están juntas en la sección 9.

---

## 1. La idea central

En Obra se controlan **cantidades**. En Patrimonio se controla **cada bien por separado**: no hay «5 laptops», hay cinco laptops, cada una con su código, su serie, su responsable y su historia.

| | Inventario de Obra (ya existe) | Inventario de Patrimonio (nuevo) |
|---|---|---|
| Qué se registra | Un ítem con stock | Un bien físico, uno por registro |
| Pregunta principal | ¿Cuánto hay y dónde? | ¿Quién lo tiene, dónde está y en qué condición? |
| Movimiento típico | Ingreso y salida | Asignación, traslado, devolución, mantenimiento, baja |
| Documento | Comprobante y vale de salida | Comprobante de compra y acta de entrega firmada |
| Valor | Costo promedio del ítem | Costo propio de cada bien, menos su depreciación |
| Control periódico | Stock mínimo | Toma de inventario físico |
| Final | Se consume | Se da de baja con sustento |

Por eso no conviene adaptar las pantallas ni las tablas de Obra. Patrimonio va con sus propias tablas, rutas y pantallas.

---

## 2. Qué se separa y qué se comparte

**Separado:** tablas, rutas (`/patrimonio/...`), pantallas, menú, reportes, catálogos y permisos. Un cambio en Patrimonio no debe poder afectar el stock ni el kardex de Obra.

**Compartido:** el mismo servidor, la misma base de datos, el inicio de sesión, los usuarios, el tema visual, el diseño para celular, la validación de archivos adjuntos, el encabezado de los PDF y el código de verificación de los vales.

No haría un segundo sistema ni otro contenedor: obligaría a mantener dos inicios de sesión, dos respaldos y dos despliegues.

### El punto delicado: equipos que ya están en Obra

El inventario de Obra ya tiene las categorías «Herramientas» y «Equipos y Maquinaria». Si un mismo taladro o una mezcladora se registra en los dos lados, se contará y valorizará dos veces.

**[decidir]** Qué bienes van en cada lado. Mi propuesta:
- **Patrimonio:** todo bien con número de serie o placa, o que supere un monto que ustedes definan, aunque esté físicamente en una obra.
- **Obra:** materiales, consumibles y herramientas menores que se manejan por cantidad.

Los equipos de Obra que correspondan a Patrimonio se pasarían una sola vez, revisando la lista con ustedes, no de forma automática.

---

## 3. Partes del módulo

### 3.1 Registro de bienes
- **Código patrimonial** único y automático, que nunca se reutiliza. Ejemplo: `PAT-COM-0001`.
- Nombre, categoría, marca, modelo, **número de serie**, color o características, y foto.
- Compra: fecha, proveedor, N° de comprobante, costo y archivo adjunto.
- Condición física: Bueno, Regular, Malo.
- Datos propios según la categoría: placa y vencimiento del SOAT en vehículos; procesador y memoria en equipos de cómputo.
- **Registro múltiple:** al comprar 10 sillas iguales se llena una vez y el sistema crea 10 bienes con códigos seguidos.
- Aviso si el número de serie ya existe.

### 3.2 Códigos QR y de barras

**Etiquetas propias**
- PDF de etiquetas para imprimir y pegar, con código, nombre y QR.
- Al escanear el QR con el celular se abre la ficha del bien. Pide iniciar sesión: la información no queda pública.

**Agregar bienes escaneando.** Un botón «Escanear» en el formulario, con tres usos:

| Qué se escanea | Qué hace el sistema |
|---|---|
| **Número de serie** (código de barras del fabricante) | Llena la serie sin teclearla. Si ya existe, abre esa ficha en lugar de crear otra |
| **Código de producto** (el de la caja, tipo EAN/UPC) | Si ya se registró ese modelo antes, llena nombre, marca, modelo y categoría |
| **Etiqueta QR propia en blanco** | Crea el bien con ese código |

- El código de producto identifica el **modelo**, no la unidad: dos monitores iguales tienen el mismo. Por eso siempre se pide además la serie. La primera vez que aparece un modelo se llena a mano, y desde ahí el sistema lo recuerda.
- **Etiquetas en blanco:** se imprime un rollo con códigos reservados, se pega una en cada bien y se registra en el sitio: escanear, tomar foto, guardar. Es la forma más rápida de hacer la carga inicial de muebles y equipos.
- **Registro en serie:** para varios bienes iguales se llenan los datos una vez y se escanean las series una tras otra.
- **Con qué se escanea:** la cámara del celular, o un lector USB o Bluetooth en la computadora, que funciona como un teclado.
- **Técnico:** el lector nativo del navegador no está disponible en iPhone, así que se incluye una librería de lectura dentro del propio sistema. La cámara exige entrar por HTTPS, que ya se tiene con Cloudflare.

### 3.2.1 Computadoras desde OCS Inventory

Sí se puede aprovechar, y conviene. Cada sistema haría lo que sabe hacer:

| OCS Inventory | Patrimonio |
|---|---|
| Datos técnicos que lee el agente: fabricante, modelo, serie, procesador, memoria, discos, sistema operativo, último reporte | Código patrimonial, responsable, ubicación, acta firmada, costo, garantía, baja |

**Cómo se conectan.** OCS (versión 2.4 o posterior) trae una API de consulta. El sistema la revisa una vez al día y pide solo las computadoras que cambiaron. También habrá un botón «Sincronizar ahora». La API es de solo lectura, así que no hay riesgo de modificar OCS.

**Qué pasa con cada computadora:**
1. **Es nueva:** entra a una bandeja «Por registrar» con los datos técnicos ya llenos. Una persona completa costo, responsable y ubicación, y confirma.
2. **Ya está registrada:** se actualizan solo los datos técnicos. Lo que se llenó a mano no se toca.
3. **Cambió el hardware** (por ejemplo, menos memoria): queda en el historial y genera un aviso.
4. **Dejó de reportar** durante 30 días: aviso para verificarla. No se da de baja sola.

**Cuidados:**
- **La coincidencia se hace por número de serie.** Algunas computadoras ensambladas no lo traen o repiten un texto genérico; esas se vinculan a mano una vez, usando su identificador en OCS.
- **No registrar automáticamente**, porque OCS puede tener máquinas virtuales, equipos duplicados o reinstalados.
- **OCS solo ve lo que tiene el agente.** Muebles, vehículos, celulares o proyectores se registran con escaneo o Excel. Los monitores pueden aparecer dentro de la computadora a la que están conectados; como son bienes aparte, se ofrecerían como sugerencia.
- **Si OCS está apagado,** Patrimonio sigue funcionando con los últimos datos recibidos.
- **Seguridad:** la API de OCS no trae claves propias; se protege desde su servidor Apache, con usuario y contraseña y limitada a la IP de nuestro servidor. Las credenciales van en el `.env`. No debe quedar abierta a internet.

**Conexión en nuestro caso.** OCS corre en el mismo servidor, en otro Docker. Los dos contenedores se unen a una red de Docker compartida y se hablan por dentro, sin publicar la API en internet ni abrir puertos. Hay que confirmar la versión y si la API está activa.

### 3.2.2 Explorador de red (impresoras, equipos de red, cámaras)

En una cámara, un switch o una impresora **no se puede instalar un agente**. Lo que sí se puede hacer es un **explorador**: un solo programa dentro de la red que pregunta a cada equipo quién es y envía lo encontrado a Patrimonio.

| Equipo | Cómo se consulta | Qué se puede obtener | Qué se necesita |
|---|---|---|---|
| Impresoras de red | SNMP | Marca, modelo, serie, contador de páginas | SNMP activo en modo lectura |
| Switches, routers, puntos de acceso | SNMP | Marca, modelo, nombre, MAC; la serie en la mayoría de equipos administrables | SNMP activo y su clave de lectura |
| Cámaras IP y grabadores | ONVIF | Marca, modelo, serie, versión de firmware | Equipo compatible y un usuario de consulta |
| Teléfonos IP, relojes de marcación, otros | Búsqueda en la red | IP, MAC y fabricante probable | Nada, pero se completa a mano |
| Celulares y tablets | **No por la red** | — | Escanear el IMEI o la serie |
| Equipos sin red (cámaras analógicas, impresoras USB, proyectores) | **No se detectan** | — | Etiqueta y escaneo |

**Celulares.** Por la red no dan serie ni IMEI, y suelen cambiar su MAC. Android e iPhone tampoco permiten que una app común lea el IMEI. Lo práctico es marcar `*#06#`, que muestra el IMEI (muchos equipos lo dan también como código de barras), y escanearlo o copiarlo. Si algún día se quiere control real (bloqueo, ubicación, apps), eso es un MDM, otro tipo de producto que se podría conectar después.

**OCS ya hace una parte.** Antes de programar conviene probar dos funciones suyas:
- **IpDiscover:** encuentra los equipos de la red que no tienen agente, con IP y MAC.
- **SNMP** (desde la versión 2.8): consulta impresoras y equipos de red. Solo funciona desde un agente en Linux o Unix.

Ambas se pueden leer por la misma API. Lo que OCS no resuelve bien son las cámaras.

**Mi recomendación:** hacer una prueba corta con OCS en una sede. Lo que OCS entregue bien se toma de ahí, y el explorador propio se programa solo para lo que falte, empezando por las cámaras. Si configurar SNMP en OCS resulta engorroso, el explorador propio cubre también impresoras y equipos de red.

**Cómo funcionaría el explorador propio:**
- Un contenedor pequeño y separado, para que una falla suya no afecte al sistema.
- Se ejecuta de noche o con un botón, y **solo en los rangos de red autorizados**.
- **Solo lee.** No cambia configuraciones ni prueba contraseñas.
- Lo encontrado entra a la misma bandeja «Por registrar» que las computadoras. Nada se registra solo.
- Reconoce cada equipo por su serie o, si no la tiene, por su MAC. Nunca por la IP, porque cambia.
- Avisa si un equipo registrado deja de responder, o si aparece uno desconocido.
- Las claves de SNMP y de las cámaras van en el `.env`, con usuarios de solo consulta.

**Varias sedes u obras.** Desde el servidor solo se ve la red a la que está conectado. Para otra sede hay dos caminos: que exista VPN entre ambas, o instalar el mismo explorador en una PC de esa sede, que envía los datos por HTTPS con su propia clave.

### 3.3 Responsables y asignaciones
- Cada bien tiene **un responsable actual** y **una ubicación actual** (sede y área, o una obra).
- Los responsables van en una lista de **trabajadores** (nombres, apellidos, DNI, cargo, área, correo y teléfono), porque la mayoría no necesita una cuenta en el sistema.
- **Acta de entrega en PDF** con los bienes, su condición y las firmas. Una sola acta puede incluir varios bienes.
- Se adjunta el acta firmada. Mientras falte, la entrega aparece como «pendiente de firma».
- Devolución con su propia acta y la condición en que regresa.
- Consulta «¿qué tiene a su cargo esta persona?», útil cuando alguien cambia de puesto o deja la empresa.

### 3.4 Traslados
- Cambio de ubicación, de responsable o de ambos, con motivo, fecha y quién lo registró.

### 3.5 Historial del bien
- Línea de tiempo con todo lo que le pasó: alta, entregas, traslados, mantenimientos, cambios de condición y baja.
- Es el equivalente al kardex: se agrega, pero **no se edita ni se borra**. Un error se corrige con un registro nuevo.

### 3.6 Mantenimiento
- Preventivo y correctivo: fecha, proveedor, costo, descripción y documento.
- Avisos de próximo mantenimiento y de vencimientos (garantía, SOAT, revisión técnica).

### 3.7 Bajas
- Motivo: venta, robo, pérdida, obsolescencia, daño irreparable o donación.
- Sustento obligatorio: informe, denuncia o comprobante de venta.
- Alguien la solicita y **otra persona la aprueba**.
- El bien sale de los activos, pero conserva su ficha y su historial.

### 3.8 Toma de inventario físico
- Se abre una campaña por sede o área y se recorre el lugar escaneando los QR con el celular.
- Cada bien queda como encontrado, no encontrado o encontrado en otro lugar.
- Al cerrar, se genera un reporte de diferencias. Los ajustes se aplican después de revisarlo, no automáticamente.

### 3.9 Depreciación y valor en libros
- Cálculo en línea recta: costo, vida útil o tasa anual y fecha de inicio. El valor se calcula a la fecha que se consulte.
- Las tasas quedan editables por categoría. Como referencia, los topes tributarios que conozco para Perú son 20 % en vehículos, 25 % en equipos de procesamiento de datos y 10 % en otros activos fijos.
- **Esto lo debe validar el contador antes de programarlo:** tasas, fecha de inicio, monto mínimo para considerar un bien como activo y si el costo va con o sin IGV. En Obra se suma el 18 %; en activos fijos normalmente no corresponde si la empresa usa ese IGV como crédito fiscal.

### 3.10 Panel y reportes
- Panel: total de bienes, valor, bienes por categoría y ubicación, sin responsable, con acta pendiente, en mantenimiento y con vencimientos próximos.
- Reportes en PDF y **Excel**: general, por responsable, por ubicación, bajas y depreciación.

---

## 4. Situación de un bien

```
Registrado ──► Disponible ◄────────► Asignado
                   ▲                    │
                   └── En mantenimiento ◄┘

Disponible / Asignado / En mantenimiento ──► Baja solicitada ──► Dado de baja
                                                   └── rechazada: vuelve a su situación anterior
```

La **situación** (disponible, asignado…) y la **condición física** (bueno, regular, malo) son dos datos distintos. Una laptop puede estar asignada y en mal estado.

---

## 5. Roles

Hoy entran a Patrimonio el Super Administrador, el Administrador y Logística (Patrimonio). Propongo empezar solo con esos tres:

| Acción | Super Admin | Administrador | Logística (Patrimonio) |
|---|:-:|:-:|:-:|
| Ver, registrar y editar bienes | ✓ | ✓ | ✓ |
| Entregas, traslados, mantenimiento | ✓ | ✓ | ✓ |
| Solicitar una baja | ✓ | ✓ | ✓ |
| Aprobar una baja (no la propia) | ✓ | ✓ | ✗ |
| Tasas de depreciación y catálogos | ✓ | ✓ | ✗ |
| Borrar definitivamente un registro | ✓ | ✗ | ✗ |

**[decidir]** Si contabilidad o gerencia necesitan una cuenta de solo lectura. Sería un rol nuevo, porque el «Visualizador» actual es de Obra.

---

## 6. Tablas nuevas

Todas con el prefijo `pat_` para distinguirlas de las de Obra.

| Tabla | Contenido |
|---|---|
| `pat_bienes` | La ficha de cada bien, con su responsable y ubicación actuales |
| `pat_categorias` | Nombre, prefijo del código, tasa de depreciación y datos adicionales que pide |
| `pat_ubicaciones` | Sedes y áreas, o vínculo a una obra existente |
| `pat_trabajadores` | Personas que pueden tener bienes a su cargo |
| `pat_catalogos` | Cargos y áreas que se eligen para cada trabajador |
| `pat_eventos` | Historial de cada bien (solo se agrega) |
| `pat_actas`, `pat_acta_detalle` | Entregas y devoluciones, con los bienes incluidos |
| `pat_mantenimientos` | Servicios realizados y programados |
| `pat_bajas` | Solicitud, sustento y aprobación |
| `pat_documentos` | Archivos adjuntos de cualquiera de las anteriores |
| `pat_campanas`, `pat_campana_detalle` | Toma de inventario físico |
| `pat_modelos` | Modelos conocidos con su código de producto, para llenar datos al escanear |
| `pat_etiquetas` | Códigos reservados de las etiquetas en blanco |
| `pat_detectados` | Equipos recibidos de OCS o del explorador de red: origen, datos técnicos, última vez visto y el bien al que corresponden |

Cada etapa crea solo las tablas que necesita.

---

## 7. Cómo lo construiría

### Organización del código
- `models/patrimonio.py`, `routes/patrimonio/` y `templates/patrimonio/`, con su propio menú.
- La regla de acceso va en el servidor para todo el módulo, igual que en Obra.
- `/patrimonio` deja de mostrar «en construcción» y pasa a ser el panel nuevo.

### Cuidados técnicos
- **Montos exactos:** usar un tipo decimal, no el `Float` que usa Obra, para que la depreciación no acumule errores de redondeo.
- **Códigos sin repetir:** dos personas registrando a la vez no deben recibir el mismo código.
- **Todo o nada:** la asignación, el cambio de responsable y el evento del historial se guardan juntos.
- **Compresión de fotos:** la tarea de cada 2 días hoy solo revisa los documentos de Obra. Hay que ampliarla, en una carpeta separada dentro del mismo volumen.
- **Respaldo:** al usar la misma base y el mismo volumen, entra en el respaldo que se configure para el sistema.
- **Pruebas automáticas:** el repositorio todavía no las tiene. Las incluiría desde la primera etapa, también para confirmar que Obra sigue igual.

### Etapas

Cada etapa es corta, se puede ver funcionando y se sube por separado.

**Estado:** ✅ lista · 🔨 en curso · ⬜ pendiente

| # | Etapa | Qué se verá al terminar | Estado |
|---|---|---|---|
| | **A. Registro de bienes** | | |
| 1 | Estructura | Patrimonio con su propio menú, panel, categorías y ubicaciones | ✅ |
| 2 | Alta y lista | Registrar un bien con código automático, verlo en la lista, buscar y filtrar | ✅ |
| 3 | Ficha e historial | Ficha de cada bien, edición y línea de tiempo que no se borra | ✅ |
| 4 | Fotos y compra | Foto del bien, comprobante adjunto y registro de varios iguales a la vez | ✅ |
| | **B. Carga rápida** | | |
| 5 | Escaneo | Leer series y códigos con la cámara o un lector USB | ✅ |
| 6 | Etiquetas QR | Imprimir etiquetas y abrir la ficha al escanearlas; etiquetas en blanco | ✅ |
| 7 | Excel | Importar la lista actual, revisándola antes de guardar | ✅ |
| 8 | OCS | Computadoras de OCS en la bandeja «Por registrar» | ✅ |
| | **C. Responsables** | | |
| 9 | Trabajadores y entrega | Asignar bienes a una persona con acta en PDF | ✅ |
| 10 | Firma y devolución | Adjuntar el acta firmada, devolver y trasladar bienes | ✅ |
| | **D. Control** | | |
| 11 | Bajas | Solicitar y aprobar bajas con sustento | ✅ |
| 12 | Panel y reportes | Cifras completas, PDF y Excel | ✅ |
| | **E. Ampliaciones** | | |
| 13 | Explorador de red | Explorador propio (`explorador.py`) con redes que agrega el administrador, más lo que descubre OCS; filtros y registro de varios. Pendiente: leer modelo y serie por SNMP u ONVIF | 🟡 |
| 14 | Mantenimiento | Servicios, costos y avisos de vencimiento | ✅ |
| 15 | Inventario físico | Campañas con escaneo y reporte de diferencias | ✅ |
| 16 | Depreciación | Cálculo y reporte. Las tasas y el costo mínimo los define el contador en Configuración | ✅ |

Las etapas **1 a 12 son la primera versión completa**. Desde la etapa 4 ya se puede usar para registrar.

La depreciación va al final porque depende del contador. Los datos que necesita (costo y fecha de compra) se guardan desde la etapa 2.

---

## 8. Lo más importante para que funcione

1. **Definir qué va en Patrimonio y qué en Obra**, para no contar dos veces.
2. **Un registro por bien físico**, sin excepciones por comodidad.
3. **Historial que no se borra**: es lo que permite responder «¿quién lo tenía?».
4. **Acta firmada en cada entrega**: sin ella no hay responsable demostrable.
5. **Una buena carga inicial**: si los datos de partida están mal, nadie confiará en el sistema.
6. **Etiqueta pegada en cada bien**: sin ella, el registro y la realidad se separan con el tiempo.

### Fuera del alcance por ahora
Asientos contables automáticos, conexión con un sistema contable o con SUNAT, seguimiento por GPS, firma digital con valor legal y una aplicación móvil aparte.

---

## 9. Lo que necesito que definan

| # | Pregunta | Si no hay preferencia, haría esto |
|---|---|---|
| 1 | ¿Qué bienes van en Patrimonio? | Todo lo que tenga serie o placa, o supere un monto mínimo |
| 2 | ¿Qué categorías manejan? | Cómputo, Mobiliario, Vehículos, Maquinaria y equipos, Comunicaciones, Otros |
| 3 | ¿Tienen una lista en Excel? ¿Cuántos bienes son? | La uso para ajustar los campos y la importación |
| 4 | ¿Ya usan códigos o etiquetas? | Código nuevo `PAT-COM-0001`, guardando el anterior como referencia |
| 5 | ¿Qué sedes y áreas hay? | Se cargan en el catálogo, y además se permite elegir una obra |
| 6 | ¿Tienen un formato de acta de entrega? | Diseño uno con el estilo de los vales actuales |
| 7 | ¿Quién aprueba las bajas? | El Administrador o el Super Administrador, nunca quien la solicitó |
| 8 | ¿Necesitan depreciación en el sistema? | Se deja para la etapa 16, con validación del contador |
| 9 | ¿Contabilidad o gerencia deben poder consultar? | No al inicio; se agrega un rol de solo lectura si lo piden |
| 10 | OCS (mismo servidor, otro Docker): ¿qué versión es y tiene activa la API? | Se revisa juntos; si no está activa, se habilita |
| 11 | ¿Cuántas sedes u obras tienen red propia, y hay VPN entre ellas? | Se empieza solo por la red donde está el servidor |
| 12 | ¿Se usará celular, lector de códigos o ambos? | Ambos; el lector USB no necesita desarrollo adicional |
| 13 | ¿Qué marcas de cámaras, switches e impresoras hay, y cuántos? | Con eso se ve cuáles responden a SNMP u ONVIF |

Para las **etapas 1 a 4** bastan las preguntas **1, 2, 4 y 5**; la lista en Excel (3) se necesita para la etapa 7. La de OCS (10) se necesita para la etapa 8, y las de red (11 y 13) para la etapa 13.
