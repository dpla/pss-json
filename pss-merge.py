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
import sys

base_path = sys.argv[1]
print(base_path)


def related_sets(base_path):
    """Each set's isRelatedTo, worked out from every set's `about` terms.

    Two sets are related when they share two or more terms, subjects and time
    periods counted together. One shared term is too loose: most sets carry
    "US History". The closest relations come first, then by slug.

    Every set in the repository counts, published or not: this script cannot
    see the index. The site leaves out the ones that are not published.
    """
    sets = {}
    for slug in os.listdir(base_path):
        path = os.path.join(base_path, slug, "set.json")
        if os.path.isfile(path):
            with open(path) as f:
                sets[slug] = json.load(f)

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
        related[slug] = [
            {
                key: sets[o][key]
                for key in ("@id", "thumbnailUrl", "repImageUrl", "name")
                if key in sets[o]
            }
            for o in closest_first
        ]
    return related


def to_api_url(url):
    return url.replace(
        "https://dp.la/primary-source-sets/sources/",
        "https://api.dp.la/primary-source-sets/sources/",
    )


related = related_sets(base_path)

for dirs in os.listdir(base_path):
    pss_set = dirs
    pss_dir = os.path.join(base_path, dirs)
    if os.path.isfile(pss_dir):
        continue
    print(pss_dir)

    f = open(f"{pss_dir}/set.json")
    j = json.load(f)

    replacement_items = list()

    # items
    for s in [
        a
        for a in j["hasPart"]
        if "disambiguatingDescription" in a
        and a["disambiguatingDescription"] == "source"
    ]:
        full_id = s["@id"]

        id = full_id.split("/")[-1]
        item_file = f"{pss_dir}/items/{id}.json"
        item_f = open(item_file)
        item_j = json.load(item_f)

        item_j.pop("@context", None)
        s.update(item_j)

        # The API looks a source up by its @id in api.dp.la form. Siblings'
        # @ids in isRelatedTo are rewritten too, only to keep the API's output
        # as it was. The text is left alone: a link there to another source is
        # for readers, and must stay on dp.la.
        s["@id"] = to_api_url(s["@id"])
        for sibling in s.get("isRelatedTo", []):
            sibling["@id"] = to_api_url(sibling["@id"])

        replacement_items.append(s)
        item_f.close

    # Guide
    for g in [
        a
        for a in j["hasPart"]
        if "disambiguatingDescription" in a
        and a["disambiguatingDescription"] == "guide"
    ]:
        guide_file = f"{pss_dir}/guide.json"
        guide_f = open(guide_file)
        guide_j = json.load(guide_f)

        # Fix links
        #   Find https://dp.la/primary-source-sets/sources/1734 (produces 404 w/o nginx redirects included in Beanstalk)
        #   Inject `second-ku-klux-klan-and-the-birth-of-a-nation` set name
        #   Result https://dp.la/primary-source-sets/second-ku-klux-klan-and-the-birth-of-a-nation/sources/1734/ (returns 200)
        s = json.dumps(guide_j).replace(
            "://dp.la/primary-source-sets/sources/",
            f"://dp.la/primary-source-sets/{pss_set}/sources/",
        )

        print(s)

        guide_j = json.loads(s)
        guide_j.pop("@context", None)
        g.update(guide_j)

        replacement_items.append(g)
        guide_f.close

    # resources and overview
    for t in [a for a in j["hasPart"] if a["name"] in ["Resources", "Overview"]]:
        replacement_items.append(t)

    # isRelatedTo is generated, never read from set.json: it depends on every
    # set's `about` terms, so a stored copy goes stale when any of them change.
    replacement = {"hasPart": replacement_items, "isRelatedTo": related[pss_set]}
    j.update(replacement)
    f.close

    with open(f"{pss_dir}/updated_{pss_set}.json", "w") as o:
        json.dump(j, o, indent=3, sort_keys=True)
    o.close
