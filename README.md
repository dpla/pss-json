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
whose source files are newer than their merged document. It cannot see a set that was merged
but never indexed; a dry run of that set can.

Tick **dry_run** (`-f dry_run=true`) to see whether the set differs from what is live without
changing the index.

A run fails, and says why, when the index is write-blocked, when more than one document
claims the set, or when the document it fetched is not the one it merged. A failure before the
write says the set was not published. A failure after it, or one where the outcome is unknown,
says so instead and asks for a dry run, which shows whether the index matches the repository.

### Setup

The workflow needs, once:

- an IAM role `github-actions-pss-json`, trusted for this repository's `main` branch through
  GitHub's OIDC provider, allowed to send `AWS-RunShellScript` to the bridge instance and read
  the result;
- repository secrets `PSS_BRIDGE_INSTANCE_ID` (the instance that can reach Elasticsearch) and
  `PSS_ES_URL` (the cluster's base URL, no trailing slash).

## Rebuilding the whole index

Only needed to change the index mapping or to start again from scratch.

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
            }
        }
    }
}'
```

Index updated documents from the ./sets/ directory (updated+[set name].json)

```
find . -name "*updated_*.json" -type f | xargs -I{} sh -c 'echo "$1" "./$(basename ${1%.*}).${1##*.}"' -- {} | xargs -n 2 -P 8 sh -c 'curl -XPOST http://ES_NODE:9200/[INDEX]/_doc -H "Content-Type: application/json" -d @"$0"'
```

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
