"""Собранные прикладные сценарии модуля Students."""

from dataclasses import dataclass

from tutorflow.modules.students.application.services.adult_connections import AdultConnectionService
from tutorflow.modules.students.application.services.adult_invitations import AdultInvitationService
from tutorflow.modules.students.application.services.cards import CardService
from tutorflow.modules.students.application.services.connections import ConnectionService
from tutorflow.modules.students.application.services.invitations import InvitationService
from tutorflow.modules.students.application.services.profiles import LearningProfileService
from tutorflow.modules.students.application.services.registration import InvitedRegistrationService
from tutorflow.modules.students.application.services.responsibilities import ResponsibilityService


@dataclass(frozen=True)
class StudentServices:
    responsibilities: ResponsibilityService
    cards: CardService
    profiles: LearningProfileService
    invitations: InvitationService
    connections: ConnectionService
    registration: InvitedRegistrationService


@dataclass(frozen=True)
class AdultServices:
    invitations: AdultInvitationService
    connections: AdultConnectionService
    registration: InvitedRegistrationService
