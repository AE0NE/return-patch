from decimal import Decimal
from pathlib import Path
from runpy import run_path

import pytest
import yaml

from return_patch.models import AnalysisRequest, ApplicabilityRule, CourseRow, OfficialRelation, Snapshot


SKILLS = Path(__file__).resolve().parents[1] / "return_patch" / "skills"


@pytest.fixture
def compare():
    path = SKILLS / "curriculum-diff"
    policy = yaml.safe_load((path / "policy.yaml").read_text(encoding="utf-8"))
    run = run_path(str(path / "scripts" / "run.py"))["run"]
    return lambda before, after: run(before, after, policy=policy)


@pytest.fixture
def personalize():
    path = SKILLS / "return-patch"
    policy = yaml.safe_load((path / "policy.yaml").read_text(encoding="utf-8"))
    run = run_path(str(path / "scripts" / "run.py"))["run"]
    return lambda request, changes, before, after: run(
        request, changes, before, after, policy=policy
    )


def row(year: int, identifier: str, code: str, name: str, **fields) -> CourseRow:
    row_id = f"{year}-{identifier}"
    return CourseRow(
        id=row_id,
        code=code,
        name=name,
        evidence={field: f"{row_id}-{field}" for field in ("name", "code", *fields)},
        **fields,
    )


def snapshot(year: int, courses: list[CourseRow], *, coverage=True, **fields) -> Snapshot:
    return Snapshot(
        year=year,
        department_id="gachon-ai",
        department_name="인공지능전공" if year == 2023 else "인공지능학과",
        scope="전공",
        source_id=f"catalog-{year}",
        course_pages=[1],
        coverage_evidence_ids=[f"{year}-coverage"] if coverage else [],
        coverage_verified=coverage,
        courses=courses,
        **fields,
    )


def test_stable_code_supports_multiple_changed_fields(compare):
    old = row(2023, "a", "00123", "알고리즘", credits=Decimal("3"), category="전공필수", grade=2, semester=1)
    new = row(2025, "a", "00123", "알고리즘", credits=Decimal("2"), category="전공선택", grade=3, semester=2)

    (change,) = compare(snapshot(2023, [old]), snapshot(2025, [new]))

    assert change.match_status == "CONFIRMED"
    assert change.kinds == ["CREDIT_CHANGED", "CATEGORY_CHANGED", "SEMESTER_CHANGED"]
    assert {old.evidence["credits"], new.evidence["credits"]} <= set(change.evidence_ids)
    assert {old.evidence["grade"], new.evidence["semester"]} <= set(change.evidence_ids)


def test_official_same_course_can_anchor_name_and_code_change(compare):
    old = row(2023, "a", "00123", "사고와 문제 해결")
    new = row(2025, "a", "00234", "알고리즘 설계")
    relation = OfficialRelation(
        kind="same", before_code=old.code, after_code=new.code, start_year=2025,
        evidence_id="relation-1",
    )

    (change,) = compare(snapshot(2023, [old]), snapshot(2025, [new], relations=[relation]))

    assert change.match_status == "CONFIRMED"
    assert change.kinds == ["RENAMED", "CODE_CHANGED"]
    assert relation.evidence_id in change.evidence_ids


def test_shared_title_with_changed_code_is_only_an_estimate(compare):
    old = row(2023, "a", "00123", "기계학습개론")
    new = row(2025, "a", "00234", "기계학습개론")

    (change,) = compare(snapshot(2023, [old]), snapshot(2025, [new]))

    assert change.match_status == "ESTIMATED"
    assert change.kinds == ["CODE_CHANGED", "NEEDS_REVIEW"]


def test_numbered_titles_remain_separate_candidates(compare):
    old = row(2023, "a", "00123", "기계학습 II", description="기계학습에 대한 긴 교과목 설명")
    new = row(2025, "a", "00234", "기계학습 III", description="기계학습에 대한 긴 교과목 설명")

    (change,) = compare(snapshot(2023, [old]), snapshot(2025, [new]))

    assert change.match_status == "REVIEW"
    assert change.kinds == ["NEEDS_REVIEW"]
    assert change.candidate_ids == [old.id, new.id]


def test_duplicate_code_conflict_is_one_review_without_false_absences(compare):
    old = row(2023, "a", "00123", "기계학습개론")
    first = row(2025, "a", "00123", "기계학습개론")
    second = row(2025, "b", "00123", "기계학습개론")

    (change,) = compare(snapshot(2023, [old]), snapshot(2025, [first, second]))

    assert change.match_status == "REVIEW"
    assert change.candidate_ids == [old.id, first.id, second.id]


def test_absent_side_requires_reviewed_coverage(compare):
    old = row(2023, "a", "00123", "기계학습개론")
    new = row(2025, "a", "00234", "인간과 컴퓨터")

    changes = compare(snapshot(2023, [old]), snapshot(2025, [new], coverage=False))

    removal_candidate = next(change for change in changes if change.before == old)
    addition = next(change for change in changes if change.after == new)
    assert removal_candidate.kinds == ["NEEDS_REVIEW"]
    assert addition.kinds == ["ADDED"]
    assert "2023-coverage" in addition.evidence_ids


def test_partial_field_does_not_create_a_credit_change(compare):
    old = row(2023, "a", "00123", "기계학습개론")
    new = row(2025, "a", "00123", "기계학습개론", credits=Decimal("3"))

    (change,) = compare(snapshot(2023, [old]), snapshot(2025, [new]))

    assert change.kinds == ["NEEDS_REVIEW"]
    assert "학점" in change.reason


def test_cohort_scoped_replacement_requires_review(compare):
    old = row(2023, "a", "00123", "수치해석")
    new = row(2025, "a", "00234", "사용자 경험")
    relation = OfficialRelation(
        kind="replacement", before_code=old.code, after_code=new.code,
        entry_years=[2023], evidence_id="cohort-replacement",
    )

    (change,) = compare(snapshot(2023, [old]), snapshot(2025, [new], relations=[relation]))

    assert change.kinds == ["NEEDS_REVIEW"]
    assert relation.evidence_id in change.evidence_ids


def test_explicit_replacement_preserves_relation_without_merging_fields(compare):
    old = row(2023, "a", "00123", "수치해석", credits=Decimal("3"))
    new = row(2025, "a", "00234", "사용자 경험", credits=Decimal("2"))
    relation = OfficialRelation(
        kind="replacement", before_code=old.code, after_code=new.code,
        start_year=2025, start_semester=2, evidence_id="new-replacement",
    )

    (change,) = compare(snapshot(2023, [old]), snapshot(2025, [new], relations=[relation]))

    assert change.kinds == ["REPLACED"]
    assert change.match_status == "CONFIRMED"
    assert relation.evidence_id in change.evidence_ids


def test_planned_and_required_change_uses_only_matching_cohort(compare, personalize):
    old = row(2023, "a", "00123", "알고리즘", category="전공필수")
    new = row(2025, "a", "00123", "알고리즘", category="전공선택")
    before = snapshot(2023, [old])
    after = snapshot(
        2025,
        [new],
        applicability=[
            ApplicabilityRule(
                entry_years=[2023], course_code=new.code, note="전공필수 이수",
                evidence_id="cohort-23",
            ),
            ApplicabilityRule(
                entry_years=[2025], course_code=new.code, note="전공선택 이수",
                evidence_id="cohort-25",
            ),
        ],
    )

    (impact,) = personalize(
        AnalysisRequest(entry_year=2023, planned_ids=[new.id]),
        compare(before, after),
        before,
        after,
    ).impacts

    assert impact.level == "HIGH"
    assert "cohort-23" in impact.evidence_ids
    assert "cohort-25" not in impact.evidence_ids
    assert "2023학번" in impact.question
