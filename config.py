import os

SCOPES = ['https://www.googleapis.com/auth/drive.file']
BASE_DIR = f'/home/julian/Scripts/Python/Minecraft' if os.name != 'nt' else os.path.join(fr'C:\Users\{os.getlogin()}\Documents', 'Scripts', 'Python', 'Minecraft_Sync')

# Carpeta donde Minecraft Bedrock guarda TODOS los mundos (cada subcarpeta es un mundo)
ruta_mundos = '/home/julian/.var/app/io.mrarm.mcpelauncher/data/mcpelauncher/games/com.mojang/minecraftWorlds' if os.name != 'nt' else fr'C:\Users\{os.getlogin()}\AppData\Roaming\Minecraft Bedrock\Users\8553173656490203070\games\com.mojang\minecraftWorlds'

# Carpeta temporal donde se arman los .zip / .mcworld
ruta_temporal = os.path.join(BASE_DIR, 'output')

# ID de la carpeta de Google Drive donde se suben y de donde se bajan los .mcworld
ID_CARPETA_DRIVE = '1VBfr7y9K-8vdXd2e7y8y7l8CZqOw-QCV'

CREDENTIALS_FILE = os.path.join(BASE_DIR, 'credentials.json')
TOKEN_FILE = os.path.join(BASE_DIR, 'token.json')
