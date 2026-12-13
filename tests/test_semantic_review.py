from return_patch import semantic_review
from return_patch.models import Change, CourseRow, Dataset, Evidence, Snapshot, SourceDocument


def test_model_pair_suggestions_stay_unconfirmed_and_require_known_ids(monkeypatch):
    evidence, sources, snapshots = {}, {}, []
    for year in (2023, 2025):
        source = SourceDocument(
            id=str(year), title="검증용", url="https://example.test", year=year,
            sha256="0" * 64, page_count=1,
        )
        sources[source.id] = source
        row = CourseRow(id=f"{year}-a", code=None, name=f"{year}년 후보", description="과목 설명", evidence={})
        for field in ("name", "description"):
            key = f"{row.id}-{field}"
            row.evidence[field] = key
            evidence[key] = Evidence(
                id=key, source_id=source.id, page=1, excerpt=getattr(row, field), kind="field",
                row_id=row.id, field=field, value=getattr(row, field),
            )
        snapshots.append(Snapshot(
            year=year, department_id="gachon-ai", department_name="검증용", scope="검증용",
            source_id=source.id, course_pages=[1], coverage_evidence_ids=[], coverage_verified=False,
            courses=[row],
        ))
    before, after = snapshots
    dataset = Dataset(sources=sources, snapshots={snap.year: snap for snap in snapshots}, evidence=evidence)
    change = Change(
        id="review", kinds=["NEEDS_REVIEW"], match_status="REVIEW", reason="검토 필요",
        candidate_ids=["2023-a", "2025-a"],
    )

    def suggest(payload, key, model):
        assert {row["id"] for row in payload[0]["before"] + payload[0]["after"]} == {"2023-a", "2025-a"}
        return semantic_review.Suggestions(pairs=[
            semantic_review.SuggestedPair(change_id="review", before_id="invalid", after_id="2025-a"),
            semantic_review.SuggestedPair(change_id="review", before_id="2023-a", after_id="2025-a"),
        ])

    monkeypatch.setattr(semantic_review, "suggest_pairs", suggest)
    result, _ = semantic_review.prioritize([change], before, after, dataset, "test-key", "test-model")
    assert result[0].match_status == "REVIEW"
    assert result[0].kinds == ["NEEDS_REVIEW"]
    assert "‘2023년 후보’와 ‘2025년 후보’" in result[0].reason
    assert "invalid" not in result[0].reason
