"""The allauth MFA forms of the core (``MFA_FORMS``, #956): the code typed on a numeric keypad.

allauth repeats the label of the code field as its placeholder and opens the letter keyboard on
a phone. TOTP and recovery codes are digits only, so the field asks for the numeric keypad, keeps
``one-time-code`` (the phone offers the code it received) and shows an example.

The field is drawn as the code it takes (#1118): tall and centred, six underlined places in two
groups of three (``data-otp``, ``site.js``), each digit shown as a large asterisk. The input stays the
real control; a recovery code (8 digits) still fits.
"""

from allauth.mfa.base.forms import AuthenticateForm, ReauthenticateForm
from allauth.mfa.totp.forms import ActivateTOTPForm
from django.utils.translation import gettext_lazy

CODE_ATTRS = {
    "inputmode": "numeric",
    "autocomplete": "one-time-code",
    "placeholder": "___ ___",
    "maxlength": "8",
    "class": "otp-input",
    "data-otp": "6",
    "spellcheck": "false",
    "autocapitalize": "none",
}
WITH_RECOVERY = gettext_lazy("Os 6 dígitos do aplicativo autenticador ou um dos seus códigos de recuperação.")


class CodeFieldMixin:
    code_help = gettext_lazy("Os 6 dígitos que o aplicativo autenticador mostra agora.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["code"]
        field.widget.attrs.update(CODE_ATTRS)
        field.help_text = self.code_help


class GuidedAuthenticateForm(CodeFieldMixin, AuthenticateForm):
    code_help = WITH_RECOVERY


class GuidedReauthenticateForm(CodeFieldMixin, ReauthenticateForm):
    code_help = WITH_RECOVERY


class GuidedActivateTOTPForm(CodeFieldMixin, ActivateTOTPForm):
    pass
