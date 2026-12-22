"""The allauth forms of the core (``ACCOUNT_FORMS``, ``SOCIALACCOUNT_FORMS``) and their fields (#956).

Besides the policy (invitations, local password), every form gets the controls of the design
guide (docs/ui-design.md, "Formulários"): a password field says to the browser whether it is the
current or a new password and gets the show/hide button, an email field shows an example instead
of repeating its label. The attributes are the ones of ``skeleton.web.form_widgets.SecretInput``,
written here because this package never imports the web surface (docs/architecture.md).
"""

from allauth.account.forms import (
    AddEmailForm,
    ChangePasswordForm,
    LoginForm,
    ReauthenticateForm,
    ResetPasswordForm,
    ResetPasswordKeyForm,
    SetPasswordForm,
    SignupForm,
)
from allauth.core import context
from allauth.socialaccount.forms import SignupForm as SocialSignupForm
from django import forms
from django.contrib.auth.password_validation import MinimumLengthValidator, get_default_password_validators
from django.utils.translation import gettext, gettext_lazy

from skeleton.accounts.emails import normalize_email
from skeleton.accounts.services import password_allowed
from skeleton.tenancy.external import pending_invitation as pending_external_invitation
from skeleton.tenancy.invitations import pending_invitation

EMAIL_EXAMPLE = "nome@empresa.com.br"
# The fields where the person types the password she has; any other password field is a new one.
CURRENT_PASSWORDS = frozenset({"password", "oldpassword"})


def secret_attrs(autocomplete: str) -> dict:
    """The attributes of a password typed by the person (``SecretInput``): reveal button included."""
    return {
        "autocomplete": autocomplete,
        "spellcheck": "false",
        "autocapitalize": "none",
        "data-reveal": "",
        "data-reveal-show": gettext_lazy("Mostrar"),
        "data-reveal-hide": gettext_lazy("Ocultar"),
    }


def password_rule() -> str:
    """The length rule in one short line; the other rules appear as errors when a password breaks them."""
    for validator in get_default_password_validators():
        if isinstance(validator, MinimumLengthValidator):
            return gettext("Pelo menos %(count)d caracteres.") % {"count": validator.min_length}
    return ""


NEW_PASSWORD_LABELS = (gettext_lazy("Nova senha"), gettext_lazy("Repita a nova senha"))


def new_password_fields(form, labels=NEW_PASSWORD_LABELS):
    """The pair of new password fields with the words of the core and the one-line rule (#1490)."""
    form.fields["password1"].label, form.fields["password2"].label = labels
    form.fields["password1"].help_text = password_rule()


def guide_fields(form, *, login_field: str | None = None) -> None:
    """Apply the guide to allauth's fields: placeholders as examples, ``autocomplete`` and reveal.

    ``login_field`` names the field that identifies the account at the login (``username``).
    """
    for name, field in form.fields.items():
        widget = field.widget
        if isinstance(widget, forms.PasswordInput):
            widget.attrs.pop("placeholder", None)  # allauth repeats the label there.
            widget.attrs.update(secret_attrs("current-password" if name in CURRENT_PASSWORDS else "new-password"))
        elif isinstance(field, forms.EmailField):
            widget.attrs["placeholder"] = EMAIL_EXAMPLE
            widget.attrs["autocomplete"] = "username" if name == login_field else "email"
            widget.attrs.setdefault("spellcheck", "false")
            widget.attrs.setdefault("autocapitalize", "none")


class GuideFieldsMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        guide_fields(self)


class GuidedLoginForm(LoginForm):
    """The login: the email is the account's ``username`` for the browser, the password the current one."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        guide_fields(self, login_field="login")
        if "remember" in self.fields:
            # Sentence case, as every label of the interface (allauth's catalog says "Lembrar de Mim").
            self.fields["remember"].label = gettext_lazy("Lembrar de mim")


class GuidedAddEmailForm(GuideFieldsMixin, AddEmailForm):
    pass


class GuidedReauthenticateForm(GuideFieldsMixin, ReauthenticateForm):
    pass


def _invited(request):
    """The invitation this sign-up comes from: a member's one or a portal's one by email (#1490)."""
    if request is None:
        return None
    return pending_invitation(request) or pending_external_invitation(request)


class InvitationSignupForm(SignupForm):
    """The sign-up; from an invitation, the email is fixed and the name comes from it (#1076).

    The name the administrator typed on the invitation is the initial value of "Nome": the person
    keeps it or changes it, and ``AccountAdapter.save_user`` writes it to the new account.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        guide_fields(self)
        new_password_fields(self, (gettext_lazy("Senha"), gettext_lazy("Repita a senha")))
        proof = self.invitation = _invited(context.request)
        if proof is not None:
            self.initial["email"] = proof.email
            self.fields["email"].disabled = True
            self.fields["email"].label = gettext_lazy("E-mail do convite (não pode mudar)")
            self.fields["name"] = forms.CharField(
                label=gettext_lazy("Nome"),
                max_length=300,
                required=False,
                initial=getattr(proof, "name", ""),
                help_text=gettext_lazy("Como você aparece para as outras pessoas. Dá para mudar depois no perfil."),
                widget=forms.TextInput(attrs={"autocomplete": "name"}),
            )
            self.order_fields(["name", "email"])

    def clean_email(self):
        email = super().clean_email()
        proof = _invited(context.request)
        if proof is not None and normalize_email(email) != proof.email:
            raise forms.ValidationError(gettext("O email do convite não pode ser alterado."))
        return email


class InvitationSocialSignupForm(SocialSignupForm):
    """Collect a real email through allauth without changing invitation scope."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        guide_fields(self)
        request = context.request
        proof = pending_invitation(request) if request is not None else None
        if proof is not None:
            self.initial["email"] = proof.email
            self.fields["email"].disabled = True

    def clean_email(self):
        email = super().clean_email()
        request = context.request
        proof = pending_invitation(request) if request is not None else None
        if proof is not None and normalize_email(email) != proof.email:
            raise forms.ValidationError(gettext("O email do convite não pode ser alterado."))
        return email


class PasswordPolicyMixin:
    def clean(self):
        data = super().clean()
        if self.user is None or not password_allowed(self.user):
            raise forms.ValidationError(gettext("O login com senha local não está disponível."))
        return data

    def save(self, *args, **kwargs):
        # Recheck at use, not only when a reset token was issued or form was first displayed.
        if self.user is None or not password_allowed(self.user):
            raise forms.ValidationError(gettext("O login com senha local não está disponível."))
        return super().save(*args, **kwargs)


class PolicyResetPasswordForm(GuideFieldsMixin, ResetPasswordForm):
    def clean_email(self):
        email = super().clean_email()
        self.users = [user for user in self.users if password_allowed(user)]
        return email


class NewPasswordMixin(PasswordPolicyMixin, GuideFieldsMixin):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        new_password_fields(self)


class PolicyResetPasswordKeyForm(NewPasswordMixin, ResetPasswordKeyForm):
    pass


class PolicyChangePasswordForm(NewPasswordMixin, ChangePasswordForm):
    sections = ((None, (("oldpassword", 12), ("password1", 6), ("password2", 6))),)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The recovery is asked for signed out: the link of the message ends this session anyway.
        self.fields["oldpassword"].label = gettext_lazy("Senha atual")
        self.fields["oldpassword"].help_text = gettext_lazy(
            "Esqueceu? Saia da conta e use “Esqueceu a senha?” na entrada."
        )


class PolicySetPasswordForm(NewPasswordMixin, SetPasswordForm):
    pass


class PhoneCodeForm(forms.Form):
    """The one-time code sent to the phone of a portal invitation (#1422), typed on a numeric keypad.

    Drawn like the code of the authenticator (``mfa_forms.CODE_ATTRS``); the value goes only in the
    body of the POST, never in the URL, and is never kept by the form.
    """

    code = forms.CharField(
        label=gettext_lazy("Código"),
        max_length=6,
        min_length=6,
        help_text=gettext_lazy("Os 6 dígitos da mensagem."),
        widget=forms.TextInput(
            attrs={
                "inputmode": "numeric",
                "autocomplete": "one-time-code",
                "placeholder": "___ ___",
                "maxlength": "6",
                "class": "otp-input",
                "data-otp": "6",
                "spellcheck": "false",
                "autocapitalize": "none",
            }
        ),
    )
