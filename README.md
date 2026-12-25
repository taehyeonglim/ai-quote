# AI Quote

[AI Quote](https://taehyeonglim.github.io/ai-quote/)는 AI 연구자와 기업가의 발언을 한국어 번역, 영어 원문, 당시 상황, 원자료와 실제 공유 게시물로 소개합니다. 데이터와 편집 이력은 이 저장소에서 관리합니다.

[첫 운영 보고서](docs/first-editorial-run.md)에서 기존 발언 18건과 신규 후보 6건의 판정, 보류 사유, 배포 기록을 확인할 수 있습니다.

[X·Threads 첫 탐색 기록](docs/first-social-discovery.md)에 실제 공유 계정과 개별 게시물, 조사 대기 상태를 정리했습니다.

홈은 상단 대표 발언과 겹치지 않게 서로 다른 인물의 최신 발언을 우선해 최대 6건을 추천합니다. [발언 아카이브](https://taehyeonglim.github.io/ai-quote/archive/)에서 전체 발언을 검색하고 인물·주제로 좁힐 수 있습니다. 한 페이지에 목록은 12건, 카드는 6건을 보여줍니다. 홈과 아카이브는 각각 마지막으로 선택한 보기 방식을 기억합니다.

홈과 아카이브에서 **이미지 복사**를 누르면 사진, 한국어 번역, 영어 원문과 출처가 담긴 1080 × 1350 PNG를 가져갈 수 있습니다. 복사를 지원하지 않는 브라우저에서는 같은 이미지를 다운로드할 수 있습니다. 출처 검증과 번역 감수를 마친 발언만 공유용 카드로 제공합니다.

아카이브는 최신순으로 열립니다. 하트순에서는 동률이면 최근 발언이 먼저 나오고, 하트 집계 대상이 아닌 발언은 뒤에 표시됩니다. 한 브라우저에서 카드마다 하트를 한 번 주거나 취소할 수 있습니다. 푸터의 오늘 방문은 한국 시간 하루 동안의 고유 브라우저 수이고, 누적 방문은 일별 방문 수의 합입니다. 집계는 2026년 12월 4일부터 시작했습니다.

[관점 지도](https://taehyeonglim.github.io/ai-quote/analysis/)에서 인물을 선택하면 관심 대상(기술·모델 ↔ 사람·사회)과 강조점(위험·한계 ↔ 가능성·활용)을 비교할 수 있습니다. 각 축에서 판단 근거가 있는 발언을 출처별로 평균한 다음 출처마다 같은 비중으로 합산합니다. 두 축 모두 근거가 있어야 표시하며, 한 축이라도 독립 출처가 세 개 미만이면 점선으로 표시합니다. 발언별 분석 탭에서는 기존에 발언 묶음에서 도출한 축과 비교 사례를 확인할 수 있습니다.

인물 지도의 초기 분류는 `src/data/perspective-seed.json`에 발언 버전별로 저장합니다. 이후 자동 분석은 별도의 분류와 감수를 거쳐 승인된 결과를 발언 분석 기록의 `perspective`에 담습니다. 같은 발언에 두 결과가 있으면 자동 감수 결과를 우선하며 수정·철회·검증 보류된 발언의 예전 분류는 집계에서 제외합니다.

## 방문·하트 집계 운영

정적 페이지는 GitHub Pages에서 제공하고 공유 집계는 전용 Cloudflare Worker와 D1이 처리합니다. 공개 API 주소는 `src/data/engagement-config.json`에 있습니다. 로컬 테스트에서는 `PUBLIC_ENGAGEMENT_API`로 주소를 지정할 수 있습니다. 브라우저 식별자는 방문일별·카드별로 서버에서 HMAC 처리하며, 비밀키는 Worker의 `VISITOR_HMAC_KEY`에 보관합니다. 키를 변경하면 기존 브라우저의 하트를 인식할 수 없으므로 일반 배포에서는 기존 바인딩을 유지합니다.

집계 서버를 변경한 뒤에는 `worker/`에서 `npm ci`, `npm test`, `npx wrangler d1 migrations apply ai-quote-engagement --remote`, `npm run deploy` 순으로 테스트와 배포를 진행합니다.

## 편집 과정

[작동방식](https://taehyeonglim.github.io/ai-quote/how-it-works/)에서 실제 X 재공유 게시물 → 원문 검증 → 카드 공개 → 관점 분석 경로를 따라가며 각 단계의 근거를 확인할 수 있습니다. 인물 명단에 새로 등록한 사람은 첫 발언이 편집 검토를 통과해 공개될 때 인물 목록에 나타납니다.

1. 로그인된 Mac의 Codex가 매일 X와 Threads에서 발언을 공유한 개별 게시물을 찾습니다. Threads의 `@choi.openai`와 X의 `@tsarnick`부터 시작하고, 인물 명단의 한영 이름·별칭과 주제를 조합해 다른 계정과 외부 글에 실린 게시물 링크도 탐색합니다. 별도로 GitHub Actions가 매일 오전 6시 23분(한국 시간)에 Lex Fridman·BBC·Guardian 피드와 Hacker News 검색에서 [후보 이슈](https://github.com/taehyeonglim/ai-quote/issues?q=label%3Acandidate)를 모읍니다. [제보 양식](https://github.com/taehyeonglim/ai-quote/issues/new?template=quote.yml)으로 개별 게시물을 추가할 수 있습니다.
2. Mac의 조사 에이전트가 실제 화자와 인용할 영어 문구, 당시의 날짜와 공유 날짜, 원자료 위치를 찾습니다. 독립 검증 에이전트는 출처를 다시 열어 화자·문구·날짜·공유 경로·영상 시점을 각각 판정합니다. 당사자 게시물은 원문과 공유 기록 두 역할을 할 수 있습니다.
3. 한국어 편집 에이전트가 번역과 맥락을 작성합니다. 최종 감수 에이전트가 원문과 대조해 조건, 부정, 수치와 상대 날짜를 확인합니다. 감수에서 수정을 요청하면 한 번 고쳐 다시 검토합니다.
4. 통과한 발언의 변경안은 [편집 PR](https://github.com/taehyeonglim/ai-quote/pulls?q=is%3Apr+%22%EB%B0%9C%EC%96%B8+%EA%B2%80%EC%A6%9D+%EA%B2%B0%EA%B3%BC%22)에 올라갑니다. PR 검사는 변경 파일 범위, 자료 구조, 발언과 증거 기록의 해시, 실제 렌더링을 검사합니다. 로컬 게시 프로세스는 검사된 커밋을 병합하고 Pages의 배포 커밋과 상세 페이지 내용을 확인합니다.

원문에 접근할 수 없는 신규 후보는 보류합니다. 기존 발언은 출처 재확인 상태로 표시할 수 있습니다. 적극적인 반증으로 오인용이 확인되면 기존 주소에 정정 안내를 게시합니다. 접근 실패만으로 발언을 철회하지 않습니다.

## Mac 운영

Python 3.12 이상, Node.js 24 이상, Git, GitHub CLI와 Codex CLI를 사용합니다. 편집 세션은 로그인한 로컬 Codex로 실행합니다. GitHub 인증은 오케스트레이터가 PR 작성·병합과 배포 확인에 사용합니다.

| 명령 | 용도 |
|---|---|
| `python3 -m harness.cli doctor` | 무인 실행에 필요한 프로그램, 인증, 저장소 접근 점검 |
| `python3 -m harness.cli discover --dry-run` | X·Threads 검색 결과와 후보 이슈 등록 내용 미리보기 |
| `python3 -m harness.cli discover` | 오늘의 소셜 후보 검색 및 이슈 등록 |
| `python3 -m harness.cli status --discovery --json` | 최근 소셜 탐색의 후보·제외 사유·접근 실패 및 조사 상태 확인 |
| `python3 -m harness.cli run --dry-run` | 후보 처리 결과 미리보기 |
| `python3 -m harness.cli run --issue 6` | 지정한 이슈 처리 |
| `python3 -m harness.cli audit --all` | 기존 발언 전체 점검 |
| `python3 -m harness.cli analyze --local` | 현재 체크아웃에서 검증된 발언을 분석하고 감수를 통과한 기록 생성 |
| `python3 -m harness.cli analyze` | 최신 공개본을 기준으로 분석을 갱신하고 독립 PR을 통해 게시 |
| `python3 -m harness.cli status --analysis` | 분석별 처리 상태와 마지막 배포 확인 기록 조회 |
| `python3 -m harness.cli status --json` | 작업별 판정과 게시 기록 확인 |
| `python3 -m harness.cli retry KEY` | 상태 목록의 작업 키로 재시도 |
| `python3 -m harness.cli install` | 로그인·시간별 실행 설치 |
| `python3 -m harness.cli install --analysis-only` | 배포된 판본 분석기로 시간별 분석 작업 갱신 |
| `python3 -m harness.cli uninstall` | 시간별 실행 해제 |

대기열과 작업 기록은 `~/Library/Application Support/ai-quote-harness`에 보관합니다. 한국 날짜 기준 하루에 신규 후보를 최대 50건 조사합니다. X·Threads 후보 34건과 기타 후보 16건을 우선 배정하고, 한쪽의 후보가 부족하면 다른 쪽에서 남은 자리를 채웁니다. 이미 시작한 후보의 재시도는 새 자리를 사용하지 않습니다. 서로 다른 게시물 두 건이 발언 공개까지 이어진 공유 계정은 다음 검색에 포함됩니다. Mac을 켜고 로그인하면 대기 중인 작업을 이어갑니다. 이미 끝난 전수 점검을 새 근거로 다시 실행하려면 `audit --all --refresh`, 한 건만 새로 조사하려면 `retry KEY --fresh`를 사용하세요. 하네스 프로그램을 업데이트한 뒤에는 `install`을 다시 실행해 예약 작업의 독립 체크아웃을 갱신합니다. 이슈나 PR이 대기 중일 때는 해당 이슈의 보류 사유와 `status`의 최근 오류를 함께 확인하세요.

분석 예약 작업은 로그인한 Mac에서 매시간 공개된 발언을 확인합니다. 새 발언은 현행 판본에 배치하고, 판본의 기준 목록에 비해 신규·수정 발언이 12건 쌓이면 전체를 다시 읽습니다. 두 분석자가 독립적으로 발언의 핵심을 기술한 뒤 공통점과 차이에서 축을 제안하고, 별도 검토자가 대표 사례와 반례로 축을 검토합니다. 발언별 배치도 원문 대조와 독립 감수를 거칩니다. 새 판본의 기준과 배치를 함께 공개하며, 철회되거나 수정된 원문에 매인 기존 배치는 공개 화면에서 빠집니다.

현행 판본의 축, 도출 근거, 기준 발언 목록은 `editorial/editions/current.json`에 있습니다. `editorial/placements/<발언 ID>.json`에서 해당 발언의 축별 판단과 인용 근거, 비교 발언 및 감수 기록을 확인할 수 있습니다. 이전 판본은 Git 이력에 보존됩니다.

## 사이트와 테스트

`npm ci` 후 `npm run dev`로 개발 서버를 시작합니다. `npm run build`는 데이터를 검사하고 GitHub Pages의 `/ai-quote/` 경로에 맞춰 사이트를 생성합니다.

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
npm run build
node --test tests/*.test.mjs
```

Pages 빌드도 전체 발언의 증거 해시를 검사합니다. 첫 전수 점검에서 보류된 기존 발언 두 건은 각각의 검토 이슈와 당시 내용의 해시를 기록했습니다. 해당 번역이나 근거를 변경하려면 새 증거가 필요합니다.

공개 데이터는 `src/data/quotes.json`, 발언별 검증 기록은 `editorial/evidence/`에 있습니다. 검증 기록에서 출처 URL, 조회 시각, 위치와 판정 근거를 확인할 수 있습니다. 사진 저작자와 라이선스는 [사이트 안내](https://taehyeonglim.github.io/ai-quote/about/)에 표시합니다.

## 라이선스

코드는 [MIT License](LICENSE)로 공개합니다. 발언 원문과 번역, 사진, 글꼴은 포함되지 않으며 각 저작자와 배포처의 조건을 따릅니다.
