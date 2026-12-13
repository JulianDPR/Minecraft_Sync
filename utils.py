import os
import re
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from config import CREDENTIALS_FILE, TOKEN_FILE, SCOPES

def autenticar_google_drive():
    creds = None
    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                raise FileNotFoundError(f"No se encontró el archivo de credenciales en la ruta: {CREDENTIALS_FILE}")
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, 'w') as token:
            token.write(creds.to_json())

    return creds


def leer_levelname(ruta_mundo):
    """Devuelve el texto de levelname.txt de un mundo, o None si no existe o está vacío."""
    ruta_levelname = os.path.join(ruta_mundo, 'levelname.txt')
    if not os.path.isfile(ruta_levelname):
        return None
    with open(ruta_levelname, 'r', encoding='utf-8', errors='replace') as f:
        nombre = f.read().strip()
    return nombre or None


def nombre_seguro(nombre):
    """Convierte un levelname en un nombre de archivo válido (sin códigos de color § ni caracteres prohibidos)."""
    nombre = re.sub(r'§.', '', nombre)
    nombre = re.sub(r'[\\/:*?"<>|\'\x00-\x1f]', '_', nombre).strip(' .')
    return nombre or 'mundo_sin_nombre'


def nombre_unico(nombre, usados):
    """Agrega ' (2)', ' (3)'... si el nombre ya fue usado (comparación sin mayúsculas)."""
    candidato, n = nombre, 2
    while candidato.lower() in usados:
        candidato = f'{nombre} ({n})'
        n += 1
    usados.add(candidato.lower())
    return candidato
