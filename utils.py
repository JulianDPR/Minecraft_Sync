import os
import re
import tkinter as tk
from tkinter import filedialog, ttk

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from config import CREDENTIALS_FILE, TOKEN_FILE, SCOPES, load_settings, save_settings, ID_CARPETA_DRIVE_DEFAULT

def autenticar_google_drive():
    creds = None
    if os.path.exists(TOKEN_FILE):
        try:
            creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        except Exception:
            creds = None
    if creds and not creds.has_scopes(SCOPES):
        creds = None  # El alcance anterior era drive.file; hay que autorizar Drive completo.
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
        if not creds or not creds.valid:
            if not os.path.exists(CREDENTIALS_FILE):
                raise FileNotFoundError(f"No se encontró credentials.json: {CREDENTIALS_FILE}")
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        with open(TOKEN_FILE, "w", encoding="utf-8") as token:
            token.write(creds.to_json())
    return creds

def seleccionar_carpeta_juego(initial=None):
    root = tk.Tk()
    root.withdraw()
    try:
        selected = filedialog.askdirectory(title="Selecciona la carpeta minecraftWorlds",
            initialdir=initial if initial and os.path.isdir(initial) else os.path.expanduser("~"),
            mustexist=True)
    finally:
        root.destroy()
    if not selected:
        raise RuntimeError("No se seleccionó la carpeta local de mundos.")
    return selected

def seleccionar_carpeta_drive(service, initial_id=None):
    """Ventana para navegar por Mi unidad y elegir una carpeta de Google Drive."""
    root = tk.Tk()
    root.title("Seleccionar carpeta de Google Drive")
    root.geometry("560x440")
    root.minsize(420, 320)
    current = {"id": initial_id or "root", "name": "Mi unidad"}
    path_label = tk.StringVar()
    status = tk.StringVar()
    listing = tk.Listbox(root, height=15, activestyle="dotbox")
    ttk.Label(root, textvariable=path_label, font=("TkDefaultFont", 10, "bold")).pack(anchor="w", padx=12, pady=10)
    listing.pack(fill="both", expand=True, padx=12, pady=6)
    ttk.Label(root, textvariable=status).pack(anchor="w", padx=12, pady=4)
    entries, result = [], {"id": None, "name": None}

    def list_folder(folder_id, folder_name):
        current.update(id=folder_id, name=folder_name)
        path_label.set(folder_name)
        listing.delete(0, tk.END)
        entries.clear()
        status.set("Cargando...")
        root.update_idletasks()
        q = f"'{folder_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
        response = service.files().list(q=q, pageSize=1000, orderBy="name",
            fields="files(id,name)").execute()
        entries.extend(sorted(response.get("files", []), key=lambda x: x["name"].casefold()))
        for item in entries:
            listing.insert(tk.END, "[Carpeta] " + item["name"])
        status.set(f"{len(entries)} carpeta(s). Doble clic para entrar.")

    def enter(event=None):
        sel = listing.curselection()
        if sel:
            item = entries[sel[0]]
            list_folder(item["id"], item["name"])

    def back():
        if current["id"] == "root":
            return
        meta = service.files().get(fileId=current["id"], fields="parents").execute()
        parents = meta.get("parents", [])
        if parents:
            parent = service.files().get(fileId=parents[0], fields="id,name").execute()
            list_folder(parent["id"], parent["name"])
        else:
            list_folder("root", "Mi unidad")

    def choose():
        result.update(id=current["id"], name=current["name"])
        root.destroy()

    listing.bind("<Double-Button-1>", enter)
    buttons = ttk.Frame(root)
    buttons.pack(fill="x", padx=12, pady=12)
    ttk.Button(buttons, text="Atrás", command=back).pack(side="left")
    ttk.Button(buttons, text="Seleccionar esta carpeta", command=choose).pack(side="right")
    try:
        try:
            meta = service.files().get(fileId=current["id"], fields="id,name").execute()
            current["name"] = meta["name"]
        except Exception:
            current.update(id="root", name="Mi unidad")
        list_folder(current["id"], current["name"])
        root.mainloop()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
    if not result["id"]:
        raise RuntimeError("No se seleccionó una carpeta de Google Drive.")
    return result["id"], result["name"]

def seleccionar_ubicaciones(service):
    settings = load_settings()
    ruta = seleccionar_carpeta_juego(settings.get("ruta_mundos"))
    drive_id, drive_name = seleccionar_carpeta_drive(service, settings.get("drive_folder_id") or ID_CARPETA_DRIVE_DEFAULT)
    settings.update(ruta_mundos=ruta, drive_folder_id=drive_id, drive_folder_name=drive_name)
    save_settings(settings)
    print(f"Carpeta local: {ruta}")
    print(f"Carpeta de Drive: {drive_name}")
    return ruta, drive_id

def leer_levelname(ruta_mundo):
    ruta_levelname = os.path.join(ruta_mundo, "levelname.txt")
    if not os.path.isfile(ruta_levelname):
        return None
    with open(ruta_levelname, "r", encoding="utf-8", errors="replace") as f:
        nombre = f.read().strip()
    return nombre or None

def nombre_seguro(nombre):
    nombre = re.sub(r"§.", "", nombre)
    nombre = re.sub(r"""[\\/:*?"<>|\x00-\x1f]""", "_", nombre).strip(" .")
    return nombre or "mundo_sin_nombre"

def nombre_unico(nombre, usados):
    candidato, n = nombre, 2
    while candidato.casefold() in usados:
        candidato = f"{nombre} ({n})"
        n += 1
    usados.add(candidato.casefold())
    return candidato
