"""Account quota snapshots and explicit earned reset redemption."""
import asyncio
import math
import time
from datetime import datetime

from .grok import grok_json
from .rpc import RpcError


class AccountUsageError(Exception):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def text(value):
    return value if isinstance(value, str) else None


def window(value):
    if not isinstance(value, dict) or number(value.get('usedPercent')) is None:
        return None
    return {'used_percent': value['usedPercent'], 'window_minutes': number(value.get('windowDurationMins')),
            'resets_at': number(value.get('resetsAt'))}


def snapshot(payload):
    fallback = payload.get('rateLimits')
    buckets = payload.get('rateLimitsByLimitId')
    if not isinstance(buckets, dict) or not buckets:
        buckets = {'codex': fallback} if isinstance(fallback, dict) and fallback else {}
    limits, plan = [], None
    for key, bucket in buckets.items():
        if not isinstance(bucket, dict):
            continue
        limit_id = text(bucket.get('limitId')) or key
        plan = plan or text(bucket.get('planType'))
        credits = bucket.get('credits')
        if isinstance(credits, dict) and type(credits.get('hasCredits')) is bool and type(credits.get('unlimited')) is bool:
            credits = {'has_credits': credits['hasCredits'], 'unlimited': credits['unlimited'], 'balance': text(credits.get('balance'))}
        else:
            credits = None
        limits.append({'id': limit_id, 'name': text(bucket.get('limitName')) or ('Codex' if limit_id == 'codex' else limit_id),
                       'primary': window(bucket.get('primary')), 'secondary': window(bucket.get('secondary')), 'credits': credits})
    if plan is None and isinstance(fallback, dict):
        plan = text(fallback.get('planType'))
    summary = payload.get('rateLimitResetCredits')
    reset_credits = None
    if isinstance(summary, dict) and type(summary.get('availableCount')) is int and summary['availableCount'] >= 0:
        rows = summary.get('credits')
        details = None
        if isinstance(rows, list):
            details = [{'id': row['id'], 'title': text(row.get('title')), 'expires_at': number(row.get('expiresAt'))}
                       for row in rows if isinstance(row, dict) and isinstance(row.get('id'), str) and row.get('status') == 'available']
        reset_credits = {'available_count': summary['availableCount'], 'credits': details}
    return {'status': 'available' if limits or reset_credits is not None else 'unavailable', 'plan_type': plan,
            'limits': limits, 'reset_credits': reset_credits, 'checked_at': time.time()}


class AccountUsage:
    provider_name = 'Codex'
    read_timeout = 8

    async def read(self):
        return snapshot(await self.service.rpc.call('account/rateLimits/read', {}))

    def __init__(self, service):
        self.service = service
        self.cached = None
        self.at = 0
        self.version = 0
        self.pending = None
        self.consume_lock = asyncio.Lock()

    def invalidate(self):
        self.cached = None
        self.version += 1

    def observe(self, message):
        if message.get('method') in {'account/rateLimits/updated', 'account/updated'}:
            self.invalidate()

    async def get(self, refresh=False):
        if not refresh and self.cached is not None and time.monotonic() - self.at < 60:
            return self.cached
        if self.pending is None or self.pending.done():
            self.pending = asyncio.create_task(self._read())
        pending = self.pending
        try:
            return await asyncio.shield(pending)
        finally:
            if pending.done() and self.pending is pending:
                self.pending = None

    async def _read(self):
        result = {'status': 'unavailable', 'plan_type': None, 'limits': [], 'reset_credits': None,
                  'message': f'Plan usage is unavailable from the {self.provider_name} runtime.'}
        try:
            async with asyncio.timeout(self.read_timeout):
                for _ in range(2):
                    version = self.version
                    data = await self.read()
                    if version == self.version:
                        result = data
                        break
        except (RpcError, OSError, TimeoutError, ValueError, TypeError, AttributeError):
            pass
        result['checked_at'] = time.time()
        self.cached, self.at = result, time.monotonic()
        return result

    async def close(self):
        pending, self.pending = self.pending, None
        if pending is not None:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    async def consume(self, body):
        key = body.get('idempotency_key')
        if not isinstance(key, str) or not key.strip() or len(key) > 256:
            raise ValueError('idempotency_key must be a nonempty string of at most 256 characters')
        params = {'idempotencyKey': key}
        if 'credit_id' in body:
            credit_id = body['credit_id']
            if not isinstance(credit_id, str) or not credit_id.strip() or len(credit_id) > 1024:
                raise ValueError('credit_id must be a nonempty string of at most 1024 characters')
            params['creditId'] = credit_id
        if self.consume_lock.locked():
            raise AccountUsageError('A reset is already in progress. Wait for it to finish before trying again.', 409)
        async with self.consume_lock:
            self.invalidate()
            try:
                result = await self.service.rpc.call('account/rateLimitResetCredit/consume', params)
            except (RpcError, OSError, TimeoutError) as exc:
                self.invalidate()
                raise AccountUsageError('The reset could not be confirmed. Retry the same attempt to check its result.') from exc
            self.invalidate()
            usage = await self.get(refresh=True)
            outcome = result.get('outcome') if isinstance(result, dict) else None
            if outcome not in {'reset', 'alreadyRedeemed', 'nothingToReset', 'noCredit'}:
                raise AccountUsageError('The Codex runtime returned an unknown reset result.')
            return {'outcome': outcome, 'usage': usage}


def grok_snapshot(payload):
    if not isinstance(payload, dict) or payload.get('status') != 'ok':
        raise ValueError('The Grok CLI did not report its plan usage')
    used = number(payload.get('usedPercent'))
    resets = text(payload.get('resetsAt'))
    try:
        when = datetime.fromisoformat(resets.replace('Z', '+00:00')) if resets else None
        reset_at = when.timestamp() if when and when.tzinfo else None
    except (ValueError, OverflowError, OSError):
        reset_at = None
    period = text(payload.get('period'))
    minutes = {'daily': 1440, 'weekly': 10080}.get(period)
    limits = [{'id': 'grok', 'name': 'Grok', 'primary': {
        'used_percent': used, 'window_minutes': minutes, 'resets_at': reset_at, 'period': period,
    }, 'secondary': None, 'credits': None}] if used is not None and 0 <= used <= 100 else []
    return {'provider': 'grok', 'connection': 'connected',
            'status': 'available' if limits else 'unavailable', 'plan_type': text(payload.get('plan')),
            'limits': limits, 'reset_credits': None, 'checked_at': time.time()}


class GrokAccountUsage(AccountUsage):
    provider_name = 'Grok'
    read_timeout = 21

    async def read(self):
        unavailable = {'provider': 'grok', 'status': 'unavailable', 'plan_type': None, 'limits': [], 'reset_credits': None}
        executable = self.service.grok.executable()
        if not executable:
            return {**unavailable, 'connection': 'missing', 'message': 'Install and sign in to Grok CLI to see plan usage.'}
        try:
            return grok_snapshot(await grok_json(executable, "usage", "--json"))
        except (OSError, ValueError, TimeoutError):
            pass
        try:
            async with asyncio.timeout(5):
                account = await grok_json(executable, "whoami", "--format", "json")
        except (OSError, ValueError, TimeoutError):
            account = {}
        authenticated = account.get("isAuthenticated") if isinstance(account, dict) else None
        if authenticated is True:
            return {**unavailable, 'connection': 'connected', 'message': 'This Grok account did not report plan usage.'}
        if authenticated is False:
            return {**unavailable, 'connection': 'sign-in-required', 'message': 'Sign in through the local Grok CLI.'}
        return {**unavailable, 'connection': 'unknown', 'message': 'Grok CLI status could not be checked.'}


def compact_usage(data):
    return {**{key: data[key] for key in ('status', 'plan_type', 'checked_at')},
            'limits': [{key: limit[key] for key in ('id', 'primary', 'secondary')} for limit in data['limits']],
            'earned_resets': (data.get('reset_credits') or {}).get('available_count'),
            **({'message': data['message']} if data.get('message') else {})}
