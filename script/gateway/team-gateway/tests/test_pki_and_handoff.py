import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402


class TestPkiAndHandoff(unittest.TestCase):
    def test_host_ca_and_multi_team_mtls_certs(self):
        with tempfile.TemporaryDirectory(prefix='tg-pki-') as tmp:
            root = Path(tmp)
            ca_dir = root / 'ca-private'
            def_dir = root / 'tls' / 'default'
            ca_crt, ca_key = common.init_host_ca(ca_dir, def_dir, host_label='test-us', cert_days=365)

            self.assertTrue(ca_crt.is_file())
            self.assertTrue(ca_key.is_file())
            if os.name != 'nt':
                self.assertEqual(stat.S_IMODE(ca_key.stat().st_mode), 0o600)

            wcan = common.issue_team_certs(ca_dir, root / 'tls' / 'wcan', 'wcan', cert_days=365)
            dpad = common.issue_team_certs(ca_dir, root / 'tls' / 'dpad', 'dpad', cert_days=365)

            srv_info = common.inspect_cert(wcan['server_crt'])
            cli_info = common.inspect_cert(wcan['client_crt'])
            self.assertIn('wcan-gateway.internal', srv_info['raw'])
            self.assertIn('wcan-front-proxy', cli_info['subject'])
            self.assertGreater(cli_info['days_left'], 300)

            # Both teams verify against the same host CA and have distinct client CNs
            common.verify_cert_chain(ca_crt, wcan['client_crt'])
            common.verify_cert_chain(ca_crt, dpad['client_crt'])
            self.assertNotEqual(
                common.inspect_cert(wcan['client_crt'])['subject'],
                common.inspect_cert(dpad['client_crt'])['subject'],
            )

            # Pack and extract handoff bundle; verify ca.key is never included
            bundle = root / 'wcan-front-handoff.tar.gz'
            manifest = common.pack_handoff_bundle(
                bundle_path=bundle,
                team='wcan',
                ca_crt=ca_crt,
                client_crt=wcan['client_crt'],
                client_key=wcan['client_key'],
                origin_host='203.0.113.10',
                origin_port=8443,
                image=common.DEFAULT_SUB2API_IMAGE,
            )
            self.assertEqual(manifest['team'], 'wcan')
            with tarfile.open(str(bundle), 'r:gz') as tf:
                names = set(tf.getnames())
                self.assertEqual(names, {'ca.crt', 'client.crt', 'client.key', 'handoff.json'})
                self.assertNotIn('ca.key', names)

            extracted = common.extract_and_validate_handoff(bundle, root / 'extracted')
            self.assertEqual(extracted['sni'], 'wcan-gateway.internal')
            if os.name != 'nt':
                self.assertEqual(stat.S_IMODE((root / 'extracted' / 'client.key').stat().st_mode), 0o600)

    def test_reject_handoff_with_ca_key_or_traversal(self):
        with tempfile.TemporaryDirectory(prefix='tg-bad-') as tmp:
            root = Path(tmp)
            dummy = root / 'dummy.txt'
            dummy.write_text('secret', encoding='utf-8')

            bad_ca_bundle = root / 'bad-ca.tar.gz'
            with tarfile.open(str(bad_ca_bundle), 'w:gz') as tf:
                tf.add(str(dummy), arcname='ca.key')
            with self.assertRaises(common.GatewayError) as ctx:
                common.extract_and_validate_handoff(bad_ca_bundle, root / 'out1')
            self.assertIn('ca.key', str(ctx.exception))

            bad_trav_bundle = root / 'bad-trav.tar.gz'
            with tarfile.open(str(bad_trav_bundle), 'w:gz') as tf:
                tf.add(str(dummy), arcname='../escape.txt')
            with self.assertRaises(common.GatewayError) as ctx2:
                common.extract_and_validate_handoff(bad_trav_bundle, root / 'out2')
            self.assertIn('Unsafe path', str(ctx2.exception))

    def test_validate_team_name_and_ports(self):
        self.assertEqual(common.validate_team_name('wcan'), 'wcan')
        self.assertEqual(common.validate_team_name('codex-a'), 'codex-a')
        self.assertEqual(common.team_db_ident('codex-a'), 'sub2api_codex_a')

        for bad in ('', 'Wcan', '1team', '../etc', 'wcan_1', 'wcan-', 'a--b', 'a;drop'):
            with self.assertRaises(common.GatewayError):
                common.validate_team_name(bad)

        with self.assertRaises(common.GatewayError):
            common.validate_port(4001)
        self.assertEqual(common.validate_port(4001, allow_reserved=True), 4001)
        self.assertEqual(common.validate_port(4011), 4011)


if __name__ == '__main__':
    unittest.main()
