import os
from unittest.mock import patch

from django.test import SimpleTestCase

from config.settings import build_database_config


class PostgreSQLSettingsTests(SimpleTestCase):
    def test_pool_manages_connection_lifetime(self):
        environment = {'POSTGRES_DB': 'pybehaviorlog', 'PYBEHAVIORLOG_FORCE_EXTERNAL_DB': '1'}
        with patch.dict(os.environ, environment, clear=True):
            database = build_database_config()

        self.assertTrue(database['OPTIONS']['pool'])
        self.assertEqual(database['CONN_MAX_AGE'], 0)
