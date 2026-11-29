"""HTTP-представление ошибок личного банка."""

from fastapi import Request

from app.modules.assignments.domain.exceptions import AssignmentError
from app.shared.presentation.problems import ProblemResponse, problem_response, request_id


ASSIGNMENT_STATUSES = {
    "assignment_not_found": 404,
    "assignment_collection_not_found": 404,
    "assignment_file_not_found": 404,
    "assignment_question_not_found": 404,
    "assignment_test_not_found": 404,
    "assignment_question_incomplete": 422,
    "assignment_test_incomplete": 409,
    "invalid_assignment": 422,
    "invalid_assignment_file": 422,
    "assignment_file_in_use": 409,
    "teacher_required": 403,
}


async def assignment_problem(request: Request, error: Exception) -> ProblemResponse:
    assert isinstance(error, AssignmentError)

    return problem_response(request_id(request), ASSIGNMENT_STATUSES[error.code], error.code)
