"""Единый HTTP-контракт ошибок RFC 9457 без содержимого запросов."""

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, TypeGuard
from uuid import uuid4

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse


MAX_VALIDATION_ERRORS = 20
# Эти названия входят в опубликованный HTTP-контракт, независимо от версии CPython.
PUBLISHED_STATUS_TITLES = {413: "Request Entity Too Large", 422: "Unprocessable Entity"}
DESCRIPTIONS = {
    "work_not_found": "Работа недоступна.",
    "work_item_not_found": "Задание работы недоступно.",
    "work_not_open": "Работа ещё не открыта.",
    "invalid_work": "Некорректные данные работы.",
    "work_conflict": "Работа изменилась, повторите действие.",
    "work_cancelled": "Работа отменена.",
    "assignment_not_found": "Задание недоступно.",
    "assignment_collection_not_found": "Коллекция недоступна.",
    "assignment_file_not_found": "Файл недоступен.",
    "assignment_question_not_found": "Карточка вопроса недоступна.",
    "assignment_test_not_found": "Тест недоступен.",
    "assignment_question_incomplete": "Заполните условие и параметры ответа.",
    "assignment_test_incomplete": "Завершите подготовку теста.",
    "assignment_test_version_conflict": "Тест изменился. Откройте его заново.",
    "invalid_work_review": "Проверьте оценки и комментарий к работе.",
    "work_not_submitted": "Проверка доступна после сдачи работы.",
    "work_review_incomplete": "Перед публикацией оцените все ответы, которые требуют проверки.",
    "invalid_assignment": "Проверьте содержимое и параметры задания.",
    "invalid_assignment_file": "Формат или размер файла недопустим.",
    "assignment_file_in_use": "Файл используется в задании.",
    "availability_not_found": "Публикация свободного времени недоступна.",
    "availability_conflict": "Свободное время или условия изменились; выберите время заново.",
    "availability_limit": "Сузьте диапазон либо выберите одну публикацию свободного времени.",
    "invalid_availability": "Проверьте интервалы и условия записи.",
    "booking_not_found": "Запись недоступна.",
    "booking_conflict": "Резерв истёк, уже рассмотрен либо запрос изменился.",
    "booking_pending_limit": "Сначала рассмотрите или отзовите предыдущий запрос этой карточки.",
    "lesson_not_started": "Занятие ещё не началось.",
    "lesson_ended": "Занятие уже закончилось.",
    "invalid_lesson_meeting_url": "Укажите действительную ссылку на встречу.",
    "lesson_not_chargeable": "По этому участнику занятия нет начисления.",
    "lesson_payment_conflict": "Оплата изменилась или запрос уже использован.",
    "lesson_payment_date_required": "Укажите дату поступления оплаты.",
    "lesson_payment_not_found": "Запись об оплате недоступна.",
    "invalid_lesson_completion": "Проверьте результат занятия и посещаемость участников.",
    "lesson_cancelled": "Сначала восстановите отменённое занятие или участие.",
    "lesson_group_required": "Отдельная отмена участия доступна для группового занятия.",
    "group_reschedule_forbidden": "Участник группы может запросить отмену своего участия.",
    "invalid_lesson_change_request": "Проверьте вид запроса и предложенное время.",
    "lesson_change_request_conflict": "Запрос уже рассмотрен либо занятие изменилось.",
    "lesson_change_request_not_found": "Запрос изменения занятия недоступен.",
    "series_not_found": "Серия не найдена.",
    "series_conflict": "Расписание изменилось; прочитайте актуальную версию.",
    "series_request_conflict": "Идентификатор запроса уже использован с другим содержанием.",
    "series_source_mismatch": "Исходное занятие не соответствует первому повторению.",
    "series_past_change": "Прошедшие и начавшиеся события не изменяются этой операцией.",
    "series_pause_not_found": "Действующая пауза не найдена.",
    "series_confirmation_required": "Подтвердите изменение согласованного расписания.",
    "series_time_conflict": "Откройте серию и разрешите конфликт местного времени.",
    "series_expansion_limit": "Сузьте диапазон подготовки или выберите одну серию.",
    "invalid_series_rule": "Некорректное правило повторения.",
    "invalid_series_pause": "Некорректный период паузы.",
    "group_conflict": "Состав группы изменился. Повторите действие.",
    "lesson_not_found": "Занятие недоступно.",
    "lesson_participant_required": "Операция доступна участнику занятия.",
    "lesson_response_forbidden": "Ответить может только ответственный за расписание карточки.",
    "lesson_conflict": "Занятие изменилось. Откройте его и повторите действие.",
    "lesson_request_conflict": "Этот идентификатор запроса уже использован с другими данными.",
    "lesson_already_started": "Начавшееся или прошедшее занятие нельзя менять этим действием.",
    "lesson_reply_not_requested": "Согласование этого участия не запрашивалось.",
    "lesson_reply_expired": "Срок ответа истёк.",
    "confirmation_responsible_required": "Выберите ответственного за расписание карточки.",
    "lesson_price_required": "Укажите стоимость либо настройте значение по умолчанию.",
    "lesson_participants_required": "Для индивидуального занятия нужен хотя бы один ученик.",
    "lesson_duplicate_participant": "Один ученик не должен повторяться в занятии.",
    "lesson_participant_limit": "Состав превышает допустимый размер одного запроса.",
    "invalid_lesson_data": "Проверьте данные занятия.",
    "invalid_lesson_time": "Укажите точное время и допустимый часовой пояс.",
    "invalid_lesson_duration": "Длительность выходит за допустимые пределы.",
    "invalid_lesson_price": "Укажите точную неотрицательную стоимость занятия в рублях.",
    "invalid_lesson_reply": "Выберите подтверждение или отказ.",
    "invalid_lesson_range": "Укажите допустимый диапазон и размер страницы.",
    "invalid_lesson_cursor": "Передайте допустимую пару даты и идентификатора страницы.",
    "group_not_found": "Группа недоступна.",
    "group_member_not_found": "Участник группы недоступен.",
    "group_member_exists": "Карточка уже состоит в группе.",
    "group_archived": "Сначала восстановите группу из архива.",
    "invalid_group_data": "Проверьте название, заметку и параметры группы.",
    "invalid_group_price": "Укажите точную неотрицательную стоимость занятия в рублях.",
    "role_not_enabled": "Этот кабинет ещё не подключён к аккаунту.",
    "self_connection_forbidden": "Нельзя быть собственным учеником или взрослым самого себя.",
    "adult_required": "Операция доступна приглашённому взрослому.",
    "adult_limit_reached": "Нет свободных мест для взрослых.",
    "adult_already_connected": "Аккаунт уже подключён к этой карточке.",
    "adult_connection_not_found": "Подключение взрослого недоступно.",
    "adult_invitation_not_found": "Приглашение взрослого недоступно.",
    "invalid_registration_role": "Назначение регистрации недопустимо.",
    "request_too_large": "Размер запроса превышает допустимый предел.",
    "student_required": "Приглашение предназначено аккаунту ученика.",
    "student_card_not_found": "Карточка недоступна.",
    "student_profile_not_found": "Учебный профиль недоступен.",
    "student_connection_not_found": "Подключение недоступно.",
    "student_already_connected": "Аккаунт уже подключён к этому преподавателю.",
    "student_card_archived": "Карточка находится в архиве.",
    "invitation_invalid": "Приглашение недействительно, истекло или уже использовано.",
    "invalid_student_data": "Проверьте данные карточки или учебного профиля.",
    "invalid_student_price": "Укажите неотрицательную стоимость в рублях с точностью до копейки.",
    "authentication_required": "Требуется вход в аккаунт.",
    "invalid_credentials": "Неверный контакт или пароль.",
    "challenge_invalid": "Код неверен, истёк или уже использован.",
    "rate_limited": "Слишком много попыток.",
    "exam_unavailable": "Не удалось получить задания ФИПИ. Повторите попытку позже.",
    "study_agent_unavailable": "Помощник недоступен. Добавьте задание вручную.",
    "assignment_busy": "Сервис материалов занят. Повторите попытку позже.",
    "identity_busy": "Сервис аккаунтов занят. Повторите попытку позже.",
    "invalid_password": "Пароль не соответствует допустимой длине.",
    "invalid_contact": "Проверьте адрес почты, номер телефона или логин ребёнка.",
    "child_not_found": "Детский аккаунт недоступен.",
    "child_not_managed_by_actor": "У вас нет полномочий управления этим аккаунтом.",
    "child_transfer_invalid": "Передача управления недоступна.",
    "child_account_managed": "Действие доступно после прекращения управления взрослым.",
    "child_manager_invalid": "Управляющий взрослый недоступен.",
    "csrf_invalid": "Обновите страницу и повторите действие.",
    "application_json_required": "Требуется JSON.",
    "teacher_required": "Операция доступна преподавателю.",
    "invalid_local_start": "Выберите допустимое однозначное местное время.",
    "invalid_duration": "Длительность должна быть от 5 до 480 минут.",
    "invalid_calendar_cursor": "Передайте дату и идентификатор страницы вместе.",
    "calendar_block_not_found": "Блок недоступен.",
    "calendar_block_conflict": "Запрос конфликтует с предыдущей операцией.",
    "identity_unavailable": "Сервис аккаунтов временно недоступен.",
    "database_unavailable": "База данных временно недоступна.",
    "database_schema_not_ready": "Сервис ещё не готов к работе.",
    "validation_error": "Проверьте поля запроса.",
    "internal_error": "Не удалось выполнить операцию.",
    "http_error": "Не удалось обработать запрос.",
    "not_found": "Маршрут не найден.",
    "method_not_allowed": "Метод запроса не поддерживается.",
    "metrics_unavailable": "Метрики временно недоступны.",
    "metrics_forbidden": "Доступ к метрикам запрещён.",
}
SAFE_LOCATIONS = {
    "body",
    "query",
    "path",
    "header",
    "cookie",
    "login_contact",
    "type",
    "value",
    "password",
    "challenge_id",
    "code",
    "display_name",
    "timezone",
    "local_start",
    "duration_minutes",
    "request_id",
    "block_id",
    "after_start",
    "after_id",
    "limit",
    "name",
    "notes",
    "price",
    "amount",
    "currency",
    "subject",
    "level",
    "goal",
    "duration",
    "description",
    "welcome",
    "token",
    "card_id",
    "invitation_id",
    "account_id",
    "profile_id",
    "include_archived",
    "kind",
    "contact",
    "title",
    "text",
    "links",
    "file_ids",
    "tags",
    "collection_ids",
    "assignment_id",
    "file_id",
    "collection_id",
    "filename",
    "q",
    "tag",
    "question_id",
    "test_id",
    "item_id",
    "question",
    "items",
    "answer_type",
    "options",
    "correct_indices",
    "points",
    "private_note",
    "explanation",
    "time_limit_seconds",
    "shuffle",
}


class InvalidField(BaseModel):
    location: list[str | int]
    code: str


class Problem(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    instance: str
    code: str
    request_id: str
    errors: list[InvalidField] = Field(default_factory=list[InvalidField])


class ProblemResponse(JSONResponse):
    media_type = "application/problem+json"


def status_title(status: int) -> str:
    return PUBLISHED_STATUS_TITLES.get(status, HTTPStatus(status).phrase)


def problem_response(
    request_id: str,
    status: int,
    code: str,
    *,
    errors: list[InvalidField] | None = None,
    headers: Mapping[str, str] | None = None,
) -> ProblemResponse:
    body = Problem(
        type=f"urn:tutorflow:problem:{code}",
        title=status_title(status),
        status=status,
        detail=DESCRIPTIONS[code],
        instance=f"urn:uuid:{request_id}",
        request_id=request_id,
        code=code,
        errors=errors or [],
    )

    return ProblemResponse(
        body.model_dump(exclude_defaults=True),
        status_code=status,
        headers={**(headers or {}), "Cache-Control": "no-store", "X-Request-ID": request_id},
    )


def request_id(request: Request) -> str:
    return getattr(request.state, "request_id", str(uuid4()))


def _known_problem(detail: object) -> TypeGuard[str]:
    return isinstance(detail, str) and detail in DESCRIPTIONS


async def http_problem(request: Request, error: Exception) -> ProblemResponse:
    assert isinstance(error, HTTPException)

    default = {404: "not_found", 405: "method_not_allowed"}.get(
        error.status_code, "internal_error" if error.status_code >= 500 else "http_error"
    )
    detail: object = error.detail
    code = detail if _known_problem(detail) else default

    return problem_response(request_id(request), error.status_code, code, headers=error.headers)


async def validation_problem(request: Request, error: Exception) -> ProblemResponse:
    assert isinstance(error, RequestValidationError)

    fields = [
        InvalidField(
            location=[
                part if isinstance(part, int) or part in SAFE_LOCATIONS else "[field]"
                for part in item["loc"]
            ],
            code=item["type"],
        )
        for item in error.errors()[:MAX_VALIDATION_ERRORS]
    ]

    return problem_response(request_id(request), 422, "validation_error", errors=fields)


PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {
        "description": status_title(status),
        "content": {
            "application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}
        },
    }
    for status in (400, 401, 403, 404, 405, 409, 413, 415, 422, 429, 500, 503)
}


def register_problem_schemas(schema: dict[str, Any]) -> None:
    problem = Problem.model_json_schema(ref_template="#/components/schemas/{model}")
    definitions = problem.pop("$defs", {})
    schemas = schema.setdefault("components", {}).setdefault("schemas", {})

    for name, definition in {**definitions, "Problem": problem}.items():
        if name in schemas and schemas[name] != definition:
            raise ValueError(f"OpenAPI: конфликт схемы {name}")

        schemas[name] = definition
