# AI Quote

[인공지능 발언 아카이브](https://taehyeonglim.github.io/ai-quote/). AI 연구자와 기업가의 발언을 한국어 번역, 원문, 원본 영상, 소셜 공유 기록으로 읽을 수 있습니다.

## 실행과 배포

Node.js 24와 npm을 사용합니다. `npm ci` 후 `npm run dev`로 개발 서버를 실행합니다. `npm run build`는 자료를 검증하고 Pages 하위 경로에 맞춰 정적 페이지를 생성합니다. main에 병합하면 GitHub Actions가 배포합니다.

## 편집

후보는 [GitHub Issues](https://github.com/taehyeonglim/ai-quote/issues?q=label%3Acandidate)에서 검토합니다. 글이나 영상을 직접 확인하고 발언 원문, 번역, 맥락, 날짜의 성격, 실제 공유 링크를 `src/data/quotes.json`에 추가하세요. 영상에서 해당 문장이나 답변의 시작 시점을 확인했으면 초 단위 값과 같은 시점의 URL을 넣습니다. 병합한 변경에 해당 후보 이슈를 연결해 닫습니다. 사진별 저작자와 라이선스는 사이트 안내 페이지에 있습니다.

매일 한국 시간 오전 6시 23분에 공개 RSS와 최근 7일간 Hacker News 검색을 조회합니다. 새 검토 이슈는 실행당 최대 12건을 만들고 기존 URL은 재사용합니다. X·Threads·Reddit 링크는 공개 자료에 포함된 주소나 제보를 통해 수집합니다. 로컬 점검은 `python3 scripts/collect.py --dry-run`으로 실행합니다.
