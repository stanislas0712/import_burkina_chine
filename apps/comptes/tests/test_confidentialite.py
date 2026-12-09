"""Confidentialité : journaux, cache des pages personnelles, conservation des codes SMS."""

import logging
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.comptes.confidentialite import mask_phone, purge_expired_otps
from apps.comptes.models import PhoneOTP, User
from apps.notifications.gateways import ConsoleGateway


def test_phone_is_masked():
    assert mask_phone("+22670123456") == "+226 •• •• •• 56"
    assert "70123" not in mask_phone("+22670123456")
    assert mask_phone("") == "••"


def test_sms_log_never_contains_the_full_number(caplog, settings):
    settings.OTP_SHOW_CODE = False
    with caplog.at_level(logging.INFO):
        ConsoleGateway().send("+22670123456", "Votre code de connexion : 123456")
    assert "70123456" not in caplog.text
    assert "123456" not in caplog.text


@pytest.mark.django_db
@pytest.mark.parametrize("url", ["/connexion/", "/panier/", "/fournisseuse/login/"])
def test_private_pages_are_never_cached(client, url):
    response = client.get(url)
    assert "no-store" in response["Cache-Control"]
    assert "private" in response["Cache-Control"]
    assert response["X-Robots-Tag"] == "noindex, nofollow"


@pytest.mark.django_db
def test_any_page_of_a_logged_in_user_is_never_cached(client):
    client.force_login(User.objects.create_user(phone="+22670111222"))
    response = client.get("/")
    assert "no-store" in response["Cache-Control"]


@pytest.mark.django_db
def test_public_catalog_stays_cacheable_for_visitors(client):
    response = client.get("/")
    assert "no-store" not in response.get("Cache-Control", "")
    assert "X-Robots-Tag" not in response


@pytest.mark.django_db
def test_old_sms_codes_are_purged():
    now = timezone.now()
    old = PhoneOTP.objects.create(phone="+22670000001", code_hash="x", expires_at=now)
    recent = PhoneOTP.objects.create(phone="+22670000002", code_hash="x", expires_at=now)
    PhoneOTP.objects.filter(pk=old.pk).update(created_at=now - timedelta(days=2))
    assert purge_expired_otps() == 1
    assert list(PhoneOTP.objects.values_list("pk", flat=True)) == [recent.pk]


@pytest.mark.django_db
def test_purge_command(capsys):
    call_command("purger_codes_sms")
    assert "supprimé" in capsys.readouterr().out
