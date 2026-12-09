"""Сборка сценариев создания, изменения и согласования регулярного расписания."""

from dataclasses import dataclass

from tutorflow.modules.scheduling.application.services.series_changes import SeriesChangeService
from tutorflow.modules.scheduling.application.services.series_creation import SeriesCreationService
from tutorflow.modules.scheduling.application.services.series_pauses import SeriesPauseService
from tutorflow.modules.scheduling.application.services.series_queries import (
    SeriesCalendarPreparation,
    SeriesQueryService,
)
from tutorflow.modules.scheduling.application.services.series_replies import SeriesReplyService
from tutorflow.modules.scheduling.domain.policies import LessonPolicy


@dataclass(frozen=True)
class SeriesServices:
    creation: SeriesCreationService
    changes: SeriesChangeService
    pauses: SeriesPauseService
    queries: SeriesQueryService
    replies: SeriesReplyService
    calendar: SeriesCalendarPreparation
    policy: LessonPolicy
