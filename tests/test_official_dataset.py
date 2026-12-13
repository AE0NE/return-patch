from collections import Counter
from pathlib import Path

from streamlit.testing.v1 import AppTest

from return_patch.dataset import load_dataset


APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


def test_reviewed_catalog_scope_and_pages():
    dataset = load_dataset()
    old, new = (dataset.snapshots[year] for year in (2023, 2025))
    assert len(old.courses) == 38
    assert len(new.courses) == 40
    assert Counter(row.track for row in old.courses) == {
        "공통과정": 24, "Language-AI 트랙": 7, "Vision-AI 트랙": 7,
    }
    assert Counter(row.track for row in new.courses) == {
        "공통과정": 26, "Intelligent SW 트랙": 5, "AIoT 트랙": 5, "Vision & Language 트랙": 4,
    }
    for snapshot, physical, printed in ((old, 4, "413"), (new, 2, "437")):
        assert snapshot.course_pages == [physical]
        assert dataset.sources[snapshot.source_id].is_excerpt
        for row in snapshot.courses:
            assert row.code is None
            title = dataset.evidence[row.evidence["name"]]
            assert (title.page, title.printed_page) == (physical, printed)


def test_streamlit_uses_the_published_dataset_and_stdio():
    dataset = load_dataset()
    planned = next(row for row in dataset.snapshots[2025].courses if row.name == "운영체제")
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not app.exception
    app.multiselect(key="planned-courses").set_value([planned.id])
    app.button[0].click().run()

    assert not app.exception
    assert not app.warning
    assert any("학수번호가 없어" in item.value for item in app.caption)
    assert any("운영체제" in item.label and "편성 학년·학기 변경" in item.label for item in app.expander)
    assert any("기초 컴퓨터비전" in item.label and "확인 필요" in item.label for item in app.expander)
    assert any("인공지능개론" in item.label and "확인 필요" in item.label for item in app.expander)
    assert any("요람 437쪽" in item.value for item in app.get("html"))

    log = app.table[-1].value
    assert log["단계"].to_list().count("get_curriculum") == 2
    assert {"Input Validation", "Document Validation", "Evidence Validation"} <= set(log["단계"])
    assert {"initialize", "curriculum-diff", "return-patch"} <= set(log["단계"])
    assert set(log["결과"]) == {"PASS"}
