"""Exercise installed core rendering and signed-base source adoption with a real wheel."""

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from skeleton.distribution import adopt_source_core, build_core_release, source_adoption_plan, wheel_inventory
from skeleton.system.packages import PackageError, validate_package

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.posix


def checkout_traces():
    """What a build in the checkout leaves there, each with its last change."""
    found = [*ROOT.glob("*.egg-info"), *ROOT.glob("skeleton_protocol/*.egg-info")]
    found += [path for path in (ROOT / "build", ROOT / "skeleton_protocol" / "build") if path.exists()]
    return {path: max(item.stat().st_mtime_ns for item in (path, *path.rglob("*"))) for path in found}


def wheel_of(directory, project, package):
    """Build the wheel of ``project`` from a copy of ``package`` in ``directory``, never in the checkout.

    setuptools writes the egg-info beside the source. In the checkout, which is on ``sys.path``, the
    other processes of the suite would read a core without its version while it is written (#1512).
    """
    source, output = directory / "source", directory / "wheel"
    source.mkdir()
    for path in (project / "pyproject.toml", *project.glob("LICENSE*")):
        shutil.copy2(path, source)
    ignore = shutil.ignore_patterns("__pycache__", "build", "*.egg-info")
    # The protocol library is a package whose own directory is the project (``package-dir``).
    shutil.copytree(package, source if package == project else source / package.name, ignore=ignore, dirs_exist_ok=True)
    before = checkout_traces()
    command = [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--wheel-dir", str(output)]
    subprocess.run([*command, str(source)], cwd=directory, check=True, capture_output=True, text=True)
    assert checkout_traces() == before, "the build wrote in the checkout"
    (wheel,) = output.glob("*.whl")
    return wheel


@pytest.fixture(scope="module")
def core_wheel(tmp_path_factory):
    return wheel_of(tmp_path_factory.mktemp("core-wheel"), ROOT, ROOT / "skeleton")


@pytest.fixture(scope="module")
def protocol_wheel(tmp_path_factory):
    """The skeleton-protocol wheel (#1152): the core package carries it beside the core wheel."""
    project = ROOT / "skeleton_protocol"
    return wheel_of(tmp_path_factory.mktemp("protocol-wheel"), project, project)


@pytest.fixture
def signed_core(core_wheel, tmp_path):
    base = wheel_inventory(core_wheel)
    key = Ed25519PrivateKey.generate()
    private = tmp_path / "publisher.pem"
    private.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    manifest = {
        "manifest_version": 1,
        "kind": "core",
        "component_id": "django-skeleton",
        "name": "Skeleton",
        "description": "Test core release",
        "version": base["version"],
        "publisher": "fixture-publisher",
        "compatibility": {"skeleton": ">=0.1.0,<1.0.0", "python": ">=3.12,<3.15", "django": ">=5.2,<5.3"},
        "dependencies": {},
        "migrations": {"leaves": [], "from_versions": ">=0.1.0"},
        "files": [],
        "python_dependencies": [
            {
                "name": "django-skeleton",
                "version": base["version"],
                "wheel": "wheels/" + core_wheel.name,
                "sha256": "0" * 64,
            }
        ],
        "lifecycle": {"data_retention": "retain", "maintenance": True, "backup": True},
    }
    source = tmp_path / "manifest.json"
    source.write_text(json.dumps(manifest))
    release = build_core_release(core_wheel, source, tmp_path / "core.skapp", private)
    return validate_package(release, {"fixture-publisher": key.public_key()})


def unpack_core(wheel, destination):
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.startswith("skeleton/") and not name.endswith("/"):
                path = destination / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(archive.read(name))


def test_real_wheel_contains_only_core_and_preserves_historical_resources(core_wheel):
    base = wheel_inventory(core_wheel)
    assert "skeleton/accounts/migrations/0001_initial.py" in base["files"]
    assert "skeleton/system/migrations/0002_technical_privileges.py" in base["files"]
    assert any("/templates/" in name for name in base["files"])
    assert any("/static/" in name for name in base["files"])
    with zipfile.ZipFile(core_wheel) as archive:
        assert all(name.startswith("skeleton/") or ".dist-info/" in name for name in archive.namelist())


def test_wheel_installs_outside_checkout_and_all_project_profiles_start(core_wheel, protocol_wheel, tmp_path):
    target = tmp_path / "installed"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--target",
            str(target),
            str(core_wheel),
            str(protocol_wheel),
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    project = tmp_path / "project"
    project.mkdir()
    shutil.copytree(ROOT / "config", project / "config", ignore=shutil.ignore_patterns("__pycache__"))
    (project / "applications").mkdir()
    (project / "applications/__init__.py").write_text("")
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(project), str(target)]),
        "SKELETON_PROJECT_ROOT": str(project),
        "SKELETON_ENABLE_EXAMPLE_APP": "false",
        "DJANGO_SECRET_KEY": "fixture-only",
        "DJANGO_ALLOWED_HOSTS": "testserver",
        "DATABASE_URL": "postgres://skeleton_runtime:fixture@127.0.0.1:5433/skeleton_test",
        "CACHE_URL": "rediscache://127.0.0.1:6380/0",
        "EMAIL_URL": "smtp://127.0.0.1:2525",
        "DEFAULT_FROM_EMAIL": "fixture@example.test",
        "MFA_ENCRYPTION_KEYS": "dV6nwLEp9c3A8-yiLskMRFbJaUMoXXJ-_SNkrulBj8I=",
    }
    for key in ("SSO_PROVIDER_CONFIG_PATH", "SKELETON_DEPLOYMENT_INVENTORY", "SKELETON_MAINTENANCE_MARKER"):
        env.pop(key, None)
    code = """
import django
from pathlib import Path
django.setup()
from django.apps import apps
from django.conf import settings
from skeleton.versioning import core_version
import skeleton
assert Path(skeleton.__file__).resolve().is_relative_to(Path(TARGET))
assert settings.BASE_DIR == Path(PROJECT)
assert settings.AUTH_USER_MODEL == 'sk_accounts.User'
assert apps.get_app_config('sk_accounts').name == 'skeleton.accounts'
assert core_version()['origin'] == 'installed'
from django.template.loader import get_template
get_template('account/login.html')
from contextlib import ExitStack
from django import forms
from django.core.exceptions import ValidationError
from django.db import connections
from django.template.loader import render_to_string
from django.utils.html import escape
from skeleton.web.presentation import _accessible

literal = '{{ user.email }} <script>alert("wheel")</script>'

class WheelForm(forms.Form):
    revision = forms.IntegerField(widget=forms.HiddenInput)
    title = forms.CharField(label='Title ' + literal, help_text='Help ' + literal)
    body = forms.CharField(
        label='Body ' + literal,
        widget=forms.Textarea(attrs={'rows': 8, 'data-crud-rows': 8}),
    )

    class Media:
        css = {'all': ('admin/css/forms.css',)}
        js = ('admin/js/core.js',)

    def clean_title(self):
        raise ValidationError('Invalid ' + literal)

form = WheelForm({'revision': '7', 'title': literal, 'body': literal})
assert not form.is_valid()
entries = []
for name, span in (('title', 4), ('body', 8)):
    bound = form[name]
    _accessible(bound)
    entries.append({
        'bound': bound, 'label': bound.label, 'help_text': bound.help_text,
        'read_only': False, 'col_span': span,
    })
section = {
    'id': 'installed', 'label': 'Section ' + literal, 'columns': 2,
    'tab_id': None, 'fields': entries,
}
readonly_section = {
    **section,
    'fields': [
        {'label': 'Title ' + literal, 'value': literal, 'help_text': 'Help ' + literal,
         'read_only': True, 'col_span': 4},
        {'label': 'Body ' + literal, 'value': 'Readonly ' + literal,
         'help_text': '', 'read_only': True, 'col_span': 8},
    ],
}

def forbid_database(execute, sql, params, many, context):
    raise AssertionError('Wheel presentation must not access the database')

with ExitStack() as stack:
    for connection in connections.all():
        stack.enter_context(connection.execute_wrapper(forbid_database))
    html = render_to_string('skeleton/web/form.html', {
        'form': form, 'sections': [section], 'title': 'Installed form',
        'csrf_token': 'wheel-csrf', 'user': {'email': 'MUST-NOT-INTERPOLATE'},
    })
    detail = render_to_string('skeleton/web/detail.html', {
        'sections': [readonly_section], 'title': 'Installed detail',
        'user': {'email': 'MUST-NOT-INTERPOLATE'},
    })
    # Profile-style forms have no declared business sections but retain media.
    profile = render_to_string('skeleton/web/form.html', {
        'form': WheelForm(), 'title': 'Installed profile', 'csrf_token': 'wheel-csrf',
    })

for rendered in (html, detail, profile):
    assert str(escape('Title ' + literal)) in rendered
# With an error, the message takes the place of the help below the field (#944).
for rendered in (detail, profile):
    assert str(escape('Help ' + literal)) in rendered
assert str(escape('Help ' + literal)) not in html
for rendered in (html, detail, profile):
    assert '<script>alert(' not in rendered
    assert 'MUST-NOT-INTERPOLATE' not in rendered
    assert '{{ user.email }}' in rendered
for rendered in (html, detail):
    assert 'field-span-4' in rendered and 'field-span-8' in rendered
    assert str(escape('Section ' + literal)) in rendered
    assert rendered.index('Title ' + str(escape(literal))) < rendered.index('Body ' + str(escape(literal)))
assert html.count('name="title"') == 1
assert html.count('name="body"') == 1
assert html.count('name="revision"') == 1
assert html.count('name="csrfmiddlewaretoken"') == 1
assert 'rows="8"' in html and 'data-crud-rows="8"' in html
assert 'aria-invalid="true"' in html
assert 'aria-describedby="id_title_error"' in html and 'id_title_helptext' not in html
assert 'aria-describedby="id_body_helptext"' not in html
assert str(escape('Invalid ' + literal)) in html
assert str(escape(literal)) in html
assert '<dl' in detail and '<dt' in detail and '<dd' in detail
assert str(escape('Readonly ' + literal)) in detail
assert '<input' not in detail and '<textarea' not in detail and '<form' not in detail
assert profile.count('name="title"') == 1
assert profile.count('name="body"') == 1
assert 'field-span-12' in profile
for rendered in (html, profile):
    assert rendered.count('admin/css/forms') == 1
    assert rendered.count('admin/js/core') == 1
""".replace("TARGET", repr(str(target))).replace("PROJECT", repr(str(project)))
    env["DJANGO_SETTINGS_MODULE"] = "config.settings.build"
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import django; django.setup(); from django.core.management import call_command; "
            "call_command('collectstatic', interactive=False, verbosity=0)",
        ],
        cwd=project,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    for profile in ("development", "test", "build", "migrate", "production"):
        env["DJANGO_SETTINGS_MODULE"] = "config.settings." + profile
        result = subprocess.run([sys.executable, "-c", code], cwd=project, env=env, capture_output=True, text=True)
        assert result.returncode == 0, profile + ": " + result.stderr


def test_signed_base_detects_local_modification_without_overwrite(core_wheel, signed_core, tmp_path):
    project = tmp_path / "project"
    unpack_core(core_wheel, project)
    assert source_adoption_plan(project, signed_core)["classification"] == "equivalent"
    original = project / "skeleton/accounts/migrations/0001_initial.py"
    original.write_text(original.read_text() + "\n# local fork\n")
    plan = source_adoption_plan(project, signed_core)
    assert plan["classification"] == "fork"
    assert "skeleton/accounts/migrations/0001_initial.py" in plan["changed"]
    with pytest.raises(PackageError, match="Locally modified"):
        adopt_source_core(project, signed_core, tmp_path / "backup")
    assert original.exists()


def test_adoption_removes_only_equivalent_source_and_retains_migrations(core_wheel, signed_core, tmp_path, monkeypatch):
    project, external = tmp_path / "project", tmp_path / "site-packages"
    unpack_core(core_wheel, project)
    unpack_core(core_wheel, external)
    preserved = {
        "applications/business.py": b"business",
        "config/settings/project.py": b"project overlay",
        "manage.py": b"entrypoint",
    }
    for name, content in preserved.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    class Installed:
        version = wheel_inventory(core_wheel)["version"]

        def locate_file(self, path):
            return external / path

    monkeypatch.setattr("skeleton.distribution.importlib.metadata.distribution", lambda name: Installed())
    result = adopt_source_core(project, signed_core, tmp_path / "backups")
    assert not (project / "skeleton").exists()
    assert (Path(result["backup"]) / "accounts/migrations/0001_initial.py").is_file()
    assert all((project / name).read_bytes() == content for name, content in preserved.items())
