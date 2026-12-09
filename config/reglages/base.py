"""Réglages communs à tous les environnements.

Les valeurs propres à un environnement viennent des variables d'environnement
(fichier .env en local), lues avec django-environ.
"""

from pathlib import Path

import environ
from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "django_htmx",
    "storages",
    "axes",
    "django_otp",
    "django_otp.plugins.otp_totp",
]
LOCAL_APPS = [
    "apps.comptes",
    "apps.catalogue",
    "apps.commandes",
    "apps.paiements",
    "apps.sourcing",
    "apps.fournisseuse",
    "apps.backoffice",
    "apps.journal",
    "apps.notifications",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.securite.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Double authentification de l'équipe : code TOTP exigé pour toute page de l'administration.
    "django_otp.middleware.OTPMiddleware",
    "apps.comptes.deux_facteurs.StaffTwoFactorMiddleware",
    "apps.comptes.confidentialite.PrivatePagesMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    # Verrouillage après trop d'échecs de mot de passe : en dernier, comme le demande django-axes.
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.catalogue.context_processors.storefront",
            ],
        },
    },
]

# ---------------------------------------------------------------------------
# Boutique
# ---------------------------------------------------------------------------
# Nombre de proxys de confiance devant Django (Nginx = 1). Sert à lire la vraie IP
# du visiteur dans X-Forwarded-For pour les limites d'envoi d'OTP et de connexion.
NUM_PROXIES = env.int("NUM_PROXIES", default=0)

SITE_NAME = env("SITE_NAME", default="ImportFaso")
DELIVERY_FEE_XOF = env.int("DELIVERY_FEE_XOF", default=1500)  # livraison locale à Ouagadougou
LOGIN_URL = "accounts:login"

# Adresse de l'administration. En production, choisir un chemin difficile à deviner
# (ex. « gestion-7f3k2/ ») : les robots qui essaient /admin/ tombent sur une 404.
ADMIN_URL = env("ADMIN_URL", default="admin/")

# ---------------------------------------------------------------------------
# Paiements Mobile Money (Orange Money, Moov Money)
# ---------------------------------------------------------------------------
# « simulated » en développement ; « cinetpay » en production (voir prod.py).
PAYMENT_PROVIDER = env("PAYMENT_PROVIDER", default="simulated")
# Adresse publique du site, pour les adresses de notification et de retour données
# à l'agrégateur (ex. https://importfaso.bf). Vide : déduite de la requête.
SITE_URL = env("SITE_URL", default="")
# Seuls hôtes vers lesquels le client peut être envoyé pour payer.
PAYMENT_REDIRECT_HOSTS = env.list("PAYMENT_REDIRECT_HOSTS", default=["checkout.cinetpay.com"])
# Un paiement resté en attente plus longtemps est déclaré expiré.
PAYMENT_EXPIRY_MINUTES = env.int("PAYMENT_EXPIRY_MINUTES", default=120)
# Clés CinetPay : uniquement dans les variables d'environnement, jamais dans le code.
CINETPAY_API_KEY = env("CINETPAY_API_KEY", default="")
CINETPAY_SITE_ID = env("CINETPAY_SITE_ID", default="")
CINETPAY_SECRET_KEY = env("CINETPAY_SECRET_KEY", default="")
CINETPAY_BASE_URL = env("CINETPAY_BASE_URL", default="https://api-checkout.cinetpay.com/v2")

# ---------------------------------------------------------------------------
# SMS : « console » en développement (journal), « orange » en production
# ---------------------------------------------------------------------------
SMS_GATEWAY = env("SMS_GATEWAY", default="console")
ORANGE_SMS_CLIENT_ID = env("ORANGE_SMS_CLIENT_ID", default="")
ORANGE_SMS_CLIENT_SECRET = env("ORANGE_SMS_CLIENT_SECRET", default="")
ORANGE_SMS_SENDER = env("ORANGE_SMS_SENDER", default="")  # numéro expéditeur, ex. +22600000000
ORANGE_SMS_BASE_URL = env("ORANGE_SMS_BASE_URL", default="https://api.orange.com")

# Équipe : session de 4 heures au plus, puis nouvelle connexion (mot de passe + code TOTP).
STAFF_SESSION_SECONDS = env.int("STAFF_SESSION_SECONDS", default=4 * 3600)
# Nom affiché dans l'application d'authentification du téléphone.
OTP_TOTP_ISSUER = env("SITE_NAME", default="ImportFaso")

# ---------------------------------------------------------------------------
# Connexions par mot de passe (administration, fournisseuse) : django-axes
# ---------------------------------------------------------------------------
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
# 5 échecs pour un même compte depuis une même adresse → 30 minutes de blocage.
# Le couple compte + adresse évite qu'un inconnu bloque la fournisseuse à distance.
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 0.5  # heures
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
# Champ du formulaire de connexion (sinon axes lirait « phone », le champ du modèle,
# et ne relierait jamais les échecs au compte visé).
AXES_USERNAME_FORM_FIELD = "username"
AXES_USE_ATTEMPT_EXPIRATION = True  # les échecs anciens sont oubliés au bout de 30 min
AXES_CLIENT_IP_CALLABLE = "apps.comptes.net.client_ip"
AXES_CLIENT_STR_CALLABLE = "apps.comptes.confidentialite.axes_client_str"
AXES_LOCKOUT_TEMPLATE = "comptes/verrouille.html"
# Confidentialité : pas de registre des connexions réussies (téléphone, adresse, navigateur).
AXES_DISABLE_ACCESS_LOG = True
AXES_VERBOSE = False

# Pays dont les numéros mobiles sont acceptés (connexion, destinataire de commande) :
# Burkina Faso et pays voisins. Codes ISO séparés par des virgules dans .env.
PHONE_ALLOWED_REGIONS = env.list("PHONE_ALLOWED_REGIONS", default=["BF", "CI", "ML", "TG", "NE", "BJ", "GH"])

# Nombre maximal de codes SMS envoyés par heure, tous numéros confondus.
OTP_GLOBAL_HOURLY_MAX = env.int("OTP_GLOBAL_HOURLY_MAX", default=300)

# Affichage du code SMS à l'écran : uniquement en développement (voir dev.py).
OTP_SHOW_CODE = False

# ---------------------------------------------------------------------------
# Base de données : PostgreSQL 16 (recherche plein texte native)
# ---------------------------------------------------------------------------
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Authentification
# ---------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"

# Argon2 en premier : les nouveaux mots de passe sont hachés avec Argon2.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---------------------------------------------------------------------------
# Langue et fuseau : clients en français, heure de Ouagadougou (UTC+0)
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "fr"
LANGUAGES = [
    ("fr", "Français"),
    ("en", "English"),
    ("zh-hans", "简体中文"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "Africa/Ouagadougou"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Fichiers statiques et médias
# ---------------------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# ---------------------------------------------------------------------------
# Django REST Framework
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 24,
}

# ---------------------------------------------------------------------------
# Celery + Redis : SMS, taux de change, e-mails, redimensionnement d'images
# ---------------------------------------------------------------------------
REDIS_URL = env("REDIS_URL", default="redis://127.0.0.1:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ACKS_LATE = True
# Tâches planifiées (processus `celery -A config beat`).
CELERY_BEAT_SCHEDULE = {
    "taux-du-marche-chaque-matin": {
        "task": "apps.backoffice.tasks.fetch_exchange_rate",
        "schedule": crontab(hour=8, minute=0),
    },
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
    }
}

# ---------------------------------------------------------------------------
# Journalisation
# ---------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
