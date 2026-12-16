import io
from contextlib import redirect_stdout
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import unittest

PKG_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PKG_DIR))
import common  # noqa: E402
import front_proxy  # noqa: E402
import origin_host  # noqa: E402


class TestHostAndFrontRender(unittest.TestCase):
    def test_full_multi_team_origin_and_front_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix='tg-e2e-') as tmp:
            root = Path(tmp)
            origin_root = root / 'origin'
            front_root = root / 'front'

            # 1. Initialize shared overseas host
            rc = origin_host.main([
                'init-host', '--root', str(origin_root),
                '--public-host', '203.0.113.10', '--https-port', '8443', '--render-only',
            ])
            self.assertEqual(rc, 0)
            self.assertTrue((origin_root / 'ca-private' / 'ca.key').is_file())
            self.assertTrue((origin_root / 'tls' / 'ca.crt').is_file())
            self.assertFalse((origin_root / 'tls' / 'ca.key').exists())
            infra_compose_yml = (origin_root / 'docker-compose.yml').read_text(encoding='utf-8')
            self.assertIn('./postgres_data:/var/lib/postgresql', infra_compose_yml)
            self.assertNotIn('PGDATA:', infra_compose_yml)
            self.assertIn('cpus: 1.0', infra_compose_yml)
            default_conf = (origin_root / 'nginx' / 'conf.d' / '00-default.conf').read_text(encoding='utf-8')
            self.assertIn('ssl_verify_client on;', default_conf)
            self.assertIn('return 444;', default_conf)
            self.assertIn('map $http_x_forwarded_proto $forwarded_proto', default_conf)
            self.assertIn('gzip on;', default_conf)
            self.assertIn('text/javascript', default_conf)
            self.assertNotIn('text/event-stream', default_conf)

            # 2. Provision wcan with custom admin email + random password, plus dpad
            rc = origin_host.main([
                'add-team', '--root', str(origin_root),
                '--team', 'wcan', '--admin-email', 'leader@wcan.example', '--render-only',
            ])
            self.assertEqual(rc, 0)
            rc = origin_host.main([
                'add-team', '--root', str(origin_root),
                '--team', 'dpad', '--render-only',
            ])
            self.assertEqual(rc, 0)

            wcan_env = (origin_root / 'teams' / 'wcan' / '.env').read_text(encoding='utf-8')
            self.assertIn('ADMIN_EMAIL=leader@wcan.example', wcan_env)
            self.assertIn('REDIS_DB=0', wcan_env)
            self.assertIn('DATABASE_DBNAME=sub2api_wcan', wcan_env)
            self.assertIn('TOKEN_REFRESH_ENABLED=true', wcan_env)
            self.assertIn('USAGE_CLEANUP_ENABLED=true', wcan_env)
            self.assertIn('GOMEMLIMIT=300MiB', wcan_env)
            self.assertIn('SUB2API_IMAGE=ghcr.io/wei-shaw/sub2api:0.2.27', wcan_env)
            wcan_compose = (origin_root / 'teams' / 'wcan' / 'docker-compose.yml').read_text(encoding='utf-8')
            self.assertIn('mem_limit: 384m', wcan_compose)
            self.assertIn('memswap_limit: 512m', wcan_compose)
            self.assertIn('cpus: 0.5', wcan_compose)
            self.assertIn('pids_limit: 256', wcan_compose)
            dpad_env = (origin_root / 'teams' / 'dpad' / '.env').read_text(encoding='utf-8')
            self.assertIn('REDIS_DB=1', dpad_env)

            # Verify client.key is NOT inside Nginx-mounted tls/teams/wcan
            self.assertFalse((origin_root / 'tls' / 'teams' / 'wcan' / 'client.key').exists())
            self.assertTrue((origin_root / 'tls' / 'teams' / 'wcan' / 'server.crt').is_file())
            if os.name != 'nt':
                self.assertEqual(stat.S_IMODE((origin_root / 'teams' / 'wcan' / 'credentials.local.txt').stat().st_mode), 0o600)

            wcan_nginx = (origin_root / 'nginx' / 'conf.d' / 'team-wcan.conf').read_text(encoding='utf-8')
            self.assertIn('server_name wcan-gateway.internal;', wcan_nginx)
            self.assertIn('CN=wcan-front-proxy', wcan_nginx)
            self.assertIn('resolver 127.0.0.11 valid=10s ipv6=off;', wcan_nginx)
            self.assertIn('proxy_buffering off;', wcan_nginx)

            wcan_sql = (origin_root / 'teams' / 'wcan' / 'provision.sql').read_text(encoding='utf-8')
            self.assertIn('REVOKE ALL ON DATABASE sub2api_wcan FROM PUBLIC;', wcan_sql)

            # 3. Front-proxy rejects reserved port 4001 unless --allow-reserved is passed
            rc_bad = front_proxy.main([
                'init-front', '--root', str(front_root),
                '--external-host', '198.51.100.16', '--dacs-host', '203.0.113.192',
                '--api-port', '4001', '--render-only',
            ])
            self.assertNotEqual(rc_bad, 0)

            # 4. Initialize GPU front-proxy on 4001 with legacy fallback
            rc = front_proxy.main([
                'init-front', '--root', str(front_root),
                '--external-host', '198.51.100.16', '--dacs-host', '203.0.113.192',
                '--api-port', '4001', '--allow-reserved',
                '--legacy-upstream', 'http://host.docker.internal:14001',
                '--render-only',
            ])
            self.assertEqual(rc, 0)
            api_main = (front_root / 'api' / 'conf.d' / 'default.conf').read_text(encoding='utf-8')
            self.assertIn('proxy_pass http://host.docker.internal:14001;', api_main)
            self.assertIn('include /etc/nginx/routes.d/team-*.inc;', api_main)
            self.assertIn('gzip on;', api_main)
            self.assertIn('application/json', api_main)
            self.assertNotIn('text/event-stream', api_main)

            # 5. Attach wcan on admin port 4011 and verify Win + Mac onboarding snippet
            wcan_handoff = origin_root / 'handoffs' / 'wcan-front-handoff.tar.gz'
            dpad_handoff = origin_root / 'handoffs' / 'dpad-front-handoff.tar.gz'
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = front_proxy.main([
                    'attach', '--root', str(front_root),
                    '--handoff', str(wcan_handoff), '--admin-port', '4011', '--render-only',
                ])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn('http://198.51.100.16:4001/wcan/v1', out)
            self.assertIn('http://203.0.113.192:4001/wcan/v1', out)
            self.assertIn('install.sh', out)
            self.assertIn('install.ps1', out)
            self.assertIn('install.cmd', out)
            self.assertIn('ANTHROPIC_BASE_URL=http://198.51.100.16:4001/wcan', out)

            upstream_conf = (front_root / 'api' / 'conf.d' / 'upstream-wcan.conf').read_text(encoding='utf-8')
            self.assertIn('upstream team_upstream_wcan', upstream_conf)
            self.assertIn('server 203.0.113.10:8443 max_fails=0;', upstream_conf)
            self.assertIn('keepalive 64;', upstream_conf)
            route_inc = (front_root / 'api' / 'routes.d' / 'team-wcan.inc').read_text(encoding='utf-8')
            self.assertIn('location ~* ^/wcan/(admin|api/v1/admin)(/|$)', route_inc)
            self.assertIn('location /wcan/ {', route_inc)
            self.assertNotIn('location ^~ /wcan/', route_inc)
            self.assertIn('return 403;', route_inc)
            self.assertIn('rewrite ^/wcan(/.*)$ $1 break;', route_inc)
            self.assertIn('proxy_pass https://team_upstream_wcan;', route_inc)
            self.assertIn('proxy_ssl_session_reuse on;', route_inc)
            self.assertIn('proxy_ssl_verify on;', route_inc)
            self.assertIn('proxy_ssl_name wcan-gateway.internal;', route_inc)
            self.assertIn('proxy_set_header Host wcan-gateway.internal;', route_inc)
            admin_conf = (front_root / 'teams' / 'wcan' / 'conf.d' / 'default.conf').read_text(encoding='utf-8')
            self.assertIn('gzip on;', admin_conf)
            self.assertIn('text/javascript', admin_conf)
            self.assertNotIn('text/event-stream', admin_conf)
            self.assertIn('proxy_cache_path /tmp/nginx-assets-cache', admin_conf)
            self.assertIn('location ^~ /assets/', admin_conf)
            self.assertIn('proxy_buffering on;', admin_conf)
            self.assertIn('X-Cache-Status', admin_conf)

            # 6. Port collision rejected when attaching dpad on same 4011; succeeds on 4012
            rc_dup = front_proxy.main([
                'attach', '--root', str(front_root),
                '--handoff', str(dpad_handoff), '--admin-port', '4011', '--render-only',
            ])
            self.assertNotEqual(rc_dup, 0)
            rc = front_proxy.main([
                'attach', '--root', str(front_root),
                '--handoff', str(dpad_handoff), '--admin-port', '4012', '--render-only',
            ])
            self.assertEqual(rc, 0)

            # 7. Batch switch all teams to shared GA port + clear legacy fallback
            rc = front_proxy.main([
                'update-upstream', '--root', str(front_root),
                '--all', '--upstream', '198.51.100.99:9880', '--render-only',
            ])
            self.assertEqual(rc, 0)
            for t in ('wcan', 'dpad'):
                self.assertIn(
                    'server 198.51.100.99:9880 max_fails=0;',
                    (front_root / 'api' / 'conf.d' / 'upstream-{}.conf'.format(t)).read_text(encoding='utf-8'),
                )
                self.assertIn(
                    'server 198.51.100.99:9880 max_fails=0;',
                    (front_root / 'teams' / t / 'conf.d' / 'default.conf').read_text(encoding='utf-8'),
                )

            rc = front_proxy.main([
                'set-legacy-upstream', '--root', str(front_root), '--clear', '--render-only',
            ])
            self.assertEqual(rc, 0)
            api_main_cleared = (front_root / 'api' / 'conf.d' / 'default.conf').read_text(encoding='utf-8')
            self.assertIn('return 404;', api_main_cleared)
            self.assertNotIn('14001', api_main_cleared)

            # 8. Rotate wcan certs on origin and apply on front-proxy (preserving tls dir inode for Docker bind mount)
            tls_dir = front_root / 'teams' / 'wcan' / 'tls'
            old_tls_ino = tls_dir.stat().st_ino
            old_fp = common.inspect_cert(tls_dir / 'client.crt')['fingerprint_sha256']
            rc = origin_host.main(['rotate-certs', '--root', str(origin_root), '--team', 'wcan', '--render-only'])
            self.assertEqual(rc, 0)
            rc = front_proxy.main([
                'rotate-certs', '--root', str(front_root),
                '--team', 'wcan', '--handoff', str(wcan_handoff), '--render-only',
            ])
            self.assertEqual(rc, 0)
            new_fp = common.inspect_cert(tls_dir / 'client.crt')['fingerprint_sha256']
            self.assertNotEqual(old_fp, new_fp)
            self.assertEqual(tls_dir.stat().st_ino, old_tls_ino)

            # 9. Detach & remove dpad, verify Redis slot 1 is released and reused
            rc = front_proxy.main(['detach', '--root', str(front_root), '--team', 'dpad', '--render-only'])
            self.assertEqual(rc, 0)
            self.assertFalse((front_root / 'api' / 'routes.d' / 'team-dpad.inc').exists())
            self.assertFalse((front_root / 'api' / 'conf.d' / 'upstream-dpad.conf').exists())
            self.assertTrue((front_root / 'api' / 'routes.d' / 'team-wcan.inc').exists())

            rc = origin_host.main(['remove-team', '--root', str(origin_root), '--team', 'dpad', '--render-only'])
            self.assertEqual(rc, 0)
            rc = origin_host.main(['add-team', '--root', str(origin_root), '--team', 'ecube', '--render-only'])
            self.assertEqual(rc, 0)
            ecube_env = (origin_root / 'teams' / 'ecube' / '.env').read_text(encoding='utf-8')
            self.assertIn('REDIS_DB=1', ecube_env)

    def test_multi_region_prefix_and_custom_infra_sizing(self):
        with tempfile.TemporaryDirectory(prefix='tg-tokyo-') as tmp:
            root = Path(tmp)
            origin_root = root / 'origin-tokyo'
            front_root = root / 'front-tokyo'

            rc = origin_host.main([
                'init-host', '--root', str(origin_root),
                '--public-host', '203.0.113.20', '--https-port', '8443',
                '--pg-mem-limit', '1024m', '--pg-memswap-limit', '1536m',
                '--pg-cpus', '1.5', '--pg-shared-buffers', '256MB', '--pg-max-connections', '120',
                '--redis-mem-limit', '192m', '--redis-cpus', '0.25', '--redis-maxmemory', '144mb',
                '--nginx-mem-limit', '128m', '--nginx-cpus', '1.0',
                '--render-only',
            ])
            self.assertEqual(rc, 0)
            infra_yml = (origin_root / 'docker-compose.yml').read_text(encoding='utf-8')
            self.assertIn('mem_limit: 1024m', infra_yml)
            self.assertIn('max_connections=120', infra_yml)
            self.assertIn('shared_buffers=256MB', infra_yml)
            self.assertIn('--maxmemory\n      - 144mb', infra_yml)

            rc = origin_host.main([
                'add-team', '--root', str(origin_root), '--team', 'bd', '--render-only',
            ])
            self.assertEqual(rc, 0)

            rc = front_proxy.main([
                'init-front', '--root', str(front_root),
                '--external-host', '198.51.100.16', '--dacs-host', '203.0.113.192',
                '--api-port', '4000', '--allow-reserved',
                '--instance-prefix', 'tokyo',
                '--legacy-upstream', 'http://host.docker.internal:14000',
                '--render-only',
            ])
            self.assertEqual(rc, 0)
            api_compose = (front_root / 'api' / 'docker-compose.yml').read_text(encoding='utf-8')
            self.assertIn('container_name: team-gw-front-api-tokyo', api_compose)

            rc = front_proxy.main([
                'attach', '--root', str(front_root),
                '--handoff', str(origin_root / 'handoffs' / 'bd-front-handoff.tar.gz'),
                '--admin-port', '4014', '--render-only',
            ])
            self.assertEqual(rc, 0)
            admin_compose = (front_root / 'teams' / 'bd' / 'docker-compose.yml').read_text(encoding='utf-8')
            self.assertIn('container_name: tokyo-bd-admin-proxy', admin_compose)

    def test_no_private_ips_or_secrets_in_tracked_files(self):
        ipv4_re = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
        allowed_ips = {'0.0.0.0', '127.0.0.1', '127.0.0.11', '10.0.0.0', '172.16.0.0', '192.168.0.0'}
        allowed_prefixes = ('192.0.2.', '198.51.100.', '203.0.113.')
        secret_patterns = [
            re.compile(r'sk-[A-Za-z0-9]{16,}'),
            re.compile(r'BEGIN [A-Z0-9 ]*PRIVATE KEY'),
        ]
        for path in PKG_DIR.rglob('*'):
            if not path.is_file() or '__pycache__' in path.parts:
                continue
            text = path.read_text(encoding='utf-8', errors='ignore')
            for ip in ipv4_re.findall(text):
                if ip in allowed_ips or any(ip.startswith(pfx) for pfx in allowed_prefixes):
                    continue
                self.fail('Non-documentation IPv4 {!r} found in {}'.format(ip, path))
            for pat in secret_patterns:
                if path.name == 'test_host_and_front_render.py':
                    continue
                self.assertIsNone(pat.search(text), 'Secret pattern {!r} found in {}'.format(pat.pattern, path))


if __name__ == '__main__':
    unittest.main()
