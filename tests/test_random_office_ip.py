from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import office_ip_policy as policy
import launcher


class RandomOfficeIPTests(unittest.TestCase):
    def test_pool_covers_selected_segments_only_and_excludes_reserved(self):
        with patch.object(policy.secrets, 'choice', side_effect=lambda choices: choices[-1]) as choose:
            self.assertEqual(policy.random_office_ip(), '172.20.8.254')
        pool = choose.call_args.args[0]
        self.assertEqual(len(pool), 5 * 254 - 1)
        self.assertEqual({ip.rsplit('.', 1)[0] for ip in pool},
                         {'172.20.1', '172.20.2', '172.20.3', '172.20.4', '172.20.8'})
        self.assertNotIn(policy.RESERVED_OFFICE_IP, pool)
        self.assertTrue(all(1 <= int(ip.rsplit('.', 1)[1]) <= 254 for ip in pool))

    def test_random_button_avoids_current_address(self):
        with patch.object(policy.secrets, 'choice', side_effect=lambda choices: choices[0]) as choose:
            candidate = policy.random_office_ip('172.20.1.10')
        self.assertNotEqual(candidate, '172.20.1.10')
        self.assertNotIn('172.20.1.10', choose.call_args.args[0])

    def test_first_configuration_gets_random_address_without_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'config.txt'
            with patch.object(launcher, 'CFG', config), \
                 patch.object(launcher, 'random_office_ip', return_value='172.20.4.50'):
                self.assertEqual(launcher.read_fields(), ['', '', '172.20.4.50', '255.255.0.0', '3'])
            self.assertFalse(config.exists())

    def test_existing_configuration_is_preserved_without_rerandomizing(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'config.txt'
            original = b'test-account test-password 172.20.1.10 255.255.0.0 3\n'
            config.write_bytes(original)
            with patch.object(launcher, 'CFG', config), \
                 patch.object(launcher, 'random_office_ip', side_effect=AssertionError('must preserve')):
                self.assertEqual(launcher.read_fields()[2], '172.20.1.10')
            self.assertEqual(config.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
