from django.apps import AppConfig


class ControlConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "control"
    verbose_name = "Control plane"

    def ready(self):
        from control.db import install_tenant_guard

        install_tenant_guard()
