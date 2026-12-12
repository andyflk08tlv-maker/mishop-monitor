# -*- coding: utf-8 -*-
"""
Mishop Monitor — app de bandeja del sistema para Windows.

Llega como instalador estándar (Inno Setup, ver instalador.iss) descargado
desde el CRM ya vinculado a la persona: el CRM le pega al final del instalador
un bloque MISHOPCFG1{...}MISHOPEND1 con su token. Al terminar de instalar, el
instalador abre la app con `--instalador "<ruta>"`; la app lee el bloque de
ese archivo, guarda %APPDATA%\\MishopMonitor\\config.json y muestra "Listo".
Desde ahí vive como iconito en la bandeja con tres estados:
Activo (verde) / En pausa (ámbar) / Turno terminado (gris).
(Se conserva el modo antiguo: si el .exe se abre desde fuera de su carpeta de
instalación y trae el bloque pegado, se instala solo en %LOCALAPPDATA%.)

v1.9.7 (12-dic-2026): programas, extensiones y lo prohibido. Andy: «se puede
hacer que el monitor traquee los programas y extensiones que utiliza la pc?»,
«tambien podemos cerrar programas?». Durante el turno (solo Activo), cada 5
min se manda al CRM qué programas tiene abiertos la persona (sin los de
Windows) y, al empezar y cada 6 h, las extensiones de Chrome, Edge y Brave.
El CRM devuelve la lista de prohibidas de la empresa: si una está abierta, se
le pide cerrarse, a los 5 s se fuerza, y la persona ve «Tu empresa no permite
…». Windows y el propio monitor nunca se cierran. Las extensiones no se
pueden cerrar: solo se reportan. Y el menú de pausas queda en Refrigerio y
Reunión, como el CRM. Ver «programas».

v1.9.6 (12-dic-2026): la medida de 1.9.5.2 pasa a todas las PC. Andy eligió
probarla en todos por un par de horas (si mide mal, se vuelve a 1.9.5.1).

v1.9.5 (9-dic-2026): mover el mouse ya no cuenta como trabajo. Andy: «¿y si
el asesor mueve el mouse para no darnos cuenta de la inactividad?». Windows
(GetLastInputInfo) cuenta igual mover el mouse que escribir, así que moverlo
cada tanto, o un programa o aparatito que lo mueve, dejaba a la persona
«activa». Ahora el tiempo sin trabajar se cuenta desde el último toque que es
trabajo: una tecla, o un clic o la rueda si cambió algo en la pantalla justo
donde se hizo. Las teclas que mandan los programas para «mantener activa» la
PC (F15, bloqueos, modificadores solos) no cuentan. El
cierre automático del turno sigue con cualquier toque. Ver «actividad real».

v1.9.4 (9-nov-2026): el aviso «estoy vivo» va aparte. Hasta 1.9.3 todo iba
en una sola fila (candado, límites, órdenes, estado, muestras, captura) y con
WiFi débil cada paso esperaba hasta 20 s + 20 s: una vuelta llegaba a ~4 min
y el CRM bloqueaba con «Tu monitor no responde» a gente trabajando (Arianna y
Luz, Ireca, 9-nov). Ahora hay cuatro hilos que no se esperan entre sí:
  - latido: estado + candado + límites + órdenes cada 25 s, con esperas cortas;
  - muestreo: una muestra cada 15 s y la captura cuando toca (solo local);
  - subidas: muestras y capturas, con reintento (nada se bota);
  - avisos: pausas y fines de turno en orden, con reintento.
El iconito cambia al instante y avisa detrás. config.json se guarda de a uno
y de forma atómica. El registro se recorta solo. La actualización se revisa
cada 30 min y el CRM puede ordenar «actualizar»; al reabrirse vuelve al
estado en que estaba (también en pausa).
"""
import os, io, sys, json, time, uuid, base64, socket, shutil, tempfile, threading, ctypes, subprocess, collections
from ctypes import wintypes
from datetime import datetime, timezone
from urllib import request as urlrequest
from urllib.error import HTTPError

APP_NAME = "Mishop Monitor"
EXE_NAME = "Mishop Monitor.exe"
VERSION = "1.9.7"

CONFIG_BASE = {
    "supabase_url": "https://dxokmvqqjfbxgqlhcire.supabase.co",
    "anon_key": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImR4b2ttdnFxamZieGdxbGhjaXJlIiwicm9sZSI6ImFub24iLCJpYXQiOjE3Nzk2NjA0NjUsImV4cCI6MjA5NTIzNjQ2NX0.CPgX8-gk6lErosTie8V8rS2Uxf0lSOVf_GJRyvz4BZM",
    "device_token": "",
    # El CRM recibe las capturas y las guarda en Storage (no dentro de la base).
    "crm_url": "https://mishopapp.com",
    "sample_interval_seconds": 15, "flush_interval_seconds": 60,
    "idle_threshold_seconds": 300, "screenshot_interval_minutes": 5,
    "auto_end_idle_minutes": 60,  # cierra el turno solo si no hay actividad por este tiempo
    "limits_check_seconds": 180,  # cada cuánto relee los límites que el dueño configuró en el CRM
    "resume_window_minutes": 30,  # si reinició estando Activo hace poco, reanuda sin preguntar
    # Auto-actualización: la app se mantiene al día sola (el trabajador no hace nada).
    "version_url": "https://github.com/andyflk08tlv-maker/mishop-monitor/releases/download/latest/version.json",
    "setup_url": "https://github.com/andyflk08tlv-maker/mishop-monitor/releases/download/latest/MishopMonitorSetup.exe",
    "update_check_minutes": 30,
}

TRAILER_INICIO = b"MISHOPCFG1"
TRAILER_FIN = b"MISHOPEND1"

APPDATA = os.environ.get("APPDATA", os.path.expanduser("~"))
LOCALAPPDATA = os.environ.get("LOCALAPPDATA", APPDATA)
DATA_DIR = os.path.join(APPDATA, "MishopMonitor")
INSTALL_DIR = os.path.join(LOCALAPPDATA, "MishopMonitor")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
LOG_PATH = os.path.join(DATA_DIR, "monitor.log")
INSTALLED_EXE = os.path.join(INSTALL_DIR, EXE_NAME)
INSTALL_DIR_INNO = os.path.join(LOCALAPPDATA, "Programs", APP_NAME)


def corre_desde_instalacion():
    """True si el .exe está en alguna de las carpetas de instalación."""
    aqui = os.path.normcase(os.path.dirname(ruta_exe()))
    return aqui in (os.path.normcase(INSTALL_DIR), os.path.normcase(INSTALL_DIR_INNO))


# ----------------------------------------------------------------- utilidades
LOG_MAX_BYTES = 1_000_000  # v1.9.4: al pasar ~1 MB se guarda como .1 y se empieza otro
_log_lock = threading.Lock()


def log(msg):
    try:
        with _log_lock:
            os.makedirs(DATA_DIR, exist_ok=True)
            try:
                if os.path.getsize(LOG_PATH) > LOG_MAX_BYTES:
                    os.replace(LOG_PATH, LOG_PATH + ".1")
            except OSError:
                pass
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S") + " " + str(msg) + "\n")
    except Exception:
        pass


def ruta_exe():
    return os.path.abspath(sys.executable)


def es_exe_congelado():
    return bool(getattr(sys, "frozen", False))


def leer_trailer(ruta=None):
    """Bloque de configuración que el CRM pega al final del archivo descargado."""
    ruta = ruta or ruta_exe()
    if ruta == ruta_exe() and not es_exe_congelado():
        return None
    try:
        with open(ruta, "rb") as f:
            f.seek(0, os.SEEK_END)
            tam = f.tell()
            f.seek(max(0, tam - 8192))
            cola = f.read()
        fin = cola.rfind(TRAILER_FIN)
        ini = cola.rfind(TRAILER_INICIO, 0, fin if fin >= 0 else None)
        if ini < 0 or fin < 0 or fin <= ini:
            return None
        cuerpo = cola[ini + len(TRAILER_INICIO):fin].strip()
        datos = json.loads(cuerpo.decode("utf-8"))
        return datos if isinstance(datos, dict) else None
    except Exception as e:
        log("trailer ilegible: %r" % (e,))
        return None


def leer_config_guardada():
    try:
        if os.path.isfile(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
                return d if isinstance(d, dict) else {}
    except Exception:
        pass
    return {}


_cfg_lock = threading.Lock()


def guardar_config(extra, quitar=()):
    """v1.9.4: de a uno (candado) y atómico (archivo temporal + reemplazo).
    Antes varios hilos podían escribir a la vez y dejar config.json a medias;
    sin el archivo legible se pierde el token y el monitor pide reinstalar."""
    with _cfg_lock:
        os.makedirs(DATA_DIR, exist_ok=True)
        actual = leer_config_guardada()
        actual.update({k: v for k, v in extra.items() if v not in (None, "")})
        for k in quitar:
            actual.pop(k, None)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(actual, f, ensure_ascii=False, indent=2)
            f.flush()
            try: os.fsync(f.fileno())
            except Exception: pass
        os.replace(tmp, CONFIG_PATH)


def armar_config():
    cfg = dict(CONFIG_BASE)
    cfg.update(leer_config_guardada())
    # Identificador estable de ESTA computadora (una por instalación). Sirve para el
    # candado de "una sola PC activa por persona". Se guarda y sobrevive a las
    # actualizaciones; solo se borra al desinstalar.
    if not cfg.get("machine_id"):
        mid = uuid.uuid4().hex
        try: guardar_config({"machine_id": mid})
        except Exception: pass
        cfg["machine_id"] = mid
    base = cfg["supabase_url"].rstrip("/") + "/rest/v1/rpc/"
    for k, fn in (("ingest_url", "ingest_activity"), ("settings_url", "get_monitor_settings"),
                  ("limits_url", "get_monitor_limits"), ("reclamar_url", "reclamar_equipo"),
                  ("screenshot_url", "ingest_screenshot"), ("pausa_iniciar_url", "pausa_iniciar"),
                  ("pausa_terminar_url", "pausa_terminar"),
                  ("confirmar_url", "confirmar_comando"), ("reportar_url", "reportar_estado")):
        cfg[k] = base + fn
    cfg["captura_url"] = cfg["crm_url"].rstrip("/") + "/api/monitor/captura"
    # v1.9.3: las funciones de la base van primero por el CRM (ver _rpc).
    cfg["crm_rpc_url"] = cfg["crm_url"].rstrip("/") + "/api/monitor/rpc/"
    return cfg


# ------------------------------------------------------------ instalación
def registrar_arranque(ruta):
    """Arranca con Windows (clave Run del usuario; no necesita ser admin)."""
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        winreg.SetValueEx(k, "MishopMonitor", 0, winreg.REG_SZ, '"%s"' % ruta)
        winreg.CloseKey(k)
        return True
    except Exception as e:
        log("registro arranque fallo: %r" % (e,))
        return False


def cerrar_instancia_instalada():
    """Si ya hay una copia corriendo (versión anterior), se le pide cerrar."""
    try:
        # Solo las otras copias: nunca este mismo proceso (mismo nombre de archivo).
        subprocess.run(["taskkill", "/F", "/FI", "PID ne %d" % os.getpid(), "/IM", EXE_NAME],
                       capture_output=True, creationflags=0x08000000)
        time.sleep(1.0)
    except Exception as e:
        log("taskkill fallo: %r" % (e,))


def vincular_desde_instalador(ruta_instalador):
    """Primera apertura tras el instalador Inno: lee el bloque del instalador."""
    trailer = leer_trailer(ruta_instalador) or {}
    log("instalador %s → trailer %s" % (ruta_instalador, "encontrado (%s)" % trailer.get("persona", "") if trailer else "ausente"))
    token = trailer.get("device_token", "")
    if token:
        guardar_config({
            "device_token": token,
            "supabase_url": trailer.get("supabase_url", ""),
            "anon_key": trailer.get("anon_key", ""),
            "empresa": trailer.get("empresa", ""),
            "persona": trailer.get("persona", ""),
        })
        return trailer
    if leer_config_guardada().get("device_token"):
        return leer_config_guardada()  # reinstalación: ya estaba vinculado
    ventana_mensaje("No se pudo vincular",
                    "Este instalador no viene vinculado a tu cuenta.\n\n"
                    "Descarga Mishop Monitor desde tu CRM, en la sección\n"
                    "\"Mi rendimiento\" → \"Instalar Mishop Monitor en esta PC\".")
    return None


def instalar_desde_descarga():
    """Primera apertura del .exe descargado del CRM: copia, config, arranque automático."""
    trailer = leer_trailer() or {}
    log("trailer: %s" % ("encontrado (%s)" % trailer.get("persona", "") if trailer else "ausente"))
    token = trailer.get("device_token", "") or leer_config_guardada().get("device_token", "")
    if not token:
        ventana_mensaje("No se pudo vincular",
                        "Este archivo no viene vinculado a tu cuenta.\n\n"
                        "Descarga Mishop Monitor desde tu CRM, en la sección\n"
                        "\"Mi rendimiento\" → \"Instalar Mishop Monitor en esta PC\".")
        return False

    guardar_config({
        "device_token": token,
        "supabase_url": trailer.get("supabase_url", ""),
        "anon_key": trailer.get("anon_key", ""),
        "empresa": trailer.get("empresa", ""),
        "persona": trailer.get("persona", ""),
    })

    os.makedirs(INSTALL_DIR, exist_ok=True)
    origen = ruta_exe()
    if os.path.normcase(origen) != os.path.normcase(INSTALLED_EXE):
        cerrar_instancia_instalada()
        for intento in range(5):
            try:
                shutil.copy2(origen, INSTALLED_EXE)
                break
            except Exception as e:
                log("copia fallo (%d): %r" % (intento, e))
                time.sleep(1.0)
        else:
            ventana_mensaje("No se pudo instalar",
                            "No pude copiar el programa a tu carpeta de usuario.\n"
                            "Cierra Mishop Monitor si ya estaba abierto e inténtalo de nuevo.")
            return False

    registrar_arranque(INSTALLED_EXE)
    log("instalado en %s (persona=%s, empresa=%s)" % (INSTALLED_EXE, trailer.get("persona", ""), trailer.get("empresa", "")))

    try:
        subprocess.Popen([INSTALLED_EXE], close_fds=True,
                         creationflags=0x00000008 | 0x00000200)  # DETACHED | NEW_PROCESS_GROUP
    except Exception as e:
        log("no pude lanzar la copia instalada: %r" % (e,))

    ventana_listo(trailer.get("persona", ""), trailer.get("empresa", ""))
    return True


def ventana_mensaje(titulo, texto):
    try:
        ctypes.windll.user32.MessageBoxW(None, texto, APP_NAME + " — " + titulo, 0x40)
    except Exception:
        pass


def _rrect(cv, x1, y1, x2, y2, r, **kw):
    """Rectángulo redondeado en un Canvas de tkinter."""
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


def _dibujar_pulso(cv, x, y, s, color, width):
    p = [(0.15, 0.52), (0.35, 0.52), (0.47, 0.32), (0.60, 0.76), (0.70, 0.48), (0.85, 0.48)]
    flat = []
    for px, py in p:
        flat += [x + px * s, y + py * s]
    cv.create_line(*flat, fill=color, width=width, capstyle="round", joinstyle="round")


def _dibujar_icono(cv, x, y, s, color="#15b36a"):
    """Dibuja el icono de la app (cuadrito redondeado + pulso) en un Canvas."""
    _rrect(cv, x, y, x + s, y + s, s * 0.24, fill=color, outline="")
    _dibujar_pulso(cv, x, y, s, "#ffffff", max(2, int(s * 0.09)))


def ventana_listo(persona, empresa):
    """Pantalla final del instalador: confirmación + iniciar turno + dónde está el iconito."""
    try:
        import tkinter as tk
        from tkinter import font as tkfont
    except Exception:
        ventana_mensaje("Listo", "Mishop Monitor quedó instalado.\nBusca el iconito verde en la bandeja (abajo a la derecha) y elige \"Iniciar turno\".")
        return

    VERDE = "#0E9A5A"; VERDE_OSC = "#0A7C46"; TXT = "#141b22"; GRIS = "#7a828b"
    root = tk.Tk()
    root.title(APP_NAME)
    root.configure(bg="#ffffff")
    root.resizable(False, False)
    ancho, alto = 468, 560
    sx, sy = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry("%dx%d+%d+%d" % (ancho, alto, (sx - ancho) // 2, (sy - alto) // 3))
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass

    f_tit = tkfont.Font(family="Segoe UI", size=17, weight="bold")
    f_txt = tkfont.Font(family="Segoe UI", size=10)
    f_sub = tkfont.Font(family="Segoe UI", size=10)
    f_bold = tkfont.Font(family="Segoe UI", size=10, weight="bold")
    f_btn = tkfont.Font(family="Segoe UI", size=13, weight="bold")
    f_min = tkfont.Font(family="Segoe UI", size=9)

    # Check verde
    ck = tk.Canvas(root, width=76, height=76, bg="#ffffff", highlightthickness=0)
    ck.pack(pady=(30, 10))
    ck.create_oval(6, 6, 70, 70, fill=VERDE, outline="")
    ck.create_line(24, 40, 34, 50, 53, 28, fill="#ffffff", width=7, capstyle="round", joinstyle="round")

    tk.Label(root, text="¡Listo! Ya quedaste instalado", font=f_tit, bg="#ffffff", fg=TXT).pack()

    quien = (persona or "").strip()
    donde = (empresa or "").strip()
    fila_sub = tk.Frame(root, bg="#ffffff"); fila_sub.pack(pady=(5, 18))
    tk.Label(fila_sub, text="Vinculado a ", font=f_sub, bg="#ffffff", fg=GRIS).pack(side="left")
    tk.Label(fila_sub, text=(quien or "tu cuenta"), font=f_bold, bg="#ffffff", fg=VERDE_OSC).pack(side="left")
    if donde:
        tk.Label(fila_sub, text="  ·  " + donde, font=f_sub, bg="#ffffff", fg=GRIS).pack(side="left")

    estado_lbl = {"nota": None, "btn": None}

    def _iniciar(_=None):
        try:
            pausa_terminar()
        except Exception:
            pass
        try:
            set_estado(Estado.ACTIVO)
        except Exception:
            pass
        b = estado_lbl["btn"]
        if b is not None:
            b.config(text="✓  Tu turno está activo", bg="#e7f5ee", fg=VERDE_OSC,
                     activebackground="#e7f5ee", state="disabled", disabledforeground=VERDE_OSC, cursor="")
        if estado_lbl["nota"] is not None:
            estado_lbl["nota"].config(text="Ya estás trabajando. Puedes cerrar esta ventana.")

    btn = tk.Button(root, text="Iniciar mi turno ahora", font=f_btn, bg=VERDE, fg="#ffffff",
                    activebackground=VERDE_OSC, activeforeground="#ffffff", relief="flat",
                    cursor="hand2", command=_iniciar)
    btn.pack(fill="x", padx=40, ipady=9)
    estado_lbl["btn"] = btn

    nota = tk.Label(root, text="Se abrirá solo cada vez que prendas la computadora.",
                    font=f_min, bg="#ffffff", fg="#9aa0a6")
    nota.pack(pady=(11, 0))
    estado_lbl["nota"] = nota

    tk.Frame(root, bg="#eef1f4", height=1).pack(fill="x", padx=40, pady=(22, 18))

    # Info: dónde está el iconito
    fila = tk.Frame(root, bg="#ffffff"); fila.pack(fill="x", padx=40)
    ic = tk.Canvas(fila, width=40, height=40, bg="#ffffff", highlightthickness=0)
    ic.pack(side="left", anchor="n")
    _dibujar_icono(ic, 2, 2, 36)
    tk.Label(fila, text="Para pausar o terminar tu turno,\nusa el iconito verde junto al reloj:",
             font=f_txt, bg="#ffffff", fg="#5b6570", justify="left").pack(side="left", padx=(12, 0))

    # Ilustración de la bandeja de Windows
    tb = tk.Canvas(root, width=388, height=72, bg="#ffffff", highlightthickness=0)
    tb.pack(pady=(16, 0))
    _rrect(tb, 40, 16, 348, 60, 12, fill="#f3f5f7", outline="#e3e7ea")
    tb.create_text(66, 38, text="⌃", font=tkfont.Font(family="Segoe UI", size=13, weight="bold"), fill="#8a929b")
    _rrect(tb, 92, 30, 108, 46, 4, fill="#c2c8ce", outline="")
    _rrect(tb, 120, 30, 136, 46, 4, fill="#c2c8ce", outline="")
    # icono verde resaltado
    tb.create_oval(150, 22, 186, 58, outline="#17C776", width=3)
    _dibujar_icono(tb, 156, 28, 24)
    tb.create_text(232, 32, text="3:45 p.m.", font=f_min, fill="#4b5560")
    tb.create_text(232, 47, text="14/09/2026", font=tkfont.Font(family="Segoe UI", size=8), fill="#8a929b")
    # flechita que apunta al icono
    tb.create_line(168, 14, 168, 20, fill="#17C776", width=2)

    root.mainloop()


def instancia_unica():
    """Evita dos copias corriendo a la vez (mutex de Windows)."""
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW(None, False, "Local\\MishopMonitorSingleton")
        return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return True


# ------------------------------------------------------- auto-actualización
def _ver_tupla(v):
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except Exception:
        return ()


def _hay_version_nueva(remota, local):
    r, l = _ver_tupla(remota), _ver_tupla(local)
    return bool(r) and r > l


def _descargar(url, destino):
    req = urlrequest.Request(url, headers={"User-Agent": "MishopMonitor/%s" % VERSION})
    with urlrequest.urlopen(req, timeout=90) as resp, open(destino, "wb") as f:
        shutil.copyfileobj(resp, f)


def buscar_e_instalar_actualizacion():
    """Si hay una versión más nueva publicada, la instala sola en segundo plano
    y reabre la app. El trabajador no hace nada y nunca queda atrasado.

    Segura: el token vive en config.json (no se toca al actualizar), y salimos
    del proceso ANTES de instalar para que no haya archivos bloqueados; un .bat
    desatendido corre el instalador silencioso y vuelve a abrir la app."""
    if not es_exe_congelado() or not corre_desde_instalacion():
        return  # en desarrollo o .exe suelto: no auto-actualizar
    try:
        req = urlrequest.Request(CFG.get("version_url", ""),
                                 headers={"User-Agent": "MishopMonitor/%s" % VERSION})
        with urlrequest.urlopen(req, timeout=15) as resp:
            info = json.loads(resp.read().decode("utf-8"))
        remota = info.get("version", "")
        if not _hay_version_nueva(remota, VERSION):
            return
        url_setup = info.get("url") or CFG.get("setup_url", "")
        if not url_setup:
            return
        log("actualización disponible: %s (tengo %s)" % (remota, VERSION))
        setup = os.path.join(tempfile.gettempdir(), "MishopMonitorSetup.exe")
        _descargar(url_setup, setup)
        if not (os.path.isfile(setup) and os.path.getsize(setup) > 500000):
            log("setup descargado inválido; abandono actualización")
            return
        exe = ruta_exe()
        bat = os.path.join(tempfile.gettempdir(), "mishop_update.bat")
        with open(bat, "w", encoding="ascii", errors="ignore") as f:
            f.write(
                "@echo off\r\n"
                "ping 127.0.0.1 -n 5 >nul\r\n"
                '"%s" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART\r\n' % setup +
                "ping 127.0.0.1 -n 3 >nul\r\n"
                'start "" "%s"\r\n' % exe +
                'del "%s"\r\n' % setup +
                'del "%%~f0"\r\n'
            )
        DETACHED = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED|NEW_GROUP|NO_WINDOW
        # Al reabrirse, volver al estado en que estaba (activo o en pausa) sin
        # preguntar: la actualización no es un turno nuevo.
        try: guardar_config({"reabrir_tras_actualizar": datetime.now(timezone.utc).isoformat()})
        except Exception: pass
        subprocess.Popen(["cmd", "/c", bat], creationflags=DETACHED, close_fds=True)
        log("instalando actualización %s y reabriendo; salgo" % remota)
        time.sleep(1.0)
        os._exit(0)
    except Exception as e:
        log("auto-actualización falló: %r" % (e,))


_actualizando = threading.Lock()


def actualizar_ya():
    """Una sola revisión a la vez (la del reloj y la que ordena el CRM)."""
    if not _actualizando.acquire(blocking=False):
        return
    try:
        buscar_e_instalar_actualizacion()
    finally:
        _actualizando.release()


def bucle_actualizaciones():
    """v1.9.4: cada 30 min (antes cada 6 h). Revisar es leer un archivo chico."""
    time.sleep(45)  # dejar que arranque todo antes de la primera revisión
    while True:
        actualizar_ya()
        try:
            minutos = max(10, int(CFG.get("update_check_minutes", 30)))
        except Exception:
            minutos = 30
        time.sleep(minutos * 60)


# ----------------------------------------------------------- monitoreo
CFG = {}
# v1.9.7: las mismas del CRM (Andy, 10-dic-2026: «en asistencia solo queda
# refrigerio y reunión»). «Otro…» y su ventanita se fueron.
MOTIVOS = ["Refrigerio", "Reunión"]


class Estado:
    APAGADO = "apagado"; ACTIVO = "activo"; PAUSA = "pausa"


estado = Estado.APAGADO
motivo_pausa = ""
_lock = threading.Lock()

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


kernel32.GetTickCount.restype = wintypes.DWORD


def segundos_inactivo():
    """Desde el último toque de cualquier tipo (también mover el mouse).
    v1.9.5: los ticks se restan como 32 bits. Antes, con la PC prendida entre
    24,8 y 49,7 días seguidos, salía siempre 0 (y el turno no se cerraba solo)."""
    try:
        lii = LASTINPUTINFO(); lii.cbSize = ctypes.sizeof(lii)
        user32.GetLastInputInfo(ctypes.byref(lii))
        d = ctypes.c_int32((int(kernel32.GetTickCount()) - int(lii.dwTime)) & 0xFFFFFFFF).value
        return max(0, d) / 1000.0   # un toque «del futuro» da 0, no 49 días
    except Exception:
        return 0.0


# ------------------------------------------------- actividad real (v1.9.5)
# Lo que cuenta como trabajo (Andy, 9-dic-2026: «¿y si el asesor mueve el mouse
# para no darnos cuenta de la inactividad?», «¿y si hace clic por las puras?»):
#   - una TECLA que escribe o mueve algo (se cuenta al soltarla: una tecla
#     apretada con un peso cuenta una sola vez). No cuentan F13 a F24, Bloq
#     Mayús, Bloq Num, Bloq Despl ni Shift, Ctrl, Alt o Windows solos: son las
#     que mandan los programas y aparatitos para «mantener activa» la PC
#     (Caffeine manda F15). Nunca se guarda qué tecla fue;
#   - un CLIC o la RUEDA del mouse, solo si cambió algo en la pantalla justo
#     donde se hizo (un recuadro de 400 x 300 alrededor del puntero; el «antes»
#     es la última foto de ese recuadro, que se toma cada 0,3 s, y el «después»
#     se mira a los 0,8, 2 y 4 s), o si cambió la ventana activa. Un clic donde
#     no pasa nada no cuenta; marcar un pedido, abrir una ventanita o bajar una
#     lista sí;
#   - mover el mouse NUNCA cuenta.
# La entrada sin dispositivo (la de un programa, pero también la del touchpad
# de precisión de una laptop, AnyDesk o el teclado en pantalla) pasa por las
# mismas reglas: no se descarta (revisión independiente del 9-dic-2026: el
# touchpad llega así y una laptop habría quedado inactiva todo el día).
# Se lee con Raw Input (WM_INPUT): Windows no lo corta por tiempo, a diferencia
# de un gancho del mouse (revisión independiente del 9-dic-2026). El reloj es
# time.monotonic(): no salta si cambia la hora de la PC.
# El cierre automático del turno sigue con cualquier toque (segundos_inactivo):
# lo que cambia es lo que se le manda al CRM como inactivo.
# Si Raw Input no se puede poner, o deja de llegar mientras Windows sí ve
# toques (más de 2 min), todo vuelve a contar como antes (cualquier toque) y
# queda en el registro.
WM_INPUT = 0x00FF
RID_INPUT = 0x10000003
RIM_TYPEMOUSE, RIM_TYPEKEYBOARD = 0, 1
RIDEV_INPUTSINK = 0x00000100
RI_KEY_BREAK = 0x01
_BOTONES_Y_RUEDA = 0x0001 | 0x0004 | 0x0010 | 0x0040 | 0x0100 | 0x0400 | 0x0800
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000   # incluye ventanas en capas (globos, menús)
# Teclas que no cuentan: F13-F24, bloqueos y modificadores solos.
_TECLAS_QUE_NO_CUENTAN = set(range(0x7C, 0x88)) | {0x14, 0x90, 0x91, 0x10, 0x11, 0x12,
                                                  0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C}
ZONA_ANCHO, ZONA_ALTO = 400, 300


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD),
                ("hDevice", wintypes.HANDLE), ("wParam", wintypes.WPARAM)]


class RAWMOUSE(ctypes.Structure):
    # usFlags y después una unión de 4 bytes (alineada a 4): de ahí el relleno.
    _fields_ = [("usFlags", wintypes.USHORT), ("_relleno", wintypes.USHORT),
                ("usButtonFlags", wintypes.USHORT), ("usButtonData", wintypes.USHORT),
                ("ulRawButtons", wintypes.ULONG), ("lLastX", wintypes.LONG), ("lLastY", wintypes.LONG),
                ("ulExtraInformation", wintypes.ULONG)]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", wintypes.USHORT), ("Flags", wintypes.USHORT), ("Reserved", wintypes.USHORT),
                ("VKey", wintypes.USHORT), ("Message", wintypes.UINT), ("ExtraInformation", wintypes.ULONG)]


class _RAWDATOS(ctypes.Union):
    _fields_ = [("mouse", RAWMOUSE), ("keyboard", RAWKEYBOARD)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("data", _RAWDATOS)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


_LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", _WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HICON), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


try:
    gdi32 = ctypes.windll.gdi32
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    user32.DefWindowProcW.restype = _LRESULT
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.RegisterRawInputDevices.restype = wintypes.BOOL
    user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT]
    user32.GetRawInputData.restype = wintypes.UINT
    user32.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                       ctypes.POINTER(wintypes.UINT), wintypes.UINT]
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    gdi32.GetDIBits.restype = ctypes.c_int
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                                wintypes.LPVOID, ctypes.c_void_p, wintypes.UINT]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
except Exception:
    gdi32 = None

_trabajo_lock = threading.Lock()
_ultimo_trabajo = time.monotonic()   # último toque que es trabajo (reloj que no salta)
_entrada_ok = False                  # Raw Input puesto: sin él se cuenta como antes
_revision = None                     # (momento, caja, imagen de antes, ventana de antes, vueltas): un clic esperando
_ultima_zona = None                  # (momento, caja, imagen): la última foto alrededor del puntero
_ultimo_wm_input = time.monotonic()  # para el vigilante: si Raw Input deja de llegar
_entrada_viva = True
_revision_lock = threading.Lock()
_wndproc_vivo = None                 # referencia viva al callback de la ventana
_cuenta = {"teclas": 0, "teclas_no": 0, "clic_si": 0, "clic_no": 0, "sin_dispositivo": 0,
           "inactivo_nuevo": 0, "inactivo_antes": 0}
_avisado = set()


def _avisar_una_vez_local(clave, msg):
    if clave not in _avisado:
        _avisado.add(clave)
        log(msg)


def _marcar_trabajo(momento):
    global _ultimo_trabajo
    with _trabajo_lock:
        if momento > _ultimo_trabajo:
            _ultimo_trabajo = momento


def cambio_donde_hizo_clic(antes, despues, salto=24, minimo=120):
    """Dos imágenes en color del mismo recuadro: ¿cambió algo de verdad?
    Al menos `minimo` puntos con un salto de `salto` o más en algún color (en
    gris, un estado que pasa de verde claro a naranja claro no se nota)."""
    from PIL import ImageChops
    if antes is None or despues is None or antes.size != despues.size:
        return True   # si no se pudo mirar, el clic cuenta (a favor de la persona)
    r, g, b = ImageChops.difference(antes.convert("RGB"), despues.convert("RGB")).split()
    m = ImageChops.lighter(ImageChops.lighter(r, g), b)
    return m.point(lambda v: 255 if v >= salto else 0).histogram()[255] >= minimo


def _foto_de_zona(x, y, ancho, alto):
    """El recuadro de la pantalla (coordenadas de Windows), o None."""
    if gdi32 is None:
        return None
    hdc = mem = bmp = viejo = None
    try:
        from PIL import Image
        hdc = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, ancho, alto)
        viejo = gdi32.SelectObject(mem, bmp)
        if not gdi32.BitBlt(mem, 0, 0, ancho, alto, hdc, x, y, SRCCOPY | CAPTUREBLT):
            return None
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth, bmi.biHeight = ancho, -alto      # de arriba hacia abajo
        bmi.biPlanes, bmi.biBitCount, bmi.biCompression = 1, 32, 0
        buf = ctypes.create_string_buffer(ancho * alto * 4)
        if gdi32.GetDIBits(mem, bmp, 0, alto, buf, ctypes.byref(bmi), 0) != alto:
            return None
        return Image.frombuffer("RGBX", (ancho, alto), buf.raw, "raw", "BGRX", 0, 1).convert("RGB")
    except Exception as e:
        _avisar_una_vez_local("foto_zona", "no se pudo mirar la zona del clic: %r" % (e,))
        return None
    finally:
        try:
            if mem and viejo: gdi32.SelectObject(mem, viejo)
            if bmp: gdi32.DeleteObject(bmp)
            if mem: gdi32.DeleteDC(mem)
            if hdc: user32.ReleaseDC(None, hdc)
        except Exception:
            pass


def _caja_del_puntero():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return (pt.x - ZONA_ANCHO // 2, pt.y - ZONA_ALTO // 2, ZONA_ANCHO, ZONA_ALTO)


def _ventana_de_ahora():
    try:
        return ventana_activa()
    except Exception:
        return None


def _empezar_revision_de_clic():
    """Al bajar un botón o mover la rueda: el «antes» es la última foto del
    recuadro alrededor del puntero (bucle_clics la toma cada 0,3 s), así no
    trae ya el efecto del clic. Una revisión a la vez."""
    global _revision
    ahora = time.monotonic()
    with _revision_lock:
        if _revision is not None:
            return
        z = _ultima_zona
        caja = _caja_del_puntero()
        if z is not None and ahora - z[0] <= 1.5 and abs(z[1][0] - caja[0]) <= 120 and abs(z[1][1] - caja[1]) <= 90:
            caja, antes = z[1], z[2]      # la foto de recién, sin el efecto del clic
        else:
            antes = _foto_de_zona(*caja)  # el puntero se movió lejos: foto ahora
        if antes is None:
            _marcar_trabajo(ahora)        # sin poder mirar, el clic cuenta
            return
        _revision = (ahora, caja, antes, _ventana_de_ahora(), 0)


_buf_entrada = ctypes.create_string_buffer(64)   # un solo buffer: el mouse manda cientos por segundo


def _leer_entrada(lparam):
    global _ultimo_wm_input
    _ultimo_wm_input = time.monotonic()
    tam = wintypes.UINT(ctypes.sizeof(_buf_entrada))
    n = user32.GetRawInputData(lparam, RID_INPUT, _buf_entrada, ctypes.byref(tam), ctypes.sizeof(RAWINPUTHEADER))
    if n == 0xFFFFFFFF or n == 0:
        return
    ri = ctypes.cast(_buf_entrada, ctypes.POINTER(RAWINPUT)).contents
    if not ri.header.hDevice:
        _cuenta["sin_dispositivo"] += 1   # programa, touchpad, AnyDesk: mismas reglas
    if ri.header.dwType == RIM_TYPEKEYBOARD:
        k = ri.data.keyboard
        if k.Flags & RI_KEY_BREAK:
            if k.VKey in _TECLAS_QUE_NO_CUENTAN:
                _cuenta["teclas_no"] += 1
            else:
                _cuenta["teclas"] += 1
                _marcar_trabajo(time.monotonic())
    elif ri.header.dwType == RIM_TYPEMOUSE:
        if ri.data.mouse.usButtonFlags & _BOTONES_Y_RUEDA:
            _empezar_revision_de_clic()


def _al_mensaje(hwnd, msg, wparam, lparam):
    if msg == WM_INPUT:
        try:
            _leer_entrada(lparam)
        except Exception as e:
            _avisar_una_vez_local("wm_input", "WM_INPUT fallo: %r" % (e,))
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def hilo_entrada_cruda():
    """Una ventana invisible que recibe el teclado y el mouse (Raw Input)."""
    global _entrada_ok, _wndproc_vivo
    try:
        _wndproc_vivo = _WNDPROC(_al_mensaje)
        inst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = _wndproc_vivo
        wc.hInstance = inst
        wc.lpszClassName = "MishopMonitorEntrada"
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            log("Raw Input: no se pudo registrar la ventana; se cuenta como antes")
            return
        hwnd = user32.CreateWindowExW(0, "MishopMonitorEntrada", "", 0, 0, 0, 0, 0,
                                      wintypes.HWND(-3), None, inst, None)   # HWND_MESSAGE
        if not hwnd:
            log("Raw Input: no se pudo crear la ventana; se cuenta como antes")
            return
        disp = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(1, 2, RIDEV_INPUTSINK, hwnd),   # mouse
                                    RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, hwnd))   # teclado
        if not user32.RegisterRawInputDevices(disp, 2, ctypes.sizeof(RAWINPUTDEVICE)):
            log("Raw Input: no se pudo registrar; se cuenta como antes")
            return
        _entrada_ok = True
        log("Raw Input listo")
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    except Exception as e:
        log("Raw Input fallo: %r; se cuenta como antes" % (e,))
    finally:
        _entrada_ok = False


def bucle_clics():
    """Cada 0,3 s: la foto del recuadro alrededor del puntero (el «antes» del
    próximo clic) y la revisión del clic pendiente a los 0,8, 2 y 4 s. Cada
    30 s vigila que Raw Input siga llegando.
    Cada 10 min deja en el registro qué se contó (para la prueba)."""
    global _revision, _ultima_zona, _entrada_viva
    ultimo_remoto = 0.0
    ultimo_registro = time.monotonic()
    while True:
        time.sleep(0.3)
        r = None
        try:
            ahora = time.monotonic()
            if ahora - ultimo_remoto >= 30:
                ultimo_remoto = ahora
                # Vigilante: Windows ve toques (último minuto) pero Raw Input no
                # llega hace más de 2 min: se vuelve a contar como antes.
                viva = not (_entrada_ok and segundos_inactivo() < 60 and ahora - _ultimo_wm_input > 120)
                if viva != _entrada_viva:
                    log("Raw Input %s" % ("volvió" if viva else "dejó de llegar: se cuenta como antes"))
                    _entrada_viva = viva
            with _revision_lock:
                r = _revision
            if r is not None:
                t, caja, antes, ventana_antes, vueltas = r
                espera = (0.8, 2.0, 4.0)[vueltas]
                if ahora - t >= espera:
                    despues = _foto_de_zona(*caja)
                    cambio = cambio_donde_hizo_clic(antes, despues) or (
                        ventana_antes is not None and _ventana_de_ahora() not in (None, ventana_antes))
                    with _revision_lock:
                        if cambio:
                            _cuenta["clic_si"] += 1
                            _marcar_trabajo(t)
                            _revision = None
                        elif vueltas >= 2:
                            _cuenta["clic_no"] += 1
                            _revision = None
                        else:
                            _revision = (t, caja, antes, ventana_antes, vueltas + 1)
            else:
                caja = _caja_del_puntero()
                foto = _foto_de_zona(*caja)
                if foto is not None:
                    _ultima_zona = (time.monotonic(), caja, foto)
            if ahora - ultimo_registro >= 600:
                ultimo_registro = ahora
                log("en 10 min: %(teclas)d teclas (%(teclas_no)d que no cuentan), %(clic_si)d clics con cambio, "
                    "%(clic_no)d sin cambio, %(sin_dispositivo)d sin dispositivo; muestras inactivas "
                    "%(inactivo_nuevo)d (antes %(inactivo_antes)d)" % _cuenta)
                for k in _cuenta:
                    _cuenta[k] = 0
        except Exception as e:
            log("clics fallo: %r" % (e,))
            with _revision_lock:           # nunca queda trabada una revisión
                if r is not None and _revision is r:
                    _revision = None
            time.sleep(5)


def segundos_sin_trabajo():
    """Lo que el monitor manda como `idle_seconds` desde 1.9.5. Sin Raw Input, como antes."""
    if not _entrada_ok or not _entrada_viva:
        return segundos_inactivo()
    with _trabajo_lock:
        u = _ultimo_trabajo
    return max(0.0, time.monotonic() - u, segundos_inactivo())


def ventana_activa():
    app_name, titulo = "", ""
    try:
        hwnd = user32.GetForegroundWindow()
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        titulo = buf.value or ""
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)
        if h:
            buf2 = ctypes.create_unicode_buffer(512); size = wintypes.DWORD(512)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf2, ctypes.byref(size)):
                app_name = os.path.basename(buf2.value)
            kernel32.CloseHandle(h)
    except Exception:
        pass
    return app_name, titulo


def _activar_conciencia_dpi():
    """Windows: sin esto, con el escalado de pantalla tipico (125 %/150 %),
    Windows le miente al proceso sobre el tamano real y la captura sale
    RECORTADA a la esquina superior izquierda. Declararse consciente del DPI
    hace que la captura sea la pantalla completa de verdad. En Mac no aplica.
    Pedido por Andy (15-sep-2026): la captura debe ser pantalla completa."""
    if os.name != "nt":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def capturar_pantalla_jpeg():
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab(all_screens=True).convert("RGB")
        img.thumbnail((1280, 1280))
        buf = io.BytesIO(); img.save(buf, "JPEG", quality=35)
        return buf.getvalue()
    except Exception as e:
        log("captura fallo: %r" % (e,))
        return None


def _post(url, payload):
    try:
        data = json.dumps(payload).encode("utf-8")
        req = urlrequest.Request(url, data=data, method="POST", headers={
            "Content-Type": "application/json", "apikey": CFG["anon_key"],
            "Authorization": "Bearer " + CFG["anon_key"]})
        with urlrequest.urlopen(req, timeout=20) as resp:
            return 200 <= resp.status < 300
    except Exception as e:
        log("post fallo %s: %r" % (url.rsplit("/", 1)[-1], e))
        return False


def _post_binario(url, datos):
    """Manda bytes tal cual (sin base64, que infla un 33%).

    v1.9.2: con la cabecera que Python pone por defecto ("Python-urllib/3.x")
    el CRM respondía 403 antes de llegar a la ruta (la ruta nunca contesta
    403), y todas las capturas volvían a guardarse dentro de la base. Ahora se
    presenta como Mishop Monitor, igual que la auto-actualización. Si vuelve a
    fallar, el registro guarda el código y el comienzo de la respuesta."""
    try:
        req = urlrequest.Request(url, data=datos, method="POST", headers={
            "Content-Type": "image/jpeg",
            "User-Agent": "MishopMonitor/%s" % VERSION})
        with urlrequest.urlopen(req, timeout=30) as resp:
            return 200 <= resp.status < 300
    except HTTPError as e:
        cuerpo = ""
        try: cuerpo = e.read(200).decode("utf-8", "replace").replace("\n", " ")
        except Exception: pass
        log("captura a Storage fallo: HTTP %s %s | %s" % (e.code, e.headers.get("cf-ray", ""), cuerpo))
        return False
    except Exception as e:
        log("captura a Storage fallo: %r" % (e,))
        return False


_fallas_avisadas = set()


def _avisar_una_vez(clave, msg):
    """El registro guarda la primera falla de cada camino, no una cada 25 s."""
    if clave in _fallas_avisadas:
        return
    _fallas_avisadas.add(clave)
    log(msg)


def _leer_json(resp):
    try:
        cuerpo = resp.read().decode("utf-8")
        return json.loads(cuerpo) if cuerpo.strip() else {}
    except Exception:
        return {}


def _rpc(fn, payload, timeout=20):
    """Llama una función de la base. v1.9.3: PRIMERO POR EL CRM.

    Hasta 1.9.2 se llamaba a la base directo, con la dirección guardada al
    instalar. El 5-oct-2026 el CRM se mudó a una base nueva y los monitores
    instalados antes siguieron mandando actividad, estado y órdenes a la vieja:
    solo las capturas (que ya iban por el CRM) llegaban, y el CRM decía
    «apagado» a gente que estaba trabajando. Ahora el CRM reenvía a la base que
    tenga ese día. Si el CRM no contesta bien, se prueba el camino viejo.
    Devuelve lo que contesta la función (dict) o None si no se pudo.
    v1.9.4: `timeout` por llamada; el latido usa uno corto (LATIDO_TIMEOUT)."""
    datos = json.dumps(payload).encode("utf-8")
    try:
        req = urlrequest.Request(CFG["crm_rpc_url"] + fn, data=datos, method="POST", headers={
            "Content-Type": "application/json", "User-Agent": "MishopMonitor/%s" % VERSION})
        with urlrequest.urlopen(req, timeout=timeout) as resp:
            if 200 <= resp.status < 300:
                _fallas_avisadas.discard("crm " + fn)
                return _leer_json(resp)
    except Exception as e:
        _avisar_una_vez("crm " + fn, "crm %s fallo, pruebo directo: %r" % (fn, e))
    try:
        req = urlrequest.Request(CFG["supabase_url"].rstrip("/") + "/rest/v1/rpc/" + fn, data=datos, method="POST", headers={
            "Content-Type": "application/json", "apikey": CFG["anon_key"],
            "Authorization": "Bearer " + CFG["anon_key"]})
        with urlrequest.urlopen(req, timeout=timeout) as resp:
            if 200 <= resp.status < 300:
                return _leer_json(resp)
    except Exception as e:
        log("post fallo %s: %r" % (fn, e))
    return None


LATIDO_TIMEOUT = 8  # v1.9.4: el latido no espera 20 s por llamada
LATIDO_CADA = 25    # segundos entre latidos


def _rpc_ok(fn, payload, timeout=20):
    """Como _rpc, pero solo importa si respondió (para lo que no devuelve datos)."""
    return _rpc(fn, payload, timeout) is not None


def _rpc_dict(fn, payload, timeout=20):
    """Como _rpc, pero solo si la función dijo ok (ajustes, límites, candado)."""
    d = _rpc(fn, payload, timeout)
    return d if isinstance(d, dict) and d.get("ok") else None


def _estado_ahora():
    with _lock:
        return estado


def confirmar_comando(cid): return _rpc_ok("confirmar_comando", {"p_device_token": CFG["device_token"], "p_comando_id": cid, "p_estado": _estado_ahora()}, LATIDO_TIMEOUT)
def reportar_estado(): return _rpc_ok("reportar_estado", {"p_device_token": CFG["device_token"], "p_estado": _estado_ahora()}, LATIDO_TIMEOUT)
def _reportar_estado_seguro():
    try: reportar_estado()
    except Exception: pass
def enviar_muestras(m): return _rpc_ok("ingest_activity", {"p_device_token": CFG["device_token"], "p_samples": m})
def enviar_captura(ts, b):
    """La captura va a Storage por el CRM; si eso falla, se usa el camino viejo."""
    from urllib.parse import quote
    url = "%s?token=%s&at=%s" % (CFG["captura_url"], CFG["device_token"], quote(ts))
    if _post_binario(url, b):
        return True
    return _post(CFG["screenshot_url"], {"p_device_token": CFG["device_token"],
                                         "p_captured_at": ts,
                                         "p_image_b64": base64.b64encode(b).decode("ascii")})
# --- Avisos en orden (v1.9.4): pausas y fines de turno ---
# Antes se mandaban en el momento y, si fallaban, se perdían: el CRM no se
# enteraba de la pausa. Ahora se encolan en orden y un hilo los manda hasta que
# lleguen. Quien los pide (el menú del iconito) no espera a la red.
_avisos = collections.deque(maxlen=500)
_avisos_hay = threading.Event()


def encolar_aviso(fn, payload):
    _avisos.append((fn, payload))
    _avisos_hay.set()


def bucle_avisos():
    while True:
        _avisos_hay.wait(5)
        _avisos_hay.clear()
        while _avisos:
            fn, payload = _avisos[0]
            if _rpc(fn, payload, 10) is None:
                time.sleep(5)  # sin conexión: se reintenta, en el mismo orden
                break
            _avisos.popleft()


def pausa_iniciar(tipo, motivo): encolar_aviso("pausa_iniciar", {"p_device_token": CFG["device_token"], "p_tipo": tipo, "p_motivo": motivo or ""})
def pausa_terminar(): encolar_aviso("pausa_terminar", {"p_device_token": CFG["device_token"]})


def leer_settings():
    return _rpc_dict("get_monitor_settings", {"p_device_token": CFG["device_token"]}, LATIDO_TIMEOUT)


def leer_limites():
    """Lee del CRM los límites que el dueño configuró para su empresa:
    - idle_threshold_minutes: a los cuántos minutos sin trabajar (ver «actividad real») se marca "inactivo".
    - auto_end_idle_minutes: a los cuántos minutos de inactividad se cierra el turno solo.
    Si falla (sin conexión, versión vieja de la base, etc.), devuelve None y se usan los valores por defecto."""
    return _rpc_dict("get_monitor_limits", {"p_device_token": CFG["device_token"]}, LATIDO_TIMEOUT)


def reclamar_equipo():
    """Candado: una sola computadora activa por persona.
    Le dice al CRM 'soy esta PC (machine_id) y estoy trabajando'. El servidor
    responde {'ok':True,'granted':True} si me toca, o {'granted':False} si esa
    persona ya está reportando desde OTRA PC. Devuelve None si no se pudo pedir
    (sin conexión, o base sin la función todavía): en ese caso el que llama asume
    que SÍ le toca, para no romper lo que ya funcionaba."""
    return _rpc_dict("reclamar_equipo", {"p_device_token": CFG["device_token"], "p_machine_id": CFG.get("machine_id", "")}, LATIDO_TIMEOUT)


def notificar_otra_pc():
    """Avisa al trabajador, una vez, que ya está activo en otra computadora."""
    msg = ("Ya estás activo en otra computadora. Este equipo no contará tu "
           "actividad hasta que cierres el monitor en la otra PC.")
    try:
        if icono is not None and hasattr(icono, "notify"):
            icono.notify(msg, APP_NAME)
            return
    except Exception:
        pass
    try:
        import tkinter as tk
        from tkinter import messagebox
        def _w():
            try:
                root = tk.Tk(); root.withdraw()
                try: root.attributes("-topmost", True)
                except Exception: pass
                messagebox.showinfo(APP_NAME, msg)
                root.destroy()
            except Exception:
                pass
        threading.Thread(target=_w, daemon=True).start()
    except Exception:
        pass


def _cambio_equipo(tengo):
    """Se llama cuando cambia si esta PC tiene o no el control del monitoreo."""
    global _aviso_otra_pc
    if not tengo:
        log("candado: otra PC está activa; este equipo deja de contar")
        try:
            if icono is not None:
                icono.title = APP_NAME + " · Activo en otra PC"
        except Exception:
            pass
        if not _aviso_otra_pc:
            _aviso_otra_pc = True
            notificar_otra_pc()
    else:
        if _aviso_otra_pc:
            log("candado: este equipo toma el control del monitoreo")
        _aviso_otra_pc = False
        try:
            if icono is not None:
                icono.title = titulo_estado()
        except Exception:
            pass


def aplicar_comando(cmd, motivo=""):
    """Aplica una orden que llegó desde el CRM."""
    cmd = (cmd or "").strip().lower()
    if cmd in ("iniciar", "reanudar", "empezar"):
        try: pausa_terminar()
        except Exception: pass
        set_estado(Estado.ACTIVO)
    elif cmd == "pausar":
        try: pausa_iniciar("pausa", motivo)
        except Exception: pass
        set_estado(Estado.PAUSA, motivo or "Pausa")
    elif cmd in ("terminar", "fin", "fin_turno"):
        try: pausa_iniciar("fin_turno", "")
        except Exception: pass
        set_estado(Estado.APAGADO)
    elif cmd == "actualizar":
        # v1.9.4: el CRM pide actualizarse ya (sin esperar la revisión de 30 min).
        # En su hilo y con un respiro, para que la orden quede confirmada antes.
        def _act():
            time.sleep(3)
            actualizar_ya()
        threading.Thread(target=_act, daemon=True).start()
    else:
        return
    log("comando del CRM aplicado: %s %s" % (cmd, motivo))


# Lo que el latido lee del CRM y el muestreo usa (v1.9.4: hilos separados).
_ajustes = {"idle_thr": 300, "auto_end": 3600, "shot_enabled": True, "shot_interval": 300}
_ajustes_lock = threading.Lock()

# Lo que espera subir. Las muestras llevan un número para borrar solo las que
# llegaron; las capturas, a lo más 10 (con mala señal no llenan la memoria).
_muestras = collections.deque(maxlen=5760)   # ~24 h a una cada 15 s
_capturas = collections.deque(maxlen=10)
_subidas_lock = threading.Lock()
_seq_muestra = 0


def _ajuste(clave):
    with _ajustes_lock:
        return _ajustes[clave]


def bucle_latido():
    """Cada 25 s: estado al CRM, candado de PC, límites y órdenes.

    v1.9.4: va solo, con esperas cortas, y el estado sale PRIMERO. Hasta 1.9.3
    iba al final de una vuelta que también subía muestras y capturas: con mala
    señal el CRM pasaba minutos sin noticias y bloqueaba a quien trabajaba."""
    global _ultimo_comando_id, _tengo_equipo
    ultimo_limites = 0
    while True:
        inicio = time.time()
        try:
            if _tengo_equipo:
                reportar_estado()
            # Candado: ¿me toca contar a MÍ, o esta persona ya está en otra PC?
            rc = reclamar_equipo()
            if rc is not None:
                nuevo = bool(rc.get("granted", True))
                if nuevo != _tengo_equipo:
                    _tengo_equipo = nuevo
                    _cambio_equipo(_tengo_equipo)
            if _tengo_equipo:
                # Límites configurados por el dueño (inactividad / cierre automático)
                if time.time() - ultimo_limites >= max(60, int(CFG.get("limits_check_seconds", 180))):
                    ultimo_limites = time.time()
                    lm = leer_limites()
                    if lm:
                        with _ajustes_lock:
                            try: _ajustes["idle_thr"] = max(30, int(float(lm.get("idle_threshold_minutes", 5)) * 60))
                            except Exception: pass
                            try: _ajustes["auto_end"] = max(5 * 60, int(float(lm.get("auto_end_idle_minutes", 60)) * 60))
                            except Exception: pass
                # Órdenes desde el CRM (funciona en cualquier estado; casi inmediato)
                s = leer_settings()
                if s:
                    with _ajustes_lock:
                        _ajustes["shot_enabled"] = bool(s.get("screenshots_enabled", True))
                        try: _ajustes["shot_interval"] = max(1, int(s.get("screenshot_interval_minutes", 5))) * 60
                        except Exception: pass
                    try:
                        cid = int(s.get("comando_id") or 0)
                    except Exception:
                        cid = 0
                    cmd = s.get("comando")
                    if cmd and cid > _ultimo_comando_id:
                        aplicar_comando(cmd, s.get("comando_motivo") or "")
                        _ultimo_comando_id = cid
                        try: confirmar_comando(cid)
                        except Exception: pass
        except Exception as e:
            log("latido fallo: %r" % (e,))
        time.sleep(max(1.0, LATIDO_CADA - (time.time() - inicio)))


def bucle_subidas():
    """Sube muestras (cada ~60 s) y capturas. Si falla, se reintenta: nada se bota."""
    ultimo_flush = 0.0
    espera_captura = 0.0
    while True:
        time.sleep(2)
        try:
            ahora = time.time()
            if ahora - ultimo_flush >= CFG["flush_interval_seconds"]:
                with _subidas_lock:
                    lote = list(_muestras)[:500]
                if lote:
                    ultimo_flush = ahora
                    if enviar_muestras([m for _, m in lote]):
                        hasta = lote[-1][0]
                        with _subidas_lock:
                            while _muestras and _muestras[0][0] <= hasta:
                                _muestras.popleft()
                        log("enviadas %d muestras" % len(lote))
            if _capturas and time.time() >= espera_captura:
                with _subidas_lock:
                    ts, img = _capturas[0]
                if enviar_captura(ts, img):
                    with _subidas_lock:
                        if _capturas and _capturas[0][0] == ts:
                            _capturas.popleft()
                    log("captura enviada")
                else:
                    espera_captura = time.time() + 30  # se reintenta en 30 s
        except Exception as e:
            log("subidas fallo: %r" % (e,))


def bucle_monitoreo():
    """Cada 15 s: una muestra de actividad, y la captura cuando toca. Solo
    local: no espera a la red (eso lo hacen bucle_subidas y bucle_avisos)."""
    global _auto_terminado, _seq_muestra
    ultima_captura = 0
    host = socket.gethostname()
    while True:
        inicio = time.time()
        try:
            # Si esta persona ya está activa en otra PC, este equipo no cuenta nada.
            if not _tengo_equipo:
                time.sleep(2); continue
            with _lock:
                activo = (estado == Estado.ACTIVO)
                apagado = (estado == Estado.APAGADO)
            if not activo:
                # Si el turno se cerró solo por inactividad y la persona volvió a la PC,
                # se le vuelve a ofrecer empezar (un clic), sin contar el tiempo que estuvo fuera.
                if apagado and _auto_terminado and segundos_inactivo() < 60:
                    _auto_terminado = False
                    mostrar_prompt_empezar()
                time.sleep(2); continue
            idle = segundos_sin_trabajo()
            idle_windows = segundos_inactivo()
            if idle >= _ajuste("idle_thr"): _cuenta["inactivo_nuevo"] += 1
            if idle_windows >= _ajuste("idle_thr"): _cuenta["inactivo_antes"] += 1
            # Cerrar el turno solo si lleva mucho rato sin tocar NADA (no contar la
            # noche ni cuando dejan la PC prendida): con cualquier toque, como antes
            # de 1.9.5. Al volver, se ofrece empezar de nuevo.
            auto_end = _ajuste("auto_end")
            if idle_windows >= auto_end:
                log("fin de turno por inactividad (%d min)" % (auto_end // 60))
                pausa_iniciar("fin_turno", "inactividad")
                set_estado(Estado.APAGADO)
                _auto_terminado = True
                continue
            app_name, titulo = ventana_activa()
            with _subidas_lock:
                _seq_muestra += 1
                _muestras.append((_seq_muestra, {"captured_at": datetime.now(timezone.utc).isoformat(),
                    "active_app": app_name, "window_title": titulo, "idle_seconds": round(idle, 1),
                    "is_idle": idle >= _ajuste("idle_thr"), "hostname": host, "os": "windows"}))
            if _ajuste("shot_enabled") and (time.time() - ultima_captura >= _ajuste("shot_interval")):
                img = capturar_pantalla_jpeg()
                if img:
                    with _subidas_lock:
                        _capturas.append((datetime.now(timezone.utc).isoformat(), img))
                ultima_captura = time.time()
        except Exception as e:
            log("muestreo fallo: %r" % (e,))
        time.sleep(max(1.0, CFG["sample_interval_seconds"] - (time.time() - inicio)))


# ------------------------------------------------------ programas (v1.9.7)
# Andy, 12-dic-2026. Durante el turno (solo Activo):
#  - cada 20 s se mira qué programas tiene abiertos la persona y, si uno está en
#    la lista de prohibidas de su empresa, se le pide cerrarse (WM_CLOSE a sus
#    ventanas); si a los 5 s sigue, se fuerza. La persona ve «Tu empresa no
#    permite …» (una vez cada 10 min por programa);
#  - cada 5 min se manda al CRM la lista de programas abiertos y lo cerrado
#    (`/api/monitor/programas`); si falla, lo cerrado se guarda y va en el
#    próximo. La respuesta trae la lista de prohibidas, que se guarda en
#    config.json para seguir cerrando sin conexión;
#  - al empezar y cada 6 h, las extensiones de Chrome, Edge y Brave (nombre,
#    navegador, prendida). Una extensión no se puede cerrar: solo se reporta.
# Nunca se toca lo que vive en la carpeta de Windows, lo de otra sesión, el
# propio monitor ni la lista PROTEGIDOS (la misma del CRM,
# `programas-prohibidos.ts`). La clave y la comparación son las del CRM.

PROTEGIDOS = {
    "explorer", "svchost", "csrss", "winlogon", "wininit", "lsass", "services",
    "smss", "system", "dwm", "taskmgr", "ctfmon", "sihost", "runtimebroker",
    "searchhost", "startmenuexperiencehost", "shellexperiencehost",
    "fontdrvhost", "conhost", "mishopmonitor",
}
# Lo que se usa para trabajar y NUNCA se cierra, aunque llegue en la lista (la
# misma `NUNCA_SE_PROHIBEN` del CRM; se compara en las dos direcciones). Estos
# sí se reportan.
NUNCA_SE_PROHIBEN = ("chrome", "msedge", "msedgewebview2", "firefox", "brave", "opera",
                     "vivaldi", "google", "microsoft", "whatsapp", "mishop", "lucidbot")
# Ayudantes que no dicen nada a quien mira (viven fuera de Windows).
RUIDO = {"msedgewebview2", "crashpadhandler", "nvcontainer", "nvdisplaycontainer"}
PROGRAMAS_MIRAR_CADA = 20
PROGRAMAS_REPORTAR_CADA = 300
EXTENSIONES_CADA = 6 * 3600
AVISO_CADA = 600

_prohibidas = []          # [{"nombre": str, "claves": [str]}], de la respuesta del CRM
_cerrados_pendientes = [] # [{"exe", "nombre", "at"}] por mandar
_programas_lock = threading.Lock()
_avisado_cierre = {}      # clave -> time.time() del último aviso
_descripciones = {}       # ruta -> nombre del programa (FileDescription)


def _clave(nombre):
    import unicodedata
    t = (nombre or "").strip().lower()
    if t.endswith(".exe"):
        t = t[:-4]
    t = "".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c))
    return "".join(c for c in t if ("a" <= c <= "z") or ("0" <= c <= "9"))


def _coincide(clave, claves):
    if not clave:
        return False
    for c in claves or ():
        if c and (clave == c or (len(c) >= 6 and clave.startswith(c))):
            return True
    return False


def _protegido(nombre):
    k = _clave(nombre)
    return k in PROTEGIDOS or k.startswith("mishopmonitor")


def _se_puede_prohibir(nombre):
    k = _clave(nombre)
    if not k or _protegido(nombre) or k in RUIDO:
        return False
    return not any(k.startswith(n) or (len(k) >= 3 and n.startswith(k)) for n in NUNCA_SE_PROHIBEN)


def _lista_limpia(lista):
    """Solo las claves que se pueden prohibir: así ninguna toca al navegador,
    a WhatsApp ni al CRM, venga de donde venga la lista (CRM o config.json)."""
    limpia = []
    for p in lista or []:
        if not isinstance(p, dict):
            continue
        claves = [c for c in (p.get("claves") or []) if isinstance(c, str) and c and _se_puede_prohibir(c)]
        if claves:
            limpia.append({"nombre": str(p.get("nombre") or claves[0])[:80], "claves": claves})
    return limpia


def _prohibida_de(exe, nombre=""):
    """La de la lista que coincide con este programa, o None. Contra el exe vale
    «empieza con» (claves de 6 letras o más); contra el nombre que muestra
    Windows, solo igual (revisión del 12-dic: «google» atrapaba «Google Drive»).
    La lista ya viene limpia (`_lista_limpia`); al que corre solo se le mira
    que no sea de Windows ni el monitor: renombrar un programa a chrome_helper
    no lo salva (2.ª revisión)."""
    if _protegido(exe):
        return None
    k1, k2 = _clave(exe), _clave(nombre)
    for p in list(_prohibidas):
        claves = [c for c in (p.get("claves") or []) if isinstance(c, str) and c]
        if _coincide(k1, claves) or (k2 and k2 in claves):
            return p
    return None


# Funciones de Windows con sus tipos (los identificadores son de 64 bits) y el
# último error, en instancias propias: no cambian las que usa el resto.
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL
_k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_k32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_k32.ProcessIdToSessionId.restype = wintypes.BOOL
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_k32.TerminateProcess.restype = wintypes.BOOL
_k32.Process32FirstW.restype = wintypes.BOOL
_k32.Process32NextW.restype = wintypes.BOOL
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u32.GetWindowThreadProcessId.restype = wintypes.DWORD
_u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u32.PostMessageW.restype = wintypes.BOOL
_INVALIDO = wintypes.HANDLE(-1).value


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


_k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]


def _ruta_del_proceso(pid):
    h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024); size = wintypes.DWORD(1024)
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value or ""
        return ""
    finally:
        _k32.CloseHandle(h)


def _descripcion(ruta):
    """El nombre que muestra Windows (FileDescription), o «» si no tiene."""
    if ruta in _descripciones:
        return _descripciones[ruta]
    nombre = ""
    try:
        ver = ctypes.windll.version
        n = ver.GetFileVersionInfoSizeW(ruta, None)
        if n:
            datos = ctypes.create_string_buffer(n)
            if ver.GetFileVersionInfoW(ruta, 0, n, datos):
                p = ctypes.c_void_p(); largo = wintypes.UINT()
                if ver.VerQueryValueW(datos, "\\VarFileInfo\\Translation", ctypes.byref(p), ctypes.byref(largo)) and largo.value >= 4:
                    lang, cp = ctypes.cast(p, ctypes.POINTER(ctypes.c_ushort * 2)).contents
                    sub = "\\StringFileInfo\\%04x%04x\\FileDescription" % (lang, cp)
                    if ver.VerQueryValueW(datos, sub, ctypes.byref(p), ctypes.byref(largo)) and largo.value:
                        nombre = ctypes.wstring_at(p, largo.value).strip("\x00 ").strip()
    except Exception:
        nombre = ""
    _descripciones[ruta] = nombre[:80]
    return _descripciones[ruta]


def _procesos_de_la_persona():
    """[(pid, exe, ruta)] de la sesión de esta persona, sin lo de Windows ni el monitor."""
    propios = []
    windir = (os.environ.get("WINDIR") or os.environ.get("SystemRoot") or "C:\\Windows").lower().rstrip("\\") + "\\"
    mi_pid = os.getpid()
    mi_sesion = wintypes.DWORD()
    _k32.ProcessIdToSessionId(mi_pid, ctypes.byref(mi_sesion))
    snap = _k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == _INVALIDO:
        return propios
    try:
        e = PROCESSENTRY32W(); e.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = _k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            pid = e.th32ProcessID
            if pid and pid != mi_pid:
                sesion = wintypes.DWORD()
                if _k32.ProcessIdToSessionId(pid, ctypes.byref(sesion)) and sesion.value == mi_sesion.value:
                    ruta = _ruta_del_proceso(pid)
                    exe = os.path.basename(ruta) if ruta else e.szExeFile
                    if ruta and not ruta.lower().startswith(windir) and not _protegido(exe):
                        propios.append((pid, exe, ruta))
            ok = _k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k32.CloseHandle(snap)
    return propios


_EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _ruta_de_handle(h):
    buf = ctypes.create_unicode_buffer(1024); size = wintypes.DWORD(1024)
    if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
        return buf.value or ""
    return ""


def _cerrar_todos(objetivos):
    """`objetivos`: {pid: ruta}. Abre cada uno ANTES de tocarlo y comprueba que
    sigue siendo ese programa (2.ª revisión: si cerró y Windows le dio el número
    a otro, se mataba al equivocado; con el identificador abierto, el número no
    se reusa). Pide cerrarse a sus ventanas, espera 5 s una sola vez y fuerza a
    los que siguen. Devuelve los pid que ya no están."""
    abiertos = {}
    for pid, ruta in objetivos.items():
        h = _k32.OpenProcess(0x0001 | 0x00100000 | 0x1000, False, pid)  # TERMINATE | SYNCHRONIZE | QUERY_LIMITED
        if not h:
            continue
        if (_ruta_de_handle(h) or "").lower() != (ruta or "").lower():
            _k32.CloseHandle(h)
            continue
        abiertos[pid] = h
    if not abiertos:
        return set()
    pids = set(abiertos)
    vivo = lambda pid: _k32.WaitForSingleObject(abiertos[pid], 0) == 0x102  # WAIT_TIMEOUT: sigue
    def _cada(hwnd, _):
        p = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value in pids:
            _u32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return True
    try:
        user32.EnumWindows(_EnumWindowsProc(_cada), 0)
    except Exception:
        pass
    try:
        for _ in range(10):
            if not any(vivo(p) for p in pids):
                break
            time.sleep(0.5)
        for pid in pids:
            if vivo(pid):
                _k32.TerminateProcess(abiertos[pid], 1)
                _k32.WaitForSingleObject(abiertos[pid], 3000)
        return {p for p in pids if not vivo(p)}
    finally:
        for h in abiertos.values():
            _k32.CloseHandle(h)


def _avisar_cierre(clave, nombre):
    ahora = time.time()
    if ahora - _avisado_cierre.get(clave, 0) < AVISO_CADA:
        return
    _avisado_cierre[clave] = ahora
    msg = "Tu empresa no permite «%s» durante el turno. Se cerró." % nombre
    try:
        if icono is not None and hasattr(icono, "notify"):
            icono.notify(msg, APP_NAME)
    except Exception:
        pass


def _extensiones_en(navegador, user_data):
    """Las extensiones de un navegador (todas sus cuentas), leyendo sus archivos."""
    vistas, lista = set(), []
    try:
        perfiles = [d for d in os.listdir(user_data) if d == "Default" or d.startswith("Profile ")]
    except Exception:
        return lista
    for perfil in perfiles:
        base = os.path.join(user_data, perfil)
        ajustes = {}
        for archivo in ("Preferences", "Secure Preferences"):
            try:
                with open(os.path.join(base, archivo), encoding="utf-8") as f:
                    ajustes.update(((json.load(f).get("extensions") or {}).get("settings") or {}))
            except Exception:
                pass
        carpeta = os.path.join(base, "Extensions")
        try:
            ids = os.listdir(carpeta)
        except Exception:
            continue
        for ext_id in ids:
            try:
                versiones = sorted(os.listdir(os.path.join(carpeta, ext_id)))
                if not versiones:
                    continue
                raiz = os.path.join(carpeta, ext_id, versiones[-1])
                with open(os.path.join(raiz, "manifest.json"), encoding="utf-8-sig") as f:
                    m = json.load(f)
                if "theme" in m:
                    continue
                nombre = str(m.get("name") or "")
                if nombre.startswith("__MSG_") and nombre.endswith("__"):
                    llave = nombre[6:-2].lower()
                    loc = m.get("default_locale") or "en"
                    for idioma in ("es", "es_419", loc):
                        try:
                            with open(os.path.join(raiz, "_locales", idioma, "messages.json"), encoding="utf-8-sig") as f:
                                mensajes = {k.lower(): v for k, v in json.load(f).items()}
                            if llave in mensajes:
                                nombre = str(mensajes[llave].get("message") or "")
                                break
                        except Exception:
                            pass
                nombre = nombre.strip()[:80]
                if not nombre or nombre.startswith("__MSG_"):
                    continue
                a = ajustes.get(ext_id) or {}
                razones = a.get("disable_reasons")
                apagada = bool(razones) if isinstance(razones, (list, int)) else False
                if a.get("state") == 0:
                    apagada = True
                llave_vista = (navegador, _clave(nombre))
                if llave_vista in vistas:
                    continue
                vistas.add(llave_vista)
                lista.append({"nombre": nombre, "navegador": navegador, "prendida": not apagada})
            except Exception:
                continue
    return lista


def _extensiones():
    local = os.environ.get("LOCALAPPDATA") or ""
    todas = []
    for navegador, partes in (("Chrome", ("Google", "Chrome", "User Data")),
                              ("Edge", ("Microsoft", "Edge", "User Data")),
                              ("Brave", ("BraveSoftware", "Brave-Browser", "User Data"))):
        if local:
            todas.extend(_extensiones_en(navegador, os.path.join(local, *partes)))
    return todas[:200]


def _cargar_prohibidas_guardadas():
    global _prohibidas
    try:
        guardadas = leer_config_guardada().get("prohibidas")
        if isinstance(guardadas, list):
            _prohibidas = _lista_limpia(guardadas)
    except Exception:
        pass


def _reportar_programas(intervalo_s, procesos, con_extensiones):
    """Manda el reporte. True si el CRM lo guardó (y trae la lista nueva)."""
    global _prohibidas
    vistos, programas = set(), []
    for _, exe, ruta in procesos:
        k = _clave(exe)
        if not k or k in vistos or k in RUIDO:
            continue
        vistos.add(k)
        programas.append({"exe": exe, "nombre": _descripcion(ruta)})
    with _programas_lock:
        cerrados = list(_cerrados_pendientes[:100])
    cuerpo = {"p_device_token": CFG["device_token"], "intervalo_s": int(intervalo_s),
              "programas": programas[:200], "cerrados": cerrados}
    if con_extensiones:
        cuerpo["extensiones"] = _extensiones()
    try:
        req = urlrequest.Request(CFG["crm_url"].rstrip("/") + "/api/monitor/programas",
                                 data=json.dumps(cuerpo).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "MishopMonitor/%s" % VERSION})
        with urlrequest.urlopen(req, timeout=20) as resp:
            if not (200 <= resp.status < 300):
                return False
            r = _leer_json(resp)
    except Exception as e:
        _avisar_una_vez("programas", "programas fallo: %r" % (e,))
        return False
    _fallas_avisadas.discard("programas")
    if not isinstance(r, dict) or not r.get("ok"):
        return False
    with _programas_lock:
        del _cerrados_pendientes[:len(cerrados)]
    nuevas = r.get("prohibidas")
    if isinstance(nuevas, list):
        nuevas = _lista_limpia(nuevas)
        if nuevas != _prohibidas:
            _prohibidas = nuevas
            try:
                guardar_config({"prohibidas": nuevas})
            except Exception:
                pass
    return True


def bucle_programas():
    """Mira cada 20 s, reporta cada 5 min, extensiones al empezar y cada 6 h."""
    _cargar_prohibidas_guardadas()
    ultimo_reporte = None      # time.time() del último reporte guardado
    ultima_extension = 0.0
    proximo_reporte = 0.0
    while True:
        time.sleep(PROGRAMAS_MIRAR_CADA)
        try:
            with _lock:
                activo = (estado == Estado.ACTIVO)
            if not activo or not _tengo_equipo:
                ultimo_reporte = None  # lo de fuera del turno no suma
                continue
            procesos = _procesos_de_la_persona()
            objetivos = {}
            for pid, exe, ruta in procesos:
                p = _prohibida_de(exe, _descripcion(ruta))
                if p:
                    objetivos[pid] = (exe, str(p.get("nombre") or exe), ruta)
            cerrados_ahora = _cerrar_todos({pid: o[2] for pid, o in objetivos.items()}) if objetivos else set()
            ya = set()
            for pid in cerrados_ahora:
                exe, nombre, _ = objetivos[pid]
                k = _clave(exe)
                if k in ya:  # un programa con varios procesos es un cierre
                    continue
                ya.add(k)
                log("cerrado por prohibido: %s" % exe)
                with _programas_lock:
                    if len(_cerrados_pendientes) < 500:
                        _cerrados_pendientes.append({"exe": exe, "nombre": nombre,
                                                     "at": datetime.now(timezone.utc).isoformat()})
                _avisar_cierre(k, nombre)
            ahora = time.time()
            if ahora >= proximo_reporte:
                intervalo = 0 if ultimo_reporte is None else ahora - ultimo_reporte
                con_ext = ahora - ultima_extension >= EXTENSIONES_CADA
                # Lo que no se pudo cerrar se reporta igual: el CRM lo marca en rojo.
                vivos = [x for x in procesos if x[0] not in cerrados_ahora]
                if _reportar_programas(intervalo, vivos, con_ext):
                    ultimo_reporte = ahora
                    if con_ext:
                        ultima_extension = ahora
                    proximo_reporte = ahora + PROGRAMAS_REPORTAR_CADA
                else:
                    proximo_reporte = ahora + 60
        except Exception as e:
            log("programas fallo: %r" % (e,))


# ------------------------------------------------------------- bandeja
COLORES = {Estado.ACTIVO: (18, 161, 80), Estado.PAUSA: (224, 160, 32), Estado.APAGADO: (150, 150, 140)}
icono = None
_auto_terminado = False   # el último fin de turno fue por inactividad (para volver a ofrecer empezar)
_prompt_abierto = False   # hay una ventana "Empezar mi turno" abierta ahora
_ultimo_comando_id = 0    # último comando del CRM ya aplicado
_tengo_equipo = True      # candado: esta PC tiene el control del monitoreo (1 por persona)
_aviso_otra_pc = False    # ya se avisó "estás activo en otra PC" (para no repetir)


def ventana_empezar_turno(persona=""):
    """Avisito diario: un botón grande para empezar el turno. Si no le dan, no cuenta nada."""
    global _prompt_abierto
    if _prompt_abierto:
        return
    _prompt_abierto = True
    try:
        import tkinter as tk
        from tkinter import font as tkfont
    except Exception:
        _prompt_abierto = False
        return
    VERDE = "#0E9A5A"; VERDE_OSC = "#0A7C46"
    root = tk.Tk()
    root.title(APP_NAME)
    root.configure(bg="#ffffff")
    root.resizable(False, False)
    ancho, alto = 400, 340
    sx, sy = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry("%dx%d+%d+%d" % (ancho, alto, (sx - ancho) // 2, (sy - alto) // 3))
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass

    ic = tk.Canvas(root, width=64, height=64, bg="#ffffff", highlightthickness=0)
    ic.pack(pady=(30, 12))
    _dibujar_icono(ic, 4, 4, 56, color="#15b36a")

    tkfont.Font(family="Segoe UI", size=15, weight="bold")
    tk.Label(root, text="¿Empezamos tu turno?", font=tkfont.Font(family="Segoe UI", size=16, weight="bold"),
             bg="#ffffff", fg="#141b22").pack()
    quien = (persona or "").strip()
    tk.Label(root, text=("Hola %s" % quien) if quien else "Marca el inicio de tu jornada",
             font=tkfont.Font(family="Segoe UI", size=10), bg="#ffffff", fg="#7a828b").pack(pady=(4, 18))

    def _empezar(_=None):
        try:
            pausa_terminar()
        except Exception:
            pass
        set_estado(Estado.ACTIVO)
        root.destroy()

    tk.Button(root, text="Empezar mi turno", font=tkfont.Font(family="Segoe UI", size=13, weight="bold"),
              bg=VERDE, fg="#ffffff", activebackground=VERDE_OSC, activeforeground="#ffffff",
              relief="flat", cursor="hand2", command=_empezar).pack(fill="x", padx=40, ipady=8)
    tk.Label(root, text="Si prendiste la PC para otra cosa, cierra esta ventana:\nno se cuenta nada hasta que empieces.",
             font=tkfont.Font(family="Segoe UI", size=8), bg="#ffffff", fg="#9aa0a6", justify="center").pack(pady=(10, 0))
    tk.Button(root, text="Ahora no", font=tkfont.Font(family="Segoe UI", size=9), bg="#ffffff", fg="#7a828b",
              activebackground="#ffffff", relief="flat", cursor="hand2", command=root.destroy).pack(pady=(6, 0))

    try:
        root.mainloop()
    finally:
        _prompt_abierto = False


def mostrar_prompt_empezar():
    """Abre el avisito de empezar turno en su propio hilo (sin bloquear el monitoreo)."""
    if _prompt_abierto:
        return
    quien = (leer_config_guardada().get("persona") or "").strip()
    threading.Thread(target=ventana_empezar_turno, args=(quien,), daemon=True).start()


def imagen_icono():
    """Icono de la bandeja: cuadrito redondeado del color del estado + pulso blanco.
    Se dibuja en grande y se reduce para que quede con bordes suaves."""
    from PIL import Image, ImageDraw
    with _lock:
        color = COLORES[estado]
    S = 256
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([20, 20, S - 20, S - 20], radius=60, fill=color)
    p = [(0.15, 0.52), (0.35, 0.52), (0.47, 0.32), (0.60, 0.76), (0.70, 0.48), (0.85, 0.48)]
    pts = [(20 + px * (S - 40), 20 + py * (S - 40)) for px, py in p]
    d.line(pts, fill=(255, 255, 255, 255), width=16, joint="curve")
    rcap = 8
    for cx, cy in (pts[0], pts[-1]):
        d.ellipse([cx - rcap, cy - rcap, cx + rcap, cy + rcap], fill=(255, 255, 255, 255))
    return img.resize((64, 64), Image.LANCZOS)


def titulo_estado():
    with _lock:
        if estado == Estado.ACTIVO: return APP_NAME + " · Activo"
        if estado == Estado.PAUSA: return "En pausa · " + motivo_pausa
        return APP_NAME + " · Turno terminado"


def set_estado(nuevo, motivo=""):
    global estado, motivo_pausa
    with _lock:
        estado = nuevo; motivo_pausa = motivo
    log("estado -> %s %s" % (nuevo, motivo))
    # Recordar el estado para poder reanudar tras un reinicio.
    try:
        guardar_config({"ultimo_estado": nuevo, "ultimo_motivo": motivo or "-",
                        "ultimo_estado_at": datetime.now(timezone.utc).isoformat()})
    except Exception:
        pass
    if nuevo == Estado.ACTIVO:
        global _auto_terminado
        _auto_terminado = False
        _marcar_trabajo(time.monotonic())   # empezar o reanudar es un clic de la persona
    if icono is not None:
        try:
            icono.icon = imagen_icono(); icono.title = titulo_estado(); icono.update_menu()
        except Exception as e:
            log("actualizar icono fallo: %r" % (e,))
    # Avisar al CRM al instante (no esperar al próximo chequeo de ~25s), en
    # segundo plano para no trabar el iconito.
    try:
        threading.Thread(target=_reportar_estado_seguro, daemon=True).start()
    except Exception:
        pass


def accion_iniciar(icon, item): pausa_terminar(); set_estado(Estado.ACTIVO)
def accion_reanudar(icon, item): pausa_terminar(); set_estado(Estado.ACTIVO)


def accion_pausar_motivo(motivo):
    def _h(icon, item):
        pausa_iniciar("pausa", motivo); set_estado(Estado.PAUSA, motivo)
    return _h


def accion_terminar(icon, item): pausa_iniciar("fin_turno", ""); set_estado(Estado.APAGADO)
def accion_salir(icon, item): icon.stop()


def _es(e):
    with _lock:
        return estado == e


def correr_bandeja():
    global icono
    import pystray
    cfg = leer_config_guardada()
    quien = (cfg.get("persona") or "").strip()
    _submenu_motivos = pystray.Menu(*[pystray.MenuItem(m, accion_pausar_motivo(m)) for m in MOTIVOS])
    MENU = pystray.Menu(
        pystray.MenuItem(lambda item: titulo_estado(), None, enabled=False),
        pystray.MenuItem(lambda item: quien, None, enabled=False, visible=bool(quien)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Pausar…", _submenu_motivos, visible=lambda item: _es(Estado.ACTIVO)),
        pystray.MenuItem("Iniciar turno", accion_iniciar, visible=lambda item: _es(Estado.APAGADO), default=True),
        pystray.MenuItem("Reanudar", accion_reanudar, visible=lambda item: _es(Estado.PAUSA)),
        pystray.MenuItem("Terminar turno", accion_terminar, visible=lambda item: _es(Estado.ACTIVO) or _es(Estado.PAUSA)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Versión " + VERSION, None, enabled=False),
        # "Salir" se quitó a propósito: el trabajador no debe poder apagar el
        # monitoreo por completo de un clic. Puede terminar su turno (sigue vivo
        # el iconito), pero no cerrar la app. La actualización y el desinstalador
        # cierran la app por su cuenta cuando toca.
    )
    icono = pystray.Icon("mishop_monitor", icon=imagen_icono(), title=titulo_estado(), menu=MENU)
    # v1.9.4: cuatro hilos que no se esperan entre sí (ver bucle_latido).
    # v1.9.5: el teclado y el mouse por Raw Input, y la revisión de clics (ver «actividad real»).
    # v1.9.7: los programas y lo prohibido, en su propio hilo (ver «programas»).
    for hilo in (hilo_entrada_cruda, bucle_clics, bucle_latido, bucle_monitoreo, bucle_subidas, bucle_avisos, bucle_programas):
        threading.Thread(target=hilo, daemon=True).start()
    icono.run()


def main():
    global CFG
    _activar_conciencia_dpi()
    log("arranque v%s desde %s" % (VERSION, ruta_exe()))
    args = sys.argv[1:]
    mostrar_listo = None

    if "--instalador" in args:
        # Nos abrió el instalador Inno al terminar: leer el bloque de vinculación.
        i = args.index("--instalador")
        ruta = args[i + 1] if i + 1 < len(args) else ""
        cerrar_instancia_instalada()
        datos = vincular_desde_instalador(ruta)
        if not datos:
            return
        mostrar_listo = datos
    elif es_exe_congelado() and not corre_desde_instalacion():
        # Modo antiguo: .exe suelto con bloque pegado → se instala solo y sale.
        instalar_desde_descarga()
        return

    if not instancia_unica():
        log("ya hay una instancia; salgo")
        return

    if mostrar_listo is not None:
        threading.Thread(target=ventana_listo, args=(mostrar_listo.get("persona", ""), mostrar_listo.get("empresa", "")), daemon=True).start()

    CFG = armar_config()
    if not CFG.get("device_token"):
        ventana_mensaje("Falta vincular",
                        "Mishop Monitor no está vinculado a tu cuenta.\n\n"
                        "Descárgalo otra vez desde tu CRM (\"Mi rendimiento\" →\n"
                        "\"Instalar Mishop Monitor en esta PC\") y ábrelo.")
        return

    # Arranque diario (no venimos del instalador): reanudar si estaba Activo hace poco
    # (reinicio en pleno trabajo) o, si no, ofrecer "Empezar mi turno" con un clic.
    if mostrar_listo is None:
        global estado
        cfg = leer_config_guardada()
        global motivo_pausa
        reanudar = False
        tras_actualizar = False
        try:
            if cfg.get("reabrir_tras_actualizar"):
                dt = datetime.fromisoformat(cfg["reabrir_tras_actualizar"])
                tras_actualizar = (datetime.now(timezone.utc) - dt).total_seconds() < 15 * 60
                guardar_config({}, quitar=("reabrir_tras_actualizar",))
        except Exception:
            pass
        # v1.9.4: también vuelve a la PAUSA (antes quedaba apagado con la pausa
        # abierta en el CRM), y tras una actualización siempre vuelve.
        if cfg.get("ultimo_estado") in (Estado.ACTIVO, Estado.PAUSA) and cfg.get("ultimo_estado_at"):
            try:
                dt = datetime.fromisoformat(cfg["ultimo_estado_at"])
                ventana = CFG.get("resume_window_minutes", 30) * 60
                if tras_actualizar or (datetime.now(timezone.utc) - dt).total_seconds() < ventana:
                    reanudar = True
            except Exception:
                pass
        if reanudar:
            estado = cfg["ultimo_estado"]
            if estado == Estado.PAUSA:
                m = cfg.get("ultimo_motivo") or ""
                motivo_pausa = "" if m == "-" else m
            log("reanudando turno (%s) tras %s" % (estado, "actualizar" if tras_actualizar else "reinicio"))
        else:
            threading.Thread(target=ventana_empezar_turno,
                             args=((cfg.get("persona") or "").strip(),), daemon=True).start()

    # Se mantiene al día sola: revisa si hay versión nueva y se actualiza en
    # segundo plano, sin que el trabajador tenga que reinstalar nada.
    threading.Thread(target=bucle_actualizaciones, daemon=True).start()

    correr_bandeja()


if __name__ == "__main__":
    main()
