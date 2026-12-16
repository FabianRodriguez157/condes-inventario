# Guía del servidor: cómo está montado y cómo levantar más servicios

> Documento de referencia para el área de TI. Explica cómo funciona hoy el servidor donde corre el **Sistema de Inventario y Kardex**, qué arquitectura tiene y el paso a paso para **agregar nuevos servicios** (otras aplicaciones web, bases de datos, herramientas internas) sin romper lo que ya funciona.
>
> **Este documento no contiene contraseñas, tokens ni direcciones reales.** Donde veas `<algo>` reemplázalo por tu valor. Los secretos viven solo en los archivos `.env` del servidor y nunca se suben a git.

---

## 1. Resumen en 30 segundos

- Hay **un servidor con Ubuntu Server**. Todo corre dentro de **Docker**, organizado con **Docker Compose**.
- Cada sistema es una **carpeta con su propio `docker-compose.yml`** y su propio **`.env`** de secretos. El inventario vive en `~/condes-inventario`.
- El código está en **GitHub**. Para actualizar se hace `git pull` y luego se reconstruyen los contenedores.
- El acceso desde internet entra por **Cloudflare Tunnel**: el servidor no abre puertos al exterior. Cloudflare da el HTTPS y reenvía el tráfico al contenedor correcto.
- Los datos importantes (base de datos y archivos subidos) están en **volúmenes de Docker**, que sobreviven a las reconstrucciones.

---

## 2. Arquitectura actual

```
                    Internet (usuarios en PC / tablet / celular)
                                   │  HTTPS (certificado de Cloudflare)
                                   ▼
                     ┌──────────────────────────────┐
                     │   Cloudflare (red de borde)  │
                     │   Public hostname:           │
                     │   <inventario.tu-dominio>    │
                     └──────────────┬───────────────┘
                                    │ túnel cifrado SALIENTE
                                    │ (el servidor llama a Cloudflare;
                                    │  no hay puertos abiertos al exterior)
┌───────────────────────────────────┼───────────────────────────────────────┐
│ Servidor Ubuntu                   │                                       │
│                                   ▼                                       │
│  ~/condes-inventario  (docker compose, red interna "default")             │
│  ┌──────────────────┐   ┌──────────────────────────┐   ┌───────────────┐  │
│  │ condes_cloudflared│──►│ condes_inventario_web    │──►│ condes_postgres│ │
│  │ (túnel)           │   │ Flask + Gunicorn :5000   │   │ PostgreSQL 16  │ │
│  └──────────────────┘   │ puerto host ${APP_PORT}  │   │ (solo interno) │  │
│                          └────────────┬─────────────┘   └───────┬───────┘  │
│  ┌──────────────────┐                 │                         │          │
│  │ condes_compresor │─────────────────┤                         │          │
│  │ (cada 2 días)    │                 ▼                         ▼          │
│  └──────────────────┘   volumen comprobantes_data     volumen postgres_data│
└───────────────────────────────────────────────────────────────────────────┘
```

### 2.1 Contenedores del inventario (`~/condes-inventario/docker-compose.yml`)

| Servicio (compose) | Contenedor | Qué hace | Puertos | Datos persistentes |
|---|---|---|---|---|
| `db` | `condes_postgres` | Base de datos PostgreSQL 16 | Ninguno hacia afuera (solo la red interna) | Volumen `postgres_data` |
| `web` | `condes_inventario_web` | La aplicación (Flask + Gunicorn, 2 workers) | `${APP_PORT:-5000}` del host → 5000 del contenedor | Volumen `comprobantes_data` (fotos y PDF de conformidad) |
| `compresor` | `condes_compresor` | Comprime las fotos de conformidad cada 48 h | Ninguno | Comparte `comprobantes_data` |
| `cloudflared` | `condes_cloudflared` | Túnel de Cloudflare (perfil `tunnel`) | Ninguno (conexión saliente) | — |

Detalles que conviene saber:
- `web` espera a que `db` esté **sana** (healthcheck con `pg_isready`) antes de arrancar.
- Todos tienen `restart: unless-stopped`: si el servidor se reinicia, **vuelven a levantarse solos**.
- `cloudflared` está en el **perfil `tunnel`**. Solo se levanta si se usa `--profile tunnel` o si el `.env` tiene `COMPOSE_PROFILES=tunnel`. Revisa en el servidor cuál de las dos formas se usa (sección 3.2).
- La app usa **ProxyFix**: confía en las cabeceras `X-Forwarded-*` que manda Cloudflare, así sabe que el usuario entró por HTTPS.
- La zona horaria de los contenedores es `America/Lima`.

### 2.2 Archivos en el servidor

```
~/condes-inventario/
├── docker-compose.yml   ← viene de git (no tiene secretos reales)
├── Dockerfile           ← viene de git
├── .env                 ← SOLO en el servidor (secretos), nunca en git
├── app.py, routes/, templates/, static/ ...  ← código (git)
```

Variables del `.env` del inventario (los nombres, no los valores):

| Variable | Para qué |
|---|---|
| `APP_PORT` | Puerto del host donde se publica la app (por defecto 5000) |
| `SECRET_KEY` | Clave para firmar las sesiones. Larga y aleatoria |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Base de datos |
| `EMPRESA_NOMBRE` | Nombre que sale en los PDF |
| `SUPERADMIN_USER`, `SUPERADMIN_INITIAL_PASSWORD` | Cuenta inicial; la contraseña se cambia en el primer ingreso |
| `SESSION_COOKIE_SECURE` | `true` cuando se entra por HTTPS (Cloudflare) |
| `CLOUDFLARE_TUNNEL_TOKEN` | Token del túnel (sale del panel de Cloudflare) |
| `COMPRESION_INTERVALO_HORAS`, `COMPRESION_DIAS_MINIMOS` | Compresión automática de fotos |

> ⚠️ El `docker-compose.yml` trae valores por defecto (`:-...`) solo para que arranque en pruebas. **En producción todas las claves deben estar definidas en el `.env`.**

---

## 3. Cómo se subió y cómo se actualiza el inventario

### 3.1 Instalación desde cero (lo que se hizo la primera vez)

```bash
# 1. Docker y el plugin compose (Ubuntu)
sudo apt update && sudo apt install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER        # salir y volver a entrar a la sesión SSH

# 2. Código
cd ~
git clone https://github.com/FabianRodriguez157/condes-inventario.git condes-inventario
cd condes-inventario

# 3. Secretos
cp .env.example .env
nano .env                            # completar claves, token del túnel, etc.

# 4. Levantar
docker compose --profile tunnel up -d --build
docker compose ps
```

### 3.2 Actualizar después de un cambio (lo de siempre)

```bash
cd ~/condes-inventario && git pull && docker compose up -d --build
```

- Solo se reconstruyen las imágenes que cambiaron. Los **volúmenes no se tocan**: la base de datos y las fotos se conservan.
- Las columnas nuevas de la base de datos las agrega la propia app al arrancar.
- **Revisa cómo se levanta el túnel en tu servidor:**
  ```bash
  docker ps --format '{{.Names}}' | grep cloudflared
  grep COMPOSE_PROFILES ~/condes-inventario/.env
  systemctl status cloudflared 2>/dev/null | head -3
  ```
  - Si aparece `condes_cloudflared`, el túnel corre en Docker. Si además `COMPOSE_PROFILES=tunnel` está en el `.env`, por eso el comando de siempre no necesita `--profile tunnel`.
  - Si no aparece el contenedor pero `systemctl` muestra `cloudflared` activo, el túnel está **instalado directo en Ubuntu** (como servicio del sistema). Esto cambia un detalle al agregar servicios (sección 5.3).

### 3.3 Comandos útiles del día a día

| Para… | Comando |
|---|---|
| Ver qué corre | `docker compose ps` (dentro de la carpeta) o `docker ps` (todo el servidor) |
| Ver logs de la app | `docker compose logs -f --tail=100 web` |
| Ver logs del compresor | `docker logs condes_compresor` |
| Reiniciar solo la app | `docker compose restart web` |
| Entrar a la base de datos | `docker compose exec db psql -U <usuario> -d <base>` |
| Crear un usuario por consola | `docker compose exec web flask --app app crear-usuario <usuario>` |
| Listar usuarios | `docker compose exec web flask --app app listar-usuarios` |
| Uso de disco de Docker | `docker system df` |
| Puertos ocupados en el host | `sudo ss -tlnp` |
| Sincronizar OCS a mano | `docker compose exec web flask --app app sincronizar-ocs` |
| Ver qué encontró el explorador de red | `docker logs --tail=20 condes_explorador` |
| Ver la última sincronización con OCS | `docker logs --tail=20 condes_sincronizador` |

### 3.3.1 Explorador de red

La sección **Red** (descubiertos y computadoras de OCS) solo la ven Super Administrador y Administrador. Logística (Patrimonio) no.

El contenedor `condes_explorador` busca equipos en las redes que un administrador agrega en **Patrimonio → Red**. Lo hace al presionar «Explorar ahora» y una vez al día (`EXPLORADOR_HORA`, 10 por defecto). No necesita OCS ni abre puertos.

- Usa la red del servidor (`network_mode: host`), porque las MAC solo se ven desde la misma red. No recibe las claves del `.env` ni tiene acceso a la base.
- Solo lee y solo acepta redes internas. Envía ping y consultas de nombre, mira 16 puertos comunes y el título de la página del equipo. No prueba contraseñas. Un antivirus o firewall puede avisar de un «escaneo» desde la IP del servidor: es esto.
- **Otra red o sede:** el servidor debe llegar a ella por el router o por VPN. Para comprobarlo: `ping <IP de un equipo de esa red>`. Los equipos detrás de un router suelen verse sin MAC y se reconocen por su IP.

### 3.4 Conectar Patrimonio con OCS Inventory

Patrimonio lee las computadoras de OCS por su API, **solo lectura**, una vez al día (servicio `condes_sincronizador`) o con el botón «Sincronizar ahora» de la página **OCS**. La API se usa por la red interna de Docker: no se publica a internet ni se abre ningún puerto.

**1. Ver cómo corre OCS** (nombre del contenedor y su red):

```bash
docker ps --format '{{.Names}}  {{.Image}}'
docker inspect -f '{{range $red, $_ := .NetworkSettings.Networks}}{{$red}} {{end}}' <contenedor_de_ocs>
```

**2. Comprobar que la API responde** desde el propio contenedor de OCS (el `-u` solo si Apache la protege con contraseña):

```bash
docker exec <contenedor_de_ocs> curl -s -o /dev/null -w '%{http_code}\n' http://localhost/ocsapi/v1/computers/listID
```

`200` = activa. `401` = pide usuario y clave. `404` = la API no está activa en esa versión de OCS (requiere 2.4 o posterior).

**3. Unir la app a la red de OCS.** En `~/condes-inventario` crea `docker-compose.override.yml` (está en `.gitignore`, así que `git pull` no lo toca):

```yaml
services:
  web:
    networks: [default, ocs]
  sincronizador:
    networks: [default, ocs]
networks:
  ocs:
    external: true
    name: <red_de_ocs>
```

**4. Agregar al `.env`** (con el nombre del contenedor de OCS, no con su IP):

```bash
OCS_API_URL=http://<contenedor_de_ocs>/ocsapi/v1
OCS_USUARIO=        # solo si el paso 2 dio 401
OCS_CLAVE=
```

**5. Aplicar y probar:**

```bash
docker compose up -d
docker compose exec web flask --app app sincronizar-ocs
```

Debe responder algo como `OCS: 25 equipos | leídos: 25 | nuevos: 25 ...`. Luego, en Patrimonio → **OCS**, aparecen en «Por registrar».

**Seguridad.** La API de OCS no tiene claves propias: quien llegue a ella ve todo el inventario técnico. No la publiques en Cloudflare ni abras su puerto. Si el contenedor de OCS publica el puerto 80 al host, conviene protegerla en su Apache con usuario y contraseña, y poner esos datos en `OCS_USUARIO` y `OCS_CLAVE`.

---

## 4. Reglas para agregar servicios sin romper nada

1. **Una carpeta por sistema**, con su propio `docker-compose.yml` y su propio `.env`. Ejemplo: `~/condes-inventario`, `~/<nuevo-sistema>`. No metas otro sistema dentro del compose del inventario.
2. **Nombres únicos** de contenedores, volúmenes y redes. Usa un prefijo por sistema (`condes_…`, `rrhh_…`, `wiki_…`).
3. **Un puerto de host distinto por servicio web**. Lleva una tabla (sección 7). Mejor aún: no publiques puertos y deja que el túnel llegue por la red de Docker (sección 5.3, opción A).
4. **Las bases de datos nunca se publican** hacia el host (sin `ports:`). Solo las ve su aplicación por la red interna.
5. **Secretos solo en `.env`**, con `.env` en el `.gitignore`, y `chmod 600 .env`.
6. **`restart: unless-stopped`** en todo, para que vuelvan solos tras un reinicio.
7. **Volúmenes con nombre** para todo dato que importe, y anotarlos en el plan de respaldo (sección 6).
8. **Un subdominio por servicio** en Cloudflare (`inventario.<dominio>`, `wiki.<dominio>`, …).
9. **Antes de levantar algo nuevo, revisa los recursos** (`free -h`, `df -h`, `docker stats --no-stream`).

---

## 5. Paso a paso: levantar un servicio nuevo

### 5.1 Preparar la carpeta

```bash
mkdir -p ~/<nuevo-sistema> && cd ~/<nuevo-sistema>
# Si es un repositorio propio:
git clone <url-del-repo> .
# Si es una imagen ya hecha (por ejemplo una herramienta de código abierto),
# basta con crear el docker-compose.yml y el .env a mano.
```

### 5.2 Plantilla de `docker-compose.yml`

Ejemplo de una aplicación web con su propia base de datos:

```yaml
services:
  db:
    image: postgres:16-alpine
    container_name: <prefijo>_postgres
    restart: unless-stopped
    environment:
      POSTGRES_DB: ${POSTGRES_DB}
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    volumes:
      - db_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER} -d ${POSTGRES_DB}"]
      interval: 5s
      timeout: 5s
      retries: 10
    # sin "ports:": la base de datos no se expone

  web:
    build: .                      # o: image: <imagen>:<versión>
    container_name: <prefijo>_web
    restart: unless-stopped
    depends_on:
      db:
        condition: service_healthy
    environment:
      DATABASE_URL: postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@db:5432/${POSTGRES_DB}
      SECRET_KEY: ${SECRET_KEY}
    # Opción B (túnel instalado en Ubuntu): publicar SOLO en localhost
    # ports:
    #   - "127.0.0.1:${APP_PORT}:<puerto-interno>"
    networks:
      - default
      - tunel                     # Opción A (túnel en Docker)
    volumes:
      - archivos:/app/archivos

volumes:
  db_data:
  archivos:

networks:
  tunel:
    external: true                # red compartida con cloudflared (ver 5.3)
```

Y su `.env` (solo en el servidor):

```bash
POSTGRES_DB=<base>
POSTGRES_USER=<usuario>
POSTGRES_PASSWORD=<clave-larga-aleatoria>
SECRET_KEY=<clave-larga-aleatoria>
APP_PORT=<puerto-libre>           # solo si usas la opción B
```

Para generar claves aleatorias: `openssl rand -base64 32`.

### 5.3 Hacer que Cloudflare llegue al servicio nuevo

El túnel ya existe; **no hace falta otro túnel**. Basta con agregar una ruta nueva en el mismo túnel. Hay dos casos según cómo corra `cloudflared` (sección 3.2):

#### Opción A: el túnel corre en Docker (`condes_cloudflared`). Es la recomendada.

Hoy `condes_cloudflared` solo está en la red interna del inventario, así que **no ve contenedores de otras carpetas**. Se resuelve con una red de Docker compartida, que se crea una sola vez:

```bash
docker network create tunel
```

En `~/condes-inventario/docker-compose.yml`, agrega la red al servicio `cloudflared` y decláralo al final. Haz este cambio en el repositorio y súbelo con git, para que no se pierda en el próximo `git pull`:

```yaml
  cloudflared:
    # ...lo que ya tiene...
    networks:
      - default
      - tunel

networks:
  tunel:
    external: true
```

Luego:
```bash
cd ~/condes-inventario && git pull && docker compose up -d
```

En el servicio nuevo, conecta el `web` a la red `tunel` (ya está en la plantilla). Así, `cloudflared` llega al servicio por el **nombre del contenedor** y **sin publicar puertos en el host**.

En el panel de Cloudflare: **Zero Trust → Networks → Tunnels → (tu túnel) → Public Hostname → Add a public hostname**.
- **Subdomain:** `<nuevo>` · **Domain:** `<tu-dominio>`
- **Service:** `HTTP` · **URL:** `<prefijo>_web:<puerto-interno>` (por ejemplo `wiki_web:3000`)

#### Opción B: el túnel está instalado directo en Ubuntu (servicio `cloudflared` de systemd)

- En el servicio nuevo publica el puerto **solo en localhost**: `ports: ["127.0.0.1:<puerto-libre>:<puerto-interno>"]`.
- En Cloudflare, en el public hostname: **Service** `HTTP`, **URL** `localhost:<puerto-libre>`.

> En los dos casos Cloudflare da el HTTPS y crea el registro DNS solo. **No hace falta abrir puertos en el router ni en el firewall.**

### 5.4 Levantar y comprobar

```bash
cd ~/<nuevo-sistema>
docker compose up -d --build
docker compose ps                       # todo en "running" / "healthy"
docker compose logs -f --tail=50 web    # sin errores
```

Luego abre `https://<nuevo>.<tu-dominio>`. Si la app está detrás de un proxy, actívale su opción de *proxy headers / trusted proxy* (equivale a ProxyFix) y las cookies seguras (`Secure`).

### 5.5 (Opcional) Proteger servicios internos con Cloudflare Access

Para herramientas que no deben ser públicas (paneles de administración, monitoreo, bases de datos con interfaz web):
**Zero Trust → Access → Applications → Add an application → Self-hosted**, con el subdominio del servicio y una política que permita, por ejemplo, solo los correos del dominio de la empresa. Cloudflare pide un código por correo antes de dejar pasar.

### 5.6 Actualizar el servicio nuevo después

Igual que el inventario:
```bash
cd ~/<nuevo-sistema> && git pull && docker compose up -d --build
# Si usa una imagen publicada en lugar de código propio:
cd ~/<nuevo-sistema> && docker compose pull && docker compose up -d
```

---

## 6. Respaldos (para el inventario y para cada servicio nuevo)

Lo que **sí** hay que respaldar de cada sistema:
1. La **base de datos** (con un *dump*, no copiando la carpeta).
2. Los **volúmenes de archivos**. En el inventario es `comprobantes_data`, con las fotos y PDF de conformidad.
3. El **`.env`**, guardado aparte y en un lugar seguro: sin él no se puede reconstruir.

Ejemplo para el inventario:

```bash
mkdir -p ~/respaldos && cd ~/condes-inventario
FECHA=$(date +%F)

# Base de datos
docker compose exec -T db pg_dump -U <usuario> -d <base> | gzip > ~/respaldos/inventario_db_$FECHA.sql.gz

# Fotos y documentos de conformidad
docker run --rm -v condes-inventario_comprobantes_data:/datos -v ~/respaldos:/destino alpine \
  tar czf /destino/inventario_comprobantes_$FECHA.tar.gz -C /datos .
```

> El nombre real del volumen lleva delante el nombre de la carpeta del proyecto. Confírmalo con `docker volume ls | grep comprobantes`.

Para automatizarlo, pon esos comandos en un script (`~/respaldos/respaldar.sh`) y prográmalo con `crontab -e`. Por ejemplo, todos los días a las 2 a. m.: `0 2 * * * /bin/bash ~/respaldos/respaldar.sh`. Copia los respaldos **fuera del servidor** (otro disco, otra máquina o la nube), y **prueba restaurar** al menos una vez.

Restaurar la base de datos:
```bash
gunzip -c inventario_db_<fecha>.sql.gz | docker compose exec -T db psql -U <usuario> -d <base>
```

---

## 7. Registro de servicios del servidor (mantener al día)

| Sistema | Carpeta | Contenedores | Puerto host | Subdominio | Volúmenes a respaldar | Responsable |
|---|---|---|---|---|---|---|
| Inventario y Kardex | `~/condes-inventario` | `condes_postgres`, `condes_inventario_web`, `condes_compresor`, `condes_sincronizador`, `condes_cloudflared` | `5000` (o el `APP_PORT` del `.env`) | `<inventario.tu-dominio>` | `postgres_data`, `comprobantes_data` | Área de TI |
| `<nuevo>` | `~/<nuevo>` | `<prefijo>_web`, `<prefijo>_postgres` | `<puerto>` / ninguno | `<nuevo.tu-dominio>` | `<volúmenes>` | `<nombre>` |

---

## 8. Problemas frecuentes

| Síntoma | Causa probable | Solución |
|---|---|---|
| `port is already allocated` al levantar | Otro servicio ya usa ese puerto del host | Cambia `APP_PORT` en el `.env` o usa la opción A (sin publicar puertos). Revisa con `sudo ss -tlnp` |
| Cloudflare muestra **502 / Bad gateway** | `cloudflared` no llega al contenedor | Revisa que la URL del public hostname sea el nombre del contenedor y el puerto **interno**, que ambos estén en la red `tunel` (`docker network inspect tunel`) y que la app esté arriba |
| Cloudflare muestra **1033 / túnel caído** | `cloudflared` está detenido o el token es inválido | `docker logs condes_cloudflared`; revisa `CLOUDFLARE_TUNNEL_TOKEN` en el `.env` |
| La app redirige a `http://` o pierde la sesión | No confía en las cabeceras del proxy o la cookie segura está mal | Activa *trusted proxy* en la app; `SESSION_COOKIE_SECURE=true` |
| El contenedor de la app se reinicia en bucle | Error al arrancar (variable faltante o base de datos no lista) | `docker compose logs web`; revisa el `.env` y el `depends_on` con `service_healthy` |
| Se llena el disco | Imágenes viejas, logs o fotos | `docker system df`; `docker image prune -f` (borra solo imágenes sin usar; **no** uses `docker volume prune` sin revisar, porque borra datos) |
| Patrimonio → OCS dice «No se pudo conectar con OCS» | La app no está en la red de OCS o el nombre del contenedor es otro | Revisa el paso 3 y 4 de la sección 3.4; prueba con `docker compose exec web python -c "import urllib.request as u; print(u.urlopen('http://<contenedor_de_ocs>/ocsapi/v1/computers/listID').status)"` |
| Tras `git pull` no se ven los cambios | No se reconstruyó la imagen | Usa `docker compose up -d --build` |
| Cambié el `.env` y no toma el valor | Los contenedores leen el `.env` al crearse | `docker compose up -d` (los recrea con los valores nuevos) |

---

## 9. Seguridad del servidor (lista corta)

- [ ] Ubuntu actualizado: `sudo apt update && sudo apt upgrade` (y reiniciar si lo pide).
- [ ] SSH con llave y sin contraseña para root (`PermitRootLogin no`, `PasswordAuthentication no`).
- [ ] Firewall `ufw` activo, permitiendo solo SSH desde la red interna. Con Cloudflare Tunnel **no hace falta abrir 80 ni 443**.
- [ ] Ninguna base de datos con `ports:` publicado.
- [ ] Archivos `.env` con `chmod 600` y fuera de git.
- [ ] Servicios internos detrás de Cloudflare Access.
- [ ] Respaldos automáticos, copiados fuera del servidor y probados.

---

## 10. Checklist para cada servicio nuevo

- [ ] Carpeta propia en `~/<nombre>` con su `docker-compose.yml` y `.env`.
- [ ] Prefijo único en contenedores y volúmenes.
- [ ] Base de datos sin puertos publicados y con healthcheck.
- [ ] `restart: unless-stopped` en todos los servicios.
- [ ] Conectado a la red `tunel` (opción A) o publicado solo en `127.0.0.1` (opción B).
- [ ] Public hostname creado en el túnel de Cloudflare.
- [ ] Access configurado si es de uso interno.
- [ ] Volúmenes agregados al script de respaldo.
- [ ] Fila agregada en el registro de servicios (sección 7).
- [ ] Probado desde un celular con datos móviles (fuera de la red de la oficina).
