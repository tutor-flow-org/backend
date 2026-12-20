"""Адаптер открытой формы ЕГЭ по русскому языку. Сетевой адрес задаёт только сервер."""

import asyncio
import re
import ssl
from html.parser import HTMLParser
from pathlib import Path

import httpx

from tutorflow.modules.assignments.application.exam import ExamPage, ExamQuestion
from tutorflow.modules.assignments.domain.exceptions import AssignmentError


PROJECT = "AF0ED3F2557F8FFC4C06F80B6803FD26"
PAGE_SIZE = 10
# КЭС может охватывать несколько номеров и задания прошлых лет.
THEMES = (
    "1.2",
    "3.3.1",
    "2",
    "3.2.3",
    "3.3.3",
    "3.3.3",
    "3.5",
    "3.6.3",
    "3.7.2",
    "3.7.4",
    "3.7.5",
    "3.7.8",
    "3.7.7",
    "3.7.9",
    "3.7.6",
    "3.8.4",
    "3.8.5",
    "3.8.6",
    "3.8.7",
    "3.8.8",
    "3.8.1",
    "3.3.2",
    "1.3",
    "1.2",
    "3.3.1",
    "1.2",
    "1.3",
)
PROMPTS = {
    1: "самостоятельно подберите",
    2: "лексическое значение|значение выделен",
    3: "характеристик.+текст",
    4: "ударени",
    5: "пароним",
    6: "отредактируйте предложение",
    7: "образовании формы",
    8: "грамматическими ошибками",
    16: "одну запятую",
    21: "найдите предложени",
    22: "установите соответствие",
    23: "содержанию текста",
    24: "из перечисленных утверждений",
    25: "из предложени|в предложени",
    26: "среди предложени",
    27: "напишите сочинение",
}
BLOCK = re.compile(r"""<div class=["']qblock(?: hide-form)?["']([^>]*)>""", re.I)
COUNT = re.compile(r"setQCount\((\d+),\s*(\d+),\s*(\d+)\)")
MAX_PAGE = 49


class Condition(HTMLParser):
    """Только текст условия и перечисленных вариантов, без HTML, форм и ссылок."""

    def __init__(self, *, passage: bool = False) -> None:
        super().__init__()

        self.active = passage
        self.unsupported = False
        self.parts: list[str] = []
        self.skip = False
        self.emphasis = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.skip = True

        if tag == "td":
            kind = dict(attrs).get("class")

            if kind == "cell_0":
                self.active = True

            if kind in {"submit-block", "varinats-block"}:
                self.active = False

        if tag == "table" and dict(attrs).get("class") == "distractors-table":
            self.active = True

        if self.active:
            if tag in {"b", "strong", "u"}:
                self.emphasis += 1

            if tag in {"img", "math", "object", "audio", "video", "svg", "iframe"}:
                self.unsupported = True

            if tag in {"br", "tr", "p", "li"}:
                self.parts.append("\n")

            if tag == "td":
                self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.skip = False

        if tag in {"b", "strong", "u"} and self.emphasis:
            self.emphasis -= 1

        if tag == "form":
            self.active = False

        if self.active and tag in {"p", "div", "tr"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.active and not self.skip:
            text = " ".join(data.splitlines()).replace("\xa0", " ")

            if self.emphasis and text.strip() and not re.fullmatch(r"\d+\)", text.strip()):
                text = text.replace(text.strip(), "**" + text.strip() + "**", 1)

            self.parts.append(text)

    def read(self, html: str) -> str:
        self.feed(html)
        self.close()

        if self.unsupported:
            return ""

        lines = (" ".join(line.split()) for line in "".join(self.parts).splitlines())

        return re.sub(r"(?m)^(\d+\))\n", r"\1 ", "\n".join(line for line in lines if line))


def matches(number: int, body: str, block: str) -> bool:
    prompt = " ".join(body[:350].replace("**", "").casefold().split())

    if number in {17, 18, 19, 20}:
        return "цифр" in prompt and "одну запятую" not in prompt and "3.8.1 " not in block

    if number == 11 and "3.7.8 " in block:
        return False

    if number in {9, 10, 11, 12, 13, 14, 15}:
        return prompt.startswith(("укажите", "определите", "выпишите", "раскройте"))

    return re.search(PROMPTS[number], prompt) is not None


def parse_page(html: str, number: int, page: int) -> ExamPage:
    count = COUNT.search(html)

    if not count:
        raise ValueError("Unexpected exam response")

    total, current, size = map(int, count.groups())

    if current != page + 1 or size != PAGE_SIZE:
        raise ValueError("Unexpected page")

    found: dict[str, ExamQuestion] = {}
    blocks = BLOCK.split(html)
    passage = ""

    if total and len(blocks) == 1:
        raise ValueError("Missing questions")

    for attrs, block in zip(blocks[1::2], blocks[2::2], strict=True):
        match = re.search(r"""id=['"]q([0-9a-f]{6})['"]""", attrs, re.I)

        if not match:
            passage = (
                Condition(passage=True).read(block.partition("</div>")[2])
                if not attrs.strip()
                else ""
            )

            continue

        code = match[1].upper()
        form, closed, _ = block.partition("</form>")

        if not closed:
            raise ValueError("Incomplete question")

        body = Condition().read(form)

        if not body or not matches(number, body, block):
            continue

        if number in {1, 2, 3, 23, 24, 25, 26, 27}:
            if not passage:
                continue

            body = passage + "\n\n" + body

        if len(body) <= 30000 and len(found) < PAGE_SIZE:
            found.setdefault(code, ExamQuestion(code, body))

    more = current * size < total and page < MAX_PAGE

    return ExamPage(tuple(found.values()), page + 1 if more else None)


def tls_context() -> ssl.SSLContext:
    # Некоторые узлы отдают только серверный сертификат. Достраиваем цепочку
    # GlobalSign до системного корня, не доверяя промежуточному как корневому.
    context = ssl.create_default_context()
    context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN

    context.load_verify_locations(cafile=Path(__file__).with_name("globalsign-r3-dv.pem"))

    return context


class FipiSource:
    def __init__(self) -> None:
        self.slots = asyncio.Semaphore(3)

    async def __call__(self, number: int, page: int) -> ExamPage:
        if not 1 <= number <= len(THEMES) or not 0 <= page <= MAX_PAGE:
            raise AssignmentError("invalid_assignment")

        if self.slots.locked():
            raise AssignmentError("assignment_busy")

        try:
            async with self.slots, asyncio.timeout(12):
                context = await asyncio.to_thread(tls_context)

                async with httpx.AsyncClient(verify=context, timeout=8, trust_env=False) as client:
                    form = {
                        "proj": PROJECT,
                        "theme": THEMES[number - 1],
                        "search": "1",
                        "page": str(page),
                        "pagesize": str(PAGE_SIZE),
                    }

                    async with client.stream(
                        "POST",
                        "https://ege.fipi.ru/bank/questions.php",
                        data=form,
                        headers={"Accept-Encoding": "identity"},
                    ) as response:
                        response.raise_for_status()

                        raw = bytearray()

                        async for chunk in response.aiter_bytes():
                            raw.extend(chunk)

                            if len(raw) > 1_500_000:
                                raise ValueError("Oversized exam page")

                return parse_page(raw.decode("cp1251"), number, page)
        except (ValueError, httpx.HTTPError, OSError) as exc:
            raise AssignmentError("exam_unavailable") from exc
