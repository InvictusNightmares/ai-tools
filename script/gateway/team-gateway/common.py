#!/usr/bin/env python3
"""Shared primitives for team-gateway origin host and GPU front-proxy scripts.

Python 3.6+ standard library only; no third-party packages required.
"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tarfile
import tempfile

TEAM_RE = re.compile(r'^[a-z][a-z0-9-]{1,20}$')
PLACEHOLDER_RE = re.compile(r'\{\{[A-Z0-9_]+\}\}')
RESERVED_PORTS = frozenset([22, 80, 443, 4000, 4001, 4003, 8080])
DEFAULT_SUB2API_IMAGE = 'ghcr.io/wei-shaw/sub2api:0.2.27'
DEFAULT_POSTGRES_IMAGE = 'postgres:18-alpine'
DEFAULT_REDIS_IMAGE = 'redis:7-alpine'
DEFAULT_NGINX_IMAGE = 'nginx:1.27-alpine'
TEMPLATES_DIR = Path(__file__).resolve().parent / 'templates'


class GatewayError(RuntimeError):
    """Raised on validation or operational errors."""


def validate_team_name(team):
    value = str(team or '').strip()
    if not TEAM_RE.match(value):
        raise GatewayError(
            'Invalid team name {!r}: must match ^[a-z][a-z0-9-]{{1,20}}$ (e.g. wcan, dpad, ecube).'.format(team)
        )
    if value.endswith('-') or '--' in value:
        raise GatewayError('Invalid team name {!r}: cannot end with "-" or contain "--".'.format(team))
    return value


def team_db_ident(team):
    valid = validate_team_name(team)
    return 'sub2api_' + valid.replace('-', '_')


def team_sni(team):
    valid = validate_team_name(team)
    return '{}-gateway.internal'.format(valid)


def team_client_cn(team):
    valid = validate_team_name(team)
    return '{}-front-proxy'.format(valid)


def validate_port(port, allow_reserved=False):
    try:
        num = int(port)
    except (TypeError, ValueError):
        raise GatewayError('Invalid port {!r}: must be an integer.'.format(port))
    if num < 1024 or num > 65535:
        raise GatewayError('Invalid port {}: must be between 1024 and 65535.'.format(num))
    if not allow_reserved and num in RESERVED_PORTS:
        raise GatewayError(
            'Port {} is reserved ({}); choose another port or pass --allow-reserved.'.format(
                num, ', '.join(str(p) for p in sorted(RESERVED_PORTS))
            )
        )
    return num


def parse_host_port(raw, default_port=None):
    value = str(raw or '').strip()
    if not value:
        raise GatewayError('Host/upstream address cannot be empty.')
    if '://' in value:
        raise GatewayError('Expected host:port without scheme, got {!r}.'.format(raw))
    if '/' in value or any(ch.isspace() for ch in value):
        raise GatewayError('Invalid host:port {!r}: spaces or paths are not allowed.'.format(raw))
    if ':' in value:
        host, port_str = value.rsplit(':', 1)
        if not host:
            raise GatewayError('Missing host in {!r}.'.format(raw))
        port = validate_port(port_str, allow_reserved=True)
        return host, port
    if default_port is None:
        raise GatewayError('Missing port in {!r}; expected <host>:<port>.'.format(raw))
    return value, validate_port(default_port, allow_reserved=True)


def check_port_available(host, port):
    bind_host = '0.0.0.0' if not host or host == '*' else host
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((bind_host, int(port)))
    except OSError as exc:
        raise GatewayError('Port {}:{} is already in use or cannot be bound: {}'.format(bind_host, port, exc))
    finally:
        sock.close()


def ensure_dir(path, mode=0o755):
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    if os.name != 'nt':
        os.chmod(str(p), mode)
    return p


def atomic_write(path, content, mode=0o644):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode('utf-8') if isinstance(content, str) else content
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix='.tmp-' + target.name + '-')
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if os.name != 'nt':
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, str(target))
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return target


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def utc_now_iso():
    return utc_now().strftime('%Y-%m-%dT%H:%M:%SZ')


def utc_now_compact():
    return utc_now().strftime('%Y%m%d-%H%M%S')


def replace_dir_contents(src_dir, dst_dir):
    """Replace files inside dst_dir in place without changing dst_dir's inode (safe for Docker bind mounts)."""
    src = Path(src_dir)
    dst = Path(dst_dir)
    dst.mkdir(parents=True, exist_ok=True)
    src_names = set()
    for item in src.iterdir():
        if not item.is_file():
            continue
        src_names.add(item.name)
        mode = item.stat().st_mode & 0o777
        atomic_write(dst / item.name, item.read_bytes(), mode=mode)
    for existing in list(dst.iterdir()):
        if existing.is_file() and existing.name not in src_names:
            existing.unlink()


def read_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return {} if default is None else default
    return json.loads(p.read_text(encoding='utf-8'))


def write_json(path, payload, mode=0o600):
    return atomic_write(path, json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + '\n', mode=mode)


def render_template(template_name, mapping):
    tmpl_path = TEMPLATES_DIR / template_name
    if not tmpl_path.is_file():
        raise GatewayError('Missing template: {}'.format(tmpl_path))
    text = tmpl_path.read_text(encoding='utf-8')
    for key, value in mapping.items():
        text = text.replace('{{' + str(key) + '}}', str(value))
    leftover = sorted(set(PLACEHOLDER_RE.findall(text)))
    if leftover:
        raise GatewayError('Unresolved placeholders in {}: {}'.format(template_name, ', '.join(leftover)))
    return text


def run_cmd(args, stdin_text=None, timeout=180, check=True, cwd=None):
    proc = subprocess.run(
        list(args),
        input=stdin_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        timeout=timeout,
        cwd=str(cwd) if cwd else None,
    )
    if check and proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or '').strip()[-1200:]
        raise GatewayError('Command failed ({}): {}\n{}'.format(proc.returncode, ' '.join(args), err_tail))
    return proc


def require_binary(name):
    found = shutil.which(name)
    if not found:
        raise GatewayError('Required binary {!r} not found in PATH.'.format(name))
    return found


def detect_compose_cmd():
    require_binary('docker')
    p = run_cmd(['docker', 'compose', 'version'], check=False, timeout=15)
    if p.returncode == 0:
        return ['docker', 'compose']
    if shutil.which('docker-compose'):
        return ['docker-compose']
    raise GatewayError('Neither "docker compose" nor "docker-compose" is available.')


def random_hex(nbytes=24):
    return secrets.token_hex(nbytes)


def random_password(length=24):
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    return ''.join(secrets.choice(alphabet) for _ in range(length))


def sha256_file(path):
    digest = hashlib.sha256()
    with open(str(path), 'rb') as fh:
        for chunk in iter(lambda: fh.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _openssl_ext_file(tmp_dir, lines):
    ext_path = Path(tmp_dir) / ('ext-' + secrets.token_hex(6) + '.cnf')
    ext_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return ext_path


def init_host_ca(ca_dir, default_tls_dir, host_label='team-gw-host', ca_days=3650, cert_days=730):
    """Initialize host-scoped private CA (ca.key stays in ca_dir 0600) and default reject cert."""
    require_binary('openssl')
    ca_path = ensure_dir(ca_dir, mode=0o700)
    def_path = ensure_dir(default_tls_dir, mode=0o755)
    ca_key = ca_path / 'ca.key'
    ca_crt = ca_path / 'ca.crt'

    with tempfile.TemporaryDirectory(prefix='team-gw-ca-') as tmp:
        if not ca_key.exists() or not ca_crt.exists():
            ca_cnf = _openssl_ext_file(tmp, [
                '[req]',
                'distinguished_name = dn',
                'x509_extensions = v3_ca',
                'prompt = no',
                '[dn]',
                'CN = {}-internal-ca'.format(host_label),
                '[v3_ca]',
                'basicConstraints = critical, CA:TRUE, pathlen:0',
                'keyUsage = critical, keyCertSign, cRLSign',
                'subjectKeyIdentifier = hash',
            ])
            run_cmd(['openssl', 'genrsa', '-out', str(ca_key), '4096'])
            if os.name != 'nt':
                os.chmod(str(ca_key), 0o600)
            run_cmd([
                'openssl', 'req', '-x509', '-new', '-nodes',
                '-key', str(ca_key),
                '-sha256', '-days', str(int(ca_days)),
                '-config', str(ca_cnf),
                '-out', str(ca_crt),
            ])
            if os.name != 'nt':
                os.chmod(str(ca_crt), 0o644)

        # Default server cert for SNI fallback default_server block (always returns 444)
        srv_key = def_path / 'server.key'
        srv_crt = def_path / 'server.crt'
        if not srv_key.exists() or not srv_crt.exists():
            _issue_leaf(
                ca_key=ca_key,
                ca_crt=ca_crt,
                out_key=srv_key,
                out_crt=srv_crt,
                cn='default.invalid',
                ext_lines=[
                    'basicConstraints = CA:FALSE',
                    'keyUsage = critical, digitalSignature, keyEncipherment',
                    'extendedKeyUsage = serverAuth',
                    'subjectAltName = DNS:default.invalid',
                ],
                days=cert_days,
                tmp_dir=tmp,
            )
    return ca_crt, ca_key


def _issue_leaf(ca_key, ca_crt, out_key, out_crt, cn, ext_lines, days, tmp_dir):
    csr_path = Path(tmp_dir) / ('leaf-' + secrets.token_hex(6) + '.csr')
    ext_path = _openssl_ext_file(tmp_dir, ext_lines)
    run_cmd(['openssl', 'genrsa', '-out', str(out_key), '2048'])
    if os.name != 'nt':
        os.chmod(str(out_key), 0o600)
    run_cmd([
        'openssl', 'req', '-new',
        '-key', str(out_key),
        '-subj', '/CN={}'.format(cn),
        '-out', str(csr_path),
    ])
    run_cmd([
        'openssl', 'x509', '-req',
        '-in', str(csr_path),
        '-CA', str(ca_crt),
        '-CAkey', str(ca_key),
        '-CAcreateserial',
        '-sha256', '-days', str(int(days)),
        '-extfile', str(ext_path),
        '-out', str(out_crt),
    ])
    if os.name != 'nt':
        os.chmod(str(out_crt), 0o644)


def issue_team_certs(ca_dir, team_tls_dir, team, cert_days=730):
    """Issue team-specific server cert (SNI) and mTLS client cert (CN-pinned)."""
    require_binary('openssl')
    valid = validate_team_name(team)
    ca_key = Path(ca_dir) / 'ca.key'
    ca_crt = Path(ca_dir) / 'ca.crt'
    if not ca_key.is_file() or not ca_crt.is_file():
        raise GatewayError('Host CA not initialized in {}; run init-host first.'.format(ca_dir))

    out_dir = ensure_dir(team_tls_dir, mode=0o755)
    sni = team_sni(valid)
    client_cn = team_client_cn(valid)
    srv_key = out_dir / 'server.key'
    srv_crt = out_dir / 'server.crt'
    cli_key = out_dir / 'client.key'
    cli_crt = out_dir / 'client.crt'

    with tempfile.TemporaryDirectory(prefix='team-gw-leaf-') as tmp:
        _issue_leaf(
            ca_key=ca_key,
            ca_crt=ca_crt,
            out_key=srv_key,
            out_crt=srv_crt,
            cn=sni,
            ext_lines=[
                'basicConstraints = CA:FALSE',
                'keyUsage = critical, digitalSignature, keyEncipherment',
                'extendedKeyUsage = serverAuth',
                'subjectAltName = DNS:{}'.format(sni),
            ],
            days=cert_days,
            tmp_dir=tmp,
        )
        _issue_leaf(
            ca_key=ca_key,
            ca_crt=ca_crt,
            out_key=cli_key,
            out_crt=cli_crt,
            cn=client_cn,
            ext_lines=[
                'basicConstraints = CA:FALSE',
                'keyUsage = critical, digitalSignature',
                'extendedKeyUsage = clientAuth',
            ],
            days=cert_days,
            tmp_dir=tmp,
        )

    verify_cert_chain(ca_crt, srv_crt)
    verify_cert_chain(ca_crt, cli_crt)
    return {
        'ca_crt': ca_crt,
        'server_crt': srv_crt,
        'server_key': srv_key,
        'client_crt': cli_crt,
        'client_key': cli_key,
        'sni': sni,
        'client_cn': client_cn,
    }


def verify_cert_chain(ca_crt, leaf_crt):
    require_binary('openssl')
    run_cmd(['openssl', 'verify', '-CAfile', str(ca_crt), str(leaf_crt)], timeout=20)


def inspect_cert(cert_path):
    require_binary('openssl')
    out = run_cmd([
        'openssl', 'x509', '-in', str(cert_path), '-noout',
        '-subject', '-enddate', '-fingerprint', '-sha256', '-ext', 'subjectAltName,extendedKeyUsage',
    ], timeout=20, check=False)
    if out.returncode != 0:
        # Older OpenSSL/LibreSSL may not support -ext flag; fallback to -text
        out = run_cmd(['openssl', 'x509', '-in', str(cert_path), '-noout', '-subject', '-enddate', '-fingerprint', '-sha256', '-text'], timeout=20)
    text = out.stdout
    subj_match = re.search(r'subject=(.+)', text)
    end_match = re.search(r'notAfter=(.+)', text)
    fp_match = re.search(r'Fingerprint=([0-9A-Fa-f:]+)', text)
    subject = subj_match.group(1).strip() if subj_match else ''
    not_after_raw = end_match.group(1).strip() if end_match else ''
    days_left = None
    if not_after_raw:
        # OpenSSL ASN1 GMT format: e.g. "Dec  4 05:30:00 2028 GMT"
        cleaned = re.sub(r'\s+', ' ', not_after_raw)
        try:
            dt = datetime.datetime.strptime(cleaned, '%b %d %H:%M:%S %Y %Z').replace(tzinfo=datetime.timezone.utc)
            delta = dt - utc_now()
            days_left = int(delta.total_seconds() // 86400)
        except ValueError:
            days_left = None
    return {
        'subject': subject,
        'not_after': not_after_raw,
        'days_left': days_left,
        'fingerprint_sha256': fp_match.group(1).strip() if fp_match else '',
        'raw': text,
    }


def verify_public_cert_key_match(cert_path, key_path):
    """Verify public TLS cert and private key match and certificate is not expired."""
    require_binary('openssl')
    c_path = Path(cert_path)
    k_path = Path(key_path)
    if not c_path.is_file():
        raise GatewayError('Certificate file not found: {}'.format(c_path))
    if not k_path.is_file():
        raise GatewayError('Private key file not found: {}'.format(k_path))

    # Extract public key from both cert and private key (works for RSA and ECDSA!)
    cert_pub = run_cmd(['openssl', 'x509', '-in', str(c_path), '-pubkey', '-noout'], timeout=20).stdout.strip()
    key_pub = run_cmd(['openssl', 'pkey', '-in', str(k_path), '-pubout'], timeout=20).stdout.strip()
    if not cert_pub or cert_pub != key_pub:
        raise GatewayError('Certificate and private key do not match: {} vs {}'.format(c_path, k_path))

    info = inspect_cert(c_path)
    if info['days_left'] is not None and info['days_left'] <= 0:
        raise GatewayError('Certificate is expired ({}): {}'.format(info['not_after'], c_path))
    return info


def pack_handoff_bundle(bundle_path, team, ca_crt, client_crt, client_key, origin_host, origin_port, image):
    """Create 0600 handoff tarball containing ONLY ca.crt, client.crt, client.key, handoff.json (NEVER ca.key)."""
    valid = validate_team_name(team)
    b_path = Path(bundle_path)
    b_path.parent.mkdir(parents=True, exist_ok=True)
    cert_info = inspect_cert(client_crt)
    manifest = {
        'schema_version': 1,
        'team': valid,
        'sni': team_sni(valid),
        'client_cn': team_client_cn(valid),
        'origin_host': origin_host,
        'origin_port': int(origin_port),
        'sub2api_image': image,
        'client_cert_not_after': cert_info['not_after'],
        'client_cert_fingerprint_sha256': cert_info['fingerprint_sha256'],
        'created_at_utc': utc_now_iso(),
    }

    with tempfile.TemporaryDirectory(prefix='team-gw-handoff-') as tmp:
        manifest_path = Path(tmp) / 'handoff.json'
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        tmp_tar = Path(tmp) / 'handoff.tar.gz'
        with tarfile.open(str(tmp_tar), 'w:gz') as tf:
            tf.add(str(ca_crt), arcname='ca.crt', recursive=False)
            tf.add(str(client_crt), arcname='client.crt', recursive=False)
            tf.add(str(client_key), arcname='client.key', recursive=False)
            tf.add(str(manifest_path), arcname='handoff.json', recursive=False)
        shutil.copyfile(str(tmp_tar), str(b_path))
    if os.name != 'nt':
        os.chmod(str(b_path), 0o600)
    return manifest


def extract_and_validate_handoff(bundle_path, dest_dir):
    """Extract handoff tarball safely, rejecting ca.key or path traversal, and verify mTLS chain & CN."""
    b_path = Path(bundle_path)
    if not b_path.is_file():
        raise GatewayError('Handoff bundle not found: {}'.format(b_path))
    expected_files = {'ca.crt', 'client.crt', 'client.key', 'handoff.json'}
    with tarfile.open(str(b_path), 'r:gz') as tf:
        names = tf.getnames()
        for name in names:
            if name.startswith('/') or '..' in Path(name).parts:
                raise GatewayError('Unsafe path inside handoff bundle: {!r}'.format(name))
            if Path(name).name == 'ca.key':
                raise GatewayError('Refusing handoff bundle containing private ca.key!')
        found = set(names)
        missing = sorted(expected_files - found)
        if missing:
            raise GatewayError('Handoff bundle missing required files: {}'.format(', '.join(missing)))
        extra = sorted(found - expected_files)
        if extra:
            raise GatewayError('Handoff bundle contains unexpected files: {}'.format(', '.join(extra)))

        out = ensure_dir(dest_dir, mode=0o700)
        for member in tf.getmembers():
            if not member.isfile():
                raise GatewayError('Non-regular file inside handoff bundle: {!r}'.format(member.name))
            data = tf.extractfile(member).read()
            mode = 0o600 if member.name == 'client.key' else 0o644
            atomic_write(out / member.name, data, mode=mode)

    manifest = read_json(Path(dest_dir) / 'handoff.json')
    team = validate_team_name(manifest.get('team'))
    expected_sni = team_sni(team)
    expected_cn = team_client_cn(team)
    if manifest.get('sni') != expected_sni:
        raise GatewayError('Handoff SNI mismatch: got {!r}, expected {!r}'.format(manifest.get('sni'), expected_sni))
    if manifest.get('client_cn') != expected_cn:
        raise GatewayError('Handoff CN mismatch: got {!r}, expected {!r}'.format(manifest.get('client_cn'), expected_cn))

    ca_crt = Path(dest_dir) / 'ca.crt'
    cli_crt = Path(dest_dir) / 'client.crt'
    cli_key = Path(dest_dir) / 'client.key'
    verify_cert_chain(ca_crt, cli_crt)
    info = verify_public_cert_key_match(cli_crt, cli_key)
    if 'CN={}'.format(expected_cn) not in info['subject'].replace(' = ', '='):
        raise GatewayError('Client cert subject {!r} does not contain CN={}'.format(info['subject'], expected_cn))
    return manifest
