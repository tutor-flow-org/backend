"""Собранные прикладные сценарии модуля Students."""

from dataclasses import dataclass

from .adults import AdultService
from .cards import CardService
from .invitations import InvitationService, InvitedRegistrationService
from .responsibilities import ResponsibilityService


@dataclass(frozen=True)
class StudentServices:
    responsibilities: ResponsibilityService
    cards: CardService
    invitations: InvitationService
    registration: InvitedRegistrationService


@dataclass(frozen=True)
class AdultServices:
    access: AdultService
    registration: InvitedRegistrationService
