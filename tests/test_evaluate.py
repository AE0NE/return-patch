import pytest

from return_patch.models import (
    AFTER_LABEL,
    AFTER_YEAR,
    BEFORE_LABEL,
    BEFORE_YEAR,
    DEPARTMENT_ID,
    AnalysisRequest,
    Change,
    CourseRow,
    Dataset,
    Evidence,
    Impact,
    Patch,
    Report,
    Snapshot,
    SourceDocument,
)
from scripts.evaluate import GoldSample, Label, Observation, RowPair, evaluate, verify_sample


def reviewed_example():
    evidence = {}

    def snapshot(year, label, courses):
        source_id = f"test-{year}"
        rows = []
        coverage_id = f"coverage-{year}"
        evidence[coverage_id] = Evidence(
            id=coverage_id, source_id=source_id, page=2, excerpt="합성 범위", kind="coverage"
        )

        for code, name, credits in courses:
            row_id = f"{year}-{code}"
            refs = {}
            for field, value in {"code": code, "name": name, "credits": str(credits)}.items():
                key = f"{row_id}-{field}"
                refs[field] = key
                evidence[key] = Evidence(
                    id=key, source_id=source_id, page=2, excerpt=value, kind="field",
                    row_id=row_id, field=field, value=value,
                )
            rows.append(CourseRow(id=row_id, code=code, name=name, credits=credits, evidence=refs))

        return Snapshot(
            year=year, department_id=DEPARTMENT_ID, department_name=label, scope="합성 범위",
            source_id=source_id, course_pages=[2], coverage_evidence_ids=[coverage_id],
            coverage_verified=True, courses=rows,
        )

    old = snapshot(
        BEFORE_YEAR, BEFORE_LABEL, [("001", "자료입문", 2), ("002", "컴퓨팅", 2), ("003", "실험기초", 1)]
    )
    new = snapshot(
        AFTER_YEAR, AFTER_LABEL, [("001", "자료입문", 3), ("002", "컴퓨팅", 2), ("004", "수치입문", 1)]
    )
    sources = {
        item.source_id: SourceDocument(
            id=item.source_id, title="합성 요람", year=item.year, url="https://example.com",
            page_count=3, origin="fixture", sha256=str(index) * 64,
        )
        for index, item in enumerate((old, new))
    }
    dataset = Dataset(
        sources=sources, snapshots={old.year: old, new.year: new}, evidence=evidence
    )
    sample = GoldSample(
        source_sha256={item.year: item.sha256 for item in sources.values()},
        request=AnalysisRequest(entry_year=2022, planned_ids=[new.courses[0].id]),
        labels=[
            Label(before_id="2023-001", after_id="2025-001", before_page=2, after_page=2,
                  same_course=True, kinds=["CREDIT_CHANGED"], note="합성 학점 변경"),
            Label(before_id="2023-002", after_id="2025-002", before_page=2, after_page=2,
                  same_course=True, kinds=["UNCHANGED"], note="합성 동일 과목"),
            Label(before_id="2023-003", before_page=2, kinds=["REMOVED"], note="합성 제외"),
            Label(after_id="2025-004", after_page=2, kinds=["ADDED"], note="합성 추가"),
        ],
        relevant_pairs=[RowPair(before_id="2023-001", after_id="2025-001")],
    )
    changes = []
    for index, label in enumerate(sample.labels):
        before = next((row for row in old.courses if row.id == label.before_id), None)
        after = next((row for row in new.courses if row.id == label.after_id), None)
        refs = [key for row in (before, after) if row for key in row.evidence.values()]
        if before is None:
            refs.extend(old.coverage_evidence_ids)
        if after is None:
            refs.extend(new.coverage_evidence_ids)
        changes.append(Change(
            id=str(index), before=before, after=after, kinds=label.kinds,
            match_status="CONFIRMED" if before and after else "UNMATCHED",
            reason=label.note, evidence_ids=refs,
        ))
    report = Report(
        changes=changes,
        patch=Patch(
            impacts=[Impact(change_id=changes[0].id, level="HIGH", reason="합성 관련성")],
            checklist=[],
        ),
        sources=sources, evidence=evidence, events=[],
    )
    return sample, dataset, report


def test_compares_text_baseline_and_skill_on_identical_labels():
    sample, dataset, report = reviewed_example()
    result = evaluate(sample, dataset, report, analysis_seconds=0.5)

    assert result["sample"] == {"labeled_items": 4, "labeled_courses": 6}
    assert result["text_baseline"]["same_course_pairs"]["recall"] == 0.5
    assert result["text_baseline"]["changes"]["overall"]["false_positives"] == 2
    assert result["text_baseline"]["changes"]["by_kind"]["CREDIT_CHANGED"]["precision"] is None
    assert result["return_patch"]["changes"]["overall"]["true_positives"] == 3
    assert result["return_patch"]["same_course_pairs"]["precision"] == 1
    assert result["return_patch"]["relevant_pairs"]["precision"] == 1
    assert result["return_patch"]["evidence_coverage"]["ratio"] == 1
    assert "manual_observation" not in result


def test_reports_false_match_and_missing_report_evidence():
    sample, dataset, report = reviewed_example()
    added, removed = report.changes[3], report.changes[2]
    report.changes.append(Change(
        id="incorrect", before=removed.before, after=added.after,
        kinds=["RENAMED"], match_status="CONFIRMED", reason="합성 오류",
    ))
    report.evidence = dict(report.evidence)
    del report.evidence[report.changes[0].before.evidence["credits"]]
    sample.manual_observation = Observation(seconds=40, steps=4, notes="합성 시간")
    sample.service_observation = Observation(seconds=10, steps=2, notes="합성 시간")
    result = evaluate(sample, dataset, report, analysis_seconds=0.3)

    assert result["return_patch"]["false_confirmed_pairs"] == [("2023-003", "2025-004")]
    assert result["return_patch"]["evidence_coverage"] == {
        "supported_changes": 2, "confirmed_change_items": 4, "ratio": 0.5,
    }
    assert result["observed_step_reduction"] == 2


def test_rejects_gold_from_another_pdf_edition():
    sample, dataset, _ = reviewed_example()
    sample.source_sha256[BEFORE_YEAR] = "a" * 64
    with pytest.raises(ValueError, match="PDF 해시"):
        verify_sample(sample, dataset)
