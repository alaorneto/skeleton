"""Landing pages (#1471, #1472) on PostgreSQL with the runtime role: upload, choice, serving and removal."""

import logging
import os
import re
import shutil
from datetime import timedelta
from io import StringIO
from pathlib import Path

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.testing.appearance import assert_app_landing_pages_valid, landing_offer, render_app_landing_page
from tests.integration.appearance_support import acting, login, member, platform_admin
from tests.landing_support import APP_ID, files, make_zip, manifest, register_landing_app, unregister_landing_app

pytestmark = pytest.mark.usefixtures("skeleton_db", "live_home_page", "storage")
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "landings" / "aurora"
KEY = "package:org.example.landing.aurora"
LANDINGS = "platform:appearance-landings"


@pytest.fixture
def storage(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "skeleton_files": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "files"), "base_url": None},
        },
    }


@pytest.fixture
def landing_app(tmp_path):
    register_landing_app(tmp_path / "app")
    yield "app:landing_demo:aurora"
    unregister_landing_app()


def package(version="1.0.0", content=None, **changes):
    return make_zip(files(content, manifest_value=manifest(version=version, **changes)))


def install(admin, data=None):
    from skeleton.appearance.landing_packages import install_landing

    with acting(admin):
        return install_landing(actor=admin, data=data or package())


def save(admin, document, *, published=True, revision=0):
    from skeleton.appearance.pages import save_home_page

    with acting(admin):
        return save_home_page(actor=admin, document=document, published=published, expected_revision=revision)


def document(key=KEY, blocks=(), **values):
    return {"version": 1, "blocks": list(blocks), "landing": {"key": key, "values": values}}


def post(client, url, data=None, **extra):
    return client.post(url, {**(data or {}), "csrfmiddlewaretoken": client.cookies["csrftoken"].value}, **extra)


def send(client, data, name="aurora.zip"):
    return post(client, reverse(LANDINGS), {"package": SimpleUploadedFile(name, data, "application/zip")}, follow=True)


def record():
    from skeleton.appearance.models import LandingPackage

    return LandingPackage.objects.filter(package_id="org.example.landing.aurora").first()


# ----------------------------------------------------------------------------------- what is served


def test_the_public_page_is_the_landing_page_isolated_from_the_session():
    admin = platform_admin()
    install(admin)
    save(admin, document(headline="Olá & <b>bem-vindos</b>", phone="(11) 4000-1234"))
    response = Client().get("/")
    html = response.content.decode()
    assert response.status_code == 200 and html.startswith("<!doctype html>")
    assert "<h1>Olá &amp; &lt;b&gt;bem-vindos&lt;/b&gt;</h1>" in html and 'href="tel:1140001234"' in html
    assert f'class="login" href="{reverse("account_login")}"' in html
    policy = dict((part.split(" ", 1) + [""])[:2] for part in response["Content-Security-Policy"].split("; "))
    assert "allow-scripts" in policy["sandbox"] and "allow-same-origin" not in policy["sandbox"]
    assert "allow-forms" not in policy["sandbox"] and "allow-top-navigation-by" not in policy["sandbox"]
    assert policy["default-src"] == policy["connect-src"] == policy["form-action"] == "'none'"
    assert "unsafe" not in policy["script-src"] and policy["frame-ancestors"] == "'none'"
    assert not response.cookies and "no-store" in response["Cache-Control"]


def test_the_files_are_immutable_and_only_the_declared_ones_leave(subtests):
    admin = platform_admin()
    install(admin)
    save(admin, document())
    html = Client().get("/").content.decode()
    paths = set(re.findall(r'(?:src|href)="(/brand/landing/[^"]+)"', html))
    assert {path.rsplit("/", 1)[1] for path in paths} == {"site.css", "site.js", "hero.png"}
    base = next(iter(paths)).split("/css/")[0].split("/js/")[0].split("/img/")[0]
    for path in [*sorted(paths), f"{base}/fonts/a.woff2"]:
        with subtests.test(path=path):
            response = Client().get(path)
            assert response.status_code == 200 and response["X-Content-Type-Options"] == "nosniff"
            assert "immutable" in response["Cache-Control"] and response["Access-Control-Allow-Origin"] == "*"
    for path in ("landing.json", "index.html", "README.md", "LICENSES/OFL.txt", "../../logo/", "nada.js"):
        with subtests.test(path=path):
            assert Client().get(f"{base}/{path}").status_code == 404
    with subtests.test("another content"):
        assert Client().get(f"/brand/landing/{'0' * 16}/css/site.css").status_code == 404


def test_blocks_come_back_when_the_page_is_gone(landing_app):
    admin = platform_admin()
    blocks = [{"type": "hero", "title": "Plano B"}]
    save(admin, document(landing_app, blocks))
    assert "Atenda melhor" in Client().get("/").content.decode()
    unregister_landing_app()
    html = Client().get("/").content.decode()
    assert "Plano B" in html and "Atenda melhor" not in html
    # The choice stays: an edit of the blocks keeps it, and the page returns with the app.
    from skeleton.appearance.pages import current_home_page

    state = current_home_page()
    save(admin, {**state.document, "blocks": [{"type": "hero", "title": "Plano C"}]}, revision=state.revision)
    assert current_home_page().landing == state.landing


def test_without_blocks_nor_page_the_root_goes_to_the_login(landing_app):
    save(platform_admin(), document(landing_app))
    unregister_landing_app()
    response = Client().get("/")
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_login"))


# ----------------------------------------------------------------------------------- packages


def test_install_again_update_and_refusals(subtests):
    admin = platform_admin()
    first = install(admin)
    assert first.outcome == "installed" and install(admin).outcome == "unchanged"
    old_tag = record().package_digest[:16]
    updated = install(admin, package("1.1.0", {"css/site.css": b".page{color:red}"}))
    assert (updated.outcome, updated.previous_version) == ("updated", "1.0.0")
    assert record().pk == first.record.pk and record().package_digest[:16] != old_tag
    cases = {
        "same_version_changed": package("1.1.0"),
        "downgrade": package("1.0.0"),
        "archive": b"not a zip",
        "inline_script": make_zip(
            files(
                page="<!doctype html><html lang=pt><head><title>x</title></head><body><script>1</script></body></html>"
            )
        ),
    }
    for code, data in cases.items():
        with subtests.test(code=code):
            with pytest.raises(ValidationError) as error:
                install(admin, data)
            assert [item.code for item in error.value.error_dict["package"]] == [code]
    with subtests.test("only the platform administrator"):
        with pytest.raises(PermissionDenied):
            install(member())


def test_an_uploaded_package_never_takes_the_id_of_an_app(landing_app):
    with pytest.raises(ValidationError) as error:
        install(platform_admin(), package(id=f"{APP_ID}.landing.outra"))
    assert error.value.error_dict["package"][0].code == "id_belongs_to_app"


def test_removal_is_refused_while_in_use_and_leaves_no_file(subtests):
    from skeleton.appearance.jobs import clean_orphans
    from skeleton.appearance.landing_packages import remove_landing, stored_keys
    from skeleton.files.storage import private_storage
    from skeleton.tenancy.context import system_context

    admin = platform_admin()
    install(admin)
    state = save(admin, document())
    row = record()
    with acting(admin):
        with subtests.test("in use"), pytest.raises(ValidationError):
            remove_landing(actor=admin, record_id=row.pk, expected_revision=row.revision)
    save(admin, {"version": 1, "blocks": []}, published=False, revision=state.revision)
    with acting(admin):
        with subtests.test("old revision"), pytest.raises(ConcurrentUpdate):
            remove_landing(actor=admin, record_id=row.pk, expected_revision=row.revision - 1)
        remove_landing(actor=admin, record_id=row.pk, expected_revision=row.revision)
    assert record() is None
    keys = stored_keys(row)
    storage = private_storage()
    assert len(keys) == 5 and all(storage.exists(key) for key in keys)
    old = (timezone.now() - timedelta(days=30)).timestamp()
    for key in keys:
        os.utime(storage.path(key), (old, old))
    with system_context(reason="test:landing-orphans"):
        assert clean_orphans() == 5  # Only after the grace period, and only what no page uses.
    assert not any(storage.exists(key) for key in keys)


# ----------------------------------------------------------------------------------- the pages


def test_the_administrator_uploads_previews_and_removes(caplog):
    admin = platform_admin()
    client = login(admin.email)
    caplog.set_level(logging.INFO, logger="skeleton.security")
    html = send(client, package()).content.decode()
    assert "Landing page Aurora 1.0.0 instalada" in html and "org.example.landing.aurora" in html
    assert Client().get("/").status_code == 302  # Installing never publishes.
    preview = client.get(reverse("platform:appearance-landing-preview", args=["platform"]), {"key": KEY})
    assert preview.status_code == 200 and "sandbox" in preview["Content-Security-Policy"]
    assert "ainda não está publicada" in preview.content.decode()
    assert send(client, b"nada").status_code == 400
    url = reverse("platform:appearance-landing-remove", args=[record().pk])
    assert "Remover landing page" in client.get(url).content.decode()
    assert post(client, url, {"revision": record().revision}).status_code == 302 and record() is None
    events = [getattr(item, "event", "") for item in caplog.records]
    assert {"appearance.landing_installed", "appearance.landing_rejected", "appearance.landing_removed"} <= set(events)


def test_only_the_platform_administrator_opens_the_pages(subtests):
    other = login(member().email)
    install(platform_admin())
    urls = [
        reverse(LANDINGS),
        reverse("platform:appearance-landing-preview", args=["platform"]) + f"?key={KEY}",
        reverse("platform:appearance-landing-remove", args=[record().pk]),
        reverse("platform:appearance-home-fields"),
    ]
    for url in urls:
        with subtests.test(url=url):
            assert other.get(url).status_code in (403, 404)
            assert Client().get(url).status_code == 302


def test_the_editor_chooses_the_page_and_fills_its_fields(subtests):
    from skeleton.appearance.pages import current_home_page

    admin = platform_admin()
    install(admin)
    client = login(admin.email)
    editor = reverse("platform:appearance-home")
    assert "Modelo da página" in client.get(editor).content.decode()
    chosen = post(client, reverse("platform:appearance-home-landing"), {"revision": 0, "key": KEY})
    fields = reverse("platform:appearance-home-fields")
    assert chosen.status_code == 302 and chosen["Location"] == fields
    state = current_home_page()
    form = client.get(fields).content.decode()
    assert 'name="value_headline"' in form and "Atenda melhor" in form
    data = {
        "revision": state.revision,
        "value_headline": "Um título",
        "value_about": "",
        "value_site": "javascript:alert(1)",
        "value_phone": "4000",
        "value_main": "",
        "value_extra": "",
    }
    with subtests.test("a refused value is on its field"):
        response = post(client, fields, data)
        assert response.status_code == 400 and "endereço https://" in response.content.decode()
        assert current_home_page().revision == state.revision
    data["value_site"] = "https://example.org/"
    assert post(client, fields, data).status_code == 302
    saved = current_home_page()
    assert saved.landing["values"]["headline"] == "Um título"
    with subtests.test("an old revision answers 409"):
        assert post(client, fields, data).status_code == 409
    with subtests.test("an unknown field is refused"):
        assert post(client, fields, {**data, "sysid": "1"}).status_code == 400
    with subtests.test("a block does not lose the page"):
        add = reverse("platform:appearance-home-add") + "?type=text"
        assert post(client, add, {"revision": saved.revision, "body": "Guardado"}).status_code == 302
        assert current_home_page().landing == saved.landing and len(current_home_page().blocks) == 1
        assert post(client, add, {"revision": current_home_page().revision, "body": "Segundo"}).status_code == 302
        for operation, index, extra in (
            ("edit", 1, {"body": "Editado"}),
            ("move", 1, {"direction": "up"}),
            ("delete", 0, {}),
        ):
            url = reverse(f"platform:appearance-home-{operation}", args=[index])
            assert post(client, url, {"revision": current_home_page().revision, **extra}).status_code == 302
            assert current_home_page().landing == saved.landing, operation
        assert [block["body"] for block in current_home_page().blocks] == ["Guardado"]
    publish = {"revision": current_home_page().revision, "published": "on"}
    assert post(client, reverse("platform:appearance-home-publish"), publish).status_code == 302
    assert "Um título" in Client().get("/").content.decode()
    with subtests.test("back to blocks"):
        back = {"revision": current_home_page().revision, "key": ""}
        assert post(client, reverse("platform:appearance-home-landing"), back).status_code == 302
        assert current_home_page().landing is None and "Guardado" in Client().get("/").content.decode()
        assert client.get(fields).status_code == 404
    with subtests.test("a page that does not exist"):
        wrong = {"revision": current_home_page().revision, "key": "package:org.example.landing.outra"}
        assert post(client, reverse("platform:appearance-home-landing"), wrong).status_code == 400


# ----------------------------------------------------------------------------------- apps, console and example


def test_the_kit_draws_the_page_as_the_site_does(landing_app, subtests):
    def draw(**options):
        return render_app_landing_page("landing_demo", "aurora", product_name="Acme", **options)

    base = landing_offer("essencial", "Essencial", amount=12345, members=5)
    extra = landing_offer("relatorios", "Relatórios", addon=True, amount=678)
    chosen = {"main": "essencial", "extra": "relatorios", "headline": "<b>Oi</b>", "site": "javascript:x"}
    with subtests.test("packages and prices of the test"):
        html = draw(values=chosen, offers=[base, extra])
        assert "/organizations/new/start/?bundle=essencial" in html and "addons=relatorios" in html
        assert "123,45" in html and "&lt;b&gt;Oi" in html and "javascript:" not in html
    with subtests.test("without a price"):
        html = draw(values=chosen, offers=[landing_offer("essencial", "Essencial")])
        assert "?bundle=essencial" in html and "R$" not in html
    with subtests.test("a closed signup and an organization offer nothing"):
        for html in (draw(values=chosen, offers=[base], signup=False), draw(values=chosen, organization_name="Beta")):
            assert "/organizations/new/" not in html and "123,45" not in html
        assert "Beta" in html
    with subtests.test("a page that does not exist"), pytest.raises(AssertionError, match="outra"):
        render_app_landing_page("landing_demo", "outra")


def test_the_kit_and_the_check_name_every_problem(tmp_path):
    from skeleton.system.checks.app_landings import app_landing_checks

    bad = {"aurora": files(manifest_value=manifest()), "outra": files({"js/site.js": None})}
    register_landing_app(tmp_path / "bad", pages=bad)
    try:
        with pytest.raises(AssertionError) as error:
            assert_app_landing_pages_valid("landing_demo")
        assert "aurora:" in str(error.value) and "outra:" in str(error.value)
        assert {item.id for item in app_landing_checks()} == {"skeleton.E078"}
    finally:
        unregister_landing_app()


def test_the_example_is_valid_as_a_package_and_as_a_page_of_an_app(tmp_path):
    out = StringIO()
    call_command("appearance", "landing-check", str(EXAMPLE), stdout=out)
    assert "org.example.landing.aurora 1.0.0" in out.getvalue() and "Landing page válida." in out.getvalue()
    target = tmp_path / "aurora.zip"
    call_command("appearance", "landing-build", str(EXAMPLE), output=str(target), stdout=out)
    with pytest.raises(CommandError):
        call_command("appearance", "landing-build", str(EXAMPLE), output=str(target))
    for text in ("instalada (não publicada)", "nada mudou"):
        out = StringIO()
        call_command("appearance", "landing-install", str(target), stdout=out)
        assert text in out.getvalue()
    copy = tmp_path / "copy"
    shutil.copytree(EXAMPLE, copy)
    content = {path.relative_to(copy).as_posix(): path.read_bytes() for path in copy.rglob("*") if path.is_file()}
    content["landing.json"] = content["landing.json"].replace(b"org.example.landing", f"{APP_ID}.landing".encode())
    register_landing_app(tmp_path / "app", pages={"aurora": content})
    try:
        assert_app_landing_pages_valid("landing_demo")
        admin = platform_admin()
        save(admin, document("app:landing_demo:aurora", headline="Exemplo"))
        assert "Exemplo" in Client().get("/").content.decode()
    finally:
        unregister_landing_app()


def test_the_console_names_the_error(tmp_path):
    archive = tmp_path / "bad.zip"
    archive.write_bytes(make_zip(files({"index.html": None})))
    with pytest.raises(CommandError, match="missing_page"):
        call_command("appearance", "landing-check", str(archive))
