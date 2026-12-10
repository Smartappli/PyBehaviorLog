import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config.signing import signing_key


class SigningKeyTests(SimpleTestCase):
    @patch.dict(os.environ, clear=True)
    def test_workers_share_the_key_created_on_first_start(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with ThreadPoolExecutor(max_workers=8) as workers:
                keys = set(workers.map(lambda _: signing_key(root, debug=True), range(16)))
            self.assertEqual(keys, {signing_key(root, debug=True)})
            self.assertEqual(list(root.iterdir()), [root / '.django-secret-key'])

    @patch.dict(os.environ, clear=True)
    def test_production_requires_a_secret_or_explicit_key_file(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(ImproperlyConfigured):
                signing_key(root, debug=False)
            os.environ['PYBEHAVIORLOG_SECRET_KEY_FILE'] = str(root / 'installation-key')
            persistent = signing_key(root, debug=False)
            os.environ['DJANGO_SECRET_KEY'] = 'change-this-to-a-long-random-secret'
            self.assertEqual(signing_key(root, debug=False), persistent)
            os.environ['DJANGO_SECRET_KEY'] = 'provided-by-deployment'
            self.assertEqual(signing_key(root, debug=False), os.environ['DJANGO_SECRET_KEY'])
