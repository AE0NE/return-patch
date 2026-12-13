import hashlib
import json

import pymupdf
import pytest

from return_patch.dataset import load_dataset
from return_patch.hooks import field_ref
from return_patch.models import AFTER_LABEL, BEFORE_LABEL, SOURCE_URLS
from scripts.prepare_curriculum import build_dataset, extract_pages, find_pages, write_dataset


def snippet(page, text):
    return {"page": page, "excerpt": text}


@pytest.fixture
def reviewed_catalogs(tmp_path):
    versions = []
    for year, department, credits in ((2023, BEFORE_LABEL, 2), (2025, AFTER_LABEL, 3)):
        path = tmp_path / f"{year}.pdf"
        title = f"{year} 검증용 교육과정"
        course_name = "추출 검증 과목"
        course_excerpt = f"00123 {course_name} {credits}학점"
        with pymupdf.open() as document:
            document.new_page().insert_text((60, 70), title, fontname="korea")
            page = document.new_page()
            page.insert_text((60, 70), department, fontname="korea")
            page.insert_text((60, 110), course_excerpt, fontname="korea")
            document.save(path)
        versions.append({
            "year": year,
            "pdf": path.name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "title": title,
            "department_name": department,
            "coverage_verified": True,
            "edition": snippet(1, title),
            "department": snippet(2, department),
            "coverage": [snippet(2, department)],
            "courses": [{
                "values": {"code": "00123", "name": course_name, "credits": credits},
                "evidence": {field: snippet(2, course_excerpt) for field in ("code", "name", "credits")},
            }],
        })
    review = {"reviewed": True, "scope": "테스트 범위", "versions": versions}
    return tmp_path / "review.json", review


def write_review(path, review):
    path.write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")


def test_extract_build_and_validate_reviewed_page_citations(reviewed_catalogs):
    path, review = reviewed_catalogs
    write_review(path, review)
    pdf = path.parent / "2023.pdf"
    images = path.parent / "preview"

    assert find_pages(pdf, "AI&SW(인공지능전공)") == [2]
    candidates = extract_pages(pdf, "1-2", images)
    assert candidates["page_count"] == 2
    assert candidates["sha256"] == review["versions"][0]["sha256"]
    assert "00123 추출 검증 과목" in candidates["pages"][1]["text"]
    assert (images / "2023-0002.png").is_file()

    output = path.parent / "curriculum.json"
    write_dataset(build_dataset(path), output)
    dataset = load_dataset(output)
    for year in (2023, 2025):
        snapshot = dataset.snapshots[year]
        row = snapshot.courses[0]
        assert dataset.sources[snapshot.source_id].url == SOURCE_URLS[year]
        assert snapshot.course_pages == [2]
        assert row.code == "00123"
        assert row.grade is None
        assert row.description is None
        assert field_ref(row, "credits", snapshot, dataset) == f"{year}-0001:credits"


@pytest.mark.parametrize(
    ("kind", "error"),
    (
        ("digest", "PDF SHA-256"),
        ("unreviewed", "reviewed"),
        ("edition", "year 2023"),
        ("page", "exceeds the PDF page count"),
        ("wrong_department", "학년도 또는 학과"),
        ("missing_evidence", "Every supplied field needs a source"),
        ("fabricated_value", "Excerpt does not support the value"),
        ("fabricated_excerpt", "Excerpt could not be found"),
        ("visual_without_bbox", "needs a bounding box"),
    ),
)
def test_build_rejects_bad_provenance(reviewed_catalogs, kind, error):
    path, review = reviewed_catalogs
    version = review["versions"][0]
    course = version["courses"][0]
    if kind == "digest":
        version["sha256"] = "0" * 64
    elif kind == "unreviewed":
        review["reviewed"] = False
    elif kind == "edition":
        version["edition"] = snippet(2, BEFORE_LABEL)
    elif kind == "page":
        version["edition"]["page"] = 4
    elif kind == "wrong_department":
        version["department_name"] = "추출 검증 과목"
        version["department"] = snippet(2, version["department_name"])
    elif kind == "missing_evidence":
        course["evidence"].pop("credits")
    elif kind == "fabricated_value":
        course["values"]["credits"] = 5
    elif kind == "fabricated_excerpt":
        course["evidence"]["credits"]["excerpt"] += " 원문에 없는 내용"
    elif kind == "visual_without_bbox":
        course["evidence"]["credits"]["mode"] = "visual"
    write_review(path, review)

    with pytest.raises(ValueError, match=error):
        build_dataset(path)
