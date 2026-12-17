# Expects command line arg to directory containing all sets
#
# python3 pss-merge.py /user/pss/sets
#
# Where ./sets/ contains
#   ./sets/{set}/set.json
#   ./sets/{set}/items/{item_x}.json
#   ./sets/{set}/guide.json

import json
import os
import re
import sys

base_path = sys.argv[1]
print(base_path)

REPO = os.path.dirname(os.path.abspath(__file__))


def read_json(path):
    with open(path) as f:
        return json.load(f)


def load_vocabulary(name, required):
    """vocabularies/<name> by id. A duplicate id or a missing field stops the
    run: once the portal edits these files, a bad entry must not publish."""
    by_id = {}
    for entry in read_json(os.path.join(REPO, "vocabularies", name)):
        missing = [key for key in required if not entry.get(key)]
        if missing:
            sys.exit(f"vocabularies/{name}: {entry} has no {', '.join(missing)}")
        if entry["id"] in by_id:
            sys.exit(f"vocabularies/{name}: id {entry['id']!r} appears twice")
        by_id[entry["id"]] = entry
    return by_id


SUBJECTS = load_vocabulary("subjects.json", ("id", "name"))
PERIODS = load_vocabulary("time-periods.json", ("id", "name", "sameAs"))
STANDARDS = load_vocabulary("common-core.json", ("id", "description"))
AUTHORS = load_vocabulary("authors.json", ("id", "name", "affiliation"))
if SUBJECTS.keys() & PERIODS.keys():
    sys.exit(f"Subject and time-period ids overlap: {SUBJECTS.keys() & PERIODS.keys()}")
DEFAULTS = read_json(os.path.join(REPO, "set-defaults.json"))
# A DPLA item ID: the 32-character hex string at the end of its dp.la/item/ URL.
HEX_ID = re.compile(r"[0-9a-f]{32}")


def is_item_id(value):
    return isinstance(value, str) and HEX_ID.fullmatch(value) is not None


def term(e, kind):
    published = {"@type": "Thing", "disambiguatingDescription": kind, "name": e["name"]}
    if "sameAs" in e:
        published["sameAs"] = e["sameAs"]
    return {**published, "identifier": e["id"]}


def author(e):
    return {
        "@type": "Person",
        "name": e["name"],
        "affiliation": {"@type": "Organization", "name": e["affiliation"]},
        "identifier": e["id"],
    }


def standard(e):
    return {
        "@type": "AlignmentObject",
        "alignmentType": "requires",
        "educationalFramework": "Common Core State Standards",
        "targetName": e["id"],
        # CCSS.ELA-Literacy.RH.6-8.7 -> ccss:ELA-Literacy/RH/6-8/7/
        "targetUrl": "ccss:" + e["id"].removeprefix("CCSS.").replace(".", "/") + "/",
        "targetDescription": e["description"],
        "identifier": e["id"],
    }


# Sets and guides refer to vocabulary entries as {"identifier": "<id>"}. Each
# field's entries, as published: the shape the API and dp.la have always read,
# plus the identifier.
PUBLISHED = {
    "about": {i: term(e, "Subject") for i, e in SUBJECTS.items()}
    | {i: term(e, "Time Period") for i, e in PERIODS.items()},
    "author": {i: author(e) for i, e in AUTHORS.items()},
    "educationalAlignment": {i: standard(e) for i, e in STANDARDS.items()},
}

# Transitional: until the hub portal writes references, sets and guides hold
# full copies of entries. A copy is matched to its entry by these keys. Remove
# this table and its use in expand() once no file holds a copy.
OLD_COPY_IDS = {
    "about": (
        lambda e: (e.get("disambiguatingDescription"), e.get("name")),
        {("Subject", e["name"]): i for i, e in SUBJECTS.items()}
        | {("Time Period", e["name"]): i for i, e in PERIODS.items()},
    ),
    "author": (lambda e: e.get("name"), {e["name"]: i for i, e in AUTHORS.items()}),
    "educationalAlignment": (lambda e: e.get("targetName"), {i: i for i in STANDARDS}),
}

# Copies that match no entry: published as stored, and listed at the end
unmatched = []


def expand(doc, field, where):
    """doc[field] written out in full. An entry with an identifier key is a
    reference, whatever its value, and one naming no entry stops the run; the
    vocabulary's values win over any other keys stored beside it."""
    out = []
    for entry in doc.get(field, []):
        if "identifier" in entry:
            ref = entry["identifier"]
        else:
            key, ids = OLD_COPY_IDS[field]
            ref = ids.get(key(entry))
            if ref is None:
                unmatched.append(f"{where}: {json.dumps(entry, ensure_ascii=False)}")
                out.append(entry)
                continue
        if not isinstance(ref, str) or ref not in PUBLISHED[field]:
            sys.exit(f"{where}: {field} refers to {ref!r}, which no vocabulary has")
        out.append(dict(PUBLISHED[field][ref]))
    doc[field] = out


def expand_set(slug, s):
    """A set's references written out, and set-defaults.json applied where the
    set has no value of its own. The age range is published as before, as
    typicalAgeRange "min-max", from its audience pair."""
    for field in ("about", "author", "educationalAlignment"):
        expand(s, field, f"{slug}/set.json")
    if "repImageDplaItemId" in s:
        hero = s["repImageDplaItemId"]
        if not is_item_id(hero):
            sys.exit(
                f"{slug}/set.json: repImageDplaItemId {hero!r} is not a DPLA item ID"
            )
    s["@context"]["repImageDplaItemId"] = "https://dp.la/terms/repImageDplaItemId"
    for key, value in DEFAULTS.items():
        s.setdefault(key, value)
    audience = s.pop("audience")
    s.setdefault(
        "typicalAgeRange",
        f"{audience['suggestedMinAge']}-{audience['suggestedMaxAge']}",
    )
    return s


def to_api_url(url):
    return url.replace(
        "https://dp.la/primary-source-sets/sources/",
        "https://api.dp.la/primary-source-sets/sources/",
    )


def summary(x):
    """A set or source as listed in another's isRelatedTo. A source's @id is
    given in api.dp.la form, as the API has always served it."""
    entry = {key: x[key] for key in ("thumbnailUrl", "repImageUrl", "name") if key in x}
    return {**entry, "@id": to_api_url(x["@id"])}


def related_sets(sets):
    """Each set's isRelatedTo, worked out from every set's `about` terms.

    Two sets are related when they share two or more terms, subjects and time
    periods counted together. One shared term is too loose: most sets carry
    "US History". The closest relations come first, then by slug.

    Every set in the repository counts, published or not: this script cannot
    see the index. The site leaves out the ones that are not published.
    """
    terms = {
        slug: {
            (t.get("disambiguatingDescription"), t.get("name"))
            for t in s.get("about", [])
        }
        for slug, s in sets.items()
    }
    related = {}
    for slug in sets:
        shared = {
            other: len(terms[slug] & terms[other]) for other in sets if other != slug
        }
        closest_first = sorted(
            (o for o, n in shared.items() if n >= 2), key=lambda o: (-shared[o], o)
        )
        related[slug] = [summary(sets[o]) for o in closest_first]
    return related


sets = {
    slug: expand_set(slug, read_json(os.path.join(base_path, slug, "set.json")))
    for slug in os.listdir(base_path)
    if os.path.isfile(os.path.join(base_path, slug, "set.json"))
}
related = related_sets(sets)

for pss_set, j in sets.items():
    pss_dir = os.path.join(base_path, pss_set)
    print(pss_dir)

    replacement_items = list()

    # isPartOf, on every source and the guide, is generated from the set
    is_part_of = {"@id": j["@id"], "@type": "CreativeWork", "name": j["name"]}

    # items
    sources = [
        a for a in j["hasPart"] if a.get("disambiguatingDescription") == "source"
    ]
    for s in sources:
        path = f"{pss_dir}/items/{s['@id'].split('/')[-1]}.json"
        item_j = read_json(path)
        item_j.pop("@context", None)
        # "" (not yet recorded) and null (no DPLA item) are allowed; any other
        # value must be an item ID.
        item_id = item_j.get("dplaItemId")
        if item_id not in ("", None) and not is_item_id(item_id):
            sys.exit(f"{path}: dplaItemId {item_id!r} is not a DPLA item ID")
        s.update(item_j)

    # A source's isRelatedTo is the other sources in its set, in the set's
    # order, and its isPartOf the set: generated, never read from the file.
    # The API looks a source up by its @id in api.dp.la form. The text is left
    # alone: a link there to another source is for readers, and must stay on
    # dp.la.
    siblings = [summary(s) for s in sources]
    for n, s in enumerate(sources):
        s["isRelatedTo"] = siblings[:n] + siblings[n + 1 :]
        s["isPartOf"] = is_part_of
        s["@id"] = to_api_url(s["@id"])
        replacement_items.append(s)

    # Guide
    for g in [a for a in j["hasPart"] if a.get("disambiguatingDescription") == "guide"]:
        guide_j = read_json(f"{pss_dir}/guide.json")

        # Fix links
        #   Find https://dp.la/primary-source-sets/sources/1734 (produces 404 w/o nginx redirects included in Beanstalk)
        #   Inject `second-ku-klux-klan-and-the-birth-of-a-nation` set name
        #   Result https://dp.la/primary-source-sets/second-ku-klux-klan-and-the-birth-of-a-nation/sources/1734/ (returns 200)
        guide_j = json.loads(
            json.dumps(guide_j).replace(
                "://dp.la/primary-source-sets/sources/",
                f"://dp.la/primary-source-sets/{pss_set}/sources/",
            )
        )
        guide_j.pop("@context", None)
        expand(guide_j, "author", f"{pss_set}/guide.json")
        guide_j["isPartOf"] = is_part_of
        g.update(guide_j)

        replacement_items.append(g)

    # resources and overview
    for t in [a for a in j["hasPart"] if a["name"] in ["Resources", "Overview"]]:
        replacement_items.append(t)

    # isRelatedTo is generated, never read from set.json: it depends on every
    # set's `about` terms, so a stored copy goes stale when any of them change.
    replacement = {"hasPart": replacement_items, "isRelatedTo": related[pss_set]}
    j.update(replacement)

    with open(f"{pss_dir}/updated_{pss_set}.json", "w") as o:
        json.dump(j, o, indent=3, sort_keys=True)

if unmatched:
    text = "\n".join(
        ["Not in a vocabulary, so published as stored:"] + [f"- {u}" for u in unmatched]
    )
    print(text, file=sys.stderr)
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a") as out:
            out.write(text + "\n")
