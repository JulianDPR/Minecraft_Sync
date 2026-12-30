import json
import os

SCOPES = ["https://www.googleapis.com/auth/drive"]
BASE_DIR = ("/home/julian/Scripts/Python/Minecraft" if os.name != "nt" else
            os.path.join(os.path.expanduser("~"), "Documents", "Scripts", "Python", "Minecraft_Sync"))
ruta_temporal = os.path.join(BASE_DIR, "output")
CREDENTIALS_FILE = os.path.join(BASE_DIR, "credentials.json")
TOKEN_FILE = os.path.join(BASE_DIR, "token.json")
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")
RUTA_MUNDOS_DEFAULT = ("/home/julian/.var/app/io.mrarm.mcpelauncher/data/mcpelauncher/games/com.mojang/minecraftWorlds"
    if os.name != "nt" else os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "Minecraft Bedrock",
    "Users"))
ID_CARPETA_DRIVE_DEFAULT = "1VBfr7y9K-8vdXd2e7y8y7l8CZqOw-QCV"

def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return {"ruta_mundos": data.get("ruta_mundos") or RUTA_MUNDOS_DEFAULT,
                "drive_folder_id": data.get("drive_folder_id") or ID_CARPETA_DRIVE_DEFAULT,
                "drive_folder_name": data.get("drive_folder_name") or "Minecraft"}
    except (OSError, ValueError):
        return {"ruta_mundos": RUTA_MUNDOS_DEFAULT,
                "drive_folder_id": ID_CARPETA_DRIVE_DEFAULT, "drive_folder_name": "Minecraft"}

def save_settings(settings):
    os.makedirs(BASE_DIR, exist_ok=True)
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2)
