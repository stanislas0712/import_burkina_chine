from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, phone, password, **extra_fields):
        if not phone:
            raise ValueError("Le numéro de téléphone est obligatoire.")
        user = self.model(phone=phone, **extra_fields)
        if password:
            user.set_password(password)
        else:
            # Les clients se connectent par OTP SMS : pas de mot de passe.
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, phone, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(phone, password, **extra_fields)

    def create_superuser(self, phone, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", User.Role.ADMIN)
        if not extra_fields["is_staff"] or not extra_fields["is_superuser"]:
            raise ValueError("Un super-utilisateur doit avoir is_staff et is_superuser.")
        return self._create_user(phone, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """Compte de la plateforme, identifié par son numéro de téléphone.

    Le visiteur n'a pas de compte : c'est un utilisateur anonyme.
    """

    class Role(models.TextChoices):
        CLIENT = "client", _("Client")
        SUPPLIER = "supplier", _("Fournisseuse partenaire")
        CATALOG_AGENT = "catalog_agent", _("Agent catalogue")
        LOGISTICS = "logistics", _("Gestionnaire logistique")
        ADMIN = "admin", _("Administrateur")

    phone = models.CharField(
        _("téléphone"),
        max_length=20,
        unique=True,
        help_text=_("Format international, ex. +22670000000"),
    )
    email = models.EmailField(_("e-mail"), blank=True)
    first_name = models.CharField(_("prénom"), max_length=150, blank=True)
    last_name = models.CharField(_("nom"), max_length=150, blank=True)
    role = models.CharField(_("rôle"), max_length=20, choices=Role.choices, default=Role.CLIENT)
    preferred_language = models.CharField(_("langue"), max_length=10, default="fr")
    sms_notifications = models.BooleanField(
        _("SMS de suivi de commande"),
        default=True,
        help_text=_("Le client peut les désactiver ; les codes de connexion sont toujours envoyés."),
    )

    is_active = models.BooleanField(_("actif"), default=True)
    is_staff = models.BooleanField(_("accès admin"), default=False)
    date_joined = models.DateTimeField(_("inscrit le"), default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = _("utilisateur")
        verbose_name_plural = _("utilisateurs")

    def __str__(self):
        return self.get_full_name() or self.phone

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name or self.phone

    @property
    def is_agency_staff(self):
        return self.role in {self.Role.CATALOG_AGENT, self.Role.LOGISTICS, self.Role.ADMIN}


class PhoneOTP(models.Model):
    """Code à usage unique envoyé par SMS pour la connexion des clients.

    Seul le haché du code est stocké ; le code expire et le nombre d'essais est limité.
    """

    phone = models.CharField(_("téléphone"), max_length=20, db_index=True)
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("code OTP")
        verbose_name_plural = _("codes OTP")
        ordering = ["-created_at"]

    def __str__(self):
        return f"OTP {self.phone} ({self.created_at:%d/%m %H:%M})"
