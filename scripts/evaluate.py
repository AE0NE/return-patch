"""Compare a reviewed sample with the text baseline and the live analysis workflow."""

import argparse
import asyncio
import json
from collections import defaultdict
from pathlib import Path
from time import perf_counter

from pydantic import Field, model_validator

from return_patch.dataset import DATA_PATH, load_dataset
from return_patch.hooks import verified_change_refs
from return_patch.models import (
    AFTER_YEAR,
    BEFORE_YEAR,
    AnalysisRequest,
    Change,
    CourseRow,
    Dataset,
    Kind,
    Model,
    Report,
)
from return_patch.workflow import AnalysisError, run_analysis


Pair = tuple[str | None, str | None]
Fact = tuple[Pair, str]
FIELDS = ("code", "name", "credits", "category", "grade", "semester")
INFORMATIONAL_KINDS = {"UNCHANGED", "NEEDS_REVIEW"}


class RowPair(Model):
    before_id: str | None = None
    after_id: str | None = None

    @property
    def key(self) -> Pair:
        return self.before_id, self.after_id

    @model_validator(mode="after")
    def require_row(self):
        if self.key == (None, None):
            raise ValueError("At least one row ID is required")
        return self


class Label(RowPair):
    before_page: int | None = Field(default=None, ge=1)
    after_page: int | None = Field(default=None, ge=1)
    same_course: bool = False
    kinds: list[Kind] = Field(min_length=1)
    note: str = Field(min_length=1)

    @model_validator(mode="after")
    def require_source_pages(self):
        for row_id, page in zip(self.key, (self.before_page, self.after_page), strict=True):
            if (row_id is None) != (page is None):
                raise ValueError("Every present row requires its physical PDF page")
        if self.same_course and None in self.key:
            raise ValueError("A same-course label requires rows in both editions")
        if "ADDED" in self.kinds and self.before_id is not None:
            raise ValueError("An added course cannot have an earlier row")
        if "REMOVED" in self.kinds and self.after_id is not None:
            raise ValueError("A removed course cannot have a later row")
        return self


class Observation(Model):
    seconds: float = Field(ge=0, allow_inf_nan=False)
    steps: int = Field(ge=1)
    notes: str = Field(min_length=1)


class GoldSample(Model):
    source_sha256: dict[int, str]
    request: AnalysisRequest
    labels: list[Label] = Field(min_length=1)
    relevant_pairs: list[RowPair] | None = None
    manual_observation: Observation | None = None
    service_observation: Observation | None = None


def verify_sample(sample: GoldSample, dataset: Dataset) -> None:
    years = (BEFORE_YEAR, AFTER_YEAR)
    documents = [dataset.sources[dataset.snapshots[year].source_id] for year in years]
    if sample.source_sha256 != {source.year: source.sha256 for source in documents}:
        raise ValueError("정답표의 PDF 해시가 등록된 요람 판본과 일치해야 합니다.")

    seen = set()
    for label in sample.labels:
        if label.key in seen:
            raise ValueError("같은 전후 과목 조합의 변경 유형은 한 행에 적어 주세요.")
        seen.add(label.key)
        for year, source, row_id, page in zip(
            years, documents, label.key, (label.before_page, label.after_page), strict=True
        ):
            if row_id is None:
                continue
            if not any(row.id == row_id for row in dataset.snapshots[year].courses):
                raise ValueError(f"정답표 과목 ID를 요람에서 찾을 수 없습니다. {row_id}")
            if page is None or page > source.page_count:
                raise ValueError(f"정답표의 PDF 페이지가 범위를 벗어났습니다. {row_id}")

    if sample.relevant_pairs is not None and not {pair.key for pair in sample.relevant_pairs} <= seen:
        raise ValueError("관련 과목으로 표시한 조합을 정답표에도 적어 주세요.")


def scores(predicted: set, expected: set) -> dict[str, int | float | None]:
    correct = len(predicted & expected)
    return {
        "true_positives": correct,
        "false_positives": len(predicted - expected),
        "false_negatives": len(expected - predicted),
        "precision": correct / len(predicted) if predicted else None,
        "recall": correct / len(expected) if expected else None,
    }


def baseline(before: list[CourseRow], after: list[CourseRow]) -> tuple[set[Pair], set[Fact]]:
    def grouping(rows: list[CourseRow]):
        groups = defaultdict(list)
        for row in rows:
            values = (getattr(row, field) for field in FIELDS)
            text_values = tuple(str(value) if value is not None else "" for value in values)
            groups[text_values].append(row.id)
        return groups

    old, new = grouping(before), grouping(after)
    unique_lines = {line for line in old.keys() & new.keys() if len(old[line]) == len(new[line]) == 1}
    matches = {(old[line][0], new[line][0]) for line in unique_lines}
    removals = {((row_id, None), "REMOVED") for line in old.keys() - unique_lines for row_id in old[line]}
    additions = {((None, row_id), "ADDED") for line in new.keys() - unique_lines for row_id in new[line]}
    return matches, removals | additions


def report_pair(change: Change) -> Pair:
    return change.before.id if change.before else None, change.after.id if change.after else None


def changes_summary(expected: set[Fact], predicted: set[Fact]) -> dict:
    kinds = sorted({kind for _, kind in expected | predicted})
    return {
        "overall": scores(predicted, expected),
        "by_kind": {
            kind: scores(
                {fact for fact in predicted if fact[1] == kind},
                {fact for fact in expected if fact[1] == kind},
            )
            for kind in kinds
        },
    }


def evaluate(sample: GoldSample, dataset: Dataset, report: Report, analysis_seconds: float) -> dict:
    verify_sample(sample, dataset)
    scope = {row_id for label in sample.labels for row_id in label.key if row_id is not None}
    before = dataset.snapshots[BEFORE_YEAR]
    after = dataset.snapshots[AFTER_YEAR]
    expected_matches = {label.key for label in sample.labels if label.same_course}
    expected_facts = {
        (label.key, kind)
        for label in sample.labels
        for kind in label.kinds
        if kind not in INFORMATIONAL_KINDS
    }

    text_pairs, text_facts = baseline(before.courses, after.courses)
    scoped_changes = [
        change for change in report.changes if scope.intersection((*report_pair(change), *change.candidate_ids))
    ]
    confirmed = [change for change in scoped_changes if change.match_status in {"CONFIRMED", "UNMATCHED"}]
    skill_pairs = {
        report_pair(change)
        for change in confirmed
        if change.before and change.after and "REPLACED" not in change.kinds
    }
    published_changes = [
        change for change in confirmed if set(change.kinds) - INFORMATIONAL_KINDS
    ]
    skill_facts = {
        (report_pair(change), kind)
        for change in published_changes
        for kind in change.kinds
        if kind not in INFORMATIONAL_KINDS
    }
    observed_dataset = dataset.model_copy(update={"sources": report.sources, "evidence": report.evidence})
    supported = 0
    for change in published_changes:
        required = verified_change_refs(change, before, after, observed_dataset)
        if required and required <= set(change.evidence_ids):
            supported += 1

    result = {
        "source_sha256": sample.source_sha256,
        "sample": {"labeled_items": len(sample.labels), "labeled_courses": len(scope)},
        "text_baseline": {
            "same_course_pairs": scores({pair for pair in text_pairs if scope.intersection(pair)}, expected_matches),
            "changes": changes_summary(expected_facts, {fact for fact in text_facts if scope.intersection(fact[0])}),
        },
        "return_patch": {
            "same_course_pairs": scores(skill_pairs, expected_matches),
            "false_confirmed_pairs": sorted(skill_pairs - expected_matches),
            "changes": changes_summary(expected_facts, skill_facts),
            "review_items": sum(
                change.match_status in {"ESTIMATED", "REVIEW"} or "NEEDS_REVIEW" in change.kinds
                for change in scoped_changes
            ),
            "evidence_coverage": {
                "supported_changes": supported,
                "confirmed_change_items": len(published_changes),
                "ratio": supported / len(published_changes) if published_changes else None,
            },
            "analysis_seconds": round(analysis_seconds, 3),
        },
    }
    if sample.relevant_pairs is not None:
        changes_by_id = {change.id: report_pair(change) for change in scoped_changes}
        relevant = {
            changes_by_id[impact.change_id] for impact in report.patch.impacts
            if impact.change_id in changes_by_id and changes_by_id[impact.change_id] != (None, None)
        }
        result["return_patch"]["relevant_pairs"] = scores(relevant, {pair.key for pair in sample.relevant_pairs})

    for key in ("manual_observation", "service_observation"):
        observation = getattr(sample, key)
        if observation is not None:
            result[key] = observation.model_dump()
    if sample.manual_observation and sample.service_observation:
        result["observed_step_reduction"] = sample.manual_observation.steps - sample.service_observation.steps
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--truth", type=Path, required=True, help="사람이 검수한 정답표 JSON")
    parser.add_argument("--data", type=Path, default=DATA_PATH, help="검수된 요람 JSON")
    args = parser.parse_args()

    try:
        sample = GoldSample.model_validate_json(args.truth.read_bytes())
        dataset = load_dataset(args.data)
        verify_sample(sample, dataset)
        started = perf_counter()
        report = asyncio.run(run_analysis(sample.request, args.data))
        result = evaluate(sample, dataset, report, perf_counter() - started)
    except (OSError, ValueError, AnalysisError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
