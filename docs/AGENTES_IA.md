# Conexión para agentes de IA (MCP)

*English below.*

Es **opcional**. Si usas una app de IA compatible con **MCP** (Model Context Protocol), puedes conectarla a Cat Cinema
para que edite contigo: importar, cortar, mover, poner textos y subtítulos, efectos, transiciones, pasar a vertical,
exportar… Tú ves cada cambio en la línea de tiempo y puedes deshacerlo con **Ctrl+Z** (cada orden del agente es un
paso de deshacer).

## Activarla

1. **Herramientas → Conexión para agentes de IA (MCP)…**
2. Marca **Activar la conexión**. Queda activada también la próxima vez que abras el programa, hasta que la apagues.
3. Copia las instrucciones de la pestaña que corresponda a tu app.

### Apps que piden una dirección (HTTP)

- Dirección: `http://127.0.0.1:47760/mcp` (si ese puerto está ocupado, la ventana muestra otro).
- Cabecera: `Authorization: Bearer <clave>` (la clave está en la misma ventana).

Ejemplo con una app de terminal que admite `mcp add`:

```
claude mcp add --transport http cat-cinema http://127.0.0.1:47760/mcp --header "Authorization: Bearer <clave>"
```

### Apps que abren un programa (stdio)

En su archivo de configuración `mcpServers`:

```json
{ "mcpServers": { "cat-cinema": { "command": "C:\\Program Files\\Cat Cinema Studio Pro\\catcinema-mcp.exe" } } }
```

Desde el código fuente: `"command": "python", "args": ["<carpeta>/catcinema_mcp.py"]`. Ese pequeño programa lee la
dirección y la clave solo; Cat Cinema tiene que estar abierto y con la conexión activada.

## Seguridad

- Solo escucha en **este equipo** (127.0.0.1). Nadie puede entrar desde internet ni desde la red.
- Hace falta la **clave**. «Clave nueva» desconecta a todas las apps que tenían la anterior.
- Las peticiones que vienen de **páginas web** se rechazan siempre.
- Un agente puede cambiar tu proyecto: guarda antes y apaga la conexión cuando no la uses.

## Qué puede hacer

Los mismos comandos que los plugins (lista completa en [PLUGINS.md](PLUGINS.md#comandos-del-editor)), más los que
añadan los plugins activados. `get_frame` devuelve además la imagen, para que el agente vea el resultado.

---

# Connection for AI agents (MCP) — English

**Optional.** Any AI app that supports **MCP** can drive Cat Cinema: import, cut, move, titles and captions, effects,
transitions, vertical 9:16, export… Every agent command is one undo step, and the person sees every change live.

Turn it on in **Herramientas → Conexión para agentes de IA (MCP)…**.

- **HTTP** (Streamable HTTP, plain JSON answers): `POST http://127.0.0.1:47760/mcp` with
  `Authorization: Bearer <key>`.
- **stdio**: run `catcinema-mcp.exe` (next to the editor) or `python catcinema_mcp.py`; it reads the address and key
  from the editor's data folder (`--data <folder>` for another one) and forwards every message.

It only listens on 127.0.0.1, needs the key, and refuses any request with an `Origin` header (web pages). Tools:
the editor commands listed in [PLUGINS.md](PLUGINS.md) plus those of enabled plugins.
