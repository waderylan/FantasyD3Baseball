"""Loopback-only settings for a separately marked simulation database."""
import os

from .settings import *  # noqa: F403
from simulation.isolation import load_workspace

if os.environ.get('FANTASY_SIMULATION') != '1' or not os.environ.get('FANTASY_SIMULATION_WORKSPACE'):
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured('Simulation settings require an explicitly created simulation workspace.')

SIMULATION_WORKSPACE, _marker = load_workspace(os.environ['FANTASY_SIMULATION_WORKSPACE'], base_dir=BASE_DIR,
                                               database_path=os.environ.get('FANTASY_DATABASE_PATH'))
SIMULATION_MODE = True
DATABASES['default']['NAME'] = _marker['database']
SECRET_KEY = _marker['secret_key']
DEBUG = True
ALLOWED_HOSTS = ['127.0.0.1', 'localhost', '[::1]']
SESSION_COOKIE_NAME = 'fantasy_sim_' + _marker['name']
CSRF_COOKIE_NAME = 'fantasy_sim_csrf_' + _marker['name']
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
CSRF_TRUSTED_ORIGINS = []
SECURE_HSTS_SECONDS = 0
SECURE_SSL_REDIRECT = False
INGEST_SECRET = ''
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
LOGGING['handlers']['file']['filename'] = SIMULATION_WORKSPACE / 'django.log'
