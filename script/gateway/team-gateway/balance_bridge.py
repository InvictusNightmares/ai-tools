#!/usr/bin/env python3
"""Lightweight internal /user/balance adapter for Sub2API multi-tenant pools.

Translates DeepSeek-style ``GET /user/balance`` (and ``GET /v1/user/balance``)
into an authenticated ``GET <UPSTREAM_BASE_URL>/v1/usage`` call using the
caller's own ``Authorization`` header, then formats the key's remaining quota
or wallet balance into DeepSeek's ``balance_infos`` JSON schema.

Security boundary:
- Never touches PostgreSQL or admin credentials.
- Forwards ONLY the caller's own API key, so each downstream team instance only
  ever sees its own allocated quota/balance.
- Never logs API keys or Authorization headers.
"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import signal
from socketserver import ThreadingMixIn
import sys
import urllib.error
import urllib.request


DEFAULT_LISTEN_HOST = '0.0.0.0'
DEFAULT_LISTEN_PORT = 18089
DEFAULT_UPSTREAM_BASE_URL = 'http://sub2api-cn-model-pool:8080'
DEFAULT_UPSTREAM_TIMEOUT = 5.0


class _ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _to_float(val):
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def usage_to_deepseek_balance(usage_payload, currency_override='', rate_multiplier=1.0):
    """Convert Sub2API ``/v1/usage`` JSON into DeepSeek ``/user/balance`` JSON."""
    if not isinstance(usage_payload, dict):
        raise ValueError('Upstream /v1/usage response must be a JSON object')

    is_valid = bool(usage_payload.get('isValid', True))
    status = str(usage_payload.get('status') or 'active').strip().lower()
    mode = str(usage_payload.get('mode') or '').strip().lower()
    quota = usage_payload.get('quota') if isinstance(usage_payload.get('quota'), dict) else {}
    sub = usage_payload.get('subscription') if isinstance(usage_payload.get('subscription'), dict) else {}

    remaining = _to_float(quota.get('remaining'))
    if remaining is None:
        remaining = _to_float(usage_payload.get('remaining'))
    if remaining is None:
        remaining = _to_float(usage_payload.get('balance'))
    if remaining is None:
        remaining = _to_float(sub.get('remaining'))

    if remaining is None:
        if mode == 'unlimited' and is_valid and status == 'active':
            remaining = 999999.0
        else:
            remaining = 0.0

    if remaining < 0.0:
        if mode == 'unlimited' and is_valid and status == 'active':
            remaining = 999999.0
        else:
            remaining = 0.0

    mult = _to_float(rate_multiplier)
    if mult is None or mult <= 0.0:
        mult = 1.0
    display_amount = max(0.0, remaining * mult)

    currency = str(currency_override or '').strip().upper()
    if not currency:
        currency = str(quota.get('unit') or usage_payload.get('unit') or 'USD').strip().upper()
    if not currency:
        currency = 'USD'

    is_available = is_valid and status == 'active' and display_amount > 0.0
    amount_str = '{:.2f}'.format(display_amount)
    return {
        'is_available': is_available,
        'balance_infos': [
            {
                'currency': currency,
                'total_balance': amount_str,
                'granted_balance': '0.00',
                'topped_up_balance': amount_str,
            }
        ],
    }


def fetch_upstream_usage(upstream_base_url, auth_header, timeout=DEFAULT_UPSTREAM_TIMEOUT):
    """Fetch ``<upstream_base_url>/v1/usage`` forwarding only caller auth."""
    url = upstream_base_url.rstrip('/') + '/v1/usage'
    req = urllib.request.Request(
        url,
        headers={
            'Authorization': auth_header,
            'Accept': 'application/json',
        },
        method='GET',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode('utf-8', errors='replace')
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {'error': {'message': raw[:200] or str(exc.reason), 'type': 'upstream_error'}}
        return exc.code, parsed


def make_handler(upstream_base_url, timeout=DEFAULT_UPSTREAM_TIMEOUT, currency_override='', rate_multiplier=1.0):
    class BalanceBridgeHandler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def _send_bytes(self, status_code, body_bytes, content_type='application/json; charset=utf-8'):
            self.send_response(status_code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body_bytes)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(body_bytes)

        def _send_json(self, status_code, payload):
            raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self._send_bytes(status_code, raw, 'application/json; charset=utf-8')

        def log_message(self, fmt, *args):
            # Log path/status only; never log Authorization headers or keys.
            sys.stdout.write('[balance-bridge] %s - %s\n' % (self.address_string(), fmt % args))
            sys.stdout.flush()

        def do_GET(self):
            path = self.path.split('?', 1)[0]
            if path == '/healthz':
                self._send_bytes(200, b'ok\n', 'text/plain; charset=utf-8')
                return

            if path not in ('/user/balance', '/v1/user/balance'):
                self._send_json(404, {'error': {'message': 'not found', 'type': 'not_found_error'}})
                return

            auth = (self.headers.get('Authorization') or '').strip()
            if not auth:
                self._send_json(401, {'error': {'message': 'missing Authorization header', 'type': 'authentication_error'}})
                return

            try:
                status, data = fetch_upstream_usage(upstream_base_url, auth, timeout=timeout)
            except Exception as exc:
                self._send_json(502, {'error': {'message': 'upstream usage fetch failed: ' + type(exc).__name__, 'type': 'upstream_error'}})
                return

            if status != 200:
                self._send_json(status, data)
                return

            try:
                translated = usage_to_deepseek_balance(
                    data,
                    currency_override=currency_override,
                    rate_multiplier=rate_multiplier,
                )
            except Exception as exc:
                self._send_json(502, {'error': {'message': 'invalid upstream usage payload: ' + str(exc), 'type': 'upstream_error'}})
                return

            self._send_json(200, translated)

    return BalanceBridgeHandler


def build_server(host, port, upstream_base_url, timeout=DEFAULT_UPSTREAM_TIMEOUT, currency_override='', rate_multiplier=1.0):
    handler = make_handler(
        upstream_base_url=upstream_base_url,
        timeout=timeout,
        currency_override=currency_override,
        rate_multiplier=rate_multiplier,
    )
    return _ThreadingHTTPServer((host, int(port)), handler)


def main():
    host = os.environ.get('BRIDGE_LISTEN_HOST', DEFAULT_LISTEN_HOST)
    port = int(os.environ.get('BRIDGE_LISTEN_PORT', str(DEFAULT_LISTEN_PORT)))
    upstream = os.environ.get('UPSTREAM_BASE_URL', DEFAULT_UPSTREAM_BASE_URL)
    timeout = float(os.environ.get('UPSTREAM_TIMEOUT_SEC', str(DEFAULT_UPSTREAM_TIMEOUT)))
    currency = os.environ.get('BRIDGE_CURRENCY', '')
    rate_mult = float(os.environ.get('BRIDGE_RATE_MULTIPLIER', '1.0'))

    srv = build_server(
        host=host,
        port=port,
        upstream_base_url=upstream,
        timeout=timeout,
        currency_override=currency,
        rate_multiplier=rate_mult,
    )

    def _shutdown(_signum, _frame):
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    sys.stdout.write('[balance-bridge] listening on %s:%d -> %s/v1/usage\n' % (host, port, upstream.rstrip('/')))
    sys.stdout.flush()
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == '__main__':
    main()
