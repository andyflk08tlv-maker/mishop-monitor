# Mishop Monitor

App de bandeja del sistema (Windows 10/11) que reporta actividad al CRM Mishop:
app y pestaña activa, tiempo activo/inactivo, capturas de pantalla y pausas con motivo.
El trabajador la controla desde el iconito: Iniciar turno · Pausar… · Reanudar · Terminar turno.

## Cómo llega a cada trabajador

1. El trabajador entra a su CRM → **Mi rendimiento** → **Instalar Mishop Monitor en esta PC**.
2. El CRM le entrega el instalador (`MishopMonitorSetup.exe`, Inno Setup) con un pequeño bloque al
   final que lo vincula a su cuenta (`MISHOPCFG1{...}MISHOPEND1`). No hay códigos ni archivos aparte.
3. Doble clic → Siguiente → Listo: se instala por usuario en `%LOCALAPPDATA%\Programs\Mishop Monitor`
   (sin contraseña de administrador), queda en "Aplicaciones instaladas" con desinstalador, se registra
   para arrancar con Windows y se abre con `--instalador "<ruta>"` para leer el bloque y guardar el token
   en `%APPDATA%\MishopMonitor\config.json`.

## Qué cuenta como actividad (desde 1.9.5)

Una tecla que escribe o mueve algo, o un clic o la rueda del mouse si cambió algo en
la pantalla justo donde se hizo (o la ventana activa). Mover el mouse no cuenta, ni
F13-F24, los bloqueos o los modificadores solos (lo que mandan los programas para
«mantener activa» la PC). Nunca se guarda qué tecla se apretó. A los minutos de «Inactivo tras»
(Monitoreo del CRM) sin nada de eso, la muestra va como inactiva. El cierre
automático del turno sigue con cualquier toque. Detalle en `mishop_monitor.py`,
«actividad real».

## Programas y lo prohibido (desde 1.9.7)

Solo con el turno Activo. Cada 5 min va al CRM qué programas tiene abiertos la
persona (sin los de Windows) y, al empezar y cada 6 h, las extensiones de Chrome,
Edge y Brave. El CRM devuelve la lista de prohibidas de la empresa (Monitoreo del
equipo, «Clasificar apps»): si una está abierta, se le pide cerrarse, a los 5 s
se fuerza y la persona ve «Tu empresa no permite …». Windows, lo de otra sesión y
el propio monitor nunca se cierran; las extensiones solo se reportan. La lista
queda guardada en `config.json` para seguir cerrando sin conexión. Detalle en
`mishop_monitor.py`, «programas». El menú de pausas queda en Refrigerio y Reunión.

**Probar antes de publicar a todos:** un cambio en una rama `claude/...` arma el
instalador en el release `prueba` (`.github/workflows/prueba.yml`), que ninguna PC
descarga sola. Se instala a mano en una PC que ya tenga el monitor y conserva su
vínculo. Recién con la prueba bien se pasa a `main`.

## Cómo se arma el .exe

Automático: cada cambio en `main` corre `.github/workflows/build.yml` en una máquina Windows de GitHub:
PyInstaller en modo `--onedir` (carpeta, no `.exe` autoextraíble: menos falsos positivos de antivirus) y
luego Inno Setup (`instalador.iss`) arma el instalador, publicado en el release fijo **latest**:

`https://github.com/<cuenta>/mishop-monitor/releases/latest/download/MishopMonitorSetup.exe`

Manual (solo para probar en tu PC): `Construir-Windows.bat` (necesita Python 3.12 con "Add to PATH").

## Requisitos

Windows 10 u 11 de 64 bits. No necesita Python ni permisos de administrador.
El instalador no está firmado todavía: la primera vez Windows puede mostrar "Windows protegió su PC" →
**Más información → Ejecutar de todas formas**. Algunos antivirus pueden marcarlo como falso positivo;
la solución definitiva es firmarlo con un certificado de firma de código.
