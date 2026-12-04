const repo = "https://github.com/taehyeonglim/ai-quote";
export interface WorkflowStep {
  id: string;
  name: string;
  owner: string;
  text: string;
  produces: string;
  links: [string, string][];
}

export const workflow: WorkflowStep[] = [
  {
    id: "social",
    name: "소셜 탐색",
    owner: "Mac · 탐색 에이전트",
    text: "X와 Threads에서 등록된 인물의 발언을 공유한 개별 게시물을 찾습니다. 인물의 한영 이름과 주제를 검색하고, 이전에 출처 검증까지 이어진 계정도 다시 살핍니다.",
    produces: "공유 게시물 주소, 화자 후보, 원자료 단서",
    links: [
      ["소셜 탐색 기록", repo + "/blob/main/docs/first-social-discovery.md"],
    ],
  },
  {
    id: "feeds",
    name: "공개 피드",
    owner: "GitHub Actions · 수집기",
    text: "매일 한국 시간 오전 6시 23분에 Lex Fridman, BBC, Guardian 피드와 Hacker News의 링크를 확인합니다. 중복을 걸러 조사할 후보를 GitHub 이슈에 등록합니다.",
    produces: "후보 이슈와 발견 경로",
    links: [["수집 워크플로", repo + "/actions/workflows/collect.yml"]],
  },
  {
    id: "report",
    name: "독자 제보",
    owner: "독자 · GitHub Issues",
    text: "독자가 제보 양식에 게시물 주소와 화자, 추가 근거를 적습니다. 소셜미디어에서 다시 공유된 오래된 발언도 원게시물까지 추적할 수 있습니다.",
    produces: "공유 게시물과 참고 자료를 담은 후보 이슈",
    links: [
      ["발언 제보하기", repo + "/issues/new?template=quote.yml"],
      ["실제 제보 #42", repo + "/issues/42"],
    ],
  },
  {
    id: "queue",
    name: "조사 대기열",
    owner: "Mac · 편집 하네스",
    text: "하네스가 후보 이슈를 읽어 조사할 순서를 정하고 작업 상태를 저장합니다. 한국 날짜 기준 하루 최대 50건을 새로 배정하며, X·Threads 34건과 기타 16건을 우선 배정합니다. 어느 쪽이 남으면 다른 쪽이 채웁니다.",
    produces: "담당 조사 작업과 재시도 기록",
    links: [
      ["후보 이슈 목록", repo + "/issues?q=label%3Acandidate"],
      ["대기열 코드", repo + "/blob/main/harness/queue.py"],
    ],
  },
  {
    id: "research",
    name: "조사",
    owner: "Mac · 조사 에이전트",
    text: "공유된 문장의 출발점을 찾아 영어 원문과 화자, 발언일 또는 공개일, 공유일을 기록합니다. 인터뷰 영상이면 발언 구간과 전사 위치도 찾습니다.",
    produces: "원문·공유 주소와 날짜를 담은 발언 후보",
    links: [["조사 지침", repo + "/blob/main/harness/agent_specs/research.md"]],
  },
  {
    id: "verify",
    name: "독립 검증",
    owner: "Mac · 검증 에이전트",
    text: "원자료와 공유 게시물을 다시 조회해 화자, 문구, 날짜, 공유 관계, 영상 시점을 각각 대조합니다. 근거가 부족하거나 조사 결과와 충돌하면 후보를 보류합니다.",
    produces: "항목별 판정, 확인 위치와 조회 기록",
    links: [["검증 지침", repo + "/blob/main/harness/agent_specs/verify.md"]],
  },
  {
    id: "edit",
    name: "번역·편집",
    owner: "Mac · 편집 에이전트",
    text: "검증된 문장을 한국어로 옮기고 앞뒤 상황을 설명합니다. 발언 시점과 공유 시점을 나누어 표기하고 원문과 직접 비교할 수 있게 합니다.",
    produces: "한국어 인용문과 맥락 설명",
    links: [["편집 지침", repo + "/blob/main/harness/agent_specs/edit.md"]],
  },
  {
    id: "review",
    name: "최종 감수",
    owner: "Mac · 감수 에이전트",
    text: "수치와 부정 표현, 조건과 확실성의 정도가 영어 원문과 일치하는지 확인합니다. 수정 요청은 편집 단계로 한 번 돌려보내고, 다시 감수해도 통과하지 못하면 보류합니다.",
    produces: "번역·맥락 감수 판정과 근거",
    links: [["감수 지침", repo + "/blob/main/harness/agent_specs/review.md"]],
  },
  {
    id: "pull-request",
    name: "편집 PR 검사",
    owner: "GitHub Actions · 편집 검사",
    text: "검증과 감수를 마친 발언을 근거 기록과 함께 변경안(PR)에 담습니다. 자동 검사는 허용된 변경 경로, 발언과 증거의 해시, 렌더링된 인용과 공유 이미지를 확인합니다.",
    produces: "특정 커밋에 결합된 검사 결과",
    links: [
      ["편집 검사", repo + "/actions/workflows/editorial.yml"],
      ["편집 PR #43", repo + "/pull/43"],
    ],
  },
  {
    id: "release",
    name: "배포·실물 확인",
    owner: "GitHub Pages · Mac 게시 프로세스",
    text: "검사를 통과한 커밋을 병합하면 Pages가 사이트를 빌드해 배포합니다. 게시 프로세스가 배포 기록과 공개 상세 페이지를 다시 조회해 발언이 실제로 반영됐는지 확인합니다.",
    produces: "발언 상세 페이지, 검증된 공유 카드, 배포 기록",
    links: [["Pages 배포 이력", repo + "/actions/workflows/pages.yml"]],
  },
  {
    id: "induction",
    name: "판본의 축 도출",
    owner: "Mac · 원문 독해와 독립 검토",
    text: "두 분석자가 화자와 기존 좌표를 가린 발언을 독립적으로 읽습니다. 비슷한 주장을 모아 차이를 설명할 축을 제안하고, 다른 검토자가 대표 발언과 반례를 대조합니다. 새 발언이나 내용이 바뀐 발언이 12건 쌓이면 이 과정을 반복합니다.",
    produces: "축의 뜻과 양끝, 경계 사례, 반례를 담은 판본",
    links: [["축 도출 지침", repo + "/blob/main/harness/agent_specs/induction-synthesize.md"]],
  },
  {
    id: "analysis",
    name: "발언별 배치",
    owner: "Mac · 발언 분석 에이전트",
    text: "확정된 판본의 각 축에 비추어 발언과 같은 화자의 인접 발화를 읽고 위치를 정합니다. 근거가 부족한 축은 비워 두고 그 이유를 적습니다.",
    produces: "축별 위치, 근거 구절과 비교할 발언",
    links: [["발언 배치 지침", repo + "/blob/main/harness/agent_specs/placement-classify.md"]],
  },
  {
    id: "analysis-review",
    name: "배치 감수·게시",
    owner: "Mac · 독립 감수 / GitHub Actions",
    text: "감수자가 원문과 비교 발언을 대조합니다. 새 판본은 발언별 배치까지 함께 검사해 공개하고, 기존 판본에 추가하는 발언도 같은 감수를 거칩니다.",
    produces: "판본별 관점 지도와 검토 기록",
    links: [["분석 검사", repo + "/actions/workflows/analysis.yml"]],
  },
];
