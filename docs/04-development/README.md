______________________________________________________________________

## type: Developer Guide audience: Developer topics: [development, setup, environment, contributing] llm_priority: high last_updated: 2025-01-04

# 👨‍💻 개발자 가이드

SBKube 프로젝트 개발을 위한 환경 설정 및 개발 워크플로우 가이드입니다.

## CI 표준 진입점

[제품 CI 선언](../../dva.yml)에서 실행 단계와 의존성을 관리한다. 저장소 루트에서 다음 명령으로 현재 진입점과 커밋 전 검사 계획을 조회할 수 있다. 두 명령은 검사를 실행하지 않는다.

```sh
dva ci --list
dva ci quick --plan
```

`component-delivery`는 선언과 전달 기록을 오프라인에서 확인하는 선택 프로필이다. `e2e`는 GitHub 테스트 워크플로의 E2E 범위를 실행하며 클러스터 관련 선행 조건은 해당 테스트 설정을
따른다.

[DVA 공통 절차](https://github.com/ScriptonBasestar/dva/blob/develop/docs/ci-workflow.md)에 따라 PR에 보낼 변경을 스테이징하고 `quick`을 한 번
실행한다. 공백 오류와 변경한 Python 파일의 문법을 Git 인덱스에서 확인한다. 자원 대기와 실행 한도는 각각 15초다. 시간 초과는 실패다. `commit`은 같은 검사의 호환 이름이다. 푸시할 때는 확인한
입력과 일치하는지 확인하고 로컬 검사를 추가로 실행하지 않는다. 기존 작업 PR을 재사용하거나 없으면 `develop` 대상으로 한 건만 연다.

[GitHub Actions](../../.github/workflows/test.yml)는 PR의 결합 커밋과 병합 대기열 후보를 각각 검사한다. Linux에서 전체 테스트와 커버리지를, macOS에서 단위
테스트와 E2E를 실행한다. 이력과 터널 CLI 회귀 검사는 단위 테스트에 포함된다. 정적 검사와 예제 작업까지 성공해야 `ci-ok`가 통과한다. 예제 내용 경고는 기존처럼 참고용이다.

`develop`은 PR을 통해서만 변경한다. 최신 기준 브랜치를 반영하고 GitHub Actions의 `ci-ok`가 성공해야 병합할 수 있다. `archmagece`(GitHub 사용자 ID 1732826)가
쓰기 권한을 유지하고 같은 저장소에서 올린 일반 PR만 열기·다시 열기·새 커밋·초안 해제 시 [자동 병합](../../.github/workflows/auto-merge-develop.yml)을 등록한다. 병합
커밋으로 원래 커밋을 보존한다. 포크와 다른 작성자의 PR은 `ci-ok` 통과 후 관리자가 최신 변경을 직접 검토하고 수동 병합한다. 새 커밋은 다시 검토한다. Dependabot은 기존 업데이트 정책을 따른다.

통합 후에는 `develop`에 반영된 SHA의 GitHub Actions `Tests`와 `ci-ok` 결과를 확인한다. 실행 누락과 대기는 미검증으로 남긴다. 로컬 통합 큐 자동 접수와 용량 기반 라우팅은
사용하지 않는다. CE 직접 전달은 로컬 integrate 미검증 경고를 낼 수 있다. 명시적으로 요청한 로컬 검사는 `queue_policy: all`로 보존한다.

테스트가 포함된 `integrate`, `full`, `e2e`, `access-tunnel` 실행은 프로젝트의 Python 3.14와 테스트 의존성이 필요하다. `integrate`의 단위 테스트, `full`의
커버리지 단계와 `access-tunnel`은 `uv run --frozen --group test`로 잠금 파일의 의존성을 직접 동기화하므로 새 체크아웃에서도 실행할 수 있다. `e2e`의 테스트 단계는
`uv run --offline --no-sync`를 사용하므로 저장소 루트에서 `uv sync --locked --group test`로 가상환경을 먼저 준비한다.

### 코드 변경 점검

테스트 환경을 활성화한 뒤 [빠른 단위 검사](../../.make/test.mk)의 `test-quick`과 [문법·구조·타입 검사](../../.make/lint.mk)의 `check`를 실행한다. 변경 범위에
맞는 테스트는 [테스트 가이드](testing.md)를 따른다. 통합 검사는 필요한 인프라를, E2E는 전용 Kubernetes 클러스터를 먼저 준비한다.

## CLI 전달 계약 확인

[`engineering.json`](../../engineering.json)은 Python CLI `sbkube`를 선언한다. `make check-structure`는 패키지 진입점과 모델의 직접 import를
정적으로 검사한다. 설치용 wheel의 해시와 설치 후 실행 경로를 구분한다. 이 검사는 클러스터에 접근하지 않는다.

이력 목록의 에이전트 출력 범위와 검증은 [이력 에이전트 인터페이스](agent-interface.md)를 따른다.

`make check-component-delivery` 또는 `dva ci component-delivery`로 명시적으로 검사한다. Git과 uv가 필요하며 아래 입력을 사용한다. 기본 빌드와 일반 CI에는 추가
입력이 필요 없다.

- `ENGINEERING_DEFINER`는 선언에 고정한 `engineering-definer`의 깨끗한 절대 경로다.
- `DEPLOYMENT_DEFINER`는 Make 대상에 고정한 `deployment-definer`의 깨끗한 절대 경로다. 두 경로는 신뢰하는 checkout을 사용하고 배포 계약의 잠금 환경을 미리 준비한다.
- `DELIVERY_RECORD`는 `deployment-definer:docs/component-delivery.md`에 따른 JSON 파일이다. 제품과 소스 저장소는 `sb-kube-app-manager`,
  컴포넌트는 `sbkube`, 소스 커밋은 현재 HEAD로 맞춘다. 공개 유통은 `distribution`, 설치 대상까지 관측한 경우는 `managed`로 기록한다.

배포 계약의 `check-application`이 구조 선언을 읽어 CLI 전달 기록 검사를 선택한다. 산출물 생성, 게시, 설치, 서명 확인은 별도 절차다. 장비별 기록과 로컬 경로는 커밋하지 않는다.

______________________________________________________________________

## 🚀 개발 환경 설정

### 사전 요구사항

- Python 3.14 이상
- `uv` 패키지 매니저
- Git

### 환경 구성

```bash
# 1. 저장소 클론
git clone https://github.com/ScriptonBasestar/sb-kube-app-manager.git
cd sb-kube-app-manager

# 2. 가상환경 생성 및 활성화
uv venv
source .venv/bin/activate

# 3. 개발 의존성 설치
uv sync --frozen
uv pip install -e .
```

`uv.lock`이 존재하므로 기본 설치는 `uv sync --frozen`을 사용합니다. 의존성을 변경했다면 `uv lock`으로 갱신한 뒤 다시 `uv sync`를 실행하세요.

### 기본 개발 워크플로우

```bash
# SBKube CLI 기본 명령어 순서
sbkube prepare --base-dir . --app-dir config
sbkube build --base-dir . --app-dir config  
sbkube template --base-dir . --app-dir config --output-dir rendered/
sbkube deploy --base-dir . --app-dir config --namespace <namespace>
```

______________________________________________________________________

## 📦 빌드 및 배포

### 패키지 빌드

```bash
# 배포용 패키지 빌드
uv build
```

### PyPI 배포

```bash
# 1. 기존 빌드 파일 정리
rm -rf dist

# 2. 새 패키지 빌드
uv build

# 3. PyPI 업로드 (twine 사용)
uv run -m twine upload dist/*
```

### 로컬 개발 설치

```bash
# 개발 버전 설치
uv build
uv pip install -e .

# 강제 재설치 (변경사항 즉시 반영)
uv pip install --force-reinstall --no-deps --upgrade .
```

### 시스템 레벨 설치

```bash
# 시스템 Python에 설치
uv build
pip install -e .
```

______________________________________________________________________

## 🧪 테스트

테스트 실행에 대한 자세한 내용은 [testing.md](testing.md)를 참조하세요.

______________________________________________________________________

## 📚 개발 가이드 문서

### 필수 참조 문서

- **[Quick Commands](quick-commands.md)** - 자주 사용하는 개발 명령어
- **[Coding Standards](coding-standards.md)** - 코드 스타일 및 규약
- **[Architecture](../10-modules/sbkube/ARCHITECTURE.md)** - 상세 아키텍처 설계
- **[Testing Guide](testing.md)** - 테스트 작성 및 실행 가이드

### 문제 해결

- **[Common Dev Issues](../07-troubleshooting/common-dev-issues.md)** - 자주 발생하는 개발 문제 해결법
- **[Troubleshooting](../07-troubleshooting/README.md)** - 종합 트러블슈팅 가이드

______________________________________________________________________

## 🏗️ 프로젝트 구조

### 핵심 디렉토리

- **sbkube/** - 메인 Python 패키지
  - **cli.py** - CLI 엔트리포인트
  - **commands/** - 개별 명령어 구현
  - **models/** - Pydantic 데이터 모델
  - **utils/** - 공통 유틸리티
- **tests/** - 테스트 코드
- **examples/** - 사용 예제
- **docs/** - 프로젝트 문서

### 아키텍처 특징

- **다단계 워크플로우**: prepare → build → template → deploy
- **설정 기반**: YAML/TOML 설정 파일 사용
- **다양한 소스 지원**: Helm repos, OCI charts, Git repos, 로컬 파일

______________________________________________________________________

## 🔧 개발 도구

### 패키지 관리

- `uv` 사용 (pip 대신)
- 의존성 추가: `uv add <library>`
- 스크립트 실행: `uv run script.py`

### 코드 스타일

- 기존 코드 패턴 준수
- Pydantic 모델 활용한 설정 검증
- 일관된 로깅 사용
- 적절한 에러 처리

### 코드 품질 도구

프로젝트에서 사용하는 코드 품질 도구들:

```bash
# 개발 의존성 설치
make install-dev

# 코드 포맷팅
make format

# 린팅 및 타입 검사
make lint
```

#### 보안 검사 (Bandit)

bandit 보안 검사에서 다음 룰들이 skip됩니다:

- **B101**: assert 사용 - 테스트 코드에서 필수
- **B404**: subprocess 모듈 import - CLI 도구 특성상 필수
- **B603**: subprocess 호출 - kubectl, helm 등 외부 도구 실행 필수
- **B607**: partial 함수 시작 (부분 경로) - 상대 경로 사용 필요
- **B602**: shell=True 사용 - 동적 명령 실행을 위해 필요

이러한 보안 룰들은 CLI 도구의 특성상 필수적이며, 실제 보안 위험보다는 도구의 기능적 요구사항입니다.

#### Pre-commit 훅

```bash
# pre-commit 설치
uv run pre-commit install

# 모든 파일에 대해 실행
uv run pre-commit run --all-files
```

pre-commit 훅은 다음 도구들을 자동으로 실행합니다:

- ruff (린팅 및 포맷팅)
- isort (import 정렬)
- mypy (타입 검사)
- mdformat (마크다운 포맷팅)
- bandit (보안 검사)
- 기본 파일 검사 (trailing-whitespace, end-of-file-fixer 등)

______________________________________________________________________

## 🐳 Kubernetes 테스트

### Kind를 사용한 로컬 테스트

```bash
# 테스트 클러스터 생성
kind create cluster --name sbkube-test
kubectl config use-context kind-sbkube-test

# SBKube 명령어 테스트
uv run -m sbkube.cli deploy --base-dir examples/k3scode --app-dir memory --namespace data-memory
```

______________________________________________________________________

## 📝 기여 방법

1. **포크 및 브랜치 생성**

   ```bash
   git checkout -b feature/새로운-기능
   ```

1. **변경사항 구현**

   - 기존 코드 스타일 준수
   - 테스트 코드 작성
   - 문서 업데이트

1. **테스트 실행**

   ```bash
   pytest tests/
   ```

1. **풀 리퀘스트 생성**

   - 변경사항 명확히 설명
   - 테스트 결과 포함

______________________________________________________________________

## 🚨 중요 참고사항

- 한국 k3s 환경에 특화된 도구
- ScriptonBasestar DevOps 인프라의 일부
- MIT 라이선스 오픈소스 프로젝트
- 한국어 문서 및 코멘트 권장

______________________________________________________________________

*📋 원본 통합: Developer.md + Deploy.md → 한국어 통합 버전*
