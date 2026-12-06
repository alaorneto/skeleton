"""Scaffold the repository of a suite of apps developed and versioned together (#1132)."""

from django.core.management.base import BaseCommand, CommandError

from skeleton.system.packages import PackageError
from skeleton.system.suite_scaffold import build_suite_scaffold, create_suite, parse_app_option, suite_next_steps


class Command(BaseCommand):
    help = (
        "Create <directory>/<name>/ as the root of a suite repository: the suite manifest (suite.json), AGENTS.md, "
        "README, CI, docs and one app per --app and --optional-app, all at the suite version. Never edits settings or overwrites a directory."
    )
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("name", help="Directory of the suite repository, e.g. acme_suite.")
        parser.add_argument("--suite-id", required=True, help="Stable suite ID, e.g. com.example.acme.")
        parser.add_argument("--publisher", required=True, help="Publisher ID that signs the apps and the index.")
        parser.add_argument(
            "--app",
            dest="apps",
            action="append",
            default=[],
            help="Required app of the suite: its label, or label=app_id (default app_id: <suite-id>.<label>). "
            "Repeatable.",
        )
        parser.add_argument(
            "--optional-app",
            dest="optional_apps",
            action="append",
            default=[],
            help="Optional app of the suite (members.optional), in the format of --app. Repeatable.",
        )
        parser.add_argument("--display-name", dest="display_name", help="Suite name shown to operators.")
        parser.add_argument("--description", default="", help="Suite description shown to operators.")
        parser.add_argument(
            "--suite-version", dest="suite_version", default="0.1.0", help="Version of every app (default: 0.1.0)."
        )
        parser.add_argument("--directory", default=".", help="Parent directory (default: the current one).")

    def handle(self, *args, **options):
        try:
            suite = build_suite_scaffold(
                directory=options["name"],
                suite_id=options["suite_id"],
                publisher=options["publisher"],
                apps=[parse_app_option(value, options["suite_id"]) for value in options["apps"]],
                optional_apps=[parse_app_option(value, options["suite_id"]) for value in options["optional_apps"]],
                name=options["display_name"],
                description=options["description"],
                version=options["suite_version"],
            )
            target, files = create_suite(suite, options["directory"])
        except (PackageError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Created {target}"))
        for name in files:
            self.stdout.write(f"  {name}")
        self.stdout.write("\nPróximos passos:")
        for number, step in enumerate(suite_next_steps(suite), start=1):
            self.stdout.write(f"  {number}. {step}")
