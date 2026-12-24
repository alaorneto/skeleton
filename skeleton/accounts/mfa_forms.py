"""The allauth MFA forms of the core (``MFA_FORMS``, #956): the code typed on a numeric keypad.

allauth repeats the label of the code field as its placeholder and opens the letter keyboard on
a phone. TOTP and recovery codes are digits only, so the field asks for the numeric keypad, keeps
``one-time-code`` (the phone offers the code it received) and shows an example.

The field is drawn as the code it takes (#1118): tall and centred, six underlined places in two
groups of three (``data-otp``, ``site.js``), each digit shown as a large asterisk. The input stays the
real control and takes no seventh digit. Where a recovery code (8 digits) is also accepted, a button of
``site.js`` changes the field to it (#1523); without JavaScript the field takes both lengths.
"""

from typing import Any

from allauth.mfa.base.forms import AuthenticateForm, ReauthenticateForm
from allauth.mfa.totp.forms import ActivateTOTPForm
from django.utils.translation import gettext_lazy

CODE_ATTRS: dict[str, Any] = {
    "inputmode": "numeric",
    "autocomplete": "one-time-code",
    "placeholder": "___ ___",
    "maxlength": "6",
    "class": "otp-input",
    "data-otp": "6",
    "spellcheck": "false",
    "autocapitalize": "none",
}
# The length of a recovery code and the labels of the button that changes the field (``site.js``).
RECOVERY_ATTRS: dict[str, Any] = {
    "maxlength": "8",
    "data-otp-recovery": gettext_lazy("Usar um código de recuperação"),
    "data-otp-app": gettext_lazy("Usar o código do aplicativo"),
}
WITH_RECOVERY = gettext_lazy("Os 6 dígitos do aplicativo autenticador ou um dos seus códigos de recuperação.")


class CodeFieldMixin:
    code_help = gettext_lazy("Os 6 dígitos que o aplicativo autenticador mostra agora.")
    code_attrs = CODE_ATTRS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["code"]
        field.widget.attrs.update(self.code_attrs)
        field.help_text = self.code_help


class RecoveryCodeFieldMixin(CodeFieldMixin):
    code_help = WITH_RECOVERY
    code_attrs = {**CODE_ATTRS, **RECOVERY_ATTRS}


class GuidedAuthenticateForm(RecoveryCodeFieldMixin, AuthenticateForm):
    pass


class GuidedReauthenticateForm(RecoveryCodeFieldMixin, ReauthenticateForm):
    pass


class GuidedActivateTOTPForm(CodeFieldMixin, ActivateTOTPForm):
    pass
