import { allQuotes, latest, type Quote } from "./archive";
import { projectAnalysis } from "./analysis.mjs";

export type Passage = {excerpt:string; sourceUrl:string; locator:string};
export type Axis = Passage & {score:number | null; rationale:string; also?:Passage};
export type Comparison = {quoteId: string; quoteDigest: string; reason: string};
export type PublicAnalysis = {perspective?:{x:string;y:string;reason:string;quoteDigest:string};quoteId: string; analyzedAt: string; axes: Record<string,Axis>; familyId: string; editionId: string; comparison: Comparison | null};
export type EditionAxis = {id:string; title:string; question:string; low:string; high:string; lowRule:string; highRule:string; boundary:string; exclusions:string;
  representatives:Record<"low"|"high"|"boundary"|"counterexample",string[]>};
export type Edition = {id:string; createdAt:string; quoteCount:number; corpusDigest:string; editionDigest:string; axes:EditionAxis[];
  method:{version:string; dependenceGroups:number; summary:string; changeSummary:string; limitations:string; rivalReading:string}};

const definition = import.meta.glob("../../editorial/editions/current.json", {eager:true, import:"default"});
const placements = import.meta.glob("../../editorial/placements/*.json", {eager:true, import:"default"});
const evidence = import.meta.glob("../../editorial/evidence/*.json", {eager:true, import:"default"});
const indexed = (files:Record<string, unknown>) => Object.fromEntries(Object.entries(files).map(([path, row]) =>
  [path.split("/").pop()!.replace(/\.json$/, ""), row]));
const view = projectAnalysis(latest(allQuotes), indexed(evidence), Object.values(definition)[0], indexed(placements));
export const edition = view.edition as Edition | null;
export const analysisEdition = edition;
export const analysisRecords = view.analysisRecords as {quote:Quote; analysis:PublicAnalysis}[];
export const pendingQuotes = view.pendingQuotes as Quote[];
