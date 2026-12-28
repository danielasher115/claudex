"""Interactive user terminals backed by session-scoped tmux servers."""
import asyncio
import hashlib
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

from anyio import CancelScope
from starlette.websockets import WebSocketDisconnect


def same_origin(socket):
    scheme = "https" if socket.url.scheme == "wss" else "http"
    return socket.headers.get("origin") == f"{scheme}://{socket.headers['host']}"


class Terminals:
    def __init__(self, service):
        self.service = service
        self.tmux = shutil.which("tmux") if sys.platform in ("linux", "darwin") else None
        self.env = {**os.environ, "TERM": "xterm-256color"}
        for key in ("TMUX", "TMUX_PANE", "TMUX_TMPDIR"):
            self.env.pop(key, None)

    def command(self, sid):
        digest = hashlib.sha256(f"{self.service.token}:{sid}".encode()).hexdigest()[:24]
        return [self.tmux, "-L", f"claudex-{digest}", "-f", os.devnull]

    async def run(self, sid, *args, cwd=None, workspace=None):
        command = [self.tmux, "-L", workspace] if workspace else self.command(sid)
        proc = await asyncio.create_subprocess_exec(
            *command, *args, cwd=cwd, env=self.env, start_new_session=True,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), 5)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode:
            if args[0] == "list-panes" and any(reason in stderr for reason in (b"no server running", b"No such file", b"no sessions")):
                return ""
            raise ValueError("Terminal unavailable. Refresh the list and check tmux.")
        return stdout.decode(errors="replace")

    async def list(self, sid):
        if not self.tmux:
            return []
        lines = await self.run(sid, "list-panes", "-a", "-F", "#{session_name} #{window_active} #{pane_active} #{pane_current_command}")
        result = []
        for line in lines.splitlines():
            match = re.fullmatch(r"([a-f0-9]{32}) 1 1 (.*)", line)
            if match:
                result.append({"id": match[1], "command": match[2]})
        return result

    def workspace(self, sid):
        if not self.tmux or not self.service.background_shells.keeps(sid):
            return None
        row = self.service.db.execute("SELECT cwd FROM agents WHERE session_id=?", (sid,)).fetchone()
        if not row or not row[0]:
            return None
        root = Path(row[0])
        if not root.is_absolute() or not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]+", root.name):
            return None
        if root.name == "default" or root.name.startswith("claudex-"):
            return None
        socket = Path("/tmp") / f"tmux-{os.getuid()}" / root.name
        return root if socket.is_socket() and not socket.is_symlink() else None

    async def workspace_panes(self, sid):
        root = self.workspace(sid)
        if root is None:
            return []
        lines = await self.run(sid, "list-panes", "-a", "-F",
                               "#{pane_id} #{pane_pid} #{window_index} #{pane_current_command} #{pane_current_path}",
                               workspace=root.name)
        result = []
        for line in lines.splitlines():
            match = re.fullmatch(r"%(\d+) (\d+) (\d+) (\S+) (.+)", line)
            if not match or not Path(match[5]).resolve().is_relative_to(root.resolve()):
                continue
            result.append({"id": f"pane-{match[1]}-{match[2]}", "command": match[4], "cwd": match[5],
                           "osPid": int(match[2]), "window": int(match[3])})
        return result

    async def tray(self, sid):
        if not self.tmux:
            return []
        panes = await self.workspace_panes(sid)
        socket = Path("/tmp") / f"tmux-{os.getuid()}" / self.command(sid)[2]
        if socket.is_socket():
            panes.extend(await self.list(sid))
        return panes

    async def manage(self, sid, body):
        session = await self.service.session(sid)
        if not self.tmux:
            raise ValueError("Interactive terminals require tmux on WSL, Linux, or macOS.")
        action = body.get("action")
        if action == "create":
            cwd = session.get("cwd")
            if not cwd or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
                raise ValueError("The session working directory is unavailable.")
            name = uuid.uuid4().hex
            command = body.get("command", "")
            if not isinstance(command, str) or len(command) > 32768 or "\x00" in command:
                raise ValueError("Enter a command of up to 32,768 characters.")
            args = ["new-session", "-d", "-s", name, "-x", "112", "-y", "30", "-c", cwd]
            if command.strip():
                args.extend(["/bin/bash", "-c", 'bash -c "$1"; exec bash -i', "claudex", command + "\n"])
            await self.run(sid, *args, ";", "set-option", "-t", name, "status", "off", cwd=cwd)
            return {"id": name}
        if action == "close":
            name = body.get("id")
            if not isinstance(name, str) or not re.fullmatch(r"[a-f0-9]{32}", name):
                raise ValueError("Invalid terminal ID.")
            await self.run(sid, "kill-session", "-t", f"={name}")
            return {"closed": True}
        if action != "list":
            raise ValueError("Unknown terminal action.")
        return {"terminals": await self.list(sid)}

    async def attach(self, socket):
        sid, name = socket.path_params["session_id"], socket.path_params["terminal_id"]
        if not same_origin(socket) or not self.tmux:
            await socket.close()
            return
        try:
            pane = re.fullmatch(r"pane-(\d+)-(\d+)", name)
            if pane:
                root = self.workspace(sid)
                if not root or not any(item["id"] == name for item in await self.workspace_panes(sid)):
                    await socket.close()
                    return
                command = [self.tmux, "-L", root.name, "attach-session", "-E", "-t", f"%{pane[1]}"]
            elif re.fullmatch(r"[a-f0-9]{32}", name) and any(item["id"] == name for item in await self.list(sid)):
                command = [*self.command(sid), "attach-session", "-E", "-t", f"={name}"]
            else:
                await socket.close()
                return
        except (ValueError, OSError, TimeoutError):
            await socket.close()
            return
        await socket.accept()
        await bridge_pty(socket, command, self.env)


async def bridge_pty(socket, command, env):
    import pty
    import termios

    master, slave = pty.openpty()
    try:
        termios.tcsetwinsize(slave, (30, 112))
        client = await asyncio.create_subprocess_exec(
            *command, env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
        )
    except BaseException:
        os.close(master)
        raise
    finally:
        os.close(slave)
    os.set_blocking(master, False)
    loop = asyncio.get_running_loop()

    async def ready(write=False):
        signal = asyncio.Event()
        register = loop.add_writer if write else loop.add_reader
        remove = loop.remove_writer if write else loop.remove_reader
        register(master, signal.set)
        try:
            await signal.wait()
        finally:
            remove(master)

    async def output():
        while True:
            await ready()
            try:
                data = os.read(master, 32768)
            except BlockingIOError:
                continue
            if not data:
                return
            await socket.send_bytes(data)

    async def keyboard():
        while True:
            message = await socket.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("text") is not None:
                size = re.fullmatch(r"([0-9]{1,3})x([0-9]{1,3})", message["text"])
                if size:
                    cols, rows = map(int, size.groups())
                    if 2 <= cols <= 500 and 1 <= rows <= 300:
                        termios.tcsetwinsize(master, (rows, cols))
                continue
            data = memoryview(message["bytes"])
            while data:
                try:
                    data = data[os.write(master, data):]
                except BlockingIOError:
                    await ready(write=True)

    try:
        await exchange(output(), keyboard())
    finally:
        os.close(master)
        with CancelScope(shield=True):
            if client.returncode is None:
                try:
                    client.terminate()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(client.wait(), 2)
                except TimeoutError:
                    client.kill()
                    await client.wait()
            if socket.client_state.name == "CONNECTED":
                await socket.close()


async def exchange(output, keyboard):
    tasks = [asyncio.create_task(output), asyncio.create_task(keyboard)]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for job in done:
            job.result()
    except (OSError, WebSocketDisconnect):
        pass
    finally:
        for job in tasks:
            job.cancel()
        with CancelScope(shield=True):
            await asyncio.gather(*tasks, return_exceptions=True)
