import os
import shutil
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from config import ruta_temporal
from utils import autenticar_google_drive, leer_levelname, nombre_seguro, seleccionar_ubicaciones

if __name__ == '__main__':
    ruta_descargas = os.path.join(ruta_temporal, 'load')
    shutil.rmtree(ruta_descargas, ignore_errors=True)
    os.makedirs(ruta_descargas, exist_ok=True)

    creds = autenticar_google_drive()
    service = build('drive', 'v3', credentials=creds)
    ruta_mundos, ID_CARPETA_DRIVE = seleccionar_ubicaciones(service)
    os.makedirs(ruta_mundos, exist_ok=True)

    # 1. Listar los .mcworld en Drive (el más reciente primero, por si hay duplicados)
    print("Buscando mundos en Google Drive...")
    query = f"'{ID_CARPETA_DRIVE}' in parents and name contains '.mcworld' and trashed = false"
    archivos = service.files().list(
        q=query, orderBy='createdTime desc', fields='files(id, name, createdTime)'
    ).execute().get('files', [])

    if not archivos:
        print("No se encontró ningún .mcworld en Google Drive.")
        exit(1)

    # 2. Indexar los mundos locales por su levelname.txt para saber cuál reemplazar
    mundos_locales = {}
    for carpeta in os.listdir(ruta_mundos):
        ruta_mundo = os.path.join(ruta_mundos, carpeta)
        if os.path.isdir(ruta_mundo):
            levelname = leer_levelname(ruta_mundo)
            if levelname is not None:
                mundos_locales.setdefault(levelname, ruta_mundo)

    procesados = set()
    restaurados = 0
    for archivo in archivos:
        if archivo['name'] in procesados:
            print(f"   Omitiendo duplicado más antiguo: {archivo['name']} ({archivo['createdTime']})")
            continue
        procesados.add(archivo['name'])

        # 3. Descargar el .mcworld y pasarlo a .zip
        nombre_base = os.path.splitext(archivo['name'])[0]
        ruta_zip = os.path.join(ruta_descargas, f'{nombre_seguro(nombre_base)}.zip')
        print(f"-> Descargando {archivo['name']}...")
        with open(ruta_zip, 'wb') as fh:
            downloader = MediaIoBaseDownload(fh, service.files().get_media(fileId=archivo['id']))
            done = False
            while not done:
                _, done = downloader.next_chunk()

        # 4. Descomprimir en la carpeta temporal y leer su levelname.txt
        ruta_extraida = os.path.splitext(ruta_zip)[0]
        shutil.unpack_archive(ruta_zip, ruta_extraida, 'zip')
        levelname = leer_levelname(ruta_extraida)
        if levelname is None:
            print(f"   Error: {archivo['name']} no contiene levelname.txt, se omite.")
            continue

        # 5. Reemplazar el mundo local con el mismo levelname, o crear una carpeta nueva
        destino = mundos_locales.get(levelname)
        if destino:
            print(f"   Reemplazando mundo local '{levelname}' en: {os.path.basename(destino)}")
            shutil.rmtree(destino)
        else:
            base = nombre_seguro(levelname)
            destino, n = os.path.join(ruta_mundos, base), 2
            while os.path.exists(destino):
                destino = os.path.join(ruta_mundos, f'{base} ({n})')
                n += 1
            print(f"   Instalando mundo nuevo '{levelname}' en: {os.path.basename(destino)}")
            mundos_locales[levelname] = destino

        shutil.move(ruta_extraida, destino)
        restaurados += 1

    print(f"¡Proceso finalizado! Se restauraron {restaurados} mundo(s) desde Google Drive.")
