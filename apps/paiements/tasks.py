from celery import shared_task

from . import services


@shared_task
def reconcile_payments():
    return services.reconcile()
