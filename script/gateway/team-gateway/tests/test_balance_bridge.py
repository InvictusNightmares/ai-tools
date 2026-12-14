from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
import threading
import unittest
import urllib.error
import urllib.request

PKG_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PKG_DIR))
import balance_bridge  # noqa: E402
import common  # noqa: E402


class _FakePoolHandler(BaseHTTPRequestHandler):
    responses = {}

    def log_message(self, _fmt, *_args):
        pass

    def do_GET(self):
        if self.path != '/v1/usage':
            self.send_response(404)
            self.end_headers()
            return
        auth = self.headers.get('Authorization', '')
        status, payload = self.responses.get(auth, (401, {'error': {'message': 'invalid key'}}))
        raw = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class TestBalanceBridge(unittest.TestCase):
    def test_usage_to_deepseek_balance_modes(self):
        # Quota-limited key (matches live Sub2API /v1/usage shape)
        out = balance_bridge.usage_to_deepseek_balance({
            'isValid': True,
            'mode': 'quota_limited',
            'status': 'active',
            'unit': 'USD',
            'remaining': 30,
            'quota': {'limit': 30, 'used': 5.25, 'remaining': 24.75, 'unit': 'USD'},
        })
        self.assertTrue(out['is_available'])
        self.assertEqual(out['balance_infos'], [{
            'currency': 'USD',
            'total_balance': '24.75',
            'granted_balance': '0.00',
            'topped_up_balance': '24.75',
        }])

        # Exhausted quota -> is_available False
        zero = balance_bridge.usage_to_deepseek_balance({
            'isValid': True,
            'mode': 'quota_limited',
            'status': 'active',
            'quota': {'limit': 30, 'used': 30, 'remaining': 0, 'unit': 'USD'},
        })
        self.assertFalse(zero['is_available'])
        self.assertEqual(zero['balance_infos'][0]['total_balance'], '0.00')

        # Currency + multiplier conversion (optional CNY display)
        cny = balance_bridge.usage_to_deepseek_balance(
            {'isValid': True, 'status': 'active', 'remaining': 10.0, 'unit': 'USD'},
            currency_override='CNY',
            rate_multiplier=6.8,
        )
        self.assertTrue(cny['is_available'])
        self.assertEqual(cny['balance_infos'][0]['currency'], 'CNY')
        self.assertEqual(cny['balance_infos'][0]['total_balance'], '68.00')

        # Disabled key -> is_available False even with positive balance
        disabled = balance_bridge.usage_to_deepseek_balance({
            'isValid': False,
            'status': 'disabled',
            'remaining': 50.0,
            'unit': 'USD',
        })
        self.assertFalse(disabled['is_available'])

    def test_http_end_to_end_and_isolation(self):
        _FakePoolHandler.responses = {
            'Bearer fake-team-a': (200, {
                'isValid': True,
                'mode': 'quota_limited',
                'status': 'active',
                'remaining': 30,
                'unit': 'USD',
                'quota': {'limit': 30, 'used': 0, 'remaining': 30, 'unit': 'USD'},
            }),
            'Bearer fake-team-b': (200, {
                'isValid': True,
                'mode': 'balance',
                'status': 'active',
                'remaining': 12.5,
                'unit': 'USD',
            }),
        }
        upstream = HTTPServer(('127.0.0.1', 0), _FakePoolHandler)
        up_port = upstream.server_address[1]
        up_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        up_thread.start()

        bridge = balance_bridge.build_server('127.0.0.1', 0, 'http://127.0.0.1:{}'.format(up_port))
        br_port = bridge.server_address[1]
        br_thread = threading.Thread(target=bridge.serve_forever, daemon=True)
        br_thread.start()

        try:
            # Healthz
            with urllib.request.urlopen('http://127.0.0.1:{}/healthz'.format(br_port), timeout=5) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual(r.read().decode('utf-8'), 'ok\n')

            # Missing auth -> 401
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen('http://127.0.0.1:{}/user/balance'.format(br_port), timeout=5)
            self.assertEqual(ctx.exception.code, 401)
            ctx.exception.close()

            # Team A & Team B get strictly isolated balances on both /user/balance and /v1/user/balance
            for path, token, expected in (
                ('/user/balance', 'Bearer fake-team-a', '30.00'),
                ('/v1/user/balance', 'Bearer fake-team-b', '12.50'),
            ):
                req = urllib.request.Request(
                    'http://127.0.0.1:{}{}'.format(br_port, path),
                    headers={'Authorization': token},
                )
                with urllib.request.urlopen(req, timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    body = json.loads(r.read().decode('utf-8'))
                    self.assertTrue(body['is_available'])
                    self.assertEqual(body['balance_infos'][0]['total_balance'], expected)
                    self.assertEqual(body['balance_infos'][0]['currency'], 'USD')

            # Invalid key passes through 401 from upstream
            req_bad = urllib.request.Request(
                'http://127.0.0.1:{}/user/balance'.format(br_port),
                headers={'Authorization': 'Bearer invalid-key'},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
                urllib.request.urlopen(req_bad, timeout=5)
            self.assertEqual(ctx_bad.exception.code, 401)
            ctx_bad.exception.close()
        finally:
            bridge.shutdown()
            bridge.server_close()
            upstream.shutdown()
            upstream.server_close()

    def test_bridge_templates_render(self):
        compose_yml = common.render_template('host-balance-bridge-compose.yml.tmpl', {
            'PYTHON_IMAGE': 'python:3.12-alpine',
            'POOL_UPSTREAM_URL': 'http://sub2api-cn-model-pool:8080',
            'BRIDGE_CURRENCY': '',
            'BRIDGE_RATE_MULTIPLIER': '1.0',
        })
        self.assertIn('container_name: team-gw-balance-bridge', compose_yml)
        self.assertIn('read_only: true', compose_yml)
        self.assertIn('UPSTREAM_BASE_URL: "http://sub2api-cn-model-pool:8080"', compose_yml)

        nginx_conf = common.render_template('host-nginx-pool-bridge.conf.tmpl', {
            'BRIDGE_NGINX_PORT': 18088,
            'POOL_UPSTREAM_URL': 'http://sub2api-cn-model-pool:8080',
        })
        self.assertIn('listen 18088;', nginx_conf)
        self.assertIn('location = /user/balance', nginx_conf)
        self.assertIn('proxy_buffering off;', nginx_conf)
        self.assertIn('http://sub2api-cn-model-pool:8080', nginx_conf)


if __name__ == '__main__':
    unittest.main()
