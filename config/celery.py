import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.reglages.dev")

app = Celery("config")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@app.on_after_finalize.connect
def setup_periodic_tasks(sender, **kwargs):
    # Paiements restés en attente : vérification auprès de l'agrégateur toutes les 5 minutes.
    sender.add_periodic_task(
        300.0, sender.signature("apps.paiements.tasks.reconcile_payments"), name="paiements"
    )
