from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


DEPARTMENT_ID = "gachon-ai"
BEFORE_YEAR = 2023
AFTER_YEAR = 2025
BEFORE_LABEL = "AI&SW(인공지능전공)"
AFTER_LABEL = "인공지능학과"
SOURCE_URLS = {
    BEFORE_YEAR: "https://ibook.gachon.ac.kr/Viewer/H06P2XTH7OBI",
    AFTER_YEAR: "https://ibook.gachon.ac.kr/Viewer/QBAKA66UUZ37",
}
Kind = Literal[
    "ADDED", "REMOVED", "RENAMED", "CODE_CHANGED", "CREDIT_CHANGED",
    "CATEGORY_CHANGED", "SEMESTER_CHANGED", "REPLACED", "UNCHANGED", "NEEDS_REVIEW",
]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SourceDocument(Model):
    id: str
    title: str = Field(min_length=1)
    url: str
    year: int
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    page_count: int = Field(gt=0)
    origin: Literal["official", "fixture"] = "official"
    is_excerpt: bool = False


class Evidence(Model):
    id: str
    source_id: str
    page: int = Field(gt=0)
    printed_page: str | None = None
    excerpt: str = Field(min_length=1)
    kind: Literal["field", "coverage", "relation", "applicability"]
    row_id: str | None = None
    field: str | None = None
    value: str | None = None


class CourseRow(Model):
    id: str
    code: str | None
    name: str = Field(min_length=1)
    description: str | None = None
    credits: Decimal | None = Field(default=None, ge=0)
    category: str | None = None
    grade: int | None = Field(default=None, ge=1, le=6)
    semester: int | None = Field(default=None, ge=1, le=2)
    track: str | None = None
    evidence: dict[str, str]


class OfficialRelation(Model):
    kind: Literal["same", "replacement"]
    before_code: str
    after_code: str
    start_year: int | None = None
    start_semester: int | None = Field(default=None, ge=1, le=2)
    end_year: int | None = None
    end_semester: int | None = Field(default=None, ge=1, le=2)
    entry_years: list[int] | None = None
    evidence_id: str


class ApplicabilityRule(Model):
    entry_years: list[int]
    course_code: str | None = None
    note: str
    evidence_id: str


class Snapshot(Model):
    year: int
    department_id: str
    department_name: str
    scope: str = Field(min_length=1)
    source_id: str
    course_pages: list[int]
    coverage_evidence_ids: list[str]
    coverage_verified: bool
    courses: list[CourseRow]
    relations: list[OfficialRelation] = Field(default_factory=list)
    applicability: list[ApplicabilityRule] = Field(default_factory=list)


class Dataset(Model):
    sources: dict[str, SourceDocument]
    snapshots: dict[int, Snapshot]
    evidence: dict[str, Evidence]


class AnalysisRequest(Model):
    department_id: str = DEPARTMENT_ID
    entry_year: int
    before_year: int = BEFORE_YEAR
    after_year: int = AFTER_YEAR
    completed_ids: list[str] = Field(default_factory=list)
    planned_ids: list[str] = Field(default_factory=list)


class Options(Model):
    before_courses: list[CourseRow]
    after_courses: list[CourseRow]


class Change(Model):
    id: str
    before: CourseRow | None = None
    after: CourseRow | None = None
    kinds: list[Kind]
    match_status: Literal["CONFIRMED", "ESTIMATED", "UNMATCHED", "REVIEW"]
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)
    candidate_ids: list[str] = Field(default_factory=list)


class Impact(Model):
    change_id: str
    level: Literal["HIGH", "MEDIUM", "LOW"]
    reason: str
    question: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class Patch(Model):
    impacts: list[Impact]
    checklist: list[str]


class TraceEvent(Model):
    component: Literal["MCP", "SKILL", "HOOK"]
    action: str
    status: Literal["PASS", "FAIL", "REVIEW"]
    duration_ms: float
    detail: str = ""


class Report(Model):
    changes: list[Change]
    patch: Patch
    sources: dict[str, SourceDocument]
    evidence: dict[str, Evidence]
    events: list[TraceEvent]
