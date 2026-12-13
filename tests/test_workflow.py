import asyncio
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from return_patch import workflow
from return_patch.dataset import DatasetUnavailable, load_dataset
from return_patch.hooks import as_value
from return_patch.models import (
    AFTER_LABEL, AFTER_YEAR, BEFORE_LABEL, BEFORE_YEAR, DEPARTMENT_ID,
    AnalysisRequest, CourseRow, Dataset, Evidence, Options, Snapshot, SourceDocument,
)


@pytest.fixture
def technical_dataset(tmp_path):
    sources, snapshots, evidence = {}, {}, {}
    for year, label, specs in (
        (BEFORE_YEAR, BEFORE_LABEL, [
            ("001", "자료의형식과구조", 2),
            ("002", "완전성증명의역사", 2),
            ("008", "비교검토대상과목", 2),
        ]),
        (AFTER_YEAR, AFTER_LABEL, [
            ("001", "자료의형식과구조", 3),
            ("003", "컴퓨터소리합성", 3),
            ("004", "비교검토대상과목", 2),
        ]),
    ):
        source = SourceDocument(
            id=f"fixture-{year}", title=f"{year}년 기술 검증용 자료", year=year,
            url=f"https://example.test/{year}", sha256="0" * 64, page_count=1, origin="fixture",
        )
        sources[source.id] = source
        coverage = Evidence(
            id=f"coverage-{year}", source_id=source.id, page=1,
            kind="coverage", excerpt="테스트에 사용되는 전체 과목 표",
        )
        evidence[coverage.id] = coverage
        rows = []
        for code, name, credits in specs:
            row = CourseRow(
                id=f"{year}-{code}", code=code, name=name, credits=credits,
                category="전공필수" if code == "001" else "전공선택",
                grade=2, semester=1, evidence={},
            )
            for field in ("code", "name", "credits", "category", "grade", "semester"):
                value = as_value(getattr(row, field))
                ref = Evidence(
                    id=f"{row.id}-{field}", source_id=source.id, page=1, kind="field",
                    excerpt=f"{row.code} {row.name} {value}", row_id=row.id, field=field, value=value,
                )
                row.evidence[field] = ref.id
                evidence[ref.id] = ref
            rows.append(row)
        snapshots[year] = Snapshot(
            year=year, department_id=DEPARTMENT_ID, department_name=label,
            scope="검증 전공 과목 전체", source_id=source.id,
            course_pages=[1], coverage_evidence_ids=[coverage.id], coverage_verified=True,
            courses=rows,
        )
    dataset = Dataset(sources=sources, snapshots=snapshots, evidence=evidence)
    path = tmp_path / "curriculum.json"
    path.write_text(dataset.model_dump_json())
    return path, dataset


def test_real_stdio_analysis_from_streamlit(technical_dataset, monkeypatch):
    path, dataset = technical_dataset
    assert dataset.snapshots[BEFORE_YEAR].scope == dataset.snapshots[AFTER_YEAR].scope

    def analysis(request):
        return asyncio.run(workflow.run_analysis(request, path, allow_fixtures=True))

    monkeypatch.setattr(workflow, "get_options", lambda: Options(
        before_courses=dataset.snapshots[BEFORE_YEAR].courses,
        after_courses=dataset.snapshots[AFTER_YEAR].courses,
    ))
    monkeypatch.setattr(workflow, "analyze", analysis)

    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "streamlit_app.py", default_timeout=30).run()
    app.multiselect(key="planned-courses").set_value(["2025-001"])
    app.button[0].click().run()
    assert not app.exception
    assert not app.warning
    assert any("학점 변경" in expander.label for expander in app.expander)
    assert any("확인 필요" in expander.label for expander in app.expander)
    assert any("요약" == tab.label for tab in app.tabs)
    log = app.table[0].value["단계"].to_list()
    assert log.count("get_curriculum") == 2
    assert {"initialize", "search_course", "get_source_evidence"} <= set(log)
    assert {"curriculum-diff", "return-patch", "Input Validation", "Document Validation", "Evidence Validation"} <= set(log)
    assert any("stdio" in detail for detail in app.table[0].value["상세"])


def test_input_rejects_other_year_and_production_rejects_fixture(technical_dataset):
    path, _ = technical_dataset
    with pytest.raises(DatasetUnavailable):
        load_dataset(path)
    with pytest.raises(workflow.AnalysisError) as error:
        asyncio.run(workflow.run_analysis(
            AnalysisRequest(entry_year=2023, before_year=2022), path, allow_fixtures=True,
        ))
    assert [(event.action, event.status) for event in error.value.events] == [
        ("Input Validation", "FAIL")
    ]


def test_document_hook_blocks_wrong_department_from_mcp(technical_dataset, monkeypatch):
    path, _ = technical_dataset
    real_call = workflow.call

    async def inject_wrong_document(client, events, tool, arguments, detail):
        answer = await real_call(client, events, tool, arguments, detail)
        if tool == "get_curriculum" and arguments["year"] == AFTER_YEAR:
            answer["department_name"] = "소프트웨어학과"
        return answer

    monkeypatch.setattr(workflow, "call", inject_wrong_document)
    with pytest.raises(workflow.AnalysisError) as error:
        asyncio.run(workflow.run_analysis(AnalysisRequest(entry_year=2023), path, allow_fixtures=True))
    assert error.value.events[-1].action == "Document Validation"
    assert error.value.events[-1].status == "FAIL"
    assert not any(event.component == "SKILL" for event in error.value.events)


@pytest.mark.parametrize("recover", [True, False])
def test_evidence_hook_retries_and_downgrades(technical_dataset, monkeypatch, recover):
    path, _ = technical_dataset
    real_call = workflow.call
    attempts = 0

    async def inject_missing_evidence(client, events, tool, arguments, detail):
        nonlocal attempts
        answer = await real_call(client, events, tool, arguments, detail)
        key = "2025-001-credits"
        if tool == "get_source_evidence" and key in arguments["evidence_ids"]:
            attempts += 1
            if attempts == 1 or not recover:
                answer.pop(key, None)
        return answer

    monkeypatch.setattr(workflow, "call", inject_missing_evidence)
    report = asyncio.run(workflow.run_analysis(
        AnalysisRequest(entry_year=2023, planned_ids=["2025-001"]), path, allow_fixtures=True,
    ))
    change = next(change for change in report.changes if change.after and change.after.id == "2025-001")
    assert attempts == 2
    assert report.events[-1].action == "Evidence Validation"
    assert report.events[-1].status == ("PASS" if recover else "REVIEW")
    assert change.kinds == (["CREDIT_CHANGED"] if recover else ["NEEDS_REVIEW"])
    assert change.match_status == ("CONFIRMED" if recover else "REVIEW")
    if not recover:
        assert "2025-001-credits" not in change.evidence_ids
        assert any("동일과목 지정" in item.question for item in report.patch.impacts if item.change_id == change.id)
