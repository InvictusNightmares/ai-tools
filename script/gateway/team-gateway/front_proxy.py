#!/usr/bin/env python3
"""Domestic GPU front-proxy manager for multi-team Sub2API gateways.

Architecture:
- Client -> GPU leg: HTTP on a single shared DACS-reachable port (e.g. 4001) routing
  each team by path prefix (/<team>/v1) with optional --legacy-upstream fallback so
  existing 4001 users experience zero disruption during transition.
- Team Admin UI: dedicated per-team intranet HTTP port (<team>-admin-proxy, e.g. 4011)
  serving Sub2API Web UI at root path '/'; /<team>/admin is blocked (403) on the shared port.
- GPU -> Overseas Origin leg: strictly encrypted HTTPS with private CA + SNI + mTLS client cert.
"""
import argparse
from pathlib import Path
import shutil
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

DEFAULT_ROOT = '/opt/team-gateways'
DEFAULT_API_PORT = 4001
INSTALLER_BASE_URL = 'https://raw.giteeusercontent.com/InvictusNightmares/ai-tools/raw/main/script/code-agent'


def state_path(root):
    return Path(root) / 'state.json'


def load_state(root):
    st = common.read_json(state_path(root))
    if not st:
        raise common.GatewayError('Front-proxy not initialized in {}; run "init-front" first.'.format(root))
    return st


def save_state(root, st):
    common.write_json(state_path(root), st, mode=0o600)


def api_container_name(st):
    return st.get('api_container_name') or 'team-gw-front-api'


def api_compose_project(st):
    return st.get('api_compose_project') or api_container_name(st)


def admin_container_name(st, team):
    prefix = st.get('admin_prefix') or ''
    return '{}{}-admin-proxy'.format(prefix, team)


def admin_compose_project(st, team):
    prefix = st.get('admin_prefix') or ''
    return 'team-admin-{}{}'.format(prefix, team)


def api_compose(root, st, *args):
    api_dir = Path(root) / 'api'
    cmd = common.detect_compose_cmd() + [
        '-p', api_compose_project(st),
        '-f', str(api_dir / 'docker-compose.yml'),
    ] + list(args)
    return common.run_cmd(cmd, timeout=180, cwd=api_dir)


def admin_compose(root, st, team, *args):
    team_dir = Path(root) / 'teams' / team
    cmd = common.detect_compose_cmd() + [
        '-p', admin_compose_project(st, team),
        '-f', str(team_dir / 'docker-compose.yml'),
    ] + list(args)
    return common.run_cmd(cmd, timeout=180, cwd=team_dir)


def reload_nginx_container(container_name):
    common.run_cmd(['docker', 'exec', container_name, 'nginx', '-t'], timeout=20)
    common.run_cmd(['docker', 'exec', container_name, 'nginx', '-s', 'reload'], timeout=20)


def wait_healthy(container_name, timeout_sec=60):
    deadline = time.time() + timeout_sec
    last = 'unknown'
    while time.time() < deadline:
        proc = common.run_cmd(
            ['docker', 'inspect', '-f', '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}', container_name],
            check=False,
            timeout=15,
        )
        last = (proc.stdout or proc.stderr or '').strip()
        if proc.returncode == 0 and last == 'healthy':
            return
        time.sleep(2)
    raise common.GatewayError('Container {} did not become healthy within {}s (last={})'.format(container_name, timeout_sec, last))


def validate_legacy_upstream(raw):
    value = str(raw or '').strip()
    if not value:
        return ''
    if not (value.startswith('http://') or value.startswith('https://')):
        raise common.GatewayError('--legacy-upstream must start with http:// or https://, got {!r}.'.format(raw))
    if any(ch.isspace() for ch in value):
        raise common.GatewayError('Invalid --legacy-upstream {!r}: whitespace not allowed.'.format(raw))
    return value.rstrip('/')


def render_api_main_conf(legacy_upstream=''):
    if legacy_upstream:
        fallback = '\n'.join([
            '        proxy_pass {};'.format(legacy_upstream),
            '        proxy_http_version 1.1;',
            '        proxy_buffering off;',
            '        proxy_request_buffering off;',
            '        proxy_connect_timeout 30s;',
            '        proxy_read_timeout 3600s;',
            '        proxy_send_timeout 3600s;',
            '        proxy_set_header Host $http_host;',
            '        proxy_set_header X-Real-IP $remote_addr;',
            '        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;',
            '        proxy_set_header Upgrade $http_upgrade;',
            '        proxy_set_header Connection $connection_upgrade;',
        ])
    else:
        fallback = '        return 404;'
    return common.render_template('front-api-main.conf.tmpl', {
        'LEGACY_FALLBACK_BLOCK': fallback,
    })


def render_team_upstream(team, upstream_host, upstream_port):
    return common.render_template('front-api-team-upstream.conf.tmpl', {
        'TEAM': team,
        'TEAM_UNDERSCORE': team.replace('-', '_'),
        'UPSTREAM_HOST': upstream_host,
        'UPSTREAM_PORT': int(upstream_port),
    })


def render_team_route(team, sni):
    return common.render_template('front-api-team-route.inc.tmpl', {
        'TEAM': team,
        'TEAM_UNDERSCORE': team.replace('-', '_'),
        'SNI_NAME': sni,
    })


def render_admin_nginx(team, sni, upstream_host, upstream_port):
    return common.render_template('front-admin-nginx.conf.tmpl', {
        'TEAM': team,
        'TEAM_UNDERSCORE': team.replace('-', '_'),
        'SNI_NAME': sni,
        'UPSTREAM_HOST': upstream_host,
        'UPSTREAM_PORT': int(upstream_port),
    })


def format_onboarding_snippet(st, team):
    info = st['teams'][team]
    ext_host = st['external_host']
    dacs_host = st['dacs_host']
    api_port = st['api_port']
    admin_port = info['admin_port']
    ext_v1 = 'http://{}:{}/{}/v1'.format(ext_host, api_port, team)
    dacs_v1 = 'http://{}:{}/{}/v1'.format(dacs_host, api_port, team)
    ext_base = 'http://{}:{}/{}'.format(ext_host, api_port, team)
    dacs_base = 'http://{}:{}/{}'.format(dacs_host, api_port, team)
    admin_url = 'http://{}:{}/login'.format(ext_host, admin_port)

    lines = [
        '================ {} 接入与交付信息 ================'.format(team),
        '组长内网后台 (浏览器): {}'.format(admin_url),
        '组员 API (DACS 外)  : {}'.format(ext_v1),
        '组员 API (DACS 内)  : {}'.format(dacs_v1),
        '',
        '[macOS · Codex / OpenCode 一键切换]',
        'curl -fsSL {base}/install.sh | sh -s -- --agents codex,opencode --external-url {ext} --dacs-url {dacs} --api-key <你的Key> --yes'.format(
            base=INSTALLER_BASE_URL, ext=ext_v1, dacs=dacs_v1
        ),
        '',
        '[Windows PowerShell · Codex / OpenCode 一键切换]',
        '& ([scriptblock]::Create((irm {base}/install.ps1))) --agents codex,opencode --external-url {ext} --dacs-url {dacs} --api-key <你的Key> --yes'.format(
            base=INSTALLER_BASE_URL, ext=ext_v1, dacs=dacs_v1
        ),
        '',
        '[Windows CMD · Codex / OpenCode 一键切换]',
        'curl -fsSL {base}/install.cmd -o "%TEMP%\\ai-install.cmd" && "%TEMP%\\ai-install.cmd" --agents codex,opencode --external-url {ext} --dacs-url {dacs} --api-key <你的Key> --yes'.format(
            base=INSTALLER_BASE_URL, ext=ext_v1, dacs=dacs_v1
        ),
        '',
        '[Claude Code / Gemini CLI 接入地址]',
        'DACS 外: ANTHROPIC_BASE_URL={ext_b}  |  GOOGLE_GEMINI_BASE_URL={ext_b}'.format(ext_b=ext_base),
        'DACS 内: ANTHROPIC_BASE_URL={dacs_b}  |  GOOGLE_GEMINI_BASE_URL={dacs_b}'.format(dacs_b=dacs_base),
        '',
        '[网络与端口说明]',
        '1) 共享 API 端口 TCP {} 已覆盖全部已挂载小组（/{}/v1），无需为每个组新开 DACS 端口'.format(api_port, team),
        '2) 组长后台端口 TCP {} 仅限公司内网访问，无需 DACS 放行'.format(admin_port),
        '3) 客户端到 GPU 走 HTTP 零证书导入坑；GPU 到海外机全程 HTTPS 双向 mTLS 加密'.format(),
        '====================================================',
    ]
    return '\n'.join(lines)


def cmd_init_front(args):
    root = Path(args.root)
    if state_path(root).exists() and not args.force:
        raise common.GatewayError('Front-proxy already initialized in {} (pass --force to re-render).'.format(root))

    api_port = common.validate_port(args.api_port, allow_reserved=args.allow_reserved)
    ext_host = str(args.external_host or '').strip()
    dacs_host = str(args.dacs_host or ext_host).strip()
    if not ext_host or '/' in ext_host or any(c.isspace() for c in ext_host):
        raise common.GatewayError('Invalid --external-host: {!r}'.format(args.external_host))
    if not dacs_host or '/' in dacs_host or any(c.isspace() for c in dacs_host):
        raise common.GatewayError('Invalid --dacs-host: {!r}'.format(args.dacs_host))

    legacy_upstream = validate_legacy_upstream(args.legacy_upstream)
    if not args.render_only and not state_path(root).exists():
        common.check_port_available(args.api_listen_host, api_port)

    common.ensure_dir(root, mode=0o755)
    api_dir = common.ensure_dir(root / 'api', mode=0o755)
    api_conf_dir = common.ensure_dir(api_dir / 'conf.d', mode=0o755)
    routes_dir = common.ensure_dir(api_dir / 'routes.d', mode=0o755)
    common.ensure_dir(root / 'teams', mode=0o755)

    placeholder = routes_dir / 'team-_placeholder.inc'
    if not placeholder.exists():
        common.atomic_write(placeholder, '# Placeholder so include team-*.inc always matches\n', mode=0o644)

    instance_prefix = str(getattr(args, 'instance_prefix', '') or '').strip()
    if instance_prefix:
        instance_prefix = common.validate_team_name(instance_prefix)
    api_cname = 'team-gw-front-api-{}'.format(instance_prefix) if instance_prefix else 'team-gw-front-api'
    admin_prefix = '{}-'.format(instance_prefix) if instance_prefix else ''

    common.atomic_write(api_conf_dir / 'default.conf', render_api_main_conf(legacy_upstream), mode=0o644)
    common.atomic_write(
        api_dir / 'docker-compose.yml',
        common.render_template('front-api-compose.yml.tmpl', {
            'NGINX_IMAGE': args.nginx_image,
            'API_CONTAINER_NAME': api_cname,
            'API_LISTEN_HOST': args.api_listen_host,
            'API_PORT': api_port,
        }),
        mode=0o644,
    )

    existing = common.read_json(state_path(root), default={})
    st = {
        'schema_version': 1,
        'external_host': ext_host,
        'dacs_host': dacs_host,
        'api_listen_host': args.api_listen_host,
        'api_port': api_port,
        'api_container_name': api_cname,
        'api_compose_project': api_cname,
        'admin_prefix': admin_prefix,
        'admin_listen_host': args.admin_listen_host,
        'legacy_upstream': legacy_upstream,
        'nginx_image': args.nginx_image,
        'teams': existing.get('teams', {}),
        'updated_at_utc': common.utc_now_iso(),
    }
    save_state(root, st)

    if not args.render_only:
        api_compose(root, st, 'up', '-d')
        wait_healthy(api_container_name(st), timeout_sec=60)

    print('OK: initialized GPU front-proxy at {}'.format(root))
    print('  Shared API port : {}:{} (external={}, dacs={})'.format(args.api_listen_host, api_port, ext_host, dacs_host))
    print('  Legacy fallback : {}'.format(legacy_upstream or '(disabled -> 404)'))
    print('  Next step       : python3 front_proxy.py attach --root {} --handoff wcan-front-handoff.tar.gz --admin-port 4011'.format(root))


def cmd_attach(args):
    root = Path(args.root)
    st = load_state(root)
    admin_port = common.validate_port(args.admin_port, allow_reserved=args.allow_reserved)
    if admin_port == int(st['api_port']):
        raise common.GatewayError('Admin port {} conflicts with shared API port {}.'.format(admin_port, st['api_port']))

    staging_dir = Path(root) / 'teams' / ('.staging-' + common.random_hex(6))
    try:
        manifest = common.extract_and_validate_handoff(args.handoff, staging_dir)
        team = manifest['team']
        if team in st.get('teams', {}):
            raise common.GatewayError('Team {!r} is already attached (use rotate-certs or update-upstream).'.format(team))
        for other_name, other_info in st.get('teams', {}).items():
            if int(other_info['admin_port']) == admin_port:
                raise common.GatewayError('Admin port {} already used by team {!r}.'.format(admin_port, other_name))

        admin_listen_host = args.admin_listen_host or st.get('admin_listen_host', '0.0.0.0')
        if not args.render_only:
            common.check_port_available(admin_listen_host, admin_port)

        if args.upstream:
            up_host, up_port = common.parse_host_port(args.upstream)
        else:
            up_host, up_port = manifest['origin_host'], int(manifest['origin_port'])

        team_dir = common.ensure_dir(root / 'teams' / team, mode=0o700)
        tls_dir = team_dir / 'tls'
        if tls_dir.exists():
            shutil.rmtree(str(tls_dir))
        shutil.move(str(staging_dir), str(tls_dir))
    except Exception:
        shutil.rmtree(str(staging_dir), ignore_errors=True)
        raise

    upstream_path = root / 'api' / 'conf.d' / 'upstream-{}.conf'.format(team)
    route_path = root / 'api' / 'routes.d' / 'team-{}.inc'.format(team)
    common.atomic_write(upstream_path, render_team_upstream(team, up_host, up_port), mode=0o644)
    common.atomic_write(route_path, render_team_route(team, manifest['sni']), mode=0o644)

    admin_conf_dir = common.ensure_dir(team_dir / 'conf.d', mode=0o755)
    common.atomic_write(
        admin_conf_dir / 'default.conf',
        render_admin_nginx(team, manifest['sni'], up_host, up_port),
        mode=0o644,
    )
    common.atomic_write(
        team_dir / 'docker-compose.yml',
        common.render_template('front-admin-compose.yml.tmpl', {
            'NGINX_IMAGE': st.get('nginx_image', common.DEFAULT_NGINX_IMAGE),
            'ADMIN_CONTAINER_NAME': admin_container_name(st, team),
            'TEAM': team,
            'ADMIN_LISTEN_HOST': admin_listen_host,
            'ADMIN_PORT': admin_port,
        }),
        mode=0o644,
    )

    if not args.render_only:
        try:
            reload_nginx_container(api_container_name(st))
        except Exception:
            if route_path.exists():
                route_path.unlink()
            if upstream_path.exists():
                upstream_path.unlink()
            raise
        admin_compose(root, st, team, 'up', '-d')
        wait_healthy(admin_container_name(st, team), timeout_sec=60)

    st.setdefault('teams', {})[team] = {
        'team': team,
        'sni': manifest['sni'],
        'client_cn': manifest['client_cn'],
        'upstream_host': up_host,
        'upstream_port': int(up_port),
        'admin_listen_host': admin_listen_host,
        'admin_port': admin_port,
        'client_cert_not_after': manifest.get('client_cert_not_after', ''),
        'attached_at_utc': common.utc_now_iso(),
    }
    save_state(root, st)
    print('OK: attached team {!r} (API :{} /{}, Admin :{})'.format(team, st['api_port'], team, admin_port))
    print(format_onboarding_snippet(st, team))


def _curl_status(args):
    proc = common.run_cmd(['curl', '-sS', '-o', '/dev/null', '-w', '%{http_code}'] + list(args), check=False, timeout=20)
    return proc.returncode, (proc.stdout or '').strip(), (proc.stderr or '').strip()


def cmd_verify(args):
    root = Path(args.root)
    st = load_state(root)
    team = common.validate_team_name(args.team)
    if team not in st.get('teams', {}):
        raise common.GatewayError('Team {!r} is not attached.'.format(team))
    info = st['teams'][team]
    api_port = st['api_port']
    admin_port = info['admin_port']

    wait_healthy(api_container_name(st), timeout_sec=15)
    wait_healthy(admin_container_name(st, team), timeout_sec=15)

    # 1. /<team>/health -> 200 across mTLS
    rc, code, err = _curl_status(['--max-time', '15', 'http://127.0.0.1:{}/{}/health'.format(api_port, team)])
    if rc != 0 or code != '200':
        raise common.GatewayError('API /{}/health failed (rc={}, http={}, err={})'.format(team, rc, code, err))
    print('OK: http://127.0.0.1:{}/{}/health -> 200'.format(api_port, team))

    # 2. /<team>/v1/responses without key -> 401
    rc, code, err = _curl_status([
        '--max-time', '15', '-X', 'POST', '-H', 'Content-Type: application/json', '-d', '{}',
        'http://127.0.0.1:{}/{}/v1/responses'.format(api_port, team),
    ])
    if rc != 0 or code != '401':
        raise common.GatewayError('Unauthenticated /{}/v1/responses expected 401, got rc={} http={} err={}'.format(team, rc, code, err))
    print('OK: http://127.0.0.1:{}/{}/v1/responses (no key) -> 401'.format(api_port, team))

    # 3. /<team>/admin and /<team>/api/v1/admin on shared API port -> 403
    for blocked in ('/{}/admin'.format(team), '/{}/api/v1/admin'.format(team)):
        rc, code, _ = _curl_status(['--max-time', '10', 'http://127.0.0.1:{}{}'.format(api_port, blocked)])
        if code != '403':
            raise common.GatewayError('Expected 403 for {} on shared API port, got http={}'.format(blocked, code))
        print('OK: http://127.0.0.1:{}{} blocked -> 403'.format(api_port, blocked))

    # 4. Admin port /api/v1/settings/public -> 200
    admin_check_host = info.get('admin_listen_host', '0.0.0.0')
    probe_host = '127.0.0.1' if admin_check_host in ('0.0.0.0', '*', '') else admin_check_host
    rc, code, err = _curl_status(['--max-time', '15', 'http://{}:{}/api/v1/settings/public'.format(probe_host, admin_port)])
    if rc != 0 or code != '200':
        raise common.GatewayError('Admin port :{} check failed (rc={}, http={}, err={})'.format(admin_port, rc, code, err))
    print('OK: http://{}:{}/api/v1/settings/public -> 200'.format(probe_host, admin_port))
    print()
    print(format_onboarding_snippet(st, team))


def cmd_update_upstream(args):
    root = Path(args.root)
    st = load_state(root)
    up_host, up_port = common.parse_host_port(args.upstream)
    targets = sorted(st.get('teams', {}).keys()) if args.all else [common.validate_team_name(args.team)]
    if not targets:
        raise common.GatewayError('No teams attached to update.')

    for team in targets:
        if team not in st.get('teams', {}):
            raise common.GatewayError('Team {!r} is not attached.'.format(team))
        info = st['teams'][team]
        upstream_path = root / 'api' / 'conf.d' / 'upstream-{}.conf'.format(team)
        route_path = root / 'api' / 'routes.d' / 'team-{}.inc'.format(team)
        admin_conf = root / 'teams' / team / 'conf.d' / 'default.conf'
        common.atomic_write(upstream_path, render_team_upstream(team, up_host, up_port), mode=0o644)
        common.atomic_write(route_path, render_team_route(team, info['sni']), mode=0o644)
        common.atomic_write(admin_conf, render_admin_nginx(team, info['sni'], up_host, up_port), mode=0o644)
        if not args.render_only:
            reload_nginx_container(admin_container_name(st, team))
        info['upstream_host'] = up_host
        info['upstream_port'] = int(up_port)

    if not args.render_only:
        reload_nginx_container(api_container_name(st))
    save_state(root, st)
    print('OK: updated upstream to {}:{} for teams: {}'.format(up_host, up_port, ', '.join(targets)))


def cmd_set_legacy_upstream(args):
    root = Path(args.root)
    st = load_state(root)
    legacy = '' if args.clear else validate_legacy_upstream(args.upstream)
    conf_path = root / 'api' / 'conf.d' / 'default.conf'
    old_conf = conf_path.read_text(encoding='utf-8')
    try:
        common.atomic_write(conf_path, render_api_main_conf(legacy), mode=0o644)
        if not args.render_only:
            reload_nginx_container(api_container_name(st))
    except Exception:
        common.atomic_write(conf_path, old_conf, mode=0o644)
        raise
    st['legacy_upstream'] = legacy
    save_state(root, st)
    print('OK: legacy fallback set to {}'.format(legacy or '(disabled -> 404)'))


def cmd_rotate_certs(args):
    root = Path(args.root)
    st = load_state(root)
    team = common.validate_team_name(args.team)
    if team not in st.get('teams', {}):
        raise common.GatewayError('Team {!r} is not attached.'.format(team))

    team_dir = root / 'teams' / team
    tls_dir = team_dir / 'tls'
    staging_dir = team_dir / ('.tls-new-' + common.random_hex(6))
    backup_dir = team_dir / ('tls-backup-' + common.utc_now_compact())
    try:
        manifest = common.extract_and_validate_handoff(args.handoff, staging_dir)
        if manifest['team'] != team:
            raise common.GatewayError('Handoff team {!r} does not match --team {!r}.'.format(manifest['team'], team))
        shutil.copytree(str(tls_dir), str(backup_dir))
        common.replace_dir_contents(staging_dir, tls_dir)
        shutil.rmtree(str(staging_dir), ignore_errors=True)
        if not args.render_only:
            reload_nginx_container(api_container_name(st))
            reload_nginx_container(admin_container_name(st, team))
    except Exception:
        shutil.rmtree(str(staging_dir), ignore_errors=True)
        if backup_dir.exists():
            common.replace_dir_contents(backup_dir, tls_dir)
        raise

    st['teams'][team]['client_cert_not_after'] = manifest.get('client_cert_not_after', '')
    save_state(root, st)
    print('OK: rotated mTLS client certs for team {!r}'.format(team))


def cmd_list(args):
    root = Path(args.root)
    st = load_state(root)
    print('Front-Proxy: external={} dacs={} api_port={} legacy_fallback={}'.format(
        st['external_host'], st['dacs_host'], st['api_port'], st.get('legacy_upstream') or 'none'
    ))
    teams = st.get('teams', {})
    if not teams:
        print('  (no teams attached)')
        return
    print('{:<14} {:<18} {:<10} {:<26} {}'.format('TEAM', 'API_PATH', 'ADMIN_PORT', 'UPSTREAM', 'SNI'))
    for team in sorted(teams):
        info = teams[team]
        print('{:<14} {:<18} {:<10} {:<26} {}'.format(
            team, '/{}/v1'.format(team), info['admin_port'],
            '{}:{}'.format(info['upstream_host'], info['upstream_port']), info['sni']
        ))


def cmd_detach(args):
    root = Path(args.root)
    st = load_state(root)
    team = common.validate_team_name(args.team)
    if team not in st.get('teams', {}):
        raise common.GatewayError('Team {!r} is not attached.'.format(team))

    route_path = root / 'api' / 'routes.d' / 'team-{}.inc'.format(team)
    upstream_path = root / 'api' / 'conf.d' / 'upstream-{}.conf'.format(team)
    if route_path.exists():
        route_path.unlink()
    if upstream_path.exists():
        upstream_path.unlink()
    if not args.render_only:
        reload_nginx_container(api_container_name(st))
        admin_compose(root, st, team, 'down')

    shutil.rmtree(str(root / 'teams' / team), ignore_errors=True)
    del st['teams'][team]
    save_state(root, st)
    print('OK: detached team {!r} cleanly without interrupting shared :{}'.format(team, st['api_port']))


def build_parser():
    p = argparse.ArgumentParser(description='Domestic GPU front-proxy manager (shared HTTP API + per-team intranet Admin + HTTPS mTLS upstream)')
    sub = p.add_subparsers(dest='cmd')
    sub.required = True

    def add_root(sp):
        sp.add_argument('--root', default=DEFAULT_ROOT, help='Front-proxy root directory (default: {})'.format(DEFAULT_ROOT))

    sp_init = sub.add_parser('init-front', help='Initialize shared GPU API container (e.g. on port 4001 with optional legacy fallback)')
    add_root(sp_init)
    sp_init.add_argument('--external-host', required=True, help='Intranet GPU IP or hostname (DACS external)')
    sp_init.add_argument('--dacs-host', required=True, help='DACS-whitelisted entry IP or hostname (DACS internal)')
    sp_init.add_argument('--api-port', type=int, default=DEFAULT_API_PORT, help='Shared API port (default: 4001; pass --allow-reserved when binding 4001)')
    sp_init.add_argument('--api-listen-host', default='0.0.0.0')
    sp_init.add_argument('--instance-prefix', default='', help='Optional region/instance prefix (e.g. tokyo) to avoid container name collisions when co-hosting multiple API ports on one GPU')
    sp_init.add_argument('--admin-listen-host', default='0.0.0.0', help='Default bind host for per-team intranet admin ports')
    sp_init.add_argument('--legacy-upstream', default='', help='Optional fallback URL (e.g. http://host.docker.internal:14001) to keep old 4001 users online')
    sp_init.add_argument('--nginx-image', default=common.DEFAULT_NGINX_IMAGE)
    sp_init.add_argument('--allow-reserved', action='store_true', help='Allow binding reserved port such as 4001 when replacing legacy proxy')
    sp_init.add_argument('--force', action='store_true')
    sp_init.add_argument('--render-only', action='store_true')
    sp_init.set_defaults(func=cmd_init_front)

    sp_att = sub.add_parser('attach', help='Attach a team handoff bundle to shared API path and dedicated admin port')
    add_root(sp_att)
    sp_att.add_argument('--handoff', required=True, help='Path to <team>-front-handoff.tar.gz from overseas host')
    sp_att.add_argument('--admin-port', type=int, required=True, help='Dedicated intranet admin port (e.g. 4011)')
    sp_att.add_argument('--admin-listen-host', default='', help='Optional override bind host for admin port')
    sp_att.add_argument('--upstream', default='', help='Optional upstream override <host>:<port> (e.g. GA_IP:9880)')
    sp_att.add_argument('--allow-reserved', action='store_true')
    sp_att.add_argument('--render-only', action='store_true')
    sp_att.set_defaults(func=cmd_attach)

    sp_ver = sub.add_parser('verify', help='Verify end-to-end path across mTLS and print Win/Mac onboarding commands')
    add_root(sp_ver)
    sp_ver.add_argument('--team', required=True)
    sp_ver.set_defaults(func=cmd_verify)

    sp_up = sub.add_parser('update-upstream', help='Switch upstream host:port (e.g. to shared GA port) for one or all teams')
    add_root(sp_up)
    g_up = sp_up.add_mutually_exclusive_group(required=True)
    g_up.add_argument('--team')
    g_up.add_argument('--all', action='store_true')
    sp_up.add_argument('--upstream', required=True, help='New upstream <host>:<port>')
    sp_up.add_argument('--render-only', action='store_true')
    sp_up.set_defaults(func=cmd_update_upstream)

    sp_leg = sub.add_parser('set-legacy-upstream', help='Update or clear legacy fallback upstream on shared API port')
    add_root(sp_leg)
    g_leg = sp_leg.add_mutually_exclusive_group(required=True)
    g_leg.add_argument('--upstream', help='Legacy fallback URL, e.g. http://host.docker.internal:14001')
    g_leg.add_argument('--clear', action='store_true', help='Disable legacy fallback (return 404 on unmapped paths)')
    sp_leg.add_argument('--render-only', action='store_true')
    sp_leg.set_defaults(func=cmd_set_legacy_upstream)

    sp_rc = sub.add_parser('rotate-certs', help='Install rotated mTLS client cert handoff bundle for a team')
    add_root(sp_rc)
    sp_rc.add_argument('--team', required=True)
    sp_rc.add_argument('--handoff', required=True)
    sp_rc.add_argument('--render-only', action='store_true')
    sp_rc.set_defaults(func=cmd_rotate_certs)

    sp_ls = sub.add_parser('list', help='List all attached teams and ports')
    add_root(sp_ls)
    sp_ls.set_defaults(func=cmd_list)

    sp_det = sub.add_parser('detach', help='Detach a team route and remove its admin proxy container')
    add_root(sp_det)
    sp_det.add_argument('--team', required=True)
    sp_det.add_argument('--render-only', action='store_true')
    sp_det.set_defaults(func=cmd_detach)

    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except common.GatewayError as exc:
        print('ERROR: {}'.format(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
