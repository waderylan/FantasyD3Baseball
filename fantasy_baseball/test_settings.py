"""Deterministic test configuration; never loads deployment credentials."""

import os

os.environ['SECRET_KEY'] = 'tests-only-key-do-not-use-in-production'
os.environ['DEBUG'] = 'True'

from .settings import *  # noqa: F403

DATABASES['default']['NAME'] = ':memory:'  # noqa: F405
PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
INGEST_SECRET = 'test-ingest-secret'
