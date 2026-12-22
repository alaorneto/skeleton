"""Every job of the core and of its libraries has a plain name on /platform/jobs/ (#1492)."""

from skeleton.jobs.labels import CORE_JOB_LABELS, error_label, job_labels
from skeleton.jobs.registry import all_job_types


def test_every_registered_type_has_a_name():
    named = job_labels()
    unnamed = [job.code for job in all_job_types() if job.owner_app.startswith("sk") and job.code not in named]
    assert unnamed == [], "add the job to CORE_JOB_LABELS, or label= in an app"
    assert all(name and name[0].isupper() and "." not in name for name in CORE_JOB_LABELS.values())


def test_an_error_is_named_by_its_code_then_by_its_class():
    assert error_label("", "") == ""
    assert error_label("JobTimeout", "timeout") == "Passou do tempo limite"
    assert error_label("OperationalError", "whatever") == "O banco não respondeu a tempo"
    assert error_label("SomethingNew", "") == "Erro inesperado"
