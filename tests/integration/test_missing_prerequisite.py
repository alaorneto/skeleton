"""Integration tests for missing-prerequisite rendering on declarative CRUD forms (#1107).

Runs against PostgreSQL with the runtime role.
"""

from contextlib import contextmanager

import pytest
from django.apps import apps
from django.db import connection, models
from django.urls import reverse

from skeleton.access.models import Role, TablePermission
from skeleton.access.services import provision_membership
from skeleton.common.migration_operations import InstallRecordInfrastructure, build_infrastructure_specification
from skeleton.common.models import SecuredRecord
from skeleton.system import registry
from skeleton.system.models import TableDefinition
from skeleton.system.setup_wizard import SetupStep, register_setup_step
from skeleton.tenancy.context import system_context
from skeleton.testing.people import FIXTURE_PASSWORD, add_member, make_organization, make_person
from skeleton.testing.registries import isolated_setup_steps
from tests.support import login

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]

APP = "example_notes"


def _meta(table, verbose_name):
    return type("Meta", (SecuredRecord.Meta,), {"app_label": APP, "db_table": table, "verbose_name": verbose_name})


@contextmanager
def _prerequisite_tables(owner_schema_editor, *, room_write_fields=("title",)):
    room = type(
        "PrereqRoom",
        (SecuredRecord,),
        {
            "__module__": "examples.notes.models",
            "title": models.CharField(max_length=100),
            "Meta": _meta("sk_test_prereq_room", "consultório"),
        },
    )
    appointment = type(
        "PrereqAppointment",
        (SecuredRecord,),
        {
            "__module__": "examples.notes.models",
            "title": models.CharField(max_length=100),
            "room": models.ForeignKey(
                room, on_delete=models.PROTECT, related_name="appointments", verbose_name="Consultório"
            ),
            "secondary_room": models.ForeignKey(
                room,
                null=True,
                blank=True,
                on_delete=models.PROTECT,
                related_name="secondary_appointments",
                verbose_name="Consultório secundário",
            ),
            "Meta": _meta("sk_test_prereq_appointment", "atendimento"),
        },
    )
    specs = (
        registry.TableSpec(
            model=room,
            description="Consultório de teste.",
            read_fields=("title",),
            write_fields=room_write_fields,
            expose_api=True,
        ),
        registry.TableSpec(
            model=appointment,
            description="Atendimento de teste.",
            read_fields=("title", "room", "secondary_room"),
            write_fields=("title", "room", "secondary_room"),
            expose_api=True,
        ),
    )
    try:
        for spec in specs:
            registry.register(spec)
        with owner_schema_editor() as editor:
            for spec in specs:
                editor.create_model(spec.model)
                specification = build_infrastructure_specification(spec.model, spec)
                InstallRecordInfrastructure(APP, spec.model._meta.model_name, specification)._postgres(
                    editor, spec.model
                )
        from skeleton.system.synchronization import sync_table_catalog

        with system_context(reason="test:prereq-sync"):
            sync_table_catalog()
        yield room, appointment
    finally:
        for spec in reversed(specs):
            registry._registry.pop(spec.model._meta.label_lower, None)
            apps.all_models[APP].pop(spec.model._meta.model_name, None)
        apps.clear_cache()
        with owner_schema_editor() as editor:
            with editor.connection.cursor() as cursor:
                cursor.execute("DROP TABLE IF EXISTS sk_test_prereq_appointment, sk_test_prereq_room CASCADE")
        connection.close()


def test_required_fk_shows_missing_prerequisite_and_respects_destination_gate(owner_schema_editor, subtests):
    with _prerequisite_tables(owner_schema_editor) as (Room, Appointment):
        admin = make_person(email="admin@prereq.example.test")
        receptionist = make_person(email="reception@prereq.example.test")
        organization = make_organization(owner=admin, slug="prereq-org", name="Clínica Pré-requisito")
        add_member(organization=organization, user=receptionist)

        with system_context(reason="test:prereq-roles", organization_id=organization.pk):
            role = Role.objects.create(organization=organization, code="reception", name="Recepção")
            appt_table = TableDefinition.objects.get(model_label=Appointment._meta.label_lower)
            room_table = TableDefinition.objects.get(model_label=Room._meta.label_lower)
            TablePermission.objects.create(organization=organization, role=role, table=appt_table, action="read")
            TablePermission.objects.create(organization=organization, role=role, table=appt_table, action="create")
            # Can read rooms, cannot create rooms.
            TablePermission.objects.create(organization=organization, role=role, table=room_table, action="read")
            provision_membership(organization=organization, user=receptionist, role=role)

        create_appt_url = reverse(
            "web:record-create",
            kwargs={"organization_id": organization.pk, "table_key": Appointment._meta.label_lower},
        )
        create_room_url = reverse(
            "web:record-create",
            kwargs={"organization_id": organization.pk, "table_key": Room._meta.label_lower},
        )

        admin_client = login(admin, password=FIXTURE_PASSWORD)
        reception_client = login(receptionist, password=FIXTURE_PASSWORD)

        with subtests.test("admin sees missing prerequisite with link for required FK; optional FK renders normally"):
            resp = admin_client.get(create_appt_url)
            assert resp.status_code == 200
            html = resp.content.decode()
            assert "Nenhum cadastro de consultório disponível ainda." in html
            assert f'href="{create_room_url}"' in html
            assert "Cadastrar consultório" in html
            # Required FK 'room' does not render its input/picker; optional FK 'secondary_room' still does.
            assert 'name="room"' not in html
            assert 'name="secondary_room"' in html

        with subtests.test("member without create on target sees ask guidance and no link"):
            resp = reception_client.get(create_appt_url)
            assert resp.status_code == 200
            html = resp.content.decode()
            assert "Nenhum cadastro de consultório disponível ainda." in html
            assert "Peça a quem administra a organização para cadastrar consultório." in html
            assert create_room_url not in html
            assert 'name="room"' not in html
            assert 'name="secondary_room"' in html

        with subtests.test("once a room exists the normal field and picker render"):
            with system_context(reason="test:prereq-create-room", organization_id=organization.pk):
                Room.objects.create(
                    organization=organization,
                    owner=admin,
                    visibility="organization",
                    title="Consultório 1",
                )
            resp = admin_client.get(create_appt_url)
            assert resp.status_code == 200
            html = resp.content.decode()
            assert "Nenhum cadastro de consultório disponível ainda." not in html
            assert 'name="room"' in html
            assert "Selecionar referência" in html


def test_missing_prerequisite_falls_back_to_setup_wizard_when_target_has_no_generic_create(owner_schema_editor):
    with _prerequisite_tables(owner_schema_editor, room_write_fields=()) as (Room, Appointment):
        admin = make_person(email="admin-wiz@prereq.example.test")
        organization = make_organization(owner=admin, slug="prereq-wiz", name="Clínica Assistente")
        admin_client = login(admin, password=FIXTURE_PASSWORD)

        create_appt_url = reverse(
            "web:record-create",
            kwargs={"organization_id": organization.pk, "table_key": Appointment._meta.label_lower},
        )
        wizard_url = reverse("web:organization-setup", kwargs={"organization_id": organization.pk})

        with isolated_setup_steps():
            register_setup_step(
                SetupStep(
                    code="example_notes.rooms",
                    label="Consultórios",
                    order=10,
                    url_name="example_notes:home",
                    is_done=lambda actor: False,
                    owner_app="example_notes",
                )
            )
            resp = admin_client.get(create_appt_url)
            assert resp.status_code == 200
            html = resp.content.decode()
            assert "Nenhum cadastro de consultório disponível ainda." in html
            assert f'href="{wizard_url}"' in html
            assert "Abrir assistente de configuração" in html
