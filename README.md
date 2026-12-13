# 복학패치

가천대학교 2023년 AI&SW 인공지능전공과 2025년 인공지능학과의 전공 교육과정을 비교합니다. 입학연도와 이수·수강 예정 과목을 고르면 과목별 변경, 원문 페이지, 학과에 확인할 질문을 보여줍니다.

앱에는 두 공식 요람 발췌본에서 대조한 전공 편성표가 포함되어 있습니다. 2023년 요람 413쪽의 38행과 2025년 요람 437쪽의 40행을 비교합니다. [데이터 준비와 출처](data/README.md)

## 실행

Python 3.11 환경에서 실행합니다.

```sh
python -m pip install -r requirements.txt
python -m streamlit run streamlit_app.py
```

PDF 추출과 테스트에는 `requirements-dev.txt`를 설치합니다.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

## 분석 요청에서 일어나는 일

1. **Input Validation Hook**이 고정된 학과·연도와 과목 선택을 확인합니다.
2. **FastMCP 클라이언트**가 분석 요청마다 별도 `stdio` 프로세스를 열어 `get_curriculum`을 두 번 호출합니다.
3. **Document Validation Hook**이 원본 판본, 실제 문서 학과명, 같은 교육과정 범위, 페이지를 대조합니다.
4. **Curriculum Diff Skill**이 공식 관계, 학수번호, 과목명과 설명을 바탕으로 매칭하고, 전후 값을 비교합니다. 불확실한 후보는 MCP에서 과목과 원문 근거를 추가 조회합니다.
5. **Return Patch Skill**이 선택한 과목과 관련된 변경을 우선순위대로 정리하고 학과에 확인할 질문을 작성합니다.
6. **Evidence Validation Hook**이 MCP의 근거 응답을 검수 자료와 대조합니다. 필수 근거가 빠지면 재조회하고, 다시 확인할 수 없으면 확인 필요로 전환합니다. 결과가 바뀌면 패치노트를 다시 생성합니다.

서비스의 Python 런타임이 각 `SKILL.md`를 파싱하고 참조된 정책과 실행 코드를 사용합니다. Hook은 앱의 분석 이벤트에서 실행되는 검증 함수입니다. Streamlit 실행 로그에 MCP 연결·도구 호출과 Skill·Hook 결과가 표시됩니다.

선택적 모델 검토는 `OPENAI_API_KEY`와 Structured Outputs를 지원하는 `RETURN_PATCH_MODEL`을 배포 환경에 설정하면 활성화됩니다. 원문 설명이 확인된 미해결 후보를 우선 검토 대상으로 제안합니다. 비교 연도별 공개 과목 정보만 요청에 포함됩니다. 모델의 제안이 매칭 상태나 입학연도 적용 여부를 바꾸지는 않습니다.

## 배포

### Streamlit Community Cloud

1. 원문을 검수한 뒤 생성한 `data/curriculum.json`과 코드, `requirements.txt`를 배포할 GitHub 브랜치에 올립니다. 원본 PDF에는 공식 링크로 접근합니다.
2. Community Cloud에서 브랜치와 `streamlit_app.py`를 선택하고 Python 3.11을 지정합니다. 모델을 사용하는 경우 Secrets에서 설정합니다.
3. 공개 URL을 로그아웃 상태로 열어 아래 시연 절차를 실행합니다. 실행 로그에서 `initialize`와 `get_curriculum` 두 건을 확인해야 배포 환경의 MCP 연결을 검증할 수 있습니다.

자식 프로세스 실행이 제한되는 호스트에서는 Docker를 지원하는 호스트를 사용합니다. 컨테이너의 Streamlit은 같은 MCP 자식 프로세스 구조로 실행됩니다.

```sh
docker build -t return-patch .
docker run --rm -p 8501:8501 return-patch
```

## 시연과 평가

- 두 공식 요람에 공통으로 보이는 과목과 실제 변경 사례를 먼저 원문에서 확인합니다.
- 입학연도와 수강 예정 과목을 고르고 **복학 패치 분석**을 누릅니다.
- 요약 및 Diff에서 전후 값과 근거 페이지를, 내 패치노트에서 확인 질문을, 실행 로그에서 실제 도구·Skill·Hook 순서를 확인합니다.
- 잘못된 문서 차단과 근거 재조회는 `tests/test_workflow.py`의 기술 검증 자료로 재현합니다.
- [평가 절차와 파일럿 결과](docs/evaluation.md)에서 표본으로 확인한 성능과 추가 측정 항목을 볼 수 있습니다.
