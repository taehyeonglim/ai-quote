"""The public profile catalog also defines the names and personal accounts used for attribution."""

import json
from pathlib import Path
import re
from urllib.parse import urlsplit

CATALOG = Path(__file__).resolve().parents[1] / "src/data/people.json"
PEOPLE = json.loads(CATALOG.read_text(encoding="utf-8"))
BY_ID = {p["id"]: p for p in PEOPLE}
ACCOUNT_OWNERS = {(platform, account["handle"].casefold()): p["id"] for p in PEOPLE
                  for platform, account in p.get("accounts", {}).items()}
SIGNED_ESSAYS = {domain: p["id"] for p in PEOPLE for domain in p.get("essayDomains", [])}


def names(person):
    return (person["english"], person["name"], *person["aliases"])


def aliases(person):
    handles = ("@" + a["handle"] for a in person.get("accounts", {}).values())
    return tuple(dict.fromkeys((*names(person), *handles)))


def name_in(text, identifiers):
    words = text.casefold()
    compact = re.sub(r"[\s\-·]", "", words)
    for name in identifiers:
        if re.search(r"[가-힣]", name):
            if re.sub(r"[\s\-·]", "", name.casefold()) in compact:
                return True
        elif re.search(r"(?<![\w@])" + re.escape(name.casefold()) + r"(?!\w)", words):
            return True
    return False


def speaker_label(person_id, label):
    # A transcript's speaker label must identify the person directly. A surname
    # may surface a discovery lead but cannot by itself verify the speaker.
    person = BY_ID.get(person_id)
    if not person:
        return False
    normalized = " ".join(label.split()).casefold()
    return any(normalized == name.casefold() for name in names(person)
               if name in (person["english"], person["name"]) or " " in name)


def social_platform(url):
    host = (urlsplit(url).hostname or "").casefold().removeprefix("www.")
    if host in {"x.com", "twitter.com", "mobile.twitter.com", "mobile.x.com"}:
        return "x"
    if host in {"threads.com", "threads.net"}:
        return "threads"
    return None


def personal_author(platform, byline):
    # Only the retrieved byline binds a post to an account. The username in
    # an X permalink can be replaced by anyone while retaining the same post ID.
    match = re.search(r"(?:^|\()@([A-Za-z0-9_.]{1,30})\)?$", byline.strip())
    return ACCOUNT_OWNERS.get((platform, match[1].casefold())) if match else None
