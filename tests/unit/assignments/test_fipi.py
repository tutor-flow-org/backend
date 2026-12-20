"""Синтетические фрагменты публичной формы, без копий банка."""

import httpx
import pytest

from tutorflow.modules.assignments.domain.exceptions import AssignmentError
from tutorflow.modules.assignments.infrastructure.fipi import FipiSource, parse_page


def question(code, text, variants=""):
    return (
        f"""<div class="qblock" id='q{code}'><div class="hint">Подсказка</div>"""
        f"""<form><table><tr><td class='cell_0'>{text}</td></tr>"""
        f"""<tr><td class='varinats-block'>{variants}</td></tr>"""
        """<tr><td class='submit-block'></td></tr></table></form></div>"""
    )


def test_split_same_theme_without_importing_markup():
    html = (
        "window.parent.setQCount(22, 1, 10);"
        + question("aabbcc", "В одном из предложений подберите пароним.<script>secret</script>")
        + question("AA0001", "Отредактируйте предложение, исключив лишнее слово.")
        + question("AA0002", "Подберите пароним <img src='fake'>")
        + question("aabbcc", "Подберите пароним.")
    )
    page = parse_page(html, 5, 0)

    assert page.next_page == 1
    assert [q.code for q in page.items] == ["AABBCC"]
    assert page.items[0].text == "В одном из предложений подберите пароним."
    assert [q.code for q in parse_page(html, 6, 0).items] == ["AA0001"]


def test_passage_and_options_are_kept_together():
    body = question(
        "ABC456",
        "Какие из высказываний соответствуют содержанию текста?",
        "<table class='distractors-table'><tr><td>1)</td><td>Первое</td></tr></table>",
    )
    count = "window.parent.setQCount(1, 1, 10);"

    assert not parse_page(body + count, 23, 0).items

    group = '<div class="qblock"><div class="hint">Задания</div><p>Общий <b>текст</b></p></div>'
    result = parse_page(group + body + count, 23, 0)

    assert result.next_page is None
    assert "Общий **текст**" in result.items[0].text
    assert "Первое" in result.items[0].text


@pytest.mark.anyio
async def test_fixed_source_and_broken_page(monkeypatch):
    async def send(self, request, **kwargs):
        assert request.url == "https://ege.fipi.ru/bank/questions.php"
        assert b"theme=3.3.3" in (await request.aread())

        return httpx.Response(200, content=b"changed", request=request)


    monkeypatch.setattr(httpx.AsyncClient, "send", send)

    with pytest.raises(AssignmentError, match="exam_unavailable"):
        await FipiSource()(5, 0)
