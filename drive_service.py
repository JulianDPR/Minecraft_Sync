"""
Sincronización Drive <-> Android de mundos de Minecraft Bedrock (sin root).

No se toca Android/data: los mundos se dejan como .mcworld en la carpeta
puente Download/MinecraftSync y Minecraft los importa al abrirlos.
En Drive se usa un solo archivo por mundo (p. ej. minecraft/worlds/Sirius.mcworld).
"""

import io
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
import zipfile


from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build, build_from_document
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

# Acceso completo a Drive: necesario para leer lo que sube tu servicio del PC.
# Con "drive.file" la app solo vería archivos creados por su propio proyecto.
SCOPES = ["https://www.googleapis.com/auth/drive"]
# Ruta en Drive desde "Mi unidad" (no distingue mayúsculas/minúsculas)
DRIVE_FOLDER_NAME = "Minecraft/Worlds"
DRIVE_FOLDER_PATH = [p for p in DRIVE_FOLDER_NAME.split("/") if p]
MCWORLD_MIME = "application/octet-stream"
# Reintentos ante cortes de red (p. ej. Errno 103 "connection abort" en Android)
RETRIES = 6
CHUNK_SIZE = 4 * 1024 * 1024


# ----------------------------------------------------------------------
# Entorno y rutas
# ----------------------------------------------------------------------
def is_android():
    return (
        os.getenv("FLET_PLATFORM") == "android"
        or hasattr(sys, "getandroidapilevel")
        or "ANDROID_ARGUMENT" in os.environ
    )


def data_dir():
    """Carpeta privada y persistente de la app (sobrevive a reinicios)."""
    path = os.getenv("FLET_APP_STORAGE_DATA") or os.path.join(
        os.path.expanduser("~"), ".config", "minecraft-sync"
    )
    os.makedirs(path, exist_ok=True)
    return path


def android_bridge_dir():
    """
    Carpeta puente en Android: Download/MinecraftSync.
    Desde Android 11 cualquier app puede crear archivos en Download sin permisos,
    y el usuario la ve con la app "Archivos". Si falla, se usa la carpeta privada.
    """
    root = os.getenv("EXTERNAL_STORAGE", "/storage/emulated/0")
    path = os.path.join(root, "Download", "MinecraftSync")
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".probe")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        return path
    except OSError:
        path = os.path.join(data_dir(), "bridge")
        os.makedirs(path, exist_ok=True)
        return path


# ----------------------------------------------------------------------
# Autenticación Android
# ----------------------------------------------------------------------
def credentials_from_access_token(access_token):
    """Crea credenciales de Google desde Google Identity Services Android."""
    if not access_token or not isinstance(access_token, str):
        raise ValueError("Google no devolvió un token de acceso válido.")
    # No persistimos este token: es temporal y Google Identity Services puede
    # emitir otro cuando la app vuelva a solicitar autorización.
    return Credentials(token=access_token, scopes=SCOPES)


def _drive_discovery_doc():
    """
    googleapiclient abre drive.v3.json con open(), lo que falla en Android
    porque las librerías van dentro de sitepackages.zip. pkgutil.get_data
    lee el archivo aunque esté dentro de un zip.
    """
    import pkgutil
    try:
        data = pkgutil.get_data(
            "googleapiclient.discovery_cache", "documents/drive.v3.json"
        )
        return data.decode("utf-8") if data else None
    except OSError:
        return None


def build_service(creds):
    doc = _drive_discovery_doc()
    if doc:
        return build_from_document(doc, credentials=creds)
    # Último recurso: descargar la definición de la API desde Google
    return build("drive", "v3", credentials=creds, cache_discovery=False,
                 static_discovery=False)


# ----------------------------------------------------------------------
# Nombres: "Sirius.mcworld", "sirius.mcworld ", "Sirius (1).mcworld"
# se consideran el MISMO mundo.
# ----------------------------------------------------------------------
_COPY_SUFFIX = re.compile(r"\s*\(\d+\)$")


def world_key(filename):
    stem = os.path.splitext(filename)[0]
    stem = unicodedata.normalize("NFC", stem).strip()
    stem = _COPY_SUFFIX.sub("", stem).strip()
    return stem.casefold()


def canonical_name(filename):
    stem = unicodedata.normalize("NFC", os.path.splitext(filename)[0]).strip()
    stem = _COPY_SUFFIX.sub("", stem).strip()
    stem = re.sub(r'[\\/:*?"<>|]+', "_", stem) or "mundo"
    return stem + ".mcworld"


# ----------------------------------------------------------------------
# Google Drive
# ----------------------------------------------------------------------
FOLDER_MIME = "application/vnd.google-apps.folder"


def _q(value):
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _list(service, query, fields="id, name, mimeType, modifiedTime, createdTime"):
    files, page_token = [], None
    while True:
        resp = service.files().list(
            q=query,
            pageSize=1000,
            pageToken=page_token,
            orderBy="createdTime",
            fields=f"nextPageToken, files({fields})",
        ).execute(num_retries=RETRIES)
        files.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            return files


def _subfolders(service, parent_id, name):
    """Subcarpetas llamadas `name`, sin importar mayúsculas ni espacios."""
    target = unicodedata.normalize("NFC", name).strip().casefold()
    return [
        f for f in _list(
            service,
            f"'{parent_id}' in parents and mimeType='{FOLDER_MIME}' and trashed=false",
        )
        if unicodedata.normalize("NFC", f["name"]).strip().casefold() == target
    ]


def _mcworlds_in(service, folder_id):
    return [
        f for f in _list(
            service,
            f"'{folder_id}' in parents and trashed=false and mimeType!='{FOLDER_MIME}'",
        )
        if f["name"].lower().rstrip().endswith(".mcworld")
    ]


def list_drive_folders(service, parent_id="root"):
    """Lista las subcarpetas directas de una carpeta de Google Drive."""
    return sorted(
        _list(
            service,
            f"'{parent_id}' in parents and mimeType='{FOLDER_MIME}' and trashed=false",
            fields="id, name, mimeType",
        ),
        key=lambda item: item["name"].casefold(),
    )


def get_worlds_folder(service, create=False, folder_id=None):
    """
    Devuelve la carpeta elegida por el usuario o, si no se indicó, resuelve
    minecraft/worlds desde "Mi unidad".
    Si Drive tiene carpetas
    duplicadas con el mismo nombre, elige la que ya contiene .mcworld
    (y si ninguna, la más antigua) para que PC y teléfono usen siempre la misma.
    """
    if folder_id:
        return folder_id

    candidates = ["root"]
    for name in DRIVE_FOLDER_PATH:
        found = []
        for parent in candidates:
            found.extend(f["id"] for f in _subfolders(service, parent, name))
        if not found:
            if not create:
                return None
            parent = candidates[0]
            for rest in DRIVE_FOLDER_PATH[DRIVE_FOLDER_PATH.index(name):]:
                parent = service.files().create(
                    body={"name": rest, "mimeType": FOLDER_MIME, "parents": [parent]},
                    fields="id",
                ).execute(num_retries=RETRIES)["id"]
            return parent
        candidates = found

    for folder_id in candidates:
        if _mcworlds_in(service, folder_id):
            return folder_id
    return candidates[0]


def _group_by_world(files):
    """{clave: [archivos]} con el más reciente primero."""
    groups = {}
    for f in files:
        groups.setdefault(world_key(f["name"]), []).append(f)
    for items in groups.values():
        items.sort(key=lambda f: f.get("modifiedTime", ""), reverse=True)
    return groups


def _trash(service, files):
    for f in files:
        service.files().update(fileId=f["id"], body={"trashed": True}).execute(num_retries=RETRIES)


def _download_to(service, file_id, dest_path):
    request = service.files().get_media(fileId=file_id)
    with io.FileIO(dest_path, "wb") as out:
        downloader = MediaIoBaseDownload(out, request, chunksize=CHUNK_SIZE)
        done = False
        while not done:
            _, done = downloader.next_chunk(num_retries=RETRIES)


def _writable_path(folder, filename):
    """
    En Download/ no se puede sobrescribir un archivo creado por una instalación
    anterior de la app; en ese caso se usa 'nombre (2).mcworld', etc.
    """
    stem, ext = os.path.splitext(filename)
    candidate, n = os.path.join(folder, filename), 1
    while True:
        try:
            with open(candidate, "ab"):
                pass
            return candidate
        except PermissionError:
            n += 1
            candidate = os.path.join(folder, f"{stem} ({n}){ext}")


def download_worlds(service, dest_folder, report=print, drive_folder_id=None):
    """
    Baja la versión MÁS RECIENTE de cada mundo a la carpeta puente.
    Si hay duplicados en Drive no se descargan dos veces.
    Devuelve (mensaje, rutas).
    """
    folder_id = get_worlds_folder(service, folder_id=drive_folder_id)
    path_label = "la carpeta seleccionada" if drive_folder_id else "/".join(DRIVE_FOLDER_PATH)
    if not folder_id:
        raise FileNotFoundError(f"No existe la carpeta '{path_label}' en Drive.")

    report("Buscando mundos en Drive...")
    groups = _group_by_world(_mcworlds_in(service, folder_id))
    if not groups:
        raise FileNotFoundError(f"No hay archivos .mcworld en '{path_label}'.")

    os.makedirs(dest_folder, exist_ok=True)
    saved, dupes = [], 0
    for i, items in enumerate(groups.values(), 1):
        newest = items[0]
        dupes += len(items) - 1
        name = canonical_name(newest["name"])
        report(f"[{i}/{len(groups)}] Descargando {name}...")
        path = _writable_path(dest_folder, name)
        _download_to(service, newest["id"], path)
        saved.append(path)

    msg = f"Se descargaron {len(saved)} mundo(s)."
    if dupes:
        msg += f" Había {dupes} copia(s) duplicada(s) en Drive; se usó la más reciente."
    return msg, saved


def _resumable_upload(request, on_progress, max_failures=8):
    """
    Sube por trozos. Si la red se corta (Errno 103, timeouts...), espera y
    continúa desde el último trozo confirmado en vez de empezar de cero.
    """
    response, failures = None, 0
    while response is None:
        try:
            status, response = request.next_chunk(num_retries=RETRIES)
            failures = 0
            if status:
                on_progress(int(status.progress() * 100))
        except (FileNotFoundError, PermissionError):
            raise  # problemas locales: reintentar no sirve
        except (ConnectionError, TimeoutError, OSError):
            failures += 1
            if failures > max_failures:
                raise
            time.sleep(min(2 ** failures, 30))
    on_progress(100)
    return response


def upload_mcworld_files(service, paths, report=print, drive_folder_id=None):
    """
    Sube cada .mcworld REEMPLAZANDO el mundo existente (aunque en Drive se
    llame 'Sirius (1).mcworld' o haya varias copias). Las copias sobrantes
    van a la papelera de Drive (recuperables 30 días).
    """
    folder_id = get_worlds_folder(service, create=not bool(drive_folder_id), folder_id=drive_folder_id)
    groups = _group_by_world(_mcworlds_in(service, folder_id))
    trashed = 0
    for i, path in enumerate(paths, 1):
        name = canonical_name(os.path.basename(path))
        report(f"[{i}/{len(paths)}] Subiendo {name}...")
        media = MediaFileUpload(
            path, mimetype=MCWORLD_MIME, resumable=True, chunksize=CHUNK_SIZE
        )
        existing = groups.pop(world_key(name), [])
        if existing:
            request = service.files().update(
                fileId=existing[0]["id"], body={"name": name}, media_body=media
            )
        else:
            request = service.files().create(
                body={"name": name, "parents": [folder_id]},
                media_body=media, fields="id",
            )
        _resumable_upload(request, lambda pct: report(
            f"[{i}/{len(paths)}] Subiendo {name}... {pct}%"
        ))
        if existing:
            _trash(service, existing[1:])
            trashed += len(existing) - 1
    msg = f"Se subieron {len(paths)} mundo(s)."
    if trashed:
        msg += f" {trashed} duplicado(s) enviados a la papelera de Drive."
    return msg


def list_bridge_files(folder):
    try:
        return sorted(
            os.path.join(folder, f) for f in os.listdir(folder)
            if f.lower().endswith(".mcworld")
        )
    except OSError:
        return []


# ----------------------------------------------------------------------
# Subir la carpeta de mundo más reciente de Download/MinecraftSync
# (copiada ahí con ZArchiver / ES File Explorer desde la carpeta de Minecraft)
# ----------------------------------------------------------------------
def _is_world(path):
    return os.path.isfile(os.path.join(path, "level.dat"))


def find_latest_world(bridge):
    """
    Carpeta de mundo (con level.dat) más reciente dentro de la carpeta puente.
    Busca en Download/MinecraftSync/<mundo> y un nivel más abajo, por si se
    copió la carpeta minecraftWorlds completa.
    """
    candidates = []
    for name in os.listdir(bridge):
        path = os.path.join(bridge, name)
        if not os.path.isdir(path):
            continue
        if _is_world(path):
            candidates.append(path)
        else:
            candidates.extend(
                os.path.join(path, sub) for sub in os.listdir(path)
                if _is_world(os.path.join(path, sub))
            )
    if not candidates:
        return None

    def added_at(path):
        st = os.stat(path)
        return max(st.st_mtime, st.st_ctime)  # ctime = cuándo se copió

    return max(candidates, key=added_at)


def world_name(world_dir):
    """Nombre del mundo según levelname.txt (p. ej. 'Sirius'), o el de la carpeta."""
    try:
        with open(os.path.join(world_dir, "levelname.txt"), encoding="utf-8") as f:
            name = f.read().strip()
            if name:
                return name
    except OSError:
        pass
    return os.path.basename(os.path.normpath(world_dir))


def pack_world(world_dir, out_path):
    """Comprime la carpeta como .mcworld (level.dat en la raíz del zip)."""
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _, files in os.walk(world_dir):
            for filename in files:
                full = os.path.join(root, filename)
                zf.write(full, os.path.relpath(full, world_dir))


def bridge_contents(bridge):
    try:
        return sorted(os.listdir(bridge))
    except OSError:
        return []


def clear_bridge(bridge):
    """Borra TODO lo que hay dentro de la carpeta puente (no la carpeta)."""
    for name in os.listdir(bridge):
        path = os.path.join(bridge, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)


def upload_latest_world(service, bridge, world_dir, report=print, drive_folder_id=None):
    """
    Comprime `world_dir` como <Nombre>.mcworld, lo sube (reemplazando el de
    Drive) y, SOLO si la subida terminó bien, vacía la carpeta puente.
    """
    name = canonical_name(world_name(world_dir) + ".mcworld")
    with tempfile.TemporaryDirectory() as tmp:
        packed = os.path.join(tmp, name)
        report(f"Comprimiendo {name}...")
        pack_world(world_dir, packed)
        msg = upload_mcworld_files(service, [packed], report, drive_folder_id)
    report("Subida completa. Limpiando Download/MinecraftSync...")
    clear_bridge(bridge)
    return f"{msg} Se vació {bridge}."

