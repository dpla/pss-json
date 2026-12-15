# pss-json

The source of DPLA's primary source sets: one directory per set under `data/`, and
`pss-merge.py`, which merges a set's files into the single document the site reads.

## How a set reaches dp.la

dp.la does not read this repository. It reads an Elasticsearch index (alias `dpla_pss`)
through the DPLA API, on every request. A commit here changes nothing on the site until the
set's merged document, `data/<slug>/updated_<slug>.json`, is in that index.

```text
set.json, guide.json, items/*.json  ->  pss-merge.py  ->  updated_<slug>.json  ->  index  ->  dp.la
```

## Publishing one set

Run the **Publish set** workflow (Actions -> Publish set -> Run workflow) with the set's slug,
which is its directory name under `data/`:

```bash
gh workflow run publish-set.yml --repo dpla/pss-json -f slug=space-race
```

It runs `pss-merge.py`, commits `updated_<slug>.json` if it changed, and replaces that set's
document in the live index, or adds one if the set is new. The change is on dp.la as soon as
the run finishes. Only the named set is published; the run's summary lists any other sets
whose merged document is out of date. It cannot see a set that was merged but never indexed;
a dry run of that set can.

Changing a set's subjects, time period, name or images also changes the
[related sets](#related-sets) of other sets, which a one-set publish does not touch. The
summary lists them; publish every set to bring them up to date.

**dry_run** (`-f dry_run=true`) skips only the index write. The run still merges, and if a
merged document changed it commits that document and pushes it to `main`. (The delete mode
merges nothing, so its dry run changes nothing anywhere.) Tick it to see whether the set
differs from what is live without changing the index. It works in every mode.

A run fails, and says why, when the index is write-blocked, when more than one document
claims the set, or when the document it fetched is not the one it merged. A failure before the
write says the set was not published. A failure after it, or one where the outcome is unknown,
says so instead and asks for a dry run, which shows whether the index matches the repository.

## Publishing every set

Choose the **publish-all** mode and leave the slug empty:

```bash
gh workflow run publish-set.yml --repo dpla/pss-json -f mode=publish-all
```

It merges every set, commits the merged documents that changed, and replaces the live document
of each set that differs from it. Sets that already match are left alone, so it is safe to run
at any time, and a dry run lists exactly which sets it would publish.

It never adds a set. One that is in the repository but not in the index is either new and not
yet published, or was unpublished on purpose, and this mode cannot tell which, so it leaves the
set out and names it in the summary. Publish such a set by its slug. The summary also names any
set the index holds that the repository does not.

If a run stops partway, the sets it had already replaced stay replaced; its summary says the
outcome could not be confirmed and the error lists them. Running it again finishes the rest.

## Unpublishing a set

Choose the **delete** mode with the set's slug:

```bash
gh workflow run publish-set.yml --repo dpla/pss-json -f mode=delete -f slug=space-race
```

It removes the set's document from the live index, and the set is gone from dp.la as soon as
the run finishes. Nothing in this repository changes: the set's files stay where they are, and
the set does not have to be in the repository at all, so this also removes one whose files were
deleted. To put a set back, publish it by its slug. **publish-all** will not.

### Setup

The workflow needs, once:

- an IAM role `github-actions-pss-json`, trusted for this repository's `main` branch through
  GitHub's OIDC provider, allowed to send `AWS-RunShellScript` to the bridge instance and read
  the result;
- repository secrets `PSS_BRIDGE_INSTANCE_ID` (the instance that can reach Elasticsearch) and
  `PSS_ES_URL` (the cluster's base URL, no trailing slash).

### Notifications

A run that changes the index posts one message saying which sets were published or unpublished
and who asked for it (the `requester` input, or whoever started the run when that is empty): to
#tech-alerts in DPLA's Slack, to the mirror Slack workspace and to the Microsoft Teams channel.
Dry runs, runs that found nothing to change and failed runs post nothing. Each destination is
optional and is skipped, with a warning on the run, when its repository secret is not set:
`SLACK_BOT_TOKEN` (with `SLACK_CHANNEL` to post somewhere other than #tech-alerts),
`SLACK_MIRROR_WEBHOOK` and `TEAMS_MIRROR_WEBHOOK`. A notification that fails to send is a
warning on the run, not a failure.

## Rebuilding the whole index

Only needed to change how an existing field is mapped, or to start again from scratch: the
workflow publishes into the index behind the alias and does not create one.

Before starting, wait for any Publish set run in progress to finish, and do not start another,
in any mode, until the alias has switched. A set published or unpublished in the current index
while the new one is being built is not carried into it, and the switch would undo the change.

Run the `pss-merge.py` script against all sets (contents of ./data/)

Create a new index with filterable fields for keyword and time period values

```
curl -XPUT http://[ES_NODE]:9200/[INDEX] -H "Content-Type: application/json" -d '
{
    "mappings":
    {
        "properties":
        {
            "about":
            {
                "type": "object",
                "properties":
                {
                    "disambiguatingDescription":
                    {
                        "type": "keyword",
                        "fields":
                        {
                            "not_analyzed":
                            {
                                "type": "keyword"
                            }
                        }
                    },
                    "name":
                    {
                        "type": "keyword",
                        "fields":
                        {
                            "not_analyzed":
                            {
                                "type": "keyword"
                            }
                        }
                    }
                }
            },
            "hasPart":
            {
                "properties":
                {
                    "dplaItemId":
                    {
                        "type": "keyword"
                    }
                }
            }
        }
    }
}'
```

`hasPart.dplaItemId` is declared so that it is an exact-match `keyword` rather than whatever
Elasticsearch would infer from the first value it sees. The same mapping can be added to an
existing index without rebuilding it, and should be before the first set carrying the field is
published there:

```
curl -XPUT http://[ES_NODE]:9200/[INDEX]/_mapping -H "Content-Type: application/json" -d '
{"properties": {"hasPart": {"properties": {"dplaItemId": {"type": "keyword"}}}}}'
```

Index updated documents from the ./sets/ directory (updated+[set name].json)

```
find . -name "*updated_*.json" -type f | xargs -I{} sh -c 'echo "$1" "./$(basename ${1%.*}).${1##*.}"' -- {} | xargs -n 2 -P 8 sh -c 'curl -XPOST http://ES_NODE:9200/[INDEX]/_doc -H "Content-Type: application/json" -d @"$0"'
```

That command indexes every merged document in the repository, including any set that was
unpublished with the **delete** mode, since unpublishing leaves a set's files in place. It also
leaves out any set the current index holds whose files are no longer in the repository. Before
switching the alias, compare the two indexes in both directions:

```
set -euo pipefail
for i in dpla_pss [INDEX]; do
  curl -fsS "http://[ES_NODE]:9200/$i/_search?size=10000&_source=@id" | jq -er '.hits.hits[]._source["@id"]' | sort > $i.ids
done
wc -l dpla_pss.ids [INDEX].ids
echo "Only in the new index:";     comm -13 dpla_pss.ids [INDEX].ids
echo "Only in the current index:"; comm -23 dpla_pss.ids [INDEX].ids
```

Run it in bash. It stops if either search fails or returns no sets: an empty list would make
the comparison report nothing, whatever the indexes hold. Check that each line count matches
that index's `_count` before trusting the comparison.

A set only in the new index would be published by the switch: remove it from the new index if
it should stay unpublished. A set only in the current index would be taken off dp.la by the
switch: copy its document across, or decide that it should go. Switch only when both lists are
empty or every entry is accounted for.

Flop the alias to the new index

```
curl -XPOST http://[ES_NODE]:9200/_aliases -H 'Content-Type: application/json' -d '{"actions":[{"remove" : {"index" : "*", "alias" : "dpla_pss"}},{"add" : { "index" : "[INDEX]", "alias" : "dpla_pss" }}]}'
```

Test the indexing by getting the facet values for Time Period and Subject filters/facets/dropdowns

```
curl -XGET http://[NODE]:9200/dpla_pss/_search\?pretty -H "Content-Type: application/json" \
-d '{
    "size": "1",
    "_source":
    {
        "includes":
        [
            "about.disambiguatingDescription", "about.name"
        ],
        "excludes":
        []
    },
    "query":
    {
        "match_all":
        {}
    },
    "aggs":
    {
        "disambiguatingDescriptionAgg":
        {
            "terms":
            {
                "field": "about.disambiguatingDescription"
            }
        }, "nameAgg":
        {
            "terms":
            {
                "field": "about.name"
            }
        }

    }
}'
```

Test sorting by dateCreated chronologically

```
curl -XGET http://[NODE]:9200/dpla_pss/_search\?pretty -H "Content-Type: application/json" \
-d '{
    "size": "500",
    "_source":
    {
        "includes":
        [
            "dateCreated", "name"
        ],
        "excludes":
        []
    },
    "query":
    {
        "match_all":
        {}
    },
    "sort" : [
        { "dateCreated" : {"order" : "desc"}}
    ]
}'
```

## Related sets

A set's `isRelatedTo`, the row of related sets at the foot of its page, is generated by
`pss-merge.py` each time the sets are merged. The copy in `set.json` is ignored: do not edit
it, and a new set does not need one.

Two sets are related when they share two or more of their `about` terms, subjects and time
periods counted together. One shared term is not enough: most sets carry "US History". The
sets sharing the most terms come first, then in order of slug. Each entry copies the related
set's `@id`, `name`, `thumbnailUrl` and `repImageUrl`.

Every set in the repository is counted, published or not, because the merge cannot see the
index. A set that has not been published can therefore be listed in a published set's
`isRelatedTo`. dp.la shows only the related sets that are published, and anything else reading
the API should check the same way.

## Which DPLA item a source is

Every source, `data/<slug>/items/<id>.json`, has a top-level `dplaItemId`: the ID of the DPLA
item the source was made from, the 32-character hex string at the end of its `dp.la/item/` URL.

| Value | Meaning |
|---|---|
| `"4c7e92ad902233f6740d89459d2c4005"` | The source is this DPLA item. |
| `""` | Not yet recorded. |
| `null` | Checked, and there is no DPLA item for this source. |

It holds the ID and nothing taken from the item. Partner, contributor, rights and the link to
the partner's site are read from the item record when they are needed, so they cannot go stale
here when a hub re-harvests.

The field lives in the source file only. `pss-merge.py` copies each source into its entry in the
set's `hasPart`, so the merged document carries `hasPart[].dplaItemId` for every source without
`set.json` repeating it. A new source must include the field.

`dplaItemId` is not a schema.org term, so each source's and each set's `@context` maps it to
`https://dp.la/terms/dplaItemId`. The merged document takes its `@context` from `set.json`.

The citation text still names the item's URL. That is editorial prose for readers; `dplaItemId`
is the value programs should use.
