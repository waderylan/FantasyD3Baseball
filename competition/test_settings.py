"""Standalone core service test configuration."""
import os

os.environ.setdefault('SECRET_KEY', 'competition-tests-only')
os.environ.setdefault('DEBUG', 'True')

from fantasy_baseball.settings import *  # noqa: E402,F403

INSTALLED_APPS = [app for app in INSTALLED_APPS if app != 'competition'] + ['competition']
MIDDLEWARE = [item for item in MIDDLEWARE if item != 'league.middleware.FantasyTeamAuthMiddleware']
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
ROOT_URLCONF = 'fantasy_baseball.urls'
LOGGING = {}
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
