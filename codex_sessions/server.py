"""Loopback HTTP adapter for the agent gateway and bundled dashboard."""
import asyncio
import json
import secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route, Mount, WebSocketRoute

from .terminals import Terminals
from starlette.staticfiles import StaticFiles

from .gateway import Gateway
from .rpc import RpcError
from .file_links import FileLinkError
from .context_usage import ContextUsage, pending_grok_usage
from .account_usage import AccountUsageError
from .session_stream import session_events


def _path_message(item, paths):
    links = []
    for path in paths:
        if not isinstance(path, str) or not path or len(path) > 4096 or "\n" in path or "\x00" in path:
            continue
        name = path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or path
        links.append(f"[{name}]({path})")
    if not links:
        return None
    message = {"id": item["id"] + ":file", "type": "agentMessage", "text": "\n".join(links[:20])}
    if isinstance(item.get("turn_id"), str):
        message["turn_id"] = item["turn_id"]
    return message


def source_items(items, *, include_changes=True):
    """Keep source and change evidence without returning commands, reasoning, or raw tool payloads."""
    def citations(values):
        result = []
        for value in values if isinstance(values, list) else []:
            if not isinstance(value, dict):
                continue
            citation = {key: value[key] for key in ("url", "title") if isinstance(value.get(key), str)}
            if isinstance(value.get("url_citation"), dict):
                citation["url_citation"] = {key: value["url_citation"][key] for key in ("url", "title")
                                            if isinstance(value["url_citation"].get(key), str)}
            if citation:
                result.append(citation)
        return result

    def public_content(value):
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            return [public_content(block) for block in value if isinstance(block, (str, dict, list))]
        if not isinstance(value, dict):
            return {}
        result = {key: public_content(value[key]) for key in ("text", "content") if key in value}
        for key in ("citations", "annotations"):
            if found := citations(value.get(key)):
                result[key] = found
        return result

    result = []
    for item in items:
        record = item.get("record", item)
        kind = record.get("type")
        if kind == "fileChange" and not include_changes:
            link = _path_message(item, [change.get("path") for change in record.get("changes") or [] if isinstance(change, dict)])
            if link:
                result.append(link)
            continue
        if not include_changes and kind == "turn":
            continue
        public = kind in ("userMessage", "agentMessage", "plan") or kind == "message" and record.get("role") in ("user", "assistant")
        source = {"id": item["id"], "type": kind}
        if isinstance(item.get("turn_id"), str):
            source["turn_id"] = item["turn_id"]
        if kind == "turn":
            source.update({key: item[key] for key in ("status", "diff", "workspace_diff", "workspace_warning") if isinstance(item.get(key), str)})
        if kind == "fileChange":
            if isinstance(record.get("status"), str):
                source["status"] = record["status"]
            source["changes"] = []
            for change in record.get("changes", []) if isinstance(record.get("changes"), list) else []:
                if not isinstance(change, dict) or not all(isinstance(change.get(key), str) for key in ("path", "diff")):
                    continue
                projected = {key: change[key] for key in ("path", "diff")}
                if isinstance(change.get("kind"), dict):
                    projected["kind"] = {key: change["kind"][key] for key in ("type", "move_path") if isinstance(change["kind"].get(key), str)}
                source["changes"].append(projected)
        if kind == "message":
            source["role"] = record.get("role")
        for key in ("attachments", "images"):
            files = []
            for owner in ([item, record] if item is not record else [item]):
                for artifact in owner.get(key, []) if isinstance(owner.get(key), list) else []:
                    if isinstance(artifact, dict) and all(isinstance(artifact.get(field), str) for field in ("id", "name", "content_url")):
                        files.append({field: artifact[field] for field in ("id", "name", "content_url", "mime", "kind", "size", "characters", "pages", "image_count", "status", "summary", "source_path") if field in artifact})
            if files:
                source[key] = files
        if source.get("images"):
            source.update({key: record[key] for key in ("path", "savedPath") if isinstance(record.get(key), str)})
        if public:
            source.update({key: public_content(record[key]) for key in ("text", "content") if key in record})
        if public or kind == "webSearch":
            for key in ("citations", "annotations"):
                if found := citations(record.get(key)):
                    source[key] = found
        if kind == "webSearch":
            action = record.get("action")
            if isinstance(action, dict) and isinstance(action.get("url"), str):
                source["action"] = {"url": action["url"]}
            source["results"] = [{key: entry[key] for key in ("url", "link", "title") if isinstance(entry.get(key), str)}
                                 for entry in record.get("results", []) if isinstance(entry, dict)] if isinstance(record.get("results"), list) else []
        paths = record.get("public_paths")
        if isinstance(paths, list) and (link := _path_message(item, paths)):
            result.append(link)
        if kind == "turn" or source.keys() - {"id", "type", "role", "turn_id"}:
            for key in ("timestamp", "_started_at", "startedAtMs", "_completed_at", "completedAtMs"):
                value = item.get(key, record.get(key))
                if type(value) in (int, float) or isinstance(value, str) and len(value) <= 64:
                    source[key] = value
            result.append(source)
        if include_changes and kind == "fileChange":
            link = _path_message(item, [change.get("path") for change in record.get("changes") or [] if isinstance(change, dict)])
            if link:
                result.append(link)
    return result


def create_app(home, socket, data_dir, port=8766, *, codex_token_file=None):
    service = Gateway(Path(home), socket, Path(data_dir), codex_token_file=codex_token_file)
    service.protocol.port = port
    terminals = Terminals(service)
    context_usage = ContextUsage(service.history, service.details.token_usage)

    @asynccontextmanager
    async def lifespan(app):
        async with service.running():
            yield

    async def api(request: Request):
        try:
            path = request.url.path
            session_id = request.path_params.get("session_id")
            if path == "/api/setup":
                return JSONResponse({"default_cwd": str(Path.home()), "config": {"mcpServers": {"claudex": {"type": "stdio", "command": sys.executable,
                    "args": ["-m", "codex_sessions", "mcp", "--data-dir", str(Path(data_dir).resolve())],
                    "env": {"PYTHONPATH": str(Path(__file__).resolve().parents[1])}}}}})
            if path == "/api/account/usage":
                return JSONResponse(await service.plan_usage(request.query_params.get("provider", "codex"), refresh=request.query_params.get("refresh") == "1"))
            if path == "/api/models":
                return JSONResponse(await service.protocol.dispatch("models.list", {"refresh": request.query_params.get("refresh") == "1"}))
            if request.method == "POST":
                if int(request.headers.get("content-length", "0")) > 36 * 1024 * 1024:
                    return JSONResponse({"error": "Message too large"}, 413)
                if request.headers.get("content-type", "").split(";")[0] != "application/json":
                    return JSONResponse({"error": "JSON required"}, 415)
                if path.startswith("/api/mcp/") or path == "/api/protocol":
                    if not secrets.compare_digest(request.headers.get("x-codex-token", ""), service.token):
                        return JSONResponse({"error": "Bridge authentication required"}, 403)
                elif request.headers.get("origin") != str(request.base_url).rstrip("/"):
                    return JSONResponse({"error": "Same-origin request required"}, 403)
                body = json.loads(await request.body())
                if not isinstance(body, dict):
                    raise ValueError("Expected a JSON object")
                if path == "/api/account/usage/reset":
                    return JSONResponse(await service.account_usage.consume(body))
                if path == "/api/protocol":
                    if body.get("protocol_version") != "1":
                        raise ValueError("Unsupported protocol_version; expected '1'")
                    return JSONResponse({"protocol_version": "1", "result": await service.protocol.dispatch(body.get("method"), body.get("params", {}))})
                if path == "/api/artifacts":
                    return JSONResponse(await service.protocol.dispatch("artifacts.put", body))
                if path.endswith("/files/preview"):
                    return JSONResponse(await service.file_links.preview(session_id, body, str(request.base_url).rstrip("/")))
                if path == "/api/agents":
                    return JSONResponse(await service.protocol.launch(body))
                if path == "/api/mcp/launch":
                    return JSONResponse(await service.launch(body))
                if path == "/api/mcp/reply":
                    session_id = body.get("threadId") or body.get("conversationId")
                    return JSONResponse(await service.reply(session_id, body.get("prompt")))
                if request.path_params.get("message_id"):
                    if path.endswith("/steer"):
                        return JSONResponse(await service.steer_queued(session_id, request.path_params["message_id"], body.get("expected_turn_id")))
                    return JSONResponse(service.cancel(session_id, request.path_params["message_id"]))
                if path.endswith("/terminals"):
                    return JSONResponse(await terminals.manage(session_id, body))
                if path.endswith("/keep-shells"):
                    return JSONResponse(await service.background_shells.set_keep(session_id, body.get("enabled")))
                if path.endswith("/model-settings"):
                    return JSONResponse(await service.session_models.set(session_id, body))
                if path.endswith("/stop"):
                    return JSONResponse(await service.protocol.dispatch("agents.stop", {"thread_id": session_id, "include_children": body.get("include_children", True)}))
                return JSONResponse(await service.send(session_id, body))
            if path == "/api/sessions":
                return JSONResponse(await service.sessions())
            if path.endswith("/details"):
                return JSONResponse(await service.details.get(session_id, refresh=request.query_params.get("refresh") == "1",
                                                              section=request.query_params.get("section", "all")))
            if path.endswith("/background-shells"):
                inventory = await service.background_shells.get(session_id)
                try:
                    panes = await terminals.tray(session_id)
                except (OSError, TimeoutError, ValueError):
                    panes = []
                return JSONResponse({**inventory, "interactive": bool(terminals.tmux), "terminals": panes,
                                     "keep": service.background_shells.keeps(session_id),
                                     "can_keep": bool(service.protocol.agent(session_id))})
            if path.endswith("/history"):
                return JSONResponse(await service.page(session_id, request.query_params.get("cursor")))
            if path.endswith("/sources"):
                inventory = request.query_params.get("view") == "inventory"
                page = await service.page(session_id, request.query_params.get("cursor"), compact=True, inventory=inventory)
                return JSONResponse({**page, "items": source_items(page["items"], include_changes=not inventory)})
            if path.endswith("/view"):
                history = await service.page(session_id, compact=True)
                session = await service.session(session_id)
                rollout_path = service.known_threads.get(session_id, {}).get("path")
                if service.grok.owns(session_id):
                    usage = await service.grok.usage_for(session_id)
                    if usage is None and session["status"] == "active":
                        usage = pending_grok_usage(history["items"])
                        if usage["estimated_tokens"] is None:
                            usage = pending_grok_usage(service.grok.recent_prompts(session_id))
                else:
                    usage = await asyncio.to_thread(context_usage.get, session_id, rollout_path)
                return JSONResponse({"session": session, "history": history, "children": service.display_children(session_id),
                                     "context_usage": usage})
            return JSONResponse(await service.session(session_id))
        except AccountUsageError as exc:
            return JSONResponse({"error": str(exc)}, exc.status)
        except FileLinkError as exc:
            return JSONResponse({"error": str(exc)}, exc.status)
        except KeyError:
            return JSONResponse({"error": "Session not found"}, 404)
        except (ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)}, 400)
        except (RpcError, OSError, TimeoutError) as exc:
            return JSONResponse({"error": str(exc)}, 503)

    async def events(request):
        stream = session_events(service.sessions, request.is_disconnected)
        return StreamingResponse(stream, media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    static = Path(__file__).parent / "static"

    async def index(request):
        return FileResponse(static / "index.html")

    async def artifact_content(request):
        try:
            artifact = service.protocol.artifacts.get(request.path_params["artifact_id"], internal=True)
            return FileResponse(artifact["path"], media_type=artifact["mime"], filename=artifact["name"], content_disposition_type="inline" if artifact["kind"] in ("image", "video") else "attachment", headers={"X-Content-Type-Options": "nosniff"})
        except ValueError:
            return JSONResponse({"error": "Attachment not found"}, 404)

    async def artifact_preview(request):
        try:
            artifact = service.protocol.artifacts.get(request.path_params["artifact_id"], internal=True)
            return JSONResponse({"name": artifact["name"], "mime": artifact["mime"], "text": artifact["text"], "summary": artifact.get("summary", ""),
                                 "images": [f"/api/artifacts/{artifact['id']}/pages/{index}" for index in range(len(artifact["image_paths"]))]})
        except ValueError:
            return JSONResponse({"error": "Attachment not found"}, 404)

    async def artifact_page(request):
        try:
            artifact = service.protocol.artifacts.get(request.path_params["artifact_id"], internal=True)
            index = int(request.path_params["index"])
            if not 0 <= index < len(artifact["image_paths"]):
                raise ValueError("Unknown page")
            page = Path(artifact["image_paths"][index]).resolve()
            if not page.is_relative_to((service.protocol.artifacts.root / artifact["id"]).resolve()):
                raise ValueError("Unknown page")
            return FileResponse(page, headers={"X-Content-Type-Options": "nosniff"})
        except (ValueError, IndexError):
            return JSONResponse({"error": "Attachment page not found"}, 404)

    routes = [Route("/api/protocol", api, methods=["POST"]), Route("/api/artifacts", api, methods=["POST"]),
              Route("/api/artifacts/{artifact_id}/content", artifact_content), Route("/api/agents", api, methods=["POST"]),
              Route("/api/artifacts/{artifact_id}/preview", artifact_preview), Route("/api/artifacts/{artifact_id}/pages/{index}", artifact_page),
              Route("/api/account/usage", api), Route("/api/account/usage/reset", api, methods=["POST"]),
              Route("/api/models", api), Route("/api/setup", api), Route("/api/sessions", api), Route("/api/sessions/{session_id}", api),
              Route("/api/sessions/{session_id}/view", api), Route("/api/sessions/{session_id}/details", api),
              Route("/api/sessions/{session_id}/background-shells", api),
              Route("/api/sessions/{session_id}/terminals", api, methods=["POST"]),
              Route("/api/sessions/{session_id}/keep-shells", api, methods=["POST"]),
              WebSocketRoute("/api/sessions/{session_id}/terminals/{terminal_id}", terminals.attach),
              Route("/api/sessions/{session_id}/sources", api),
              Route("/api/sessions/{session_id}/files/preview", api, methods=["POST"]),
              Route("/api/sessions/{session_id}/history", api), Route("/api/sessions/{session_id}/messages", api, methods=["POST"]),
              Route("/api/sessions/{session_id}/model-settings", api, methods=["POST"]),
              Route("/api/sessions/{session_id}/stop", api, methods=["POST"]),
              Route("/api/sessions/{session_id}/messages/{message_id}/cancel", api, methods=["POST"]),
              Route("/api/sessions/{session_id}/messages/{message_id}/steer", api, methods=["POST"]),
              Route("/api/mcp/launch", api, methods=["POST"]), Route("/api/mcp/reply", api, methods=["POST"]), Route("/api/events", events)]
    if (static / "assets").exists():
        routes.append(Mount("/assets", StaticFiles(directory=static / "assets")))
    routes.append(Route("/{path:path}", index))
    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "claudex.localhost"])
    app.state.service = service
    return app
