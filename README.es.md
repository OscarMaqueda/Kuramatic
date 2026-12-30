<p align="center"><img src="kuramatic/static/img/logo.svg" width="96" alt=""></p>

<h1 align="center">Kuramatic</h1>

<p align="center"><b>Tu vault de schematics de Minecraft, en tu servidor.</b><br>
Guarda tus <code>.litematic</code>, <code>.schem</code>, <code>.schematic</code> y <code>.nbt</code> en un solo sitio.
<i>Kura</i> (蔵) es el almacén tradicional japonés.</p>

<p align="center"><a href="README.md">Read in English</a></p>

<p align="center"><img src="docs/screenshots/vault.webp" alt="El vault: cada construcción con su foto, versión mínima, autor y tags"></p>

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/viewer-3d.webp" alt="Vista 3D de una construcción"><br><sub>Vista 3D con las texturas reales del juego</sub></td>
    <td width="50%"><img src="docs/screenshots/materials.webp" alt="Lista de materiales"><br><sub>Materiales, con stacks y cajas de shulker</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/vault-light.webp" alt="Vault en modo claro"><br><sub>Modo claro</sub></td>
    <td width="50%" align="center"><img src="docs/screenshots/mobile.webp" width="200" alt="Ficha en el móvil"><br><sub>En el móvil</sub></td>
  </tr>
</table>

---

## Qué hace

- **Subes una schematic y se rellena sola.** Kuramatic lee el archivo y saca:
  - el tamaño, los bloques y el autor;
  - la versión de Minecraft que exportó el archivo;
  - lo más útil: la **versión mínima que piden sus bloques**. Una construcción con pale oak no se puede pegar antes de la 1.21.4.

  También entiende la convención `{1.21.4+} Nombre.nbt`. Si ese mismo archivo ya está en el vault, te dice dónde.
- **Varios archivos en una misma schematic**, para las variantes de una construcción: se suben juntos, se les pone nombre y se
  ordenan arrastrando. La ficha tiene un selector, y la vista 3D, el tamaño, los materiales, la versión y la descarga son los
  de la variante elegida. También se pueden descargar todos juntos, en un `.zip`.
- **Lista de materiales**: objetos en vez de bloques (la cama cuenta una vez, la losa doble
  dos, el agua son cubos…), con stacks y shulkers, los iconos del inventario del juego, filtro y botón de copiar. Puedes ir
  marcando los que ya tienes mientras los reúnes; se acuerda el navegador.
- **Vista 3D en el navegador** con los modelos y texturas reales de cada bloque (escaleras, vallas, camas, cofres,
  estandartes, cabezas…), el sombreado de caras y la oclusión ambiental de Minecraft:
  - girar, desplazar y hacer zoom hacia el puntero, que no se queda atascado delante de una pared: sigue a través;
  - andar con <kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd> (<kbd>Espacio</kbd> sube, <kbd>Mayús</kbd> baja y <kbd>E</kbd> va más rápido, o <kbd>Ctrl</kbd> en pantalla completa);
  - volar con <kbd>F</kbd> y el ratón;
  - cortar por capas (el corte enseña la parte de arriba de los bloques).

  Cualquier vista se puede guardar como foto.
- **Solo vanilla**: un archivo con bloques de mods se rechaza al subirlo, diciendo de qué mods son.
- **Fotos, tags, versiones, autor, enlace de origen y vídeo** de YouTube o Bilibili con su reproductor oficial (los
  demás enlaces de vídeo salen como enlace). La descripción admite Markdown. Las fotos se ordenan arrastrando y la
  estrella elige la portada. Cada ficha dice quién la subió, aparte del autor de la construcción.
- **Valoraciones y comentarios**: de 1 a 5 estrellas por cuenta (no se vota lo propio) y comentarios de texto que
  borran su autor o un administrador. Hacen falta cuentas (`KURAMATIC_AUTH=true`).
- **Favoritos**: el corazón guarda una schematic para tenerla a mano, y la portada puede enseñar solo esas. Cada cuenta tiene
  los suyos.
- **Tags dentro de tags**: `granja/hueso` y `granja/azúcar` están las dos en `granja`. Al elegir `granja` sale todo lo que
  tenga dentro, y aparecen sus subtags para afinar. Los administradores pueden renombrar un tag en todo el vault, o poner y
  quitar tags en todas las schematics que seleccionen.
- **Búsqueda y filtros**: texto (sin importar las tildes), tag, "funciona en la versión X" y formato; se puede ordenar
  por las mejor valoradas.
- **Exportar e importar**: una schematic desde su ficha; o, desde el inicio, las que elijas, todo lo que encuentre una
  búsqueda o el vault entero, en un `.zip` con un `posts.json` legible, los archivos y las fotos. Al importarlo, aquí o en otro vault,
  vuelven todos los campos, fechas, descargas, valoraciones y comentarios. Solo para administradores; ver abajo.
- **Cuentas opcionales** por variables de entorno: abierta del todo (red local), privada, pública solo para ver, y con
  o sin registro libre. Cada uno edita lo suyo; los administradores, todo.
- **Tu nombre y tu logo:** `KURAMATIC_SITE_NAME` cambia el nombre; un `logo.svg`, `logo.png` o `logo.webp` en `./data/branding/` cambia el logo (cabecera, login, favicon y app instalable) sin reiniciar.
- **Se instala como app (PWA)** en el móvil o el escritorio, con su icono y una página «sin conexión». Los navegadores solo lo permiten con HTTPS (por ejemplo, detrás de tu proxy inverso). No guarda páginas ni datos en el dispositivo, solo los archivos estáticos.
- **Inglés y español**, y cualquier otro idioma añadiendo un archivo JSON (ver abajo). Tema oscuro y claro, y se
  adapta al móvil.
- **Ligera**: imagen de unos 160 MB y unos 80 MB de RAM. SQLite, sin servicios externos y sin peticiones a internet
  (la única excepción es la descarga opcional de texturas de abajo, y solo cuando un administrador la pide; los
  reproductores de vídeo los carga el navegador del visitante).

## Texturas de Minecraft: de tu propio client.jar

Kuramatic **no trae ningún archivo de Mojang**, porque Mojang no permite redistribuirlos. Al crear el administrador
(o después, desde el menú de usuario → *Texturas de Minecraft*) puedes darle el `client.jar` del juego:

- **Subiéndolo**: es un archivo que ya tienes, `.minecraft/versions/<versión>/<versión>.jar`
  (en Windows, `%APPDATA%\.minecraft\versions`). Vale cualquier versión desde la 1.13; cuanto más nueva, más bloques conoce.
- **O descargándolo de Mojang**: marcas que tienes Minecraft y aceptas la [EULA de Minecraft](https://www.minecraft.net/eula),
  y Kuramatic baja la última versión de `piston-data.mojang.com`, comprueba su SHA-1 y la importa.

En los dos casos se guarda solo lo necesario (estados de bloque, modelos, definiciones de objetos y texturas, unos
4 MB, en `/data/assets`) y el jar se borra en el acto. A partir de ahí la vista 3D resuelve cada bloque con el propio
sistema de modelos del juego (variantes, multipart, modelos padre, rotaciones, uvlock y tintes; los cofres,
estandartes, cabezas, shulkers y vasijas se reconstruyen con los modelos de entidad del juego) y los iconos de
materiales se dibujan como en el inventario. Sin texturas todo funciona igual, dibujado con la tabla de colores de
Kuramatic.

**Nombres de los bloques en tu idioma.** El jar trae los nombres en inglés y Kuramatic los usa en la lista de
materiales. Los demás idiomas no van en el jar: Mojang los publica aparte. La descarga de Mojang los baja también
(los de los idiomas de la interfaz, de `resources.download.minecraft.net`); si subiste tu propio jar, el botón
*Bajar nombres traducidos* hace solo esa parte. Sin ellos, los nombres salen en inglés.

## Qué incluye

| | |
|---|---|
| `kuramatic/data/blocks.json.gz` (42 KB) | Color medio (arriba, lado y abajo), opacidad y forma de cada uno de los 1.284 bloques, más el color de 759 objetos planos. Son números sacados del juego, no texturas. Se usan cuando no hay texturas importadas, y para calcular la versión mínima y los materiales. |
| `kuramatic/data/block_names.json.gz` (42 KB) | El historial oficial de nombres. Incluye la tabla del *Flattening* de la 1.13 (IDs numéricos como `38:0` y nombres de la 1.12 como `red_flower[type=poppy]` → `poppy`) y todos los renombres posteriores con su DataVersion (`grass_path` → `dirt_path`, `grass` → `short_grass`, `chain` → `iron_chain`…). |
| `kuramatic/data/versions.json` (29 KB) | Cada release desde la 1.13, su DataVersion y los bloques que añadió. |
| `kuramatic/data/block_defaults.json.gz` (6 KB) | Las propiedades por defecto de cada bloque (`oak_log` → `axis=y`), para los archivos que no las traen. |

Las cuatro tablas las genera el mantenedor a partir de un `.jar` oficial, con los scripts de [`tools/mcdata`](tools/mcdata).
El historial de nombres se lee del propio DataFixer de Minecraft, con un pequeño intérprete de bytecode
([`tools/mcdata/jvm.py`](tools/mcdata/jvm.py)). Así, las schematics antiguas se actualizan igual que lo hace el juego.

## Puesta en marcha

```bash
mkdir kuramatic && cd kuramatic
# copia aquí compose.yaml (y el código, para construir la imagen)
mkdir data
docker compose up -d --build
```

Abre `http://tu-servidor:8098`. La primera visita pide crear la cuenta de administrador (o pon antes
`KURAMATIC_ADMIN_USER` y `KURAMATIC_ADMIN_PASSWORD`).

¿Olvidaste la contraseña del admin? Pon `KURAMATIC_ADMIN_USER`, `KURAMATIC_ADMIN_PASSWORD` y
`KURAMATIC_ADMIN_RESET=true`, reinicia una vez, entra y vuelve a quitar `KURAMATIC_ADMIN_RESET`.

Kuramatic corre con el usuario dueño de `./data`, así que los archivos siguen siendo tuyos. Si Docker crea la carpeta
(es de root), usa 1000:1000. Con `PUID`/`PGID` eliges otro usuario y la carpeta pasa a ser suya. Nunca corre como
root: el contenedor arranca como root solo para elegir el usuario (con `su-exec`, como las imágenes de linuxserver).

## Configuración

| Variable | Por defecto | |
|---|---|---|
| `KURAMATIC_AUTH` | `true` | Cuentas y login. Con `false` no hay cuentas y cualquiera que llegue a la web puede subir, editar y borrar: solo para red local o detrás de otro login. |
| `KURAMATIC_PUBLIC` | `false` | Los visitantes sin sesión pueden ver y descargar. |
| `KURAMATIC_REGISTRATION` | `false` | Los visitantes pueden crearse una cuenta (de miembro, no de administrador). |
| `KURAMATIC_ADMIN_USER` / `_PASSWORD` | – | Crea (o restablece) este administrador al arrancar, en vez de usar la página inicial. |
| `KURAMATIC_MAX_UPLOAD_MB` | `100` | Tamaño máximo de una schematic. |
| `KURAMATIC_MAX_PHOTOS` / `_PHOTO_MB` | `12` / `15` | Fotos por schematic y tamaño de cada una. |
| `KURAMATIC_SITE_NAME` | `Kuramatic` | Nombre en la cabecera y en la pestaña. |
| `KURAMATIC_LANGUAGE` | `auto` | `auto` (el del navegador) o un código de idioma (`en`, `es`…). |
| `KURAMATIC_HOME_TITLE` | `Vault` | Título de la página de inicio (traducido si no se pone). |
| `KURAMATIC_LOCALES_DIR` | `/data/locales` | Idiomas extra o textos corregidos; ver abajo. |
| `KURAMATIC_API_DOCS` | `false` | Muestra la documentación interactiva de la API en `/docs`. Solo para administradores; carga Swagger UI de un CDN. |
| `KURAMATIC_SECRET_KEY` | se genera | Firma las cookies de sesión. Si no se da, se guarda en `/data/secret.key`. |
| `KURAMATIC_SECURE_COOKIES` | `false` | `true` si a la web solo se entra por HTTPS. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Proxys cuyo `X-Forwarded-For` se cree (sirve para limitar los intentos de login). |

Todo comentado en [`.env.example`](.env.example).

### Detrás de un proxy inverso

- Sube el tamaño máximo de las peticiones en el proxy para que quepan las schematics grandes (con nginx: `client_max_body_size 300m;`).
  Una importación sube en una sola petición, así que un vault entero puede necesitar más; o importa desde tu red local, sin el proxy.
- Pon `KURAMATIC_SECURE_COOKIES=true` si solo se sirve por HTTPS.
- Pon en `FORWARDED_ALLOW_IPS` la IP del proxy o su red de Docker (p. ej. `172.18.0.0/16`). Sin ello, todas las
  visitas parecen venir del proxy y unas pocas contraseñas mal puestas bloquearían el login para todos. Usa `*`
  solo si al puerto no llega nada más que el proxy.

## Exportar e importar

*Exportar* e *Importar* están en el inicio (con *Seleccionar* eliges sueltas, aunque cambies de página o de búsqueda; si no, exporta lo que muestre la búsqueda) y *Exportar* también en cada ficha. En
el `.zip`, `posts.json` lista los posts y dice cuáles son sus archivos:

```json
{"version": 1, "posts": [{"name": "Mi granja", "file": "granja.litematic", "photos": ["granja.png"], "tags": ["granja"]}]}
```

Solo hacen falta `name` y `file`, así que también puedes escribir uno a mano para añadir muchas schematics de golpe; el
tamaño, los materiales y la versión mínima se leen de cada archivo. Un post con varios archivos lleva `files` en vez de
`file`, con el principal primero: `"files": [{"file": "mini.litematic", "label": "Mini"}, {"file": "grande.litematic", "label": "Grande"}]`.

- Un post con el mismo nombre y los mismos archivos que otro del vault se salta, no se actualiza.
- Las valoraciones, los comentarios y quién subió cada una se asignan por nombre de usuario: crea antes las cuentas que
  falten. Si no, esos comentarios salen sin nombre, esas valoraciones se quedan fuera y esos posts son de quien importa.
- Las cuentas, las contraseñas, los favoritos y la configuración no se exportan: para una copia completa, ver Copias de seguridad.

## Copias de seguridad

Todo está en `./data`: la base de datos (`kuramatic.db`), los archivos y las fotos. Para el contenedor y copia la
carpeta o, con él en marcha, copia la base con `sqlite3 data/kuramatic.db ".backup kuramatic.db"` y el resto de
la carpeta tal cual.

## Idiomas

Cada idioma es un archivo JSON en [`kuramatic/locales`](kuramatic/locales): `en.json` y `es.json`. Para añadir uno:

1. Copia `en.json` como, por ejemplo, `fr.json`.
2. Traduce los textos y el bloque `_meta`: nombre, meses, separadores de números y formato de fecha.
3. Reconstruye la imagen, o deja el archivo en `/data/locales/` y reinicia.

Lo que falte en un archivo sale en inglés, así que una traducción a medias funciona. Si en `/data/locales/` hay un
archivo con el mismo nombre que uno de serie, solo cambia los textos que lleve. El menú de idiomas los lista todos.

## Archivos que admite

| Formato | Herramientas | Notas |
|---|---|---|
| `.litematic` | Litematica | Todas las versiones y varias regiones. La imagen de vista previa que lleva dentro puede ser la portada. |
| `.schem` | WorldEdit 7+, FastAsyncWorldEdit | Sponge v1, v2 y v3. |
| `.schematic` | MCEdit, Schematica, WorldEdit 6 | IDs numéricos de antes de la 1.13, convertidos con la tabla oficial del Flattening. |
| `.nbt` | Bloques de estructura | Cualquier versión; los nombres de la 1.12 se convierten. |

El formato se detecta por el contenido, no por la extensión. Los `.mcstructure` de Bedrock no se admiten.

## Seguridad

- La documentación interactiva de la API (`/docs`, `/openapi.json`) está apagada por defecto. Solo describe la API, pero no hay por qué
  enseñarle ese mapa a todo el mundo.
- Contraseñas con scrypt.
- Sesiones en cookies firmadas, que se invalidan al cambiar la contraseña.
- Token CSRF en cada formulario y en cada subida.
- Límite de intentos de login por IP y por usuario.
- El tamaño de las subidas se comprueba antes de leerlas.
- Las fotos se recodifican a WebP sin metadatos (GPS incluido).
- Los archivos se guardan con nombres aleatorios.
- Content-Security-Policy estricta: sin scripts en línea ni recursos de terceros.
- El contenedor corre sin root.

## Desarrollo

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
KURAMATIC_DATA_DIR=./data .venv/bin/python -m kuramatic      # http://127.0.0.1:8000
.venv/bin/python -m pytest                                    # 60 tests (un jar de prueba sustituye al de Mojang)
```

Tecnología: Python 3.13, FastAPI, SQLAlchemy 2 + Alembic sobre SQLite, Jinja2, NumPy y Pillow. Sin framework de
front-end: CSS y JavaScript propios, y la vista 3D es un renderizador WebGL2 escrito a mano (`static/js/viewer.js`).

## Actualizar a una versión nueva de Minecraft

Mira [`tools/mcdata/README.md`](tools/mcdata/README.md): son tres comandos sobre el `client.jar` de la release nueva.

---

No está afiliado a Mojang ni a Microsoft. Minecraft es una marca de Mojang Synergies AB.
