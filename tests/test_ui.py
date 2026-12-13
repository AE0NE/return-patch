from pathlib import Path

from streamlit.testing.v1 import AppTest

from return_patch import workflow
from return_patch.models import (
    AFTER_YEAR,
    BEFORE_YEAR,
    SOURCE_URLS,
    AnalysisRequest,
    Change,
    CourseRow,
    Evidence,
    Impact,
    Options,
    Patch,
    Report,
    SourceDocument,
    TraceEvent,
)


APP_FILE = Path(__file__).resolve().parents[1] / "streamlit_app.py"


def test_missing_catalog_hides_analysis_form(monkeypatch):
    def get_options():
        raise workflow.AnalysisError(message="검수한 두 버전의 요람이 필요합니다.", events=[])

    monkeypatch.setattr(workflow, "get_options", get_options)
    app = AppTest.from_file(APP_FILE, default_timeout=15).run()

    assert not app.exception
    assert "검수한 두 버전" in app.warning[0].value
    assert not app.selectbox
    assert not app.tabs
    assert [button.proto.url for button in app.get("link_button")] == [SOURCE_URLS[BEFORE_YEAR], SOURCE_URLS[AFTER_YEAR]]


def test_submission_shows_results_and_clears_stale_report_on_failure(monkeypatch):
    before = CourseRow(id="test-before", code="00001", name="검증용 기초 과목", credits=2, evidence={})
    after = CourseRow(id="test-after", code="00001", name="검증용 기초 과목", credits=3, evidence={})
    options = Options(before_courses=[before], after_courses=[after])
    change = Change(
        id="test-change",
        before=before,
        after=after,
        kinds=["CREDIT_CHANGED"],
        match_status="CONFIRMED",
        reason="검증용 과목의 학점 변경",
        evidence_ids=["test-evidence"],
    )
    impact = Impact(
        change_id=change.id,
        level="HIGH",
        reason="검증용 예정 과목의 학점 변경",
        question="입학연도에 적용되는 기준을 확인하세요.",
        evidence_ids=["test-evidence"],
    )
    source = SourceDocument(
        id="test-source",
        title="검증용 문서",
        url="https://example.com/catalog",
        year=2023,
        sha256="0" * 64,
        page_count=7,
        origin="fixture",
    )
    evidence = Evidence(id="test-evidence", source_id=source.id, page=7, excerpt="검증용 문구", kind="field")
    report = Report(
        changes=[change],
        patch=Patch(impacts=[impact], checklist=["이수구분 확인"]),
        sources={source.id: source},
        evidence={evidence.id: evidence},
        events=[
            TraceEvent(
                component="MCP", action="get_curriculum", status="PASS", duration_ms=1, detail="검증용 로그"
            )
        ],
    )
    requests: list[AnalysisRequest] = []

    def analyze(request):
        requests.append(request)
        if len(requests) > 1:
            raise workflow.AnalysisError(message="요람 조회에 실패했습니다.", events=[])
        return report

    monkeypatch.setattr(workflow, "get_options", lambda: options)
    monkeypatch.setattr(workflow, "analyze", analyze)

    app = AppTest.from_file(APP_FILE, default_timeout=15).run()
    assert not app.exception
    assert any("2023 요람" in option for option in app.multiselect(key="planned-courses").options)
    app.selectbox(key="entry-year").set_value(2022)
    app.multiselect(key="completed-courses").set_value([before.id])
    app.multiselect(key="planned-courses").set_value([after.id])
    app.button[0].click().run()

    assert not app.exception
    assert len(requests) == 1
    assert requests[0].entry_year == 2022
    assert requests[0].completed_ids == [before.id]
    assert requests[0].planned_ids == [after.id]
    assert [tab.label for tab in app.tabs] == ["요약", "교육과정 Diff", "내 패치노트", "실행 로그"]
    assert app.metric[0].value == "1"
    assert any("학점 변경" in expander.label for expander in app.expander)
    assert any("복학 전 체크리스트" == item.value for item in app.subheader)
    assert any("PDF 7쪽" in html.proto.body and source.url in html.proto.body for html in app.get("html"))
    assert "get_curriculum" in app.table[0].value["단계"].values

    app.button[0].click().run()

    assert not app.exception
    assert "요람 조회에 실패" in app.warning[0].value
    assert not app.tabs
