import asyncio
import os

import flet as ft
import flet_permission_handler as fph
from flet_open_file import OpenFile

import drive_service as ds


def main(page: ft.Page):
    page.title = "Minecraft Sync"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.theme = ft.Theme(color_scheme_seed="#356AE6")
    page.padding = 20
    page.spacing = 12
    page.scroll = ft.ScrollMode.AUTO

    state = {"service": None, "busy": False, "login": None}
    bridge = ds.android_bridge_dir()

    file_picker = ft.FilePicker()
    url_launcher = ft.UrlLauncher()
    clipboard = ft.Clipboard()
    permissions = fph.PermissionHandler()
    wakelock = ft.Wakelock()
    opener = OpenFile()
    page.services.extend(
        [file_picker, url_launcher, clipboard, permissions, wakelock, opener]
    )

    # ------------------------------------------------------------------
    # Estado / UI
    # ------------------------------------------------------------------
    drive_status = ft.Text("Cuenta no conectada", color=ft.Colors.GREY_600)
    operation_status = ft.Text("Sin sincronizaciones todavía", color=ft.Colors.GREY_600)
    progress = ft.ProgressBar(visible=False, value=None)
    bridge_list = ft.Column(spacing=4)

    def set_status(message, show_progress=None):
        operation_status.value = message
        if show_progress is not None:
            progress.visible = show_progress
        page.update()

    def report_from_thread(message):
        page.loop.call_soon_threadsafe(set_status, message)

    def set_busy(value):
        state["busy"] = value
        for b in (connect_button, logout_button, download_button,
                  upload_latest_button, upload_button):
            b.disabled = value
        page.update()

    def set_connected(service):
        state["service"] = service
        connected = service is not None
        drive_status.value = "Cuenta conectada" if connected else "Cuenta no conectada"
        drive_status.color = ft.Colors.GREEN if connected else ft.Colors.GREY_600
        connect_button.visible = not connected
        logout_button.visible = connected
        page.update()

    async def run_job(start_msg, func, *args):
        if state["busy"]:
            return None
        set_busy(True)
        set_status(start_msg, True)
        # Pantalla encendida: si el teléfono se suspende, Android corta la red
        try:
            await wakelock.enable()
        except Exception:
            pass
        try:
            return await asyncio.to_thread(func, *args)
        except Exception as ex:
            set_status(f"Error: {ex}")
            return None
        finally:
            try:
                await wakelock.disable()
            except Exception:
                pass
            progress.visible = False
            set_busy(False)

    def require_service():
        if state["service"] is None:
            set_status("Primero conecta Google Drive.")
            return False
        return True

    def card(title, icon, controls):
        return ft.Card(
            elevation=1,
            content=ft.Container(
                padding=18,
                content=ft.Column(
                    [
                        ft.Row(
                            [ft.Icon(icon, size=28),
                             ft.Text(title, size=18, weight=ft.FontWeight.BOLD, expand=True)],
                            spacing=12,
                        ),
                        *controls,
                    ],
                    spacing=12,
                ),
            ),
        )

    # ------------------------------------------------------------------
    # Google Drive
    # ------------------------------------------------------------------
    # Panel que se muestra mientras se inicia sesión
    url_field = ft.TextField(
        label="Dirección 127.0.0.1 copiada del navegador",
        dense=True, multiline=False,
    )
    login_panel = ft.Column(
        visible=False,
        spacing=8,
        controls=[
            ft.Text(
                "1. Inicia sesión en Chrome y acepta el permiso de Drive.\n"
                "2. Cuando la página se quede cargando, vuelve a esta app: "
                "normalmente se conecta sola.\n"
                "3. Si no, en Chrome toca la barra de direcciones, copia la "
                "dirección (empieza con http://127.0.0.1) y pulsa 'Pegar'.",
                size=13, color=ft.Colors.GREY_700,
            ),
            url_field,
            ft.Row(
                [
                    ft.Button("Pegar", icon=ft.Icons.CONTENT_PASTE,
                              on_click=lambda e: page.run_task(paste_and_continue)),
                    ft.OutlinedButton("Continuar",
                                      on_click=lambda e: page.run_task(continue_with_url)),
                    ft.TextButton("Cancelar", on_click=lambda e: cancel_login()),
                ],
                wrap=True,
            ),
        ],
    )

    def end_login_ui():
        login_panel.visible = False
        connect_button.disabled = False
        progress.visible = False
        page.update()

    def cancel_login():
        session, state["login"] = state["login"], None
        if session:
            session.cancel()
        end_login_ui()
        set_status("Inicio de sesión cancelado.")

    async def complete_login(session, params):
        """Lo llaman tanto el servidor local como el botón 'Pegar'."""
        if state["login"] is not session:
            return  # ya se completó por la otra vía
        try:
            code = session.code_from_params(params)
        except Exception as ex:
            set_status(f"Error: {ex}")
            return
        state["login"] = None
        session.cancel()
        set_status("Obteniendo acceso a Drive...", True)
        try:
            creds = await asyncio.to_thread(session.finish, code)
            set_connected(await asyncio.to_thread(ds.build_service, creds))
            set_status("Google Drive conectado. Credenciales guardadas en el dispositivo.")
        except Exception as ex:
            set_status(f"Error al conectar: {ex}")
        finally:
            url_field.value = ""
            end_login_ui()

    async def wait_for_redirect(session):
        params = await asyncio.to_thread(session.wait_for_redirect)
        if params:
            await complete_login(session, params)
        elif state["login"] is session:
            state["login"] = None
            end_login_ui()
            set_status("Se agotó el tiempo para iniciar sesión. Inténtalo de nuevo.")

    async def continue_with_url():
        session = state["login"]
        if not session:
            set_status("Primero pulsa 'Conectar cuenta'.")
            return
        try:
            params = ds.LoginSession.params_from_url(url_field.value)
        except ValueError as ex:
            set_status(str(ex))
            return
        await complete_login(session, params)

    async def paste_and_continue():
        url_field.value = (await clipboard.get()) or ""
        page.update()
        await continue_with_url()

    async def connect_drive(e):
        creds = await asyncio.to_thread(ds.load_saved_credentials)
        if creds:
            set_connected(await asyncio.to_thread(ds.build_service, creds))
            set_status("Sesión restaurada.")
            return
        try:
            session = ds.LoginSession()
        except Exception as ex:
            set_status(f"Error: {ex}")
            return
        if state["login"]:
            state["login"].cancel()
        state["login"] = session
        connect_button.disabled = True
        login_panel.visible = True
        set_status("Esperando el inicio de sesión en el navegador...", True)
        page.run_task(wait_for_redirect, session)
        # Chrome normal (no pestaña interna) para poder copiar la dirección
        await url_launcher.launch_url(
            session.auth_url, mode=ft.LaunchMode.EXTERNAL_APPLICATION
        )

    async def logout(e):
        ds.forget_credentials()
        set_connected(None)
        set_status("Sesión cerrada y credenciales borradas.")

    async def try_auto_login():
        creds = await asyncio.to_thread(ds.load_saved_credentials)
        if creds:
            set_connected(await asyncio.to_thread(ds.build_service, creds))
            set_status("Sesión restaurada.")

    # ------------------------------------------------------------------
    # Permiso "Acceso a todos los archivos"
    # Hace falta para leer y borrar en Download/MinecraftSync los archivos que
    # copiaste con ZArchiver / ES File Explorer (son "de otra app").
    # ------------------------------------------------------------------
    MANAGE = fph.Permission.MANAGE_EXTERNAL_STORAGE

    async def has_files_access():
        if not ds.is_android():
            return True
        try:
            return await permissions.get_status(MANAGE) == fph.PermissionStatus.GRANTED
        except Exception:
            return False

    async def ensure_files_access():
        if await has_files_access():
            return True
        set_status("Activa 'Permitir acceso para administrar todos los archivos' "
                   "y vuelve a la app.")
        try:
            status = await permissions.request(MANAGE)
        except Exception as ex:
            set_status(f"No se pudo pedir el permiso: {ex}")
            return False
        granted = status == fph.PermissionStatus.GRANTED
        files_access_button.visible = not granted
        set_status("Permiso concedido." if granted else
                   "Sin ese permiso la app no puede leer las carpetas que copies.")
        await refresh_bridge()
        return granted

    async def request_files_access(e):
        await ensure_files_access()

    # ------------------------------------------------------------------
    # Carpeta puente
    # ------------------------------------------------------------------
    async def open_in_minecraft(path, mime_type="application/octet-stream"):
        """'Abrir con' de Android (ACTION_VIEW), igual que ZArchiver."""
        try:
            r = await opener.open(path, mime_type)
            if r.type == "noAppToOpen" and mime_type != "*/*":
                r = await opener.open(path, "*/*")
        except Exception as ex:
            set_status(f"No se pudo abrir: {ex}")
            return
        if not r.ok:
            set_status(f"No se pudo abrir ({r.type}): {r.message}")

    async def refresh_bridge():
        names = await asyncio.to_thread(ds.bridge_contents, bridge)
        rows = []
        for name in names:
            path = os.path.join(bridge, name)
            is_dir = os.path.isdir(path)
            controls = [
                ft.Icon(ft.Icons.FOLDER if is_dir else ft.Icons.INSERT_DRIVE_FILE,
                        size=18, color=ft.Colors.GREY_700),
                ft.Text(name, expand=True),
            ]
            if not is_dir and name.lower().endswith(".mcworld"):
                controls += [
                    ft.TextButton(
                        "Abrir en Minecraft", icon=ft.Icons.OPEN_IN_NEW,
                        on_click=lambda e, p=path: page.run_task(open_in_minecraft, p),
                    ),
                    ft.PopupMenuButton(items=[
                        ft.PopupMenuItem(
                            content="Abrir como archivo genérico (*/*)",
                            on_click=lambda e, p=path: page.run_task(
                                open_in_minecraft, p, "*/*"),
                        ),
                        ft.PopupMenuItem(
                            content="Abrir como zip",
                            on_click=lambda e, p=path: page.run_task(
                                open_in_minecraft, p, "application/zip"),
                        ),
                    ]),
                ]
            rows.append(ft.Row(controls))
        bridge_list.controls = rows or [ft.Text("Vacía", color=ft.Colors.GREY_600)]
        files_access_button.visible = not await has_files_access()
        page.update()

    # ------------------------------------------------------------------
    # Bajar
    # ------------------------------------------------------------------
    async def download(e):
        if not require_service():
            return
        result = await run_job(
            "Descargando...", ds.download_worlds,
            state["service"], bridge, report_from_thread,
        )
        if result:
            set_status(result[0] + " Pulsa 'Abrir en Minecraft'.")
            await refresh_bridge()

    # ------------------------------------------------------------------
    # Subir la carpeta más reciente de Download/MinecraftSync
    # ------------------------------------------------------------------
    async def upload_latest(e):
        if not require_service() or state["busy"]:
            return
        if not await ensure_files_access():
            return
        try:
            world = await asyncio.to_thread(ds.find_latest_world, bridge)
        except OSError as ex:
            set_status(f"No se pudo leer {bridge}: {ex}")
            return
        if not world:
            set_status(
                f"No hay ninguna carpeta de mundo (con level.dat) en {bridge}. "
                "Cópiala ahí con ZArchiver desde la carpeta de Minecraft."
            )
            return

        items = ds.bridge_contents(bridge)
        name = ds.canonical_name(ds.world_name(world) + ".mcworld")
        listed = "\n".join(f"• {n}" for n in items[:10])
        if len(items) > 10:
            listed += f"\n• ... y {len(items) - 10} más"

        async def confirm(ev):
            page.pop_dialog()
            msg = await run_job(
                "Preparando...", ds.upload_latest_world,
                state["service"], bridge, world, report_from_thread,
            )
            if msg:
                set_status(msg)
            await refresh_bridge()

        page.show_dialog(ft.AlertDialog(
            modal=True,
            title=ft.Text("¿Subir y limpiar?"),
            content=ft.Text(
                f"Se subirá la carpeta '{os.path.relpath(world, bridge)}' "
                f"como {name}, reemplazando la de Drive.\n\n"
                f"Si la subida sale bien, se borrará TODO lo que hay en "
                f"Download/MinecraftSync:\n{listed}"
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda ev: page.pop_dialog()),
                ft.Button("Subir y borrar", on_click=confirm),
            ],
        ))

    # ------------------------------------------------------------------
    # Subir un .mcworld elegido a mano (opcional)
    # ------------------------------------------------------------------
    async def upload_exported(e):
        if not require_service():
            return
        files = await file_picker.pick_files(
            dialog_title="Elige los .mcworld",
            file_type=ft.FilePickerFileType.ANY,
            allow_multiple=True,
        )
        paths = [f.path for f in files if f.path and f.name.lower().endswith(".mcworld")]
        if not paths:
            set_status("No se eligió ningún archivo .mcworld.")
            return
        msg = await run_job(
            "Subiendo...", ds.upload_mcworld_files,
            state["service"], paths, report_from_thread,
        )
        if msg:
            set_status(msg)

    # ------------------------------------------------------------------
    # Controles
    # ------------------------------------------------------------------
    connect_button = ft.Button("Conectar cuenta", icon=ft.Icons.LOGIN, on_click=connect_drive)
    logout_button = ft.OutlinedButton(
        "Cerrar sesión", icon=ft.Icons.LOGOUT, on_click=logout, visible=False
    )
    download_button = ft.Button(
        "Bajar mundos de Drive", icon=ft.Icons.DOWNLOAD, on_click=download,
        style=ft.ButtonStyle(bgcolor=ft.Colors.GREEN_700, color=ft.Colors.WHITE),
    )
    upload_latest_button = ft.Button(
        "Subir último mundo de MinecraftSync", icon=ft.Icons.UPLOAD,
        on_click=upload_latest,
        style=ft.ButtonStyle(bgcolor=ft.Colors.BLUE_700, color=ft.Colors.WHITE),
    )
    upload_button = ft.TextButton(
        "Subir un .mcworld elegido a mano", icon=ft.Icons.UPLOAD_FILE,
        on_click=upload_exported,
    )
    files_access_button = ft.OutlinedButton(
        "Dar acceso a archivos", icon=ft.Icons.FOLDER_SHARED,
        on_click=request_files_access, visible=False,
    )

    page.add(
        ft.Text("Minecraft Sync", size=28, weight=ft.FontWeight.BOLD),
        ft.Text("Mundos de Drive a Minecraft, sin root", color=ft.Colors.GREY_600),
        card("Google Drive", ft.Icons.CLOUD_OUTLINED,
             [drive_status, connect_button, login_panel, logout_button]),
        card(
            "Mundos", ft.Icons.PUBLIC,
            [
                ft.Text(
                    "Bajar: deja Sirius.mcworld en Download/MinecraftSync. "
                    "Pulsa 'Abrir en Minecraft' (o ábrelo con ZArchiver).\n"
                    "Subir: copia la carpeta del mundo a Download/MinecraftSync "
                    "con ZArchiver y pulsa 'Subir último mundo'. La app la "
                    "comprime, la sube y vacía Download/MinecraftSync.",
                    size=13, color=ft.Colors.GREY_700,
                ),
                files_access_button,
                download_button,
                upload_latest_button,
                upload_button,
                ft.Text("Carpeta puente", weight=ft.FontWeight.BOLD),
                bridge_list,
            ],
        ),
        ft.Card(
            content=ft.Container(
                padding=18,
                content=ft.Column(
                    [ft.Text("Última operación", size=16, weight=ft.FontWeight.BOLD),
                     operation_status, progress],
                    spacing=10,
                ),
            )
        ),
    )

    page.run_task(refresh_bridge)
    page.run_task(try_auto_login)


if __name__ == "__main__":
    ft.run(main)
