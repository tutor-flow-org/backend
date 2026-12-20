"""Сборка HTTP-маршрутов первой версии API."""

from fastapi import APIRouter, Depends, HTTPException, Request

from tutorflow.dependencies import (
    adult_access,
    adult_services,
    assignment_service,
    authenticated_session,
    authentication_service,
    availability_services,
    calendar_service,
    child_services,
    group_service,
    identity_session,
    lesson_services,
    notification_actor,
    notification_feed,
    previous_session,
    principal_access,
    profile_service,
    registration_service,
    role_service,
    series_services,
    set_invited_session,
    student_access,
    student_services,
    teacher_access,
    test_service,
    work_service,
)
from tutorflow.modules.assignments.presentation.http.router import assignments_router
from tutorflow.modules.assignments.presentation.http.test_router import tests_router
from tutorflow.modules.assignments.presentation.http.work_router import work_router
from tutorflow.modules.groups.router import groups_router
from tutorflow.modules.identity.router import identity_router
from tutorflow.modules.notifications.router import notifications_router
from tutorflow.modules.scheduling.presentation.http.availability_router import availability_router
from tutorflow.modules.scheduling.presentation.http.lesson_router import lessons_router
from tutorflow.modules.scheduling.presentation.http.series_router import series_router
from tutorflow.modules.scheduling.presentation.router import calendar_router
from tutorflow.modules.students.adult_router import adult_access_router
from tutorflow.modules.students.child_router import child_accounts_router
from tutorflow.modules.students.responsibility_router import (
    responsibilities_router,
)
from tutorflow.modules.students.router import students_router


PREFIX = "/api/v1"


async def require_self_booking(request: Request) -> None:
    if not request.app.state.self_booking_enabled:
        raise HTTPException(404, "not_found")


router = APIRouter(prefix=PREFIX)

router.include_router(
    identity_router(
        identity_session,
        authenticated_session,
        registration_service,
        authentication_service,
        profile_service,
        role_service,
    )
)
router.include_router(calendar_router(calendar_service, teacher_access.read, teacher_access.write))

router.include_router(
    students_router(
        student_services,
        teacher_access,
        student_access,
        principal_access,
        previous_session,
        set_invited_session,
    )
)


router.include_router(
    adult_access_router(
        adult_services,
        teacher_access,
        adult_access,
        principal_access,
        previous_session,
        set_invited_session,
    )
)


router.include_router(groups_router(group_service, teacher_access, student_access, adult_access))

router.include_router(child_accounts_router(child_services, adult_access))


router.include_router(responsibilities_router(student_services, teacher_access))


router.include_router(lessons_router(lesson_services, teacher_access, student_access, adult_access))


router.include_router(series_router(series_services, teacher_access, student_access, adult_access))

router.include_router(
    availability_router(availability_services, teacher_access, student_access, adult_access),
    dependencies=[Depends(require_self_booking)],
)

router.include_router(assignments_router(assignment_service, teacher_access))

router.include_router(tests_router(test_service, teacher_access))

router.include_router(work_router(work_service, teacher_access, student_access, adult_access))

router.include_router(notifications_router(notification_feed, notification_actor))
