"""Native background terminals and opt-in retention while a shell is running."""
import asyncio
import time

from .rpc import RpcError


class BackgroundShells:
    def __init__(self, service):
        self.service = service
        service.db.execute("CREATE TABLE IF NOT EXISTS keep_shells (session_id TEXT PRIMARY KEY)")
        service.db.commit()

    def keeps(self, session_id):
        return self.service.db.execute("SELECT 1 FROM keep_shells WHERE session_id=?", (session_id,)).fetchone() is not None

    async def set_keep(self, session_id, enabled):
        if type(enabled) is not bool:
            raise ValueError("Choose whether to keep shells alive.")
        async with self.service.turn_locks[session_id]:
            if self.service.grok.owns(session_id) or not self.service.protocol.agent(session_id):
                raise ValueError("Only managed Codex agents support native terminal retention.")
            with self.service.db:
                if enabled:
                    self.service.db.execute("INSERT OR IGNORE INTO keep_shells VALUES (?)", (session_id,))
                else:
                    self.service.db.execute("DELETE FROM keep_shells WHERE session_id=?", (session_id,))
            self.service.thread_lifecycle.wake.set()
            return {"keep": enabled}

    async def should_retain(self, session_id):
        if not self.keeps(session_id):
            return False
        async with asyncio.timeout(3):
            page = await self.service.rpc.call("thread/backgroundTerminals/list", {"threadId": session_id, "limit": 1})
        return bool(page.get("data"))

    async def get(self, session_id):
        await self.service.session(session_id)
        result = {'status': 'available', 'source': 'thread/backgroundTerminals/list',
                  'scope': 'Background terminals reported by the connected Codex runtime for this session.',
                  'items': [], 'partial': False, 'checked_at': time.time()}
        items, cursors = {}, set()
        cursor = None
        try:
            async with asyncio.timeout(6):
                for _ in range(10):
                    page = await self.service.rpc.call('thread/backgroundTerminals/list',
                                                       {'threadId': session_id, 'limit': 100, 'cursor': cursor})
                    for item in page['data']:
                        items[item['processId']] = {key: item[key] for key in
                            ('processId', 'itemId', 'command', 'cwd', 'osPid', 'cpuPercent', 'rssKb') if key in item}
                    cursor = page.get('nextCursor')
                    if not cursor:
                        break
                    if cursor in cursors:
                        result['partial'] = True
                        break
                    cursors.add(cursor)
                else:
                    result['partial'] = True
        except (RpcError, OSError, TimeoutError, KeyError, TypeError):
            return {**result, 'status': 'unavailable',
                    'message': 'The connected runtime could not list background terminals for this session.'}
        result['items'] = list(items.values())
        if result['partial']:
            result['message'] = 'The runtime returned an incomplete background terminal list.'
        return result
