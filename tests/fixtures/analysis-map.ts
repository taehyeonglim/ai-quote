import { quotes } from "./archive";
const dimensionCount = 2;
const axis = (id: string, title: string, low: string, high: string) => ({
  id,
  title,
  low,
  high,
  question: "발언이 어떻게 갈리는가?",
  lowRule: "하나의 결과를 강조한다.",
  highRule: "여러 결과를 비교한다.",
  boundary: "중심 사례에서는 양쪽 근거가 함께 나타난다.",
  exclusions: "대상의 이름만 언급한 경우 제외한다.",
  representatives: {
    low: ["example-0"],
    high: ["example-1"],
    boundary: ["example-2"],
    counterexample: ["example-5"],
  },
});
const axes = [
  axis("approach", "개발을 바라보는 관점", "성능 개선", "사용 조건"),
  axis("reach", "영향을 설명하는 범위", "개인의 경험", "공동체의 영향"),
].slice(0, dimensionCount);
export const edition =
  dimensionCount === 0
    ? null
    : {
        id: "fixture-edition",
        createdAt: "2026-12-05T00:00:00Z",
        quoteCount: 7,
        axes,
        method: {
          summary: "테스트 자료에 쓰인 근거의 차이를 비교했다.",
          changeSummary: "최초 판본이다.",
          rivalReading: "다른 구분도 가능하다.",
          limitations: "개별 인터뷰에 한정한다.",
          dependenceGroups: 4,
          version: "fixture",
        },
      };
const mixedExample = quotes.find((q) => q.id === "generation-and-prediction")!;
const peopleQuotes = [...new Map(quotes.map((q) => [q.person, q])).values()];
const partialOnly = false;
const scores = [
  [2, 1],
  [2, 1],
  [0, 0],
  [1, null],
  [null, -1],
  [null, null],
];
export const analysisRecords = edition
  ? scores.map((values, i) => {
      const quote = {
        ...peopleQuotes[i % peopleQuotes.length],
        id: "example-" + i,
        en: "Verified fixture quote " + i,
        ...(i === 2
          ? {
              person: mixedExample.person,
              ko: mixedExample.ko,
              en: mixedExample.en,
              url: mixedExample.url,
              date: mixedExample.date,
              source: mixedExample.source,
            }
          : {}),
      };
      return {
        quote,
        analysis: {
          editionId: edition.id,
          axes: Object.fromEntries(
            axes.map((a, j) => {
              const score =
                partialOnly && j === 1 && values[0] !== null ? null : values[j];
              return [
                a.id,
                {
                  score,
                  rationale: a.title + " 근거 " + i,
                  excerpt: score === null ? "" : "Source sentence " + i,
                  sourceUrl:
                    score === null ? "" : "https://example.org/source/" + i,
                  locator: score === null ? "" : "paragraph " + i,
                  ...(i === 2 && j === 0
                    ? {
                        rationale:
                          "사실적으로 보이는 영상 생성과 행동에 따른 예측을 구분한다.",
                        excerpt: "mostly realistic-looking videos from prompts",
                        sourceUrl: mixedExample.url,
                        locator: "X 원문 둘째 문장",
                        also: {
                          excerpt: "particularly when conditioned on an action",
                          sourceUrl: mixedExample.url,
                          locator: "X 원문 다섯째 문장",
                        },
                      }
                    : {}),
                },
              ];
            }),
          ),
          comparison:
            i === 0
              ? {
                  quoteId: "example-1",
                  reason: "두 발언의 비교 근거",
                  quoteDigest: "test",
                }
              : null,
        },
      };
    })
  : [];
export const pendingQuotes = [{ ...quotes[0], id: "example-pending" }];
