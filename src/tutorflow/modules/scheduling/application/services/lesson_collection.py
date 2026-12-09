"""Собранные сценарии занятий, ответов и пользовательских значений по умолчанию."""

from dataclasses import dataclass

from tutorflow.modules.scheduling.application.services.lesson_cancellation import (
    LessonCancellationService,
)
from tutorflow.modules.scheduling.application.services.lesson_changes import LessonChangeService
from tutorflow.modules.scheduling.application.services.lesson_completion import (
    LessonCompletionService,
)
from tutorflow.modules.scheduling.application.services.lesson_creation import LessonCreationService
from tutorflow.modules.scheduling.application.services.lesson_preferences import (
    TeachingPreferencesService,
)
from tutorflow.modules.scheduling.application.services.lesson_queries import LessonQueryService
from tutorflow.modules.scheduling.application.services.lesson_replies import LessonReplyService
from tutorflow.modules.scheduling.application.services.lesson_requests import LessonRequestService
from tutorflow.modules.scheduling.domain.policies import LessonPolicy


@dataclass(frozen=True)
class LessonServices:
    creation: LessonCreationService
    changes: LessonChangeService
    queries: LessonQueryService
    replies: LessonReplyService
    preferences: TeachingPreferencesService
    policy: LessonPolicy
    cancellation: LessonCancellationService
    requests: LessonRequestService
    completion: LessonCompletionService
