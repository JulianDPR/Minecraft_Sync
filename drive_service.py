"""
Sincronización Drive <-> Android de mundos de Minecraft Bedrock (sin root).

No se toca Android/data: los mundos se dejan como .mcworld en la carpeta
puente Download/MinecraftSync y Minecraft los importa al abrirlos.
En Drive se usa un solo archivo por mundo (p. ej. minecraft/worlds/Sirius.mcworld).
"""

import base64
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
import unicodedata
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from google.auth.transport.requests import Request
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
APP_DIR = os.path.dirname(os.path.abspath(__file__))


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


def token_path():
    return os.path.join(data_dir(), "token.json")


def find_client_secrets():
    candidates = [
        os.path.join(APP_DIR, "assets", "credentials.json"),
        os.path.join(APP_DIR, "credentials.json"),
        os.path.join(APP_DIR, "credentials_linux.json"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(
        "No se encontró credentials.json (se buscó en assets/ y en la raíz)."
    )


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
# Autenticación
# ----------------------------------------------------------------------
def _save_credentials(creds):
    with open(token_path(), "w") as f:
        f.write(creds.to_json())


def load_saved_credentials():
    """Devuelve credenciales guardadas (refrescándolas si hace falta) o None."""
    path = token_path()
    if not os.path.exists(path):
        return None
    try:
        creds = Credentials.from_authorized_user_file(path, SCOPES)
    except Exception:
        return None
    if not creds.has_scopes(SCOPES):
        return None  # token viejo con otro alcance: hay que volver a iniciar sesión
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_credentials(creds)
            return creds
        except Exception:
            return None
    return None


def forget_credentials():
    try:
        os.remove(token_path())
    except FileNotFoundError:
        pass


class LoginSession:
    """
    Inicio de sesión OAuth (cliente "App de escritorio") con PKCE.

    Google redirige a http://127.0.0.1:<puerto>/?code=...  El código se puede
    obtener de dos formas (la primera que llegue gana):
      1. wait_for_redirect(): un servidor local dentro de la app recibe la
         redirección. En Android solo responde cuando la app vuelve al frente,
         porque el sistema la pausa mientras el navegador está abierto.
      2. params_from_url(): el usuario pega la dirección 127.0.0.1 que quedó
         en el navegador.
    """

    def __init__(self):
        with open(find_client_secrets(), encoding="utf-8") as f:
            self.client = json.load(f).get("installed") or {}
        if not self.client.get("client_secret"):
            raise RuntimeError(
                "credentials.json no es de tipo 'App de escritorio' (no tiene "
                "client_secret). Los clientes OAuth tipo Android no permiten "
                "este inicio de sesión."
            )

        # (equivalente a google_auth_oauthlib, que no se usa porque necesita
        # wsgiref, que no existe en el Python de Android)
        self.verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(self.verifier.encode()).digest()
        ).rstrip(b"=").decode()
        self.state = secrets.token_urlsafe(16)
        self._captured = {}
        self._cancelled = False
        captured = self._captured

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                qs = parse_qs(urlparse(self.path).query)
                if "code" in qs or "error" in qs:
                    captured.update({k: v[0] for k, v in qs.items()})
                    body = "Listo. Ya puedes volver a Minecraft Sync."
                else:
                    body = ""
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(f"<h2>{body}</h2>".encode())

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.timeout = 1
        self.redirect_uri = f"http://127.0.0.1:{self.server.server_port}/"
        self.auth_url = self.client["auth_uri"] + "?" + urlencode({
            "client_id": self.client["client_id"],
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "state": self.state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })

    def wait_for_redirect(self, timeout=900):
        """Bloquea hasta recibir la redirección, cancelar o agotar el tiempo."""
        deadline = time.time() + timeout
        try:
            while not self._captured and not self._cancelled and time.time() < deadline:
                self.server.handle_request()
        finally:
            self.server.server_close()
        return dict(self._captured) or None

    def cancel(self):
        self._cancelled = True

    @staticmethod
    def params_from_url(url):
        url = (url or "").strip()
        qs = parse_qs(urlparse(url).query)
        if "code" not in qs and "error" not in qs:
            raise ValueError(
                "Esa dirección no tiene el código de Google. Debe empezar con "
                "http://127.0.0.1 y contener 'code='."
            )
        return {k: v[0] for k, v in qs.items()}

    def code_from_params(self, params):
        if "error" in params:
            raise RuntimeError(f"Google rechazó el acceso: {params['error']}")
        if params.get("state") != self.state:
            raise ValueError(
                "Esa dirección es de un intento anterior. Pulsa 'Conectar cuenta' "
                "otra vez y usa la nueva."
            )
        return params["code"]

    def finish(self, code):
        resp = requests.post(
            self.client["token_uri"],
            data={
                "code": code,
                "client_id": self.client["client_id"],
                "client_secret": self.client["client_secret"],
                "redirect_uri": self.redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": self.verifier,
            },
            timeout=30,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"No se pudo obtener el token: {resp.text}")
        token = resp.json()
        creds = Credentials(
            token=token["access_token"],
            refresh_token=token.get("refresh_token"),
            token_uri=self.client["token_uri"],
            client_id=self.client["client_id"],
            client_secret=self.client["client_secret"],
            scopes=SCOPES,
        )
        _save_credentials(creds)
        return creds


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


def get_worlds_folder(service, create=False):
    """
    Resuelve minecraft/worlds desde "Mi unidad". Si Drive tiene carpetas
    duplicadas con el mismo nombre, elige la que ya contiene .mcworld
    (y si ninguna, la más antigua) para que PC y teléfono usen siempre la misma.
    """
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


def download_worlds(service, dest_folder, report=print):
    """
    Baja la versión MÁS RECIENTE de cada mundo a la carpeta puente.
    Si hay duplicados en Drive no se descargan dos veces.
    Devuelve (mensaje, rutas).
    """
    folder_id = get_worlds_folder(service)
    path_label = "/".join(DRIVE_FOLDER_PATH)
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


def upload_mcworld_files(service, paths, report=print):
    """
    Sube cada .mcworld REEMPLAZANDO el mundo existente (aunque en Drive se
    llame 'Sirius (1).mcworld' o haya varias copias). Las copias sobrantes
    van a la papelera de Drive (recuperables 30 días).
    """
    folder_id = get_worlds_folder(service, create=True)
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


def upload_latest_world(service, bridge, world_dir, report=print):
    """
    Comprime `world_dir` como <Nombre>.mcworld, lo sube (reemplazando el de
    Drive) y, SOLO si la subida terminó bien, vacía la carpeta puente.
    """
    name = canonical_name(world_name(world_dir) + ".mcworld")
    with tempfile.TemporaryDirectory() as tmp:
        packed = os.path.join(tmp, name)
        report(f"Comprimiendo {name}...")
        pack_world(world_dir, packed)
        msg = upload_mcworld_files(service, [packed], report)
    report("Subida completa. Limpiando Download/MinecraftSync...")
    clear_bridge(bridge)
    return f"{msg} Se vació {bridge}."

