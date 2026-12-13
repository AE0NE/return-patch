from pathlib import Path
from urllib.parse import urlsplit

from return_patch.models import AFTER_YEAR, BEFORE_YEAR, SOURCE_URLS, Dataset


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "curriculum.json"


class DatasetUnavailable(ValueError):
    pass


def load_dataset(path: Path = DATA_PATH, *, allow_fixtures: bool = False) -> Dataset:
    if not path.is_file():
        raise DatasetUnavailable("검수한 2023년·2025년 요람 자료가 준비되면 분석할 수 있습니다.")
    try:
        dataset = Dataset.model_validate_json(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise DatasetUnavailable("등록된 요람 자료를 읽을 수 없어 분석을 시작할 수 없습니다.") from exc
    if set(dataset.snapshots) != {BEFORE_YEAR, AFTER_YEAR}:
        raise DatasetUnavailable("2023년과 2025년의 지정 학과 자료가 모두 준비되면 분석할 수 있습니다.")

    for key, source in dataset.sources.items():
        host = urlsplit(source.url).hostname or ""
        official_url = urlsplit(source.url).scheme == "https" and (
            host == "gachon.ac.kr" or host.endswith(".gachon.ac.kr")
        )
        allowed = official_url if source.origin == "official" else allow_fixtures
        if key != source.id or not allowed:
            raise DatasetUnavailable("등록된 요람의 출처를 확인할 수 없어 분석을 시작할 수 없습니다.")
    for year, snapshot in dataset.snapshots.items():
        source = dataset.sources.get(snapshot.source_id)
        if not source or (source.origin == "official" and source.url != SOURCE_URLS[year]):
            raise DatasetUnavailable("등록된 자료의 링크가 지정된 공식 요람 링크와 달라 분석을 시작할 수 없습니다.")
    return dataset
