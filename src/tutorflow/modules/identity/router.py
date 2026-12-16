"""HTTP-граница аккаунта, cookie, сессий и CSRF."""

from collections.abc import Awaitable, Callable
from typing import Annotated, NoReturn

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response

from tutorflow.http.problems import ProblemResponse, problem_response, request_id
from tutorflow.http.request import request_ip, require_json

from . import Actor, InvitedSession, Principal, Role
from .domain import Account, IdentityError, SignedIn
from .registration import RegistrationService
from .schemas import (
    AccountView,
    AuthenticatedSession,
    ChildPassword,
    CompleteRegistration,
    CsrfView,
    Login,
    LoginContact,
    Profile,
    ProfilePatch,
    RegistrationView,
    SessionView,
    StartRegistration,
)
from .service import (
    AuthenticationService,
    ProfileService,
    RoleService,
    SessionService,
)


SECURE_SESSION_COOKIE = "__Host-tutorflow_session"
LOCAL_SESSION_COOKIE = "tutorflow_session"


IDENTITY_STATUSES = {
    "authentication_required": 401,
    "invalid_credentials": 401,
    "challenge_invalid": 400,
    "rate_limited": 429,
    "invalid_contact": 422,
    "invalid_password": 422,
    "identity_busy": 503,
    "invalid_registration_role": 403,
    "role_not_enabled": 403,
    "child_not_found": 404,
    "child_not_managed_by_actor": 403,
    "child_transfer_invalid": 409,
    "child_account_managed": 403,
    "child_manager_invalid": 403,
}


def raise_identity_error(error: IdentityError) -> NoReturn:
    raise HTTPException(IDENTITY_STATUSES[error.code], error.code) from None


async def identity_problem(request: Request, error: Exception) -> ProblemResponse:
    assert isinstance(error, IdentityError)

    return problem_response(request_id(request), IDENTITY_STATUSES[error.code], error.code)


class IdentityHttpSession:
    def __init__(self, sessions: SessionService, secure: bool) -> None:
        self.sessions = sessions
        self.secure = secure

    @property
    def cookie_name(self) -> str:
        return SECURE_SESSION_COOKIE if self.secure else LOCAL_SESSION_COOKIE

    def token(self, request: Request) -> str | None:
        return request.cookies.get(self.cookie_name)

    async def authenticate(self, request: Request, *, csrf: bool = False) -> AuthenticatedSession:
        token = self.token(request)

        if not token:
            raise HTTPException(401, "authentication_required")

        try:
            account = await self.sessions.get_account(token)
        except IdentityError as error:
            raise_identity_error(error)

        if csrf and not self.sessions.matches_csrf(token, request.headers.get("x-csrf-token", "")):
            raise HTTPException(403, "csrf_invalid")

        return AuthenticatedSession(token, account)

    async def principal(self, request: Request, *, csrf: bool = False) -> Principal:
        account = (await self.authenticate(request, csrf=csrf)).account

        return Principal(account.id, account.profile.timezone)

    async def actor(self, request: Request, *, role: Role, csrf: bool = False) -> Actor:
        account = (await self.authenticate(request, csrf=csrf)).account

        account.require_role(role)

        return Actor(account.id, role, account.profile.timezone)

    def set_cookie(self, response: Response, result: SignedIn | InvitedSession) -> None:
        response.set_cookie(
            self.cookie_name,
            result.session_token,
            max_age=int(self.sessions.policy.session_lifetime.total_seconds()),
            secure=self.secure,
            httponly=True,
            samesite="lax",
        )

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(self.cookie_name, secure=self.secure, httponly=True, samesite="lax")

    def csrf_token(self, current: AuthenticatedSession) -> str:
        return self.sessions.csrf_token(current.token)

    async def logout(self, current: AuthenticatedSession, response: Response) -> None:
        await self.sessions.delete(current.token)

        self.clear_cookie(response)


def account_view(account: Account) -> AccountView:
    return AccountView(
        id=account.id,
        roles=sorted(account.roles, key=lambda role: role.value),
        workspace_id=account.id,
        login_contact=LoginContact.model_validate(
            {"type": account.contact.kind.value, "value": account.contact.value}
        ),
    )


def session_view(response: Response, session: IdentityHttpSession, result: SignedIn) -> SessionView:
    session.set_cookie(response, result)

    return SessionView(account=account_view(result.account), csrf_token=result.csrf_token)


def identity_router(
    get_session: Callable[[Request], Awaitable[IdentityHttpSession]],
    require_session: Callable[[Request], Awaitable[IdentityHttpSession]],
    get_registration: Callable[[Request], Awaitable[RegistrationService]],
    get_authentication: Callable[[Request], Awaitable[AuthenticationService]],
    get_profile: Callable[[Request], Awaitable[ProfileService]],
    get_roles: Callable[[Request], Awaitable[RoleService]],
) -> APIRouter:
    router = APIRouter(tags=["Аккаунт"])


    @router.post("/auth/registrations", status_code=202)
    async def register(
        command: StartRegistration,
        request: Request,
        background: BackgroundTasks,
        registration: Annotated[RegistrationService, Depends(get_registration)],
    ) -> RegistrationView:
        require_json(request)

        contact = command.login_contact.to_input()

        try:
            challenge_id = await registration.start(contact, request_ip(request))
        except IdentityError as error:
            raise_identity_error(error)

        background.add_task(registration.deliver_pending, challenge_id)

        return RegistrationView(challenge_id=challenge_id)


    @router.post("/auth/registrations/complete", status_code=201)
    async def complete(
        command: CompleteRegistration,
        request: Request,
        response: Response,
        session: Annotated[IdentityHttpSession, Depends(get_session)],
        registration: Annotated[RegistrationService, Depends(get_registration)],
    ) -> SessionView:
        require_json(request)

        try:
            result = await registration.complete(
                command.challenge_id,
                command.code,
                command.password.get_secret_value(),
                request_ip(request),
                session.token(request),
            )
        except IdentityError as error:
            raise_identity_error(error)

        return session_view(response, session, result)


    @router.post("/auth/password-resets", status_code=202)
    async def start_password_reset(
        command: StartRegistration,
        request: Request,
        background: BackgroundTasks,
        registration: Annotated[RegistrationService, Depends(get_registration)],
    ) -> RegistrationView:
        require_json(request)

        challenge_id = await registration.start_password_reset(
            command.login_contact.to_input(), request_ip(request)
        )

        background.add_task(registration.deliver_pending, challenge_id)

        return RegistrationView(challenge_id=challenge_id)


    @router.post("/auth/password-resets/complete", status_code=204)
    async def complete_password_reset(
        command: CompleteRegistration,
        request: Request,
        registration: Annotated[RegistrationService, Depends(get_registration)],
    ) -> Response:
        require_json(request)

        await registration.complete_password_reset(
            command.challenge_id,
            command.code,
            command.password.get_secret_value(),
            request_ip(request),
        )

        return Response(status_code=204)


    @router.post("/auth/login")
    async def login(
        command: Login,
        request: Request,
        response: Response,
        session: Annotated[IdentityHttpSession, Depends(get_session)],
        authentication: Annotated[AuthenticationService, Depends(get_authentication)],
    ) -> SessionView:
        require_json(request)

        try:
            result = await authentication.login(
                command.login_contact.to_input(),
                command.password.get_secret_value(),
                request_ip(request),
                session.token(request),
                role=command.role,
            )
        except IdentityError as error:
            raise_identity_error(error)

        return session_view(response, session, result)


    @router.get("/auth/csrf")
    async def csrf_token(
        request: Request, session: Annotated[IdentityHttpSession, Depends(require_session)]
    ) -> CsrfView:
        current = await session.authenticate(request)

        return CsrfView(csrf_token=session.csrf_token(current))


    @router.delete("/auth/session", status_code=204)
    async def logout(
        request: Request,
        response: Response,
        session: Annotated[IdentityHttpSession, Depends(require_session)],
    ) -> None:
        current = await session.authenticate(request, csrf=True)

        await session.logout(current, response)


    @router.get("/me")
    async def me(
        request: Request,
        session: Annotated[IdentityHttpSession, Depends(require_session)],
        role: Role | None = None,
    ) -> AccountView:
        current = await session.authenticate(request)

        if role is not None:
            current.account.require_role(role)

        return account_view(current.account)


    @router.post("/me/roles/teacher")
    async def activate_teacher(
        request: Request,
        session: Annotated[IdentityHttpSession, Depends(require_session)],
        roles: Annotated[RoleService, Depends(get_roles)],
    ) -> AccountView:
        current = await session.authenticate(request, csrf=True)

        return account_view(await roles.activate_teacher(current.account.id))


    @router.put("/me/child-account/password", status_code=204)
    async def change_child_password(
        command: ChildPassword,
        request: Request,
        response: Response,
        session: Annotated[IdentityHttpSession, Depends(require_session)],
        authentication: Annotated[AuthenticationService, Depends(get_authentication)],
    ) -> None:
        require_json(request)

        current = await session.authenticate(request, csrf=True)

        await authentication.change_child_password(
            current.account.id, command.password.get_secret_value(), current.token
        )
        session.clear_cookie(response)


    @router.get("/me/profile")
    async def profile(
        request: Request, session: Annotated[IdentityHttpSession, Depends(require_session)]
    ) -> Profile:
        current = await session.authenticate(request)

        return Profile.model_validate(current.account.profile)


    @router.patch("/me/profile")
    async def change_profile(
        command: ProfilePatch,
        request: Request,
        session: Annotated[IdentityHttpSession, Depends(require_session)],
        profiles: Annotated[ProfileService, Depends(get_profile)],
    ) -> Profile:
        require_json(request)

        current = await session.authenticate(request, csrf=True)

        try:
            updated = await profiles.update(current.account.id, command.change)
        except IdentityError as error:
            raise_identity_error(error)

        return Profile.model_validate(updated.profile)


    return router
