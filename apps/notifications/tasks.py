import logging

from celery import shared_task
from django.utils import timezone

from .gateways import GatewayError, get_gateway
from .models import SmsLog

logger = logging.getLogger(__name__)

MAX_RETRIES = 6  # environ 1 h au total avec l'attente exponentielle


@shared_task(bind=True, max_retries=MAX_RETRIES)
def deliver_sms(self, log_id: int, phone: str, message: str):
    log = SmsLog.objects.filter(pk=log_id).first()
    if log is None or log.status == SmsLog.Status.SENT:
        return None
    log.attempts += 1
    try:
        result = get_gateway(log.gateway or None).send(phone, message)
    except GatewayError as exc:
        log.error = str(exc)[:255]
        final = self.request.retries >= MAX_RETRIES
        log.status = SmsLog.Status.FAILED if final else SmsLog.Status.QUEUED
        log.save(update_fields=["attempts", "error", "status"])
        if final:
            logger.error("SMS %s abandonné après %d essais : %s", log.pk, log.attempts, exc)
            return None
        # Attente exponentielle : 30 s, 1 min, 2 min, 4 min… plafonnée à 30 min.
        raise self.retry(exc=exc, countdown=min(30 * 2**self.request.retries, 1800)) from exc
    log.status = SmsLog.Status.SENT
    log.sent_at = timezone.now()
    log.provider_id = result.provider_id
    log.cost = result.cost
    log.error = ""
    log.save(update_fields=["attempts", "status", "sent_at", "provider_id", "cost", "error"])
    return log.pk
