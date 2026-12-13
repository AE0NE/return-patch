# 요람 데이터 준비

비교 범위는 가천대학교 **2023 AI·소프트웨어학부 인공지능전공 → 2025 인공지능학과**입니다. 2025 PDF에서 기존 인공지능전공과 인공지능학과가 개별 항목으로 표시되면 인공지능학과를 선택합니다. 두 요람에서 같은 비교 범위로 볼 수 있는 전공, 트랙, 편성 학년을 확인합니다. [2023 공식 요람](https://ibook.gachon.ac.kr/Viewer/H06P2XTH7OBI) · [2025 공식 요람](https://ibook.gachon.ac.kr/Viewer/QBAKA66UUZ37)

## 1. 원본과 비교 페이지 확보

1. 공식 뷰어에서 원본 PDF를 내려받아 `data/originals/2023.pdf`와 `data/originals/2025.pdf`에 둡니다.
2. 표지, 학과 제목과 전체 과목 표 페이지를 확인합니다. `find`는 텍스트를 검색하여 PDF 파일의 물리 페이지 번호를 반환합니다. 이 번호는 첫 페이지를 1로 셉니다.
3. `extract`에서 각 PDF의 확인된 물리 페이지를 지정합니다. 결과 JSON의 텍스트와 표 후보를 페이지 이미지와 대조합니다. 스캔 페이지와 추출 과정에서 열이 섞인 표도 같은 방식으로 사람이 읽어 옮길 수 있습니다.

```bash
python -m scripts.prepare_curriculum find data/originals/2023.pdf '인공지능전공'
python -m scripts.prepare_curriculum find data/originals/2025.pdf '인공지능학과'
```

아래에서 `<확인한_물리_페이지>`를 `1,98-101`과 같은 페이지 범위로 바꿉니다.

```bash
python -m scripts.prepare_curriculum extract data/originals/2023.pdf \
  --pages "<확인한_물리_페이지>" --render-dir data/originals/preview \
  > data/originals/extracted-2023.json
python -m scripts.prepare_curriculum extract data/originals/2025.pdf \
  --pages "<확인한_물리_페이지>" --render-dir data/originals/preview \
  > data/originals/extracted-2025.json
```

## 2. 원문 대조 결과 작성

`data/originals/review.json`에 `reviewed`, `scope`, `versions`를 작성합니다. 두 버전의 학과와 표 범위를 확인한 뒤에만 `reviewed`를 `true`로 지정합니다. `scope`에는 비교하는 트랙과 편성 학년 범위를 텍스트로 적습니다. `versions`는 아래 모양의 객체 두 개로 구성합니다. 아래 값은 작성 형식 예시입니다. 문서명, 학과명, 페이지와 과목은 원본에서 읽은 값으로 바꿉니다.

```json
{
  "year": 2023,
  "pdf": "2023.pdf",
  "sha256": "<extract 결과의 sha256>",
  "title": "<표지의 문서명>",
  "department_name": "<원문 학과명>",
  "edition": {"page": 1, "excerpt": "<문서명이 포함된 표지 문구>"},
  "department": {"page": 2, "excerpt": "<학과 제목 원문>"},
  "coverage_verified": false,
  "coverage": [{"page": 2, "printed_page": "<인쇄 쪽수>", "excerpt": "<표 제목이나 해당 페이지 첫 과목 행>"}],
  "courses": [
    {
      "values": {"code": "<선행 0을 포함한 학수번호>", "name": "<과목명>", "description": null},
      "evidence": {
        "code": {"page": 2, "excerpt": "<학수번호와 과목명이 포함된 원문>"},
        "name": {"page": 2, "excerpt": "<학수번호와 과목명이 포함된 원문>"}
      }
    }
  ]
}
```

- `coverage`에는 비교에 사용한 표의 물리 페이지마다 한 항목을 둡니다. 빠진 표와 행이 없음을 확인한 버전에만 `coverage_verified: true`를 지정합니다. 범위가 일부인 경우 상대 버전 과목의 목록 추가·제외 판정에 검토 상태를 적용합니다.
- 과목 값에 `code`, `name`, `description`, `credits`, `category`, `grade`, `semester`를 쓸 수 있습니다. 이름을 제외한 확인되지 않은 값은 생략하거나 `null`로 둡니다. 값을 확인한 각 필드에는 원문 발췌와 페이지를 연결합니다. 과목 설명은 학과의 별도 설명 페이지도 사용할 수 있습니다.
- 기본은 PDF 텍스트에서 발췌를 검증합니다. 이미지에서 읽은 발췌라면 검수자가 눈으로 대조한 후 `"mode": "visual"`과 `"bbox": [x0, y0, x1, y1]`를 지정합니다. 좌표는 페이지 좌상단을 기준으로 한 PDF 포인트입니다. 텍스트가 있는 표에서 행 주변으로 검증 범위를 좁힐 때도 `bbox`를 지정할 수 있습니다.
- `printed_page`는 페이지 아래쪽 등 원본에 실제로 인쇄된 쪽수입니다. 인쇄 쪽수를 확인할 수 없으면 생략합니다.
- 요람에서 적용 범위까지 확인한 동일·대체 과목이 있으면 해당 버전의 `relations`에 `{"values": {"kind": "same", "before_code": "<이전 코드>", "after_code": "<이후 코드>"}, "evidence": {"page": 2, "excerpt": "<두 코드가 포함된 원문>"}}` 형태로 넣습니다. 공식 적용 조건이 기록되어 있으면 `values`에 `entry_years`, `start_year`, `start_semester`, `end_year`, `end_semester`를 추가합니다.
- 입학연도에 적용되는 과목 규정은 해당 버전의 `applicability`에 `{"values": {"entry_years": [2023], "course_code": "<학수번호>", "note": "<확인한 적용 규정>"}, "evidence": {"page": 2, "excerpt": "<규정 원문>"}}` 형태로 넣습니다. 연도와 과목에 관한 근거를 확인한 경우에 작성합니다.

## 3. 배포 데이터 생성

```bash
python -m scripts.prepare_curriculum build --review data/originals/review.json
```

빌드가 두 원본의 SHA-256, 페이지 범위, 학과명과 각 발췌를 확인한 후 `data/curriculum.json`을 생성합니다. 원본 PDF, 렌더링 이미지, 작업 중인 검수 파일은 Git에서 제외되는 `data/originals/`에 보관합니다. 실제 요람을 검수할 때까지 예시나 테스트 데이터는 앱의 `data/curriculum.json`에 두지 않습니다.

## 현재 배포 데이터

`data/curriculum.json`은 사용자가 제공한 두 발췌본에서 만들었습니다. 두 PDF는 이미지로 구성되어 있어 과목 행과 짧은 설명을 화면으로 대조해 전사했습니다. 근거에 제공본 페이지와 인쇄 쪽수를 함께 기록했습니다. SHA-256은 해당 발췌 파일 기준입니다.

| 판본 | 제공본 페이지 | 요람 인쇄 쪽수 | 전공 과목 편성 |
| --- | ---: | ---: | ---: |
| 2023 AI·소프트웨어학부 인공지능전공 | 4 | 413 | 공통 24행 + 트랙 14행 |
| 2025 인공지능학과 | 2 | 437 | 공통 26행 + 트랙 14행 |

공통과정·트랙과정의 전공필수와 전공선택을 포함했습니다. 두 표 모두 학수번호 열이 없어 값은 비어 있습니다. 확인할 수 있는 관련 설명 발췌를 연결했습니다. 타 학과 과목을 수강할 수 있도록 지정한 코드셰어링 표는 보조 자료로 확인했으며, 소속 학과의 동일·대체과목이나 입학연도 적용 근거로 사용하지 않았습니다.
