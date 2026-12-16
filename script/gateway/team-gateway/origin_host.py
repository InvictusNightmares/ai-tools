#!/usr/bin/env python3
"""Overseas multi-tenant Sub2API host manager (shared PG + Redis + SNI/mTLS Nginx).

Manages one shared infrastructure stack in --root (default /opt/team-sub2api) and
isolated per-team Sub2API containers with dedicated PostgreSQL DB/role, dedicated
Redis DB slot (0..15), and CN-pinned mTLS certificates sharing a single HTTPS port.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

DEFAULT_ROOT = '/opt/team-sub2api'
DEFAULT_HTTPS_PORT = 8443
MAX_REDIS_DBS = 16


def state_path(root):
    return Path(root) / 'state.json'


def load_state(root):
    st = common.read_json(state_path(root))
    if not st:
        raise common.GatewayError('Host not initialized in {}; run "init-host" first.'.format(root))
    return st


def save_state(root, st):
    common.write_json(state_path(root), st, mode=0o600)


def infra_compose(root, *args):
    cmd = common.detect_compose_cmd() + [
        '-p', 'team-gw-infra',
        '-f', str(Path(root) / 'docker-compose.yml'),
    ] + list(args)
    return common.run_cmd(cmd, timeout=300, cwd=root)


def team_compose(root, team, *args):
    team_dir = Path(root) / 'teams' / team
    cmd = common.detect_compose_cmd() + [
        '-p', 'team-app-{}'.format(team),
        '-f', str(team_dir / 'docker-compose.yml'),
    ] + list(args)
    return common.run_cmd(cmd, timeout=300, cwd=team_dir)


def pg_exec_super(sql, db='postgres', timeout=120):
    return common.run_cmd(
        ['docker', 'exec', '-i', 'team-gw-postgres', 'psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', db, '-At'],
        stdin_text=sql,
        timeout=timeout,
    ).stdout


def ensure_postgres_dir_owner(pg_dir, postgres_image):
    if os.name == 'nt' or (hasattr(os, 'geteuid') and os.geteuid() != 0):
        return
    common.run_cmd(['docker', 'image', 'inspect', postgres_image], check=False, timeout=15)
    proc = common.run_cmd([
        'docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'sh',
        postgres_image, '-c', 'id -u postgres; id -g postgres',
    ], timeout=120)
    parts = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip().isdigit()]
    if len(parts) >= 2:
        os.chown(str(pg_dir), int(parts[0]), int(parts[1]))


def wait_for_container_healthy(container_name, timeout_sec=120):
    deadline = time.time() + timeout_sec
    last_status = 'unknown'
    while time.time() < deadline:
        proc = common.run_cmd(
            ['docker', 'inspect', '-f', '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}', container_name],
            check=False,
            timeout=15,
        )
        last_status = (proc.stdout or proc.stderr or '').strip()
        if proc.returncode == 0 and last_status in ('healthy', 'running'):
            if last_status == 'healthy':
                return
        time.sleep(2)
    raise common.GatewayError('Container {} did not become healthy within {}s (last={})'.format(
        container_name, timeout_sec, last_status
    ))


def reload_origin_nginx():
    common.run_cmd(['docker', 'exec', 'team-gw-nginx', 'nginx', '-t'], timeout=20)
    common.run_cmd(['docker', 'exec', 'team-gw-nginx', 'nginx', '-s', 'reload'], timeout=20)


def build_provision_sql(db_user, db_name, db_password):
    """Return (cluster_sql, db_exists_sql, create_db_sql, db_priv_sql) for idempotent per-team DB isolation."""
    role_sql = (
        "DO $$ BEGIN\n"
        "  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{u}') THEN\n"
        "    CREATE ROLE {u} LOGIN PASSWORD '{p}';\n"
        "  ELSE\n"
        "    ALTER ROLE {u} WITH LOGIN PASSWORD '{p}';\n"
        "  END IF;\n"
        "END $$;\n"
    ).format(u=db_user, p=db_password)
    exists_sql = "SELECT 1 FROM pg_database WHERE datname = '{}';\n".format(db_name)
    create_db_sql = "CREATE DATABASE {d} OWNER {u};\n".format(d=db_name, u=db_user)
    grant_db_sql = (
        "REVOKE ALL ON DATABASE {d} FROM PUBLIC;\n"
        "GRANT ALL PRIVILEGES ON DATABASE {d} TO {u};\n"
    ).format(d=db_name, u=db_user)
    schema_sql = (
        "REVOKE ALL ON SCHEMA public FROM PUBLIC;\n"
        "GRANT ALL ON SCHEMA public TO {u};\n"
        "ALTER SCHEMA public OWNER TO {u};\n"
    ).format(u=db_user)
    return role_sql, exists_sql, create_db_sql, grant_db_sql, schema_sql


def check_host_capacity_advisory(root, current_team_count):
    meminfo = Path('/proc/meminfo')
    total_gib = None
    if meminfo.is_file():
        for line in meminfo.read_text(encoding='utf-8').splitlines():
            if line.startswith('MemTotal:'):
                kb = int(line.split()[1])
                total_gib = kb / (1024.0 * 1024.0)
                break
    if total_gib is not None and total_gib < 4.5 and current_team_count >= 6:
        print('WARNING: host RAM is {:.1f} GiB and already has {} teams (recommended 6-8 max on 2C4G).'.format(
            total_gib, current_team_count
        ), file=sys.stderr)
    usage = shutil.disk_usage(str(root))
    free_gib = usage.free / float(1024 ** 3)
    if free_gib < 5.0:
        print('WARNING: low disk space under {} ({:.1f} GiB free).'.format(root, free_gib), file=sys.stderr)


def allocate_redis_db(st):
    used = set(int(info['redis_db']) for info in st.get('teams', {}).values())
    for idx in range(MAX_REDIS_DBS):
        if idx not in used:
            return idx
    raise common.GatewayError('All {} Redis DB slots (0..15) are occupied on this host.'.format(MAX_REDIS_DBS))


def cmd_init_host(args):
    root = Path(args.root)
    if state_path(root).exists() and not args.force:
        raise common.GatewayError('Host already initialized at {} (pass --force to re-render configs without wiping data).'.format(root))

    https_port = common.validate_port(args.https_port, allow_reserved=args.allow_reserved)
    public_host = str(args.public_host or '').strip()
    if not public_host or '/' in public_host or any(c.isspace() for c in public_host):
        raise common.GatewayError('Invalid --public-host: {!r}'.format(args.public_host))
    if not args.render_only and not state_path(root).exists():
        common.check_port_available(args.listen_host, https_port)

    common.ensure_dir(root, mode=0o755)
    common.ensure_dir(root / 'nginx' / 'conf.d', mode=0o755)
    common.ensure_dir(root / 'tls' / 'teams', mode=0o755)
    common.ensure_dir(root / 'teams', mode=0o755)
    common.ensure_dir(root / 'handoffs', mode=0o700)
    common.ensure_dir(root / 'backups', mode=0o700)
    common.ensure_dir(root / 'postgres_data', mode=0o700)
    common.ensure_dir(root / 'redis_data', mode=0o700)

    ca_crt, _ = common.init_host_ca(
        ca_dir=root / 'ca-private',
        default_tls_dir=root / 'tls' / 'default',
        host_label=args.host_label,
        ca_days=args.ca_days,
        cert_days=args.cert_days,
    )
    shutil.copyfile(str(ca_crt), str(root / 'tls' / 'ca.crt'))
    if os.name != 'nt':
        os.chmod(str(root / 'tls' / 'ca.crt'), 0o644)

    existing = common.read_json(state_path(root), default={})
    pg_pass = existing.get('postgres_super_password') or common.random_hex(24)
    redis_pass = existing.get('redis_password') or common.random_hex(24)

    env_text = (
        '# Managed by origin_host.py -- shared host infra credentials\n'
        'POSTGRES_SUPER_PASSWORD={}\n'
        'REDIS_PASSWORD={}\n'
    ).format(pg_pass, redis_pass)
    common.atomic_write(root / '.env', env_text, mode=0o600)

    compose_text = common.render_template('host-infra-compose.yml.tmpl', {
        'POSTGRES_IMAGE': args.postgres_image,
        'REDIS_IMAGE': args.redis_image,
        'NGINX_IMAGE': args.nginx_image,
        'ORIGIN_LISTEN_HOST': args.listen_host,
        'ORIGIN_HTTPS_PORT': https_port,
        'PG_MEM_LIMIT': args.pg_mem_limit,
        'PG_MEMSWAP_LIMIT': args.pg_memswap_limit,
        'PG_CPUS': args.pg_cpus,
        'PG_SHARED_BUFFERS': args.pg_shared_buffers,
        'PG_MAX_CONNECTIONS': args.pg_max_connections,
        'REDIS_MEM_LIMIT': args.redis_mem_limit,
        'REDIS_CPUS': args.redis_cpus,
        'REDIS_MAXMEMORY': args.redis_maxmemory,
        'NGINX_MEM_LIMIT': args.nginx_mem_limit,
        'NGINX_CPUS': args.nginx_cpus,
    })
    common.atomic_write(root / 'docker-compose.yml', compose_text, mode=0o644)

    default_nginx = common.render_template('host-nginx-default.conf.tmpl', {})
    common.atomic_write(root / 'nginx' / 'conf.d' / '00-default.conf', default_nginx, mode=0o644)

    st = {
        'schema_version': 1,
        'host_label': args.host_label,
        'public_host': public_host,
        'listen_host': args.listen_host,
        'https_port': https_port,
        'postgres_image': args.postgres_image,
        'redis_image': args.redis_image,
        'nginx_image': args.nginx_image,
        'postgres_super_password': pg_pass,
        'redis_password': redis_pass,
        'teams': existing.get('teams', {}),
        'updated_at_utc': common.utc_now_iso(),
    }
    save_state(root, st)

    if not args.render_only:
        ensure_postgres_dir_owner(root / 'postgres_data', args.postgres_image)
        infra_compose(root, 'up', '-d')
        wait_for_container_healthy('team-gw-postgres', timeout_sec=120)
        wait_for_container_healthy('team-gw-redis', timeout_sec=60)
        wait_for_container_healthy('team-gw-nginx', timeout_sec=60)

    print('OK: shared overseas host initialized at {}'.format(root))
    print('  HTTPS mTLS port : {}:{} (public_host={})'.format(args.listen_host, https_port, public_host))
    print('  CA private key  : {} (0600, never mounted)'.format(root / 'ca-private' / 'ca.key'))
    print('  Next step       : python3 origin_host.py add-team --root {} --team wcan'.format(root))


def cmd_add_team(args):
    root = Path(args.root)
    st = load_state(root)
    team = common.validate_team_name(args.team)
    if team in st.get('teams', {}):
        raise common.GatewayError('Team {!r} already exists in {}.'.format(team, root))

    check_host_capacity_advisory(root, len(st.get('teams', {})))
    redis_db = allocate_redis_db(st)
    db_ident = common.team_db_ident(team)
    db_pass = common.random_hex(24)
    admin_email = (args.admin_email or 'admin@{}.internal'.format(team)).strip()
    admin_pass = args.admin_password or common.random_password(24)
    if len(admin_pass.encode('utf-8')) < 8 or len(admin_pass.encode('utf-8')) > 72:
        raise common.GatewayError('ADMIN_PASSWORD must be 8..72 bytes.')

    team_dir = common.ensure_dir(root / 'teams' / team, mode=0o700)
    common.ensure_dir(team_dir / 'data', mode=0o755)
    verify_client_dir = common.ensure_dir(team_dir / 'client-verify', mode=0o700)
    team_tls_dir = common.ensure_dir(root / 'tls' / 'teams' / team, mode=0o755)

    certs = common.issue_team_certs(
        ca_dir=root / 'ca-private',
        team_tls_dir=team_tls_dir,
        team=team,
        cert_days=args.cert_days,
    )

    # Keep client.key strictly out of mounted tls/ directory
    shutil.move(str(certs['client_crt']), str(verify_client_dir / 'client.crt'))
    shutil.move(str(certs['client_key']), str(verify_client_dir / 'client.key'))
    if os.name != 'nt':
        os.chmod(str(verify_client_dir / 'client.key'), 0o600)

    handoff_bundle = root / 'handoffs' / '{}-front-handoff.tar.gz'.format(team)
    manifest = common.pack_handoff_bundle(
        bundle_path=handoff_bundle,
        team=team,
        ca_crt=root / 'tls' / 'ca.crt',
        client_crt=verify_client_dir / 'client.crt',
        client_key=verify_client_dir / 'client.key',
        origin_host=st['public_host'],
        origin_port=st['https_port'],
        image=args.image,
    )

    role_sql, exists_sql, create_db_sql, grant_db_sql, schema_sql = build_provision_sql(db_ident, db_ident, db_pass)
    common.atomic_write(
        team_dir / 'provision.sql',
        '-- Cluster role setup\n{}\n-- Create database if missing\n{}\n-- Database & schema privileges\n{}\n{}\n'.format(
            role_sql, create_db_sql, grant_db_sql, schema_sql
        ),
        mode=0o600,
    )

    env_text = common.render_template('origin-team.env.tmpl', {
        'TEAM': team,
        'SUB2API_IMAGE': args.image,
        'ADMIN_EMAIL': admin_email,
        'ADMIN_PASSWORD': admin_pass,
        'DB_USER': db_ident,
        'DB_NAME': db_ident,
        'DB_PASSWORD': db_pass,
        'REDIS_PASSWORD': st['redis_password'],
        'REDIS_DB': redis_db,
        'JWT_SECRET': common.random_hex(32),
        'TOTP_ENCRYPTION_KEY': common.random_hex(32),
        'APP_GOMEMLIMIT': args.gomemlimit,
    })
    common.atomic_write(team_dir / '.env', env_text, mode=0o600)

    compose_text = common.render_template('origin-team-compose.yml.tmpl', {
        'TEAM': team,
        'APP_MEM_LIMIT': args.mem_limit,
        'APP_MEMSWAP_LIMIT': args.memswap_limit,
        'APP_CPUS': args.cpus,
    })
    common.atomic_write(team_dir / 'docker-compose.yml', compose_text, mode=0o644)

    creds_text = (
        'Team          : {team}\n'
        'Sub2API Image : {img}\n'
        'Admin Email   : {email}\n'
        'Admin Password: {pwd}\n'
        'Origin SNI    : {sni}\n'
        'Client CN     : {cn}\n'
        'DB / User     : {db}\n'
        'Redis DB      : {rdb}\n'
        'Handoff Bundle: {bundle}\n'
        'Note          : Deliver ONLY Admin Email/Password to team leader after GPU front_proxy attach;\n'
        '                remind team leader to change password on first login.\n'
    ).format(
        team=team, img=args.image, email=admin_email, pwd=admin_pass,
        sni=certs['sni'], cn=certs['client_cn'], db=db_ident, rdb=redis_db, bundle=handoff_bundle,
    )
    creds_path = common.atomic_write(team_dir / 'credentials.local.txt', creds_text, mode=0o600)

    nginx_conf_path = root / 'nginx' / 'conf.d' / 'team-{}.conf'.format(team)
    nginx_text = common.render_template('origin-team-nginx.conf.tmpl', {
        'TEAM': team,
        'TEAM_UNDERSCORE': team.replace('-', '_'),
        'SNI_NAME': certs['sni'],
        'CLIENT_CN': certs['client_cn'],
    })
    common.atomic_write(nginx_conf_path, nginx_text, mode=0o644)

    if not args.render_only:
        pg_exec_super(role_sql, db='postgres')
        if pg_exec_super(exists_sql, db='postgres').strip() != '1':
            pg_exec_super(create_db_sql, db='postgres')
        pg_exec_super(grant_db_sql, db='postgres')
        pg_exec_super(schema_sql, db=db_ident)

        team_compose(root, team, 'up', '-d')
        wait_for_container_healthy('sub2api-{}'.format(team), timeout_sec=180)
        try:
            reload_origin_nginx()
        except Exception:
            if nginx_conf_path.exists():
                nginx_conf_path.unlink()
            raise

    st.setdefault('teams', {})[team] = {
        'team': team,
        'image': args.image,
        'mem_limit': args.mem_limit,
        'memswap_limit': args.memswap_limit,
        'gomemlimit': args.gomemlimit,
        'cpus': str(args.cpus),
        'max_db_mb': int(args.max_db_mb),
        'db_name': db_ident,
        'db_user': db_ident,
        'redis_db': redis_db,
        'sni': certs['sni'],
        'client_cn': certs['client_cn'],
        'admin_email': admin_email,
        'handoff_bundle': str(handoff_bundle),
        'cert_not_after': manifest['client_cert_not_after'],
        'created_at_utc': common.utc_now_iso(),
    }
    save_state(root, st)

    print('OK: provisioned team {!r}'.format(team))
    print('  Handoff bundle (transfer to GPU): {}'.format(handoff_bundle))
    print('  Admin credentials (0600 local)  : {}'.format(creds_path))
    print('  Verify on origin                : python3 origin_host.py doctor --root {} --team {}'.format(root, team))


def _curl_status(args):
    proc = common.run_cmd(['curl', '-sS', '-o', '/dev/null', '-w', '%{http_code}'] + list(args), check=False, timeout=20)
    return proc.returncode, (proc.stdout or '').strip(), (proc.stderr or '').strip()


def cmd_doctor(args):
    root = Path(args.root)
    st = load_state(root)
    teams = [common.validate_team_name(args.team)] if args.team else sorted(st.get('teams', {}).keys())
    if args.team and args.team not in st.get('teams', {}):
        raise common.GatewayError('Team {!r} is not registered in {}.'.format(args.team, root))

    usage = shutil.disk_usage(str(root))
    free_gib = usage.free / float(1024 ** 3)
    print('Disk free under {}: {:.2f} GiB'.format(root, free_gib))
    if free_gib < 3.0:
        raise common.GatewayError('Critically low disk space (< 3 GiB).')

    for name in ('team-gw-postgres', 'team-gw-redis', 'team-gw-nginx'):
        wait_for_container_healthy(name, timeout_sec=10)
        print('OK: infra container {} healthy'.format(name))

    port = st['https_port']
    ca_crt = root / 'tls' / 'ca.crt'

    # 1. Plaintext HTTP must be rejected (400)
    rc, code, _ = _curl_status(['--max-time', '5', 'http://127.0.0.1:{}/health'.format(port)])
    if code == '200':
        raise common.GatewayError('SECURITY FAILURE: plaintext HTTP returned 200 on port {}!'.format(port))
    print('OK: plaintext HTTP rejected (rc={}, http={})'.format(rc, code))

    for team in teams:
        info = st['teams'][team]
        sni = info['sni']
        wait_for_container_healthy('sub2api-{}'.format(team), timeout_sec=15)

        srv_cert = root / 'tls' / 'teams' / team / 'server.crt'
        cert_meta = common.inspect_cert(srv_cert)
        if cert_meta['days_left'] is not None and cert_meta['days_left'] < 30:
            print('WARNING: team {} cert expires in {} days ({})'.format(team, cert_meta['days_left'], cert_meta['not_after']))

        # 2. HTTPS without client cert must fail
        rc, code, _ = _curl_status([
            '--max-time', '5', '--cacert', str(ca_crt),
            '--resolve', '{}:{}:127.0.0.1'.format(sni, port),
            'https://{}:{}/health'.format(sni, port),
        ])
        if rc == 0 and code == '200':
            raise common.GatewayError('SECURITY FAILURE: mTLS not enforced for team {}!'.format(team))
        print('OK: [{}] HTTPS without client cert rejected (rc={}, http={})'.format(team, rc, code))

        # 3. Valid mTLS client cert + matching SNI must return 200
        cli_crt = root / 'teams' / team / 'client-verify' / 'client.crt'
        cli_key = root / 'teams' / team / 'client-verify' / 'client.key'
        rc, code, err = _curl_status([
            '--max-time', '10', '--cacert', str(ca_crt),
            '--cert', str(cli_crt), '--key', str(cli_key),
            '--resolve', '{}:{}:127.0.0.1'.format(sni, port),
            'https://{}:{}/health'.format(sni, port),
        ])
        if rc != 0 or code != '200':
            raise common.GatewayError('mTLS health check failed for {} (rc={}, http={}, err={})'.format(team, rc, code, err))
        print('OK: [{}] mTLS /health -> 200 (cert days_left={})'.format(team, cert_meta['days_left']))

        # 4. Unknown SNI with valid client cert must be dropped (444 / non-200)
        rc, code, _ = _curl_status([
            '--max-time', '5', '--cacert', str(ca_crt),
            '--cert', str(cli_crt), '--key', str(cli_key),
            '--resolve', 'unknown.invalid:{}:127.0.0.1'.format(port),
            'https://unknown.invalid:{}/health'.format(port),
        ])
        if rc == 0 and code == '200':
            raise common.GatewayError('SECURITY FAILURE: unknown SNI returned 200!')
        print('OK: [{}] unknown SNI rejected (rc={}, http={})'.format(team, rc, code))

    # 5. Cross-team CN isolation check when >= 2 teams exist
    all_teams = sorted(st.get('teams', {}).keys())
    if len(all_teams) >= 2:
        t_a, t_b = all_teams[0], all_teams[1]
        cli_crt_a = root / 'teams' / t_a / 'client-verify' / 'client.crt'
        cli_key_a = root / 'teams' / t_a / 'client-verify' / 'client.key'
        sni_b = st['teams'][t_b]['sni']
        rc, code, _ = _curl_status([
            '--max-time', '5', '--cacert', str(ca_crt),
            '--cert', str(cli_crt_a), '--key', str(cli_key_a),
            '--resolve', '{}:{}:127.0.0.1'.format(sni_b, port),
            'https://{}:{}/health'.format(sni_b, port),
        ])
        if code != '403':
            raise common.GatewayError('SECURITY FAILURE: cross-team cert ({} -> {}) returned http={} (expected 403)'.format(t_a, t_b, code))
        print('OK: cross-team CN isolation verified ({} cert -> {} SNI = 403)'.format(t_a, t_b))


def cmd_list(args):
    root = Path(args.root)
    st = load_state(root)
    print('Origin Host: {} ({}:{})'.format(st['host_label'], st['public_host'], st['https_port']))
    teams = st.get('teams', {})
    if not teams:
        print('  (no teams provisioned)')
        return
    print('{:<14} {:<8} {:<24} {:<30} {}'.format('TEAM', 'REDIS', 'SNI', 'IMAGE', 'CERT_EXPIRES'))
    for team in sorted(teams):
        info = teams[team]
        print('{:<14} {:<8} {:<24} {:<30} {}'.format(
            team, info['redis_db'], info['sni'], info['image'], info.get('cert_not_after', '-')
        ))


def cmd_stop_start(args, action):
    root = Path(args.root)
    st = load_state(root)
    team = common.validate_team_name(args.team)
    if team not in st.get('teams', {}):
        raise common.GatewayError('Team {!r} not found.'.format(team))
    if action == 'stop':
        team_compose(root, team, 'stop')
        print('OK: stopped sub2api-{}'.format(team))
    else:
        team_compose(root, team, 'up', '-d')
        wait_for_container_healthy('sub2api-{}'.format(team), timeout_sec=120)
        print('OK: started sub2api-{}'.format(team))


def cmd_logs(args):
    root = Path(args.root)
    st = load_state(root)
    team = common.validate_team_name(args.team)
    if team not in st.get('teams', {}):
        raise common.GatewayError('Team {!r} not found.'.format(team))
    proc = team_compose(root, team, 'logs', '--tail', str(args.tail))
    print(proc.stdout)


def backup_one_team(root, st, team, keep_backups=7):
    info = st['teams'][team]
    usage = shutil.disk_usage(str(root))
    if usage.free < 2 * (1024 ** 3):
        raise common.GatewayError('Refusing backup with < 2 GiB free disk.')
    ts = common.utc_now_compact()
    dump_name = '{}-{}.dump'.format(team, ts)
    container_path = '/backup/' + dump_name
    common.run_cmd([
        'docker', 'exec', 'team-gw-postgres', 'pg_dump',
        '-U', 'postgres', '-d', info['db_name'], '-Fc', '-Z1',
        '--lock-wait-timeout=5s', '-f', container_path,
    ], timeout=600)
    host_path = Path(root) / 'backups' / dump_name
    if os.name != 'nt' and host_path.exists():
        os.chmod(str(host_path), 0o600)
    if keep_backups and int(keep_backups) > 0:
        existing = sorted(
            (Path(root) / 'backups').glob('{}-*.dump'.format(team)),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for stale in existing[int(keep_backups):]:
            stale.unlink()
    return host_path


def cmd_backup(args):
    root = Path(args.root)
    st = load_state(root)
    targets = sorted(st.get('teams', {}).keys()) if args.all else [common.validate_team_name(args.team)]
    for team in targets:
        if team not in st.get('teams', {}):
            raise common.GatewayError('Team {!r} not found.'.format(team))
        out = backup_one_team(root, st, team, keep_backups=args.keep_backups)
        print('OK: backup written -> {}'.format(out))


def cmd_stats(args):
    root = Path(args.root)
    st = load_state(root)
    usage = shutil.disk_usage(str(root))
    free_gb = usage.free / float(1024 ** 3)
    total_gb = usage.total / float(1024 ** 3)
    print('Host Disk ({}): {:.1f} GiB free / {:.1f} GiB total'.format(root, free_gb, total_gb))

    containers = ['team-gw-postgres', 'team-gw-redis', 'team-gw-nginx']
    teams = sorted(st.get('teams', {}).keys())
    containers.extend('sub2api-{}'.format(t) for t in teams)
    proc = common.run_cmd(
        ['docker', 'stats', '--no-stream', '--format', 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.PIDs}}'] + containers,
        check=False,
        timeout=30,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        print('\n[Container Live Usage]')
        print(proc.stdout.strip())

    if teams:
        print('\n[Per-Team DB & Data Disk Usage]')
        print('{:<14} {:<12} {:<12} {:<10} {}'.format('TEAM', 'DB_MB', 'QUOTA_MB', 'DATA_MB', 'STATUS'))
        warn_count = 0
        for team in teams:
            info = st['teams'][team]
            quota_mb = int(info.get('max_db_mb', 2048))
            raw_bytes = pg_exec_super(
                "SELECT pg_database_size('{}');".format(info['db_name']), db='postgres'
            ).strip()
            db_mb = int(raw_bytes) / float(1024 * 1024) if raw_bytes.isdigit() else 0.0
            data_dir = root / 'teams' / team / 'data'
            data_bytes = sum(p.stat().st_size for p in data_dir.rglob('*') if p.is_file()) if data_dir.exists() else 0
            data_mb = data_bytes / float(1024 * 1024)
            status = 'WARN_OVER_QUOTA' if db_mb > quota_mb else 'OK'
            if status != 'OK':
                warn_count += 1
            print('{:<14} {:<12.1f} {:<12d} {:<10.1f} {}'.format(team, db_mb, quota_mb, data_mb, status))
        if warn_count:
            print('WARN: {} team(s) exceeded soft DB quota; run "cleanup-logs --all --keep-days 14".'.format(warn_count))


def cmd_restore(args):
    root = Path(args.root)
    st = load_state(root)
    team = common.validate_team_name(args.team)
    if team not in st.get('teams', {}):
        raise common.GatewayError('Team {!r} not found.'.format(team))
    dump_file = Path(args.file).resolve()
    if not dump_file.is_file():
        raise common.GatewayError('Dump file not found: {}'.format(dump_file))
    backups_dir = (root / 'backups').resolve()
    if dump_file.parent != backups_dir:
        dest = backups_dir / dump_file.name
        shutil.copyfile(str(dump_file), str(dest))
        dump_name = dest.name
    else:
        dump_name = dump_file.name

    info = st['teams'][team]
    team_compose(root, team, 'stop')
    try:
        common.run_cmd([
            'docker', 'exec', 'team-gw-postgres', 'pg_restore',
            '-U', 'postgres', '-d', info['db_name'],
            '--clean', '--if-exists', '--no-owner', '--role=' + info['db_user'],
            '/backup/' + dump_name,
        ], timeout=900)
    finally:
        team_compose(root, team, 'up', '-d')
    wait_for_container_healthy('sub2api-{}'.format(team), timeout_sec=120)
    print('OK: restored team {!r} from {}'.format(team, dump_name))


def cmd_upgrade(args):
    root = Path(args.root)
    st = load_state(root)
    targets = sorted(st.get('teams', {}).keys()) if args.all else [common.validate_team_name(args.team)]
    common.run_cmd(['docker', 'pull', args.image], timeout=600)
    for team in targets:
        if team not in st.get('teams', {}):
            raise common.GatewayError('Team {!r} not found.'.format(team))
        if not args.skip_backup:
            bpath = backup_one_team(root, st, team)
            print('OK: pre-upgrade backup for {} -> {}'.format(team, bpath))
        env_file = Path(root) / 'teams' / team / '.env'
        lines = env_file.read_text(encoding='utf-8').splitlines()
        new_lines = [('SUB2API_IMAGE=' + args.image) if ln.startswith('SUB2API_IMAGE=') else ln for ln in lines]
        common.atomic_write(env_file, '\n'.join(new_lines) + '\n', mode=0o600)
        team_compose(root, team, 'up', '-d')
        wait_for_container_healthy('sub2api-{}'.format(team), timeout_sec=180)
        st['teams'][team]['image'] = args.image
        save_state(root, st)
        print('OK: upgraded team {!r} to {}'.format(team, args.image))


def cmd_cleanup_logs(args):
    root = Path(args.root)
    st = load_state(root)
    keep_days = int(args.keep_days)
    if keep_days < 1:
        raise common.GatewayError('--keep-days must be >= 1.')
    targets = sorted(st.get('teams', {}).keys()) if args.all else [common.validate_team_name(args.team)]
    tables = ('ops_error_logs', 'ops_system_logs', 'usage_logs')
    for team in targets:
        if team not in st.get('teams', {}):
            raise common.GatewayError('Team {!r} not found.'.format(team))
        db_name = st['teams'][team]['db_name']
        for tbl in tables:
            exists = pg_exec_super(
                "SELECT to_regclass('public.{}') IS NOT NULL;".format(tbl), db=db_name
            ).strip()
            if exists != 't':
                continue
            if args.dry_run:
                cnt = pg_exec_super(
                    "SELECT count(*) FROM {} WHERE created_at < now() - interval '{} days';".format(tbl, keep_days),
                    db=db_name,
                ).strip()
                print('[dry-run] {}.{} older than {}d: {} rows'.format(db_name, tbl, keep_days, cnt))
            else:
                out = pg_exec_super(
                    "WITH d AS (DELETE FROM {} WHERE created_at < now() - interval '{} days' RETURNING 1) SELECT count(*) FROM d;".format(
                        tbl, keep_days
                    ),
                    db=db_name,
                    timeout=300,
                ).strip()
                print('OK: cleaned {}.{} -> {} rows deleted'.format(db_name, tbl, out))


def cmd_rotate_certs(args):
    root = Path(args.root)
    st = load_state(root)
    team = common.validate_team_name(args.team)
    if team not in st.get('teams', {}):
        raise common.GatewayError('Team {!r} not found.'.format(team))
    info = st['teams'][team]

    team_tls_dir = root / 'tls' / 'teams' / team
    verify_client_dir = root / 'teams' / team / 'client-verify'
    backup_dir = root / 'teams' / team / ('tls-backup-' + common.utc_now_compact())
    shutil.copytree(str(team_tls_dir), str(backup_dir))

    try:
        certs = common.issue_team_certs(
            ca_dir=root / 'ca-private',
            team_tls_dir=team_tls_dir,
            team=team,
            cert_days=args.cert_days,
        )
        shutil.move(str(certs['client_crt']), str(verify_client_dir / 'client.crt'))
        shutil.move(str(certs['client_key']), str(verify_client_dir / 'client.key'))
        if os.name != 'nt':
            os.chmod(str(verify_client_dir / 'client.key'), 0o600)
        if not args.render_only:
            reload_origin_nginx()
    except Exception:
        common.replace_dir_contents(backup_dir, team_tls_dir)
        raise

    handoff_bundle = root / 'handoffs' / '{}-front-handoff.tar.gz'.format(team)
    manifest = common.pack_handoff_bundle(
        bundle_path=handoff_bundle,
        team=team,
        ca_crt=root / 'tls' / 'ca.crt',
        client_crt=verify_client_dir / 'client.crt',
        client_key=verify_client_dir / 'client.key',
        origin_host=st['public_host'],
        origin_port=st['https_port'],
        image=info['image'],
    )
    st['teams'][team]['cert_not_after'] = manifest['client_cert_not_after']
    save_state(root, st)
    print('OK: rotated mTLS certs for team {!r}'.format(team))
    print('  New handoff bundle: {}'.format(handoff_bundle))
    print('  Next on GPU       : python3 front_proxy.py rotate-certs --team {} --handoff {}'.format(team, handoff_bundle.name))


def cmd_remove_team(args):
    root = Path(args.root)
    st = load_state(root)
    team = common.validate_team_name(args.team)
    if team not in st.get('teams', {}):
        raise common.GatewayError('Team {!r} not found.'.format(team))
    info = st['teams'][team]

    nginx_conf = root / 'nginx' / 'conf.d' / 'team-{}.conf'.format(team)
    if nginx_conf.exists():
        nginx_conf.unlink()
    if not args.render_only:
        reload_origin_nginx()
        team_compose(root, team, 'down')
        if args.drop_db:
            pg_exec_super(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{}' AND pid <> pg_backend_pid();".format(
                    info['db_name']
                ),
                db='postgres',
            )
            pg_exec_super('DROP DATABASE IF EXISTS {};'.format(info['db_name']), db='postgres')
            pg_exec_super('DROP ROLE IF EXISTS {};'.format(info['db_user']), db='postgres')

    shutil.rmtree(str(root / 'tls' / 'teams' / team), ignore_errors=True)
    handoff = root / 'handoffs' / '{}-front-handoff.tar.gz'.format(team)
    if handoff.exists():
        handoff.unlink()
    if args.purge_files:
        shutil.rmtree(str(root / 'teams' / team), ignore_errors=True)

    del st['teams'][team]
    save_state(root, st)
    print('OK: removed team {!r} (drop_db={}, purge_files={})'.format(team, args.drop_db, args.purge_files))


def build_parser():
    p = argparse.ArgumentParser(description='Overseas multi-tenant Sub2API host manager')
    sub = p.add_subparsers(dest='cmd')
    sub.required = True

    def add_root(sp):
        sp.add_argument('--root', default=DEFAULT_ROOT, help='Host root directory (default: {})'.format(DEFAULT_ROOT))

    sp_init = sub.add_parser('init-host', help='Initialize shared PG + Redis + SNI/mTLS Nginx base stack')
    add_root(sp_init)
    sp_init.add_argument('--public-host', required=True, help='Overseas public IP or hostname placed into handoff manifest')
    sp_init.add_argument('--https-port', type=int, default=DEFAULT_HTTPS_PORT, help='Shared overseas HTTPS mTLS port (default: 8443)')
    sp_init.add_argument('--listen-host', default='0.0.0.0', help='Host bind address (default: 0.0.0.0)')
    sp_init.add_argument('--host-label', default='overseas-gw', help='Host label embedded in internal CA CN')
    sp_init.add_argument('--postgres-image', default=common.DEFAULT_POSTGRES_IMAGE)
    sp_init.add_argument('--redis-image', default=common.DEFAULT_REDIS_IMAGE)
    sp_init.add_argument('--nginx-image', default=common.DEFAULT_NGINX_IMAGE)
    sp_init.add_argument('--pg-mem-limit', default='512m')
    sp_init.add_argument('--pg-memswap-limit', default='768m')
    sp_init.add_argument('--pg-cpus', default='0.75')
    sp_init.add_argument('--pg-shared-buffers', default='128MB')
    sp_init.add_argument('--pg-max-connections', type=int, default=80)
    sp_init.add_argument('--redis-mem-limit', default='128m')
    sp_init.add_argument('--redis-cpus', default='0.15')
    sp_init.add_argument('--redis-maxmemory', default='96mb')
    sp_init.add_argument('--nginx-mem-limit', default='96m')
    sp_init.add_argument('--nginx-cpus', default='1.0')
    sp_init.add_argument('--ca-days', type=int, default=3650)
    sp_init.add_argument('--cert-days', type=int, default=730)
    sp_init.add_argument('--allow-reserved', action='store_true')
    sp_init.add_argument('--force', action='store_true')
    sp_init.add_argument('--render-only', action='store_true', help='Render configs and PKI without invoking Docker')
    sp_init.set_defaults(func=cmd_init_host)

    sp_add = sub.add_parser('add-team', help='Provision an isolated Sub2API instance for a team')
    add_root(sp_add)
    sp_add.add_argument('--team', required=True, help='Team slug, e.g. wcan, dpad, ecube')
    sp_add.add_argument('--image', default=common.DEFAULT_SUB2API_IMAGE)
    sp_add.add_argument('--admin-email', default='')
    sp_add.add_argument('--admin-password', default='')
    sp_add.add_argument('--mem-limit', default='384m', help='Container hard RAM cap (default: 384m)')
    sp_add.add_argument('--memswap-limit', default='512m', help='Container RAM+swap cap (default: 512m)')
    sp_add.add_argument('--gomemlimit', default='300MiB', help='Go GC soft memory limit (default: 300MiB)')
    sp_add.add_argument('--cpus', default='0.5', help='Container CPU core cap (default: 0.5)')
    sp_add.add_argument('--max-db-mb', type=int, default=2048, help='Per-team soft DB quota in MB for stats warning (default: 2048)')
    sp_add.add_argument('--cert-days', type=int, default=730)
    sp_add.add_argument('--render-only', action='store_true')
    sp_add.set_defaults(func=cmd_add_team)

    sp_doc = sub.add_parser('doctor', help='Verify infra health, mTLS rejection, SNI isolation, and cert expiry')
    add_root(sp_doc)
    sp_doc.add_argument('--team', default='')
    sp_doc.set_defaults(func=cmd_doctor)

    sp_list = sub.add_parser('list', help='List provisioned teams on this host')
    add_root(sp_list)
    sp_list.set_defaults(func=cmd_list)

    sp_stats = sub.add_parser('stats', help='Show live container CPU/RAM usage and per-team PostgreSQL DB size vs quota')
    add_root(sp_stats)
    sp_stats.set_defaults(func=cmd_stats)

    for action in ('stop-team', 'start-team'):
        sp_ss = sub.add_parser(action, help='{} a team Sub2API container'.format(action))
        add_root(sp_ss)
        sp_ss.add_argument('--team', required=True)
        sp_ss.set_defaults(func=lambda a, act=action.split('-')[0]: cmd_stop_start(a, act))

    sp_logs = sub.add_parser('logs', help='Show recent logs for a team container')
    add_root(sp_logs)
    sp_logs.add_argument('--team', required=True)
    sp_logs.add_argument('--tail', type=int, default=100)
    sp_logs.set_defaults(func=cmd_logs)

    sp_bak = sub.add_parser('backup', help='Dump PostgreSQL database for one or all teams')
    add_root(sp_bak)
    g_bak = sp_bak.add_mutually_exclusive_group(required=True)
    g_bak.add_argument('--team')
    g_bak.add_argument('--all', action='store_true')
    sp_bak.add_argument('--keep-backups', type=int, default=7, help='Retain newest N dumps per team (default: 7; 0 disables pruning)')
    sp_bak.set_defaults(func=cmd_backup)

    sp_res = sub.add_parser('restore', help='Restore PostgreSQL dump for a team')
    add_root(sp_res)
    sp_res.add_argument('--team', required=True)
    sp_res.add_argument('--file', required=True)
    sp_res.set_defaults(func=cmd_restore)

    sp_up = sub.add_parser('upgrade', help='Backup and upgrade Sub2API image for one or all teams')
    add_root(sp_up)
    g_up = sp_up.add_mutually_exclusive_group(required=True)
    g_up.add_argument('--team')
    g_up.add_argument('--all', action='store_true')
    sp_up.add_argument('--image', required=True)
    sp_up.add_argument('--skip-backup', action='store_true')
    sp_up.set_defaults(func=cmd_upgrade)

    sp_cl = sub.add_parser('cleanup-logs', help='Delete expired telemetry/usage log rows')
    add_root(sp_cl)
    g_cl = sp_cl.add_mutually_exclusive_group(required=True)
    g_cl.add_argument('--team')
    g_cl.add_argument('--all', action='store_true')
    sp_cl.add_argument('--keep-days', type=int, default=30)
    sp_cl.add_argument('--dry-run', action='store_true')
    sp_cl.set_defaults(func=cmd_cleanup_logs)

    sp_rot = sub.add_parser('rotate-certs', help='Rotate a team mTLS certs under the same host CA')
    add_root(sp_rot)
    sp_rot.add_argument('--team', required=True)
    sp_rot.add_argument('--cert-days', type=int, default=730)
    sp_rot.add_argument('--render-only', action='store_true')
    sp_rot.set_defaults(func=cmd_rotate_certs)

    sp_rm = sub.add_parser('remove-team', help='Remove team route and container (optionally drop DB)')
    add_root(sp_rm)
    sp_rm.add_argument('--team', required=True)
    sp_rm.add_argument('--drop-db', action='store_true')
    sp_rm.add_argument('--purge-files', action='store_true')
    sp_rm.add_argument('--render-only', action='store_true')
    sp_rm.set_defaults(func=cmd_remove_team)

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
