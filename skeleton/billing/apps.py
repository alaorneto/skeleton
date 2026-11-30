from django.apps import AppConfig
from django.utils.translation import gettext_lazy


class BillingConfig(AppConfig):
    name = "skeleton.billing"
    label = "sk_billing"
    verbose_name = gettext_lazy("Cobrança")
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.conf import settings

        from skeleton.common.entitlements import register_exempt_segment, register_policy
        from skeleton.common.packages import register_package_policy

        from . import checks  # noqa: F401 - registers the billing checks
        from .dunning import register_dunning
        from .entitlements import POLICY
        from .events import register_billing_events
        from .extras import register_extras
        from .jobs import register_billing_jobs
        from .notices import register_notices
        from .package_policy import POLICY as PACKAGE_POLICY
        from .payments import register_payment_jobs
        from .providers import asaas, mercadopago, stripe
        from .usage import register_usage
        from .vouchers import register_voucher_lines

        # The policy is always registered and answers "allow everything" while billing is off,
        # so a setting override in tests or at runtime needs no new registration.
        register_policy(POLICY)
        register_exempt_segment("billing")
        register_package_policy(PACKAGE_POLICY)  # The packages become subscription items (#1034).
        register_billing_events()
        register_voucher_lines()
        register_usage()
        register_extras()  # Members and MB above the allowance (#1037).
        register_dunning()
        register_notices()
        register_payment_jobs(enabled=bool(getattr(settings, "SKELETON_BILLING_ENABLED", False)))
        stripe.register()
        mercadopago.register()
        asaas.register()
        register_billing_jobs(enabled=bool(getattr(settings, "SKELETON_BILLING_ENABLED", False)))
