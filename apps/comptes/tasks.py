import logging

from celery import shared_task

from .confidentialite import purge_expired_otps

logger = logging.getLogger(__name__)


@shared_task
def purge_otps():
    """Tâche quotidienne : supprime les codes SMS de plus de 24 h."""
    deleted = purge_expired_otps()
    logger.info("Codes SMS supprimés : %d", deleted)
    return deleted
