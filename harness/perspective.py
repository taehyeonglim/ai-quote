"""Additional fixed-axis review for the people view, independent of edition axes."""
import json
from .editorial import checkpoint, run_agent, validate_schema, SPECS
from .publish import digest

SCORE = {"type": "string", "enum": ["-2", "-1", "0", "1", "2", "?"]}
TEXT = {"type": "string"}


def classify(quote, work, agent=run_agent):
    def stage(role, payload, fields):
        schema = {"type": "object", "properties": fields, "required": list(fields),
                  "additionalProperties": False}
        key = digest([role, (SPECS / (role + ".md")).read_text(), payload, schema])
        path = work / "perspective" / (key + ".json")
        result = json.loads(path.read_text()) if path.exists() else agent(role, payload, schema=schema)
        validate_schema(result, schema)
        if not path.exists():
            checkpoint(path, result)
        return result, key

    text = {"en": quote["en"], "context": quote["context"]}
    draft, proposal = stage("perspective-classify", text, {"x": SCORE, "y": SCORE, "reason": TEXT})
    verdict, review = stage("perspective-review", dict(text, draft=draft), {
        "decision": {"type": "string", "enum": ["approved", "hold"]}, "reason": TEXT})
    if verdict["decision"] != "approved":
        return None, verdict["reason"]
    data = dict(draft, quoteDigest=digest(quote), proposal=proposal, review=review, verdict=verdict)
    return dict(data, binding=digest(data)), ""
