"""Talks to the connector the way Claude does, with the simulated machine behind it.

    .venv/bin/python scripts/try_connector.py
"""
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent
TEXT = "# Фізика\nСила тяжіння діє на кожне тіло поблизу Землі.\nЗапишемо другий закон Ньютона: F=ma."


def show(result):
    if result.is_error:
        return "ERROR " + " ".join(getattr(c, "text", "") for c in result.content)
    parts = []
    for c in result.content:
        parts.append(c.text if c.type == "text" else f"<{c.type} {len(c.data) * 3 // 4 // 1024} kB>")
    return " ".join(parts)[:400]


async def main():
    connection = json.loads((ROOT / "config/connection.json").read_text()) if (ROOT / "config/connection.json").exists() else None
    parameters = StdioServerParameters(command=sys.executable, args=["-m", "writemachine.mcp_server"], cwd=str(ROOT))
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print(len(tools), "tools:", ", ".join(t.name for t in tools))

            async def call(tool, **arguments):
                result = await session.call_tool(tool, arguments)
                print(f"{tool}: {show(result)}")
                return result

            await call("connect", backend="simulate")
            await call("write_page", name="connector")                       # must refuse: nothing prepared
            await call("prepare_text", text=TEXT, name="connector", tries=2)
            await call("show_page", name="connector", view="pen")
            await call("where_will_it_write", name="connector", origin_x=300.0)   # must refuse: off the bed
            await call("where_will_it_write", name="connector")
            await call("outline", name="connector")                          # must refuse: not homed
            await call("home")
            await call("outline", name="connector")
            await call("write_page", name="connector")
            for _ in range(50):
                status = await session.call_tool("job_status", {})
                if '"writing"' not in show(status):
                    break
                await asyncio.sleep(0.2)
            print("job_status:", show(status))
            await call("stop")
            await call("set_profile", values={"press_mm": 5.0}, reason="connector trial")     # held inside its limit
            await call("undo_profile")
            await call("take_photo")                                         # must refuse: needs the rebuilt machine
            if (ROOT / "out/rehearsal/after.jpg").exists():
                await call("check_page", photo_path=str(ROOT / "out/rehearsal/after.jpg"), name="rehearsal")
            await call("write_tuning_sheet")
            for _ in range(50):
                status = await session.call_tool("job_status", {})
                if '"writing"' not in show(status):
                    break
                await asyncio.sleep(0.2)
            if (ROOT / "out/tuning_rehearsal/sheet.jpg").exists():
                await call("read_tuning_sheet", photo_path=str(ROOT / "out/tuning_rehearsal/sheet.jpg"))
            await call("machine_status")
    # Leave the saved connection as it was.
    path = ROOT / "config/connection.json"
    path.write_text(json.dumps(connection, indent=2)) if connection else path.unlink(missing_ok=True)


asyncio.run(main())
