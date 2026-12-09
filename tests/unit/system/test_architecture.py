"""Регрессии для архитектурной проверки импортов."""

import runpy
import unittest
from pathlib import Path


architecture = runpy.run_path(
    str(Path(__file__).resolve().parents[3] / "scripts/check-architecture.py")
)


class ArchitectureTest(unittest.TestCase):
    def test_rejects_absolute_and_relative_internal_imports(self):
        source = (
            "import tutorflow.modules.identity.domain\n"
            "from ..identity import repository\n"
            "from tutorflow.modules.identity import AccountId\n"
            "from .domain import Card\n"
        )
        violations = list(
            architecture["violations"](
                source, Path("students/cards.py"), exports={"identity": {"AccountId"}}
            )
        )

        self.assertEqual(
            violations,
            [
                (1, "tutorflow.modules.identity.domain"),
                (2, "tutorflow.modules.identity.repository"),
            ],
        )

    def test_layers_depend_inwards(self):
        application = (
            "from ..domain.accounts import Account\n"
            "from ..infrastructure.persistence.repository import PostgresIdentityRepository\n"
            "from tutorflow.modules.scheduling import CalendarPort\n"
            "from sqlalchemy import Engine\n"
            "from tutorflow.bootstrap import build_services\n"
        )

        self.assertEqual(
            list(
                architecture["violations"](
                    application,
                    Path("identity/application/service.py"),
                    exports={"scheduling": {"CalendarPort"}},
                )
            ),
            [
                (
                    2,
                    "tutorflow.modules.identity.infrastructure.persistence.repository.PostgresIdentityRepository",
                ),
                (4, "sqlalchemy.Engine"),
                (5, "tutorflow.bootstrap.build_services"),
            ],
        )

        public = (
            "from .presentation.http.router import route\n"
            "from .application.services.sessions import SessionService\n"
            "from dataclasses import dataclass\n"
        )

        self.assertEqual(
            list(architecture["violations"](public, Path("identity/__init__.py"))),
            [
                (1, "tutorflow.modules.identity.presentation.http.router.route"),
                (2, "tutorflow.modules.identity.application.services.sessions.SessionService"),
            ],
        )

    def test_presentation_cannot_reach_the_composition_root(self):
        source = (
            "from tutorflow.bootstrap import Services\n"
            "from tutorflow.api_v1 import resolve_services\n"
            "from tutorflow.http.request import require_json\n"
            "from tutorflow.database import postgres_engine\n"
        )

        self.assertEqual(
            list(architecture["violations"](source, Path("scheduling/presentation/router.py"))),
            [
                (1, "tutorflow.bootstrap.Services"),
                (2, "tutorflow.api_v1.resolve_services"),
                (4, "tutorflow.database.postgres_engine"),
            ],
        )

    def test_shared_cannot_reexport_modules_or_application_services(self):
        source = (
            "from tutorflow.api_v1 import resolve_services\n"
            "from tutorflow.modules.identity.public import Actor\n"
            "from ..database import postgres_engine\n"
            "from fastapi import Request\n"
        )

        self.assertEqual(
            list(architecture["violations"](source, Path("http/request.py"), area="shared")),
            [
                (1, "tutorflow.api_v1.resolve_services"),
                (2, "tutorflow.modules.identity.public.Actor"),
                (3, "tutorflow.database.postgres_engine"),
            ],
        )

    def test_adapters_reject_blocking_io_imports(self):
        source = (
            "from sqlalchemy import create_engine\n"
            "from sqlalchemy.orm import Session\n"
            "import smtplib\n"
            "from http.client import HTTPSConnection\n"
            "from sqlalchemy.ext.asyncio import AsyncSession\n"
        )

        self.assertEqual(
            list(architecture["violations"](source, Path("identity/infrastructure/delivery.py"))),
            [
                (1, "sqlalchemy.create_engine"),
                (2, "sqlalchemy.orm.Session"),
                (3, "smtplib"),
                (4, "http.client.HTTPSConnection"),
            ],
        )

    def test_http_handlers_must_be_async(self):
        source = (
            "@router.get('/items')\ndef items():\n    return []\n"
            "@router.post('/items')\nasync def create():\n    return {}\n"
        )

        self.assertEqual(list(architecture["blocking_handlers"](source)), [(2, "items")])

    def test_compact_module_has_explicit_dependency_directions(self):
        imports = (
            "from .domain import Group\n"
            "from .repository import GroupRepository\n"
            "from .models import GroupModel\n"
            "from .router import groups_router\n"
            "from tutorflow.modules.students import CardAccess\n"
            "from tutorflow.modules.students.infrastructure import repository\n"
            "from sqlalchemy import select\n"
        )


        def rejected(file):
            return [
                line
                for line, _ in architecture["violations"](
                    imports, Path("groups") / file, exports={"students": {"CardAccess"}}
                )
            ]


        self.assertEqual(rejected("domain.py"), [2, 3, 4, 5, 6, 7])
        self.assertEqual(rejected("service.py"), [3, 4, 6, 7])
        self.assertEqual(rejected("repository.py"), [4, 6])
        self.assertEqual(rejected("router.py"), [2, 3, 6, 7])
        self.assertEqual(rejected("__init__.py"), [2, 3, 4, 6, 7])

    def test_compact_package_cannot_reexport_private_dependencies(self):
        source = "from .repository import GroupRepository\n"

        self.assertEqual(
            list(architecture["violations"](source, Path("groups/__init__.py"))),
            [(1, "tutorflow.modules.groups.repository.GroupRepository")],
        )

    def test_identity_subjects_keep_io_outside_services(self):
        imports = (
            "from .domain import IdentityError\n"
            "from .service import SessionService\n"
            "from .models import AccountModel\n"
            "from .security import ArgonPasswords\n"
            "from .registration import RegistrationService\n"
            "from sqlalchemy import select\n"
            "import httpx\n"
        )


        def rejected(file):
            return [
                line for line, _ in architecture["violations"](imports, Path("identity") / file)
            ]


        self.assertEqual(rejected("registration.py"), [3, 4, 5, 6, 7])
        self.assertEqual(rejected("accounts.py"), [3, 4, 6, 7])
        self.assertEqual(rejected("delivery.py"), [3, 4, 5, 6])
        self.assertEqual(rejected("maintenance.py"), [2, 4, 5, 7])
        self.assertEqual(rejected("security.py"), [2, 3, 4, 5, 6, 7])

    def test_explicit_package_exports_are_allowed_without_private_bypass(self):
        exports = {"groups": frozenset({"LessonGroups"})}
        source = (
            "from tutorflow.modules.groups import LessonGroups\n"
            "from ..groups import LessonGroups as Groups\n"
            "from tutorflow.modules.groups import repository\n"
            "from tutorflow.modules.groups import *\n"
            "from tutorflow.modules.groups.public import LessonGroups\n"
            "import tutorflow.modules.groups\n"
            "from tutorflow.modules.assignments.public import InternalPort\n"
            "from tutorflow.modules.assignments import InternalPort\n"
        )

        rejected = list(
            architecture["violations"](source, Path("students/service.py"), exports=exports)
        )

        self.assertEqual([line for line, _ in rejected], [3, 4, 5, 6, 7, 8])

    def test_package_exports_cannot_expose_accidental_stdlib_import(self):
        source = (
            "from dataclasses import field\n"
            "from .domain import Role\n"
            "class Principal: pass\n"
            "__all__ = ['Principal', 'Role']\n"
        )

        self.assertEqual(architecture["package_exports"](source, "identity"), {"Principal", "Role"})

        for invalid in (
            source.replace("'Role'", "'field'"),
            source.replace("'Role'", "'missing'"),
            source.replace("'Role'", "'Principal'"),
            "from .domain import _private as Public\n__all__ = ['Public']\n",
            "from .repository import Repository\n__all__ = ['Repository']\n",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                architecture["package_exports"](invalid, "identity")

    def test_unknown_compact_file_does_not_bypass_dependency_rules(self):
        self.assertTrue(
            list(
                architecture["violations"](
                    "from .repository import GroupRepository\n", Path("groups/helpers.py")
                )
            )
        )

    def test_student_subjects_cannot_reach_orm_from_service_or_http(self):
        imports = (
            "from .domain import StudentCard\n"
            "from .contracts import StudentsTransaction\n"
            "from .models import StudentCardModel\n"
            "from .repository import StudentRepository\n"
            "from .access import owned_card\n"
            "from sqlalchemy import select\n"
        )


        def rejected(file):
            return [
                line for line, _ in architecture["violations"](imports, Path("students") / file)
            ]


        self.assertEqual(rejected("cards.py"), [3, 4, 6])
        self.assertEqual(rejected("router.py"), [3, 4, 5, 6])
        self.assertEqual(rejected("adult_repository.py"), [5])
