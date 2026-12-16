"""HTTP-провайдеры сервисов приложения и аутентифицированного пользователя."""

from fastapi import HTTPException, Request, Response
from sqlalchemy.exc import ArgumentError

from tutorflow.bootstrap import Services, services_from_environment
from tutorflow.http.request import RequestAccess
from tutorflow.modules.assignments.application.bank import AssignmentService
from tutorflow.modules.assignments.application.tests import TestService
from tutorflow.modules.assignments.application.work import WorkService
from tutorflow.modules.groups.service import GroupService
from tutorflow.modules.identity import Actor, InvitedSession, Principal, Role
from tutorflow.modules.identity.registration import RegistrationService
from tutorflow.modules.identity.router import (
    LOCAL_SESSION_COOKIE,
    SECURE_SESSION_COOKIE,
    IdentityHttpSession,
)
from tutorflow.modules.identity.service import AuthenticationService, ProfileService, RoleService
from tutorflow.modules.notifications.service import NotificationFeed
from tutorflow.modules.scheduling.application.availability_service import (
    AvailabilityServices,
)
from tutorflow.modules.scheduling.application.calendar import Calendar
from tutorflow.modules.scheduling.application.lesson_service import LessonServices
from tutorflow.modules.scheduling.application.series_service import SeriesServices
from tutorflow.modules.students.children import ChildAccountService
from tutorflow.modules.students.service import (
    AdultServices,
    StudentServices,
)


async def resolve_services(request: Request) -> Services:
    injected: Services | None = request.app.state.services

    if injected is not None:
        return injected

    try:
        async with request.app.state.services_lock:
            if request.app.state.services is None:
                request.app.state.services = await services_from_environment()

            return request.app.state.services
    except ValueError, ArgumentError:
        raise HTTPException(503, "identity_unavailable") from None


async def identity_session(request: Request) -> IdentityHttpSession:
    services = await resolve_services(request)

    return IdentityHttpSession(services.identity.sessions, services.secure_cookie)


async def authenticated_session(request: Request) -> IdentityHttpSession:
    if not any(request.cookies.get(name) for name in (SECURE_SESSION_COOKIE, LOCAL_SESSION_COOKIE)):
        raise HTTPException(401, "authentication_required")

    return await identity_session(request)


async def registration_service(request: Request) -> RegistrationService:
    return (await resolve_services(request)).identity.registration


async def authentication_service(request: Request) -> AuthenticationService:
    return (await resolve_services(request)).identity.authentication


async def profile_service(request: Request) -> ProfileService:
    return (await resolve_services(request)).identity.profiles


async def calendar_service(request: Request) -> Calendar:
    return (await resolve_services(request)).calendar


async def teacher_reader(request: Request) -> Actor:
    return await (await authenticated_session(request)).actor(request, role=Role.TEACHER)


async def teacher_writer(request: Request) -> Actor:
    return await (await authenticated_session(request)).actor(request, role=Role.TEACHER, csrf=True)


async def student_reader(request: Request) -> Actor:
    return await (await authenticated_session(request)).actor(request, role=Role.STUDENT)


async def student_writer(request: Request) -> Actor:
    return await (await authenticated_session(request)).actor(request, role=Role.STUDENT, csrf=True)


async def adult_reader(request: Request) -> Actor:
    return await (await authenticated_session(request)).actor(request, role=Role.ADULT)


async def adult_writer(request: Request) -> Actor:
    return await (await authenticated_session(request)).actor(request, role=Role.ADULT, csrf=True)


async def principal_reader(request: Request) -> Principal:
    return await (await authenticated_session(request)).principal(request)


async def principal_writer(request: Request) -> Principal:
    return await (await authenticated_session(request)).principal(request, csrf=True)


teacher_access = RequestAccess(teacher_reader, teacher_writer)
student_access = RequestAccess(student_reader, student_writer)
adult_access = RequestAccess(adult_reader, adult_writer)
principal_access = RequestAccess(principal_reader, principal_writer)


async def role_service(request: Request) -> RoleService:
    return (await resolve_services(request)).identity.roles


async def student_services(request: Request) -> StudentServices:
    return (await resolve_services(request)).students


async def previous_session(request: Request) -> str | None:
    return (await identity_session(request)).token(request)


async def set_invited_session(
    request: Request, response: Response, session: InvitedSession
) -> None:
    (await identity_session(request)).set_cookie(response, session)


async def adult_services(request: Request) -> AdultServices:
    return (await resolve_services(request)).adults


async def child_services(request: Request) -> ChildAccountService:
    return (await resolve_services(request)).children


async def group_service(request: Request) -> GroupService:
    return (await resolve_services(request)).groups


async def lesson_services(request: Request) -> LessonServices:
    return (await resolve_services(request)).lessons


async def series_services(request: Request) -> SeriesServices:
    return (await resolve_services(request)).series


async def availability_services(request: Request) -> AvailabilityServices:
    return (await resolve_services(request)).availability


async def assignment_service(request: Request) -> AssignmentService:
    return (await resolve_services(request)).assignments


async def test_service(request: Request) -> TestService:
    return (await resolve_services(request)).tests


async def work_service(request: Request) -> WorkService:
    return (await resolve_services(request)).works


async def notification_feed(request: Request) -> NotificationFeed:
    return (await resolve_services(request)).notifications


async def notification_actor(request: Request, role: Role) -> Actor:
    return await (await authenticated_session(request)).actor(request, role=role)
