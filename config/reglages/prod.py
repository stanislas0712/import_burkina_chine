"""Réglages de production (VPS Docker Compose, puis AWS)."""

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403
from .base import env

DEBUG = False
OTP_SHOW_CODE = False  # jamais de code SMS affiché à l'écran en production

# Paiements réels : l'agrégateur simulé n'est jamais disponible en production.
PAYMENT_PROVIDER = env("PAYMENT_PROVIDER", default="cinetpay")
if PAYMENT_PROVIDER == "simulated":
    raise ImproperlyConfigured("PAYMENT_PROVIDER=simulated est interdit en production.")

# HTTPS partout (Nginx termine TLS et transmet X-Forwarded-Proto).
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_CONTENT_TYPE_NOSNIFF = True
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])

# Nginx devant Gunicorn : il doit transmettre
#   proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
NUM_PROXIES = env.int("NUM_PROXIES", default=1)

# Stockage objets S3 / MinIO.
# Photos produits : publiques. Factures et documents de douane : privés,
# servis par URL signée à durée limitée (voir STORAGES["private"]).
_S3_OPTIONS = {
    "access_key": env("S3_ACCESS_KEY"),
    "secret_key": env("S3_SECRET_KEY"),
    "endpoint_url": env("S3_ENDPOINT_URL", default=None),
    "region_name": env("S3_REGION", default=None),
}
STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            **_S3_OPTIONS,
            "bucket_name": env("S3_PUBLIC_BUCKET"),
            "querystring_auth": False,
            "default_acl": None,
        },
    },
    "private": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            **_S3_OPTIONS,
            "bucket_name": env("S3_PRIVATE_BUCKET"),
            "querystring_auth": True,
            "querystring_expire": 600,
        },
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage",
    },
}

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = True
