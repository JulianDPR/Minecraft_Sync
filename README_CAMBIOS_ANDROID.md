# Minecraft Sync — cambios de autenticación Android

## Archivos incluidos

- `main.py`: sustituye el flujo de navegador/localhost por el servicio nativo de Google.
- `drive_service.py`: elimina el OAuth de escritorio y crea credenciales desde el token Android.
- `pyproject.toml`: registra la extensión local y sus dependencias Android.
- `extensions/flet-google-drive-auth/`: extensión Flet con puente Dart + plugin Kotlin basado en Google Identity Services `AuthorizationClient`.

## Integración

1. Reemplaza `main.py`, `drive_service.py` y `pyproject.toml` por los incluidos.
2. Copia `extensions/flet-google-drive-auth/` dentro de tu proyecto, al mismo nivel que tu extensión existente `extensions/flet-open-file/`. No reemplaces ni borres `flet-open-file`.
3. Conserva el `assets/credentials.json` que ya tienes. El flujo Android nativo nuevo no lee ese archivo: Google Play Services identifica la app por el `applicationId` y la firma SHA-1 configurados en Google Cloud.
4. Desde la raíz del proyecto ejecuta:

   ```bash
   uv sync
   uv run flet build apk --verbose
   ```

5. Instala el APK y prueba **Conectar cuenta**. La autorización se realiza desde Android, no desde Chrome ni con `127.0.0.1`.

## Consideraciones

- Se conserva el alcance completo `https://www.googleapis.com/auth/drive` para poder leer los mundos que sube la aplicación del PC.
- El token de acceso es temporal y no se guarda en disco. La app vuelve a solicitarlo mediante Google Identity Services antes de cada operación con Drive; si el consentimiento ya está concedido, Google normalmente puede devolverlo sin repetir la pantalla de permisos.
- No se necesita servidor backend ni `client_secret`.
- La compilación Python/TOML se validó y la extensión pudo empaquetarse como wheel. No se pudo compilar el APK en este entorno porque no hay Android SDK/Gradle disponible y el acceso a PyPI falló por DNS. Por tanto, todavía hay que hacer la primera compilación y prueba en el equipo Android del proyecto.
