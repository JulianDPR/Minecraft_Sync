import os
import shutil
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from config import ruta_temporal
from utils import autenticar_google_drive, leer_levelname, nombre_seguro, nombre_unico, seleccionar_ubicaciones

if __name__ == '__main__':
    # 1. Seleccionar las ubicaciones antes de utilizarlas.
    creds = autenticar_google_drive()
    service = build('drive', 'v3', credentials=creds)
    ruta_mundos, ID_CARPETA_DRIVE = seleccionar_ubicaciones(service)

    if not os.path.isdir(ruta_mundos):
        print(f"Error: No existe la carpeta de mundos: {ruta_mundos}")
        exit(1)

    # 2. Empaquetar cada mundo local como <levelname>.mcworld en la carpeta temporal
    ruta_salida = os.path.join(ruta_temporal, 'save')
    shutil.rmtree(ruta_salida, ignore_errors=True)
    os.makedirs(ruta_salida, exist_ok=True)

    paquetes = []
    usados = set()
    for carpeta in sorted(os.listdir(ruta_mundos)):
        ruta_mundo = os.path.join(ruta_mundos, carpeta)
        if not os.path.isdir(ruta_mundo):
            continue
        levelname = leer_levelname(ruta_mundo)
        if levelname is None:
            print(f"   Omitiendo '{carpeta}': no tiene levelname.txt")
            continue

        nombre = nombre_unico(nombre_seguro(levelname), usados)
        print(f"Empaquetando '{levelname}' (carpeta: {carpeta}) -> {nombre}.mcworld")

        # make_archive genera <nombre>.zip con el contenido del mundo en la raíz del zip
        zip_file = shutil.make_archive(os.path.join(ruta_salida, nombre), 'zip', ruta_mundo)
        mcworld_file = os.path.join(ruta_salida, f'{nombre}.mcworld')
        os.replace(zip_file, mcworld_file)
        paquetes.append(mcworld_file)

    if not paquetes:
        print("No se encontró ningún mundo para respaldar.")
        exit(1)

    # 3. Subir los nuevos .mcworld a Google Drive
    query = f"'{ID_CARPETA_DRIVE}' in parents and name contains '.mcworld' and trashed = false"
    archivos_antiguos = service.files().list(q=query, fields='files(id, name)').execute().get('files', [])

    for mcworld_file in paquetes:
        nombre_archivo = os.path.basename(mcworld_file)
        print(f"Subiendo '{nombre_archivo}' a Google Drive...")
        media = MediaFileUpload(mcworld_file, mimetype='application/octet-stream', resumable=True)
        service.files().create(
            body={'name': nombre_archivo, 'parents': [ID_CARPETA_DRIVE]},
            media_body=media,
            fields='id'
        ).execute()

    # 4. Eliminar los respaldos anteriores (solo después de subir todo, para no perder datos si algo falla)
    for archivo in archivos_antiguos:
        print(f"   -> Eliminando respaldo viejo de Drive: {archivo['name']} ({archivo['id']})")
        try:
            service.files().delete(fileId=archivo['id']).execute()
        except Exception as e:
            print(f"   No se pudo eliminar {archivo['name']}: {e}")

    print(f"¡Proceso finalizado! Se subieron {len(paquetes)} mundo(s) a Google Drive.")
