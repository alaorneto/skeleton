from allauth.account.auth_backends import AuthenticationBackend


class SkeletonAuthenticationBackend(AuthenticationBackend):
    def user_can_authenticate(self, user):
        return bool(
            super().user_can_authenticate(user)
            and user.deleted_at is None
            and user.local_password_allowed
            and not user.is_service_account  # Service accounts never log in (#44).
        )

    def get_user(self, user_id):
        # SSO-only identities may retain a session on this backend, but never authenticate by password.
        from django.contrib.auth import get_user_model

        try:
            # The profile comes in the same statement: the language, time zone and colour scheme of
            # every authenticated request read it right after (#1225). A person without a profile
            # row reads as before: ``user.profile`` raises, and its readers treat that as "none".
            user = get_user_model().objects.select_related("profile").get(pk=user_id)
        except get_user_model().DoesNotExist:
            return None
        # A service account never holds a session, even one forged or left over.
        return user if user.is_active and user.deleted_at is None and not user.is_service_account else None

    def get_user_permissions(self, user_obj, obj=None):
        return set()

    def get_group_permissions(self, user_obj, obj=None):
        return set()

    def get_all_permissions(self, user_obj, obj=None):
        return set()

    def has_perm(self, user_obj, perm, obj=None):
        from skeleton.accounts.platform import is_platform_admin

        return is_platform_admin(user_obj)

    def has_module_perms(self, user_obj, app_label):
        return self.has_perm(user_obj, app_label)
