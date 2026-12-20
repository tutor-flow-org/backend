"""HTTP-представление ошибок личного банка."""

from fastapi import Request

from tutorflow.http.problems import ProblemResponse, problem_response, request_id
from tutorflow.modules.assignments.domain.exceptions import AssignmentError


ASSIGNMENT_STATUSES = {
    "study_agent_unavailable": 503,
    "assignment_busy": 503,
    "exam_unavailable": 503,
    "assignment_not_found": 404,
    "assignment_collection_not_found": 404,
    "assignment_file_not_found": 404,
    "assignment_question_not_found": 404,
    "assignment_test_not_found": 404,
    "assignment_question_incomplete": 422,
    "assignment_test_incomplete": 409,
    "assignment_test_version_conflict": 409,
    "invalid_assignment": 422,
    "invalid_assignment_file": 422,
    "assignment_file_in_use": 409,
    "teacher_required": 403,
    "student_required": 403,
    "adult_required": 403,
    "work_not_found": 404,
    "work_item_not_found": 404,
    "work_not_open": 403,
    "invalid_work": 422,
    "work_conflict": 409,
    "work_not_submitted": 409,
    "invalid_work_review": 422,
    "work_review_incomplete": 422,
    "work_cancelled": 409,
    "student_card_not_found": 404,
    "student_card_archived": 409,
    "group_not_found": 404,
    "group_archived": 409,
    "lesson_not_found": 404,
}


async def assignment_problem(request: Request, error: Exception) -> ProblemResponse:
    assert isinstance(error, AssignmentError)

    return problem_response(request_id(request), ASSIGNMENT_STATUSES[error.code], error.code)
