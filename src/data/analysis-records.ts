import { allQuotes, latest } from "./archive";
import { currentAnalysis, publicAnalysis, rubricVersion, validateAnalysis } from "./analysis.mjs";

export type Axis = {score: number | null; rationale: string; excerpt: string; sourceUrl: string; locator: string};
export type PublicAnalysis = {quoteId: string; analyzedAt: string; axes: {openness: Axis; outlook: Axis}};

const records = import.meta.glob("../../editorial/analysis/*.json", {eager: true, import: "default"});
const evidence = import.meta.glob("../../editorial/evidence/*.json", {eager: true, import: "default"});
const specs = import.meta.glob<string>("../../harness/agent_specs/quote-analysis*", {eager: true, query: "?raw", import: "default"});
const version = Object.keys(records).length ? rubricVersion((name: string) => specs["../../harness/agent_specs/" + name]) : "";

export const analysisRecords = latest(allQuotes).flatMap(quote => {
  const record = records["../../editorial/analysis/" + quote.id + ".json"];
  const receipt = evidence["../../editorial/evidence/" + quote.id + ".json"];
  if (!currentAnalysis(quote, receipt, record, version)) return [];
  validateAnalysis(quote, receipt, record, version);
  return [{quote, analysis: publicAnalysis(record) as PublicAnalysis}];
});
