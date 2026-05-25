# Chart Creation Walkthrough — From Teams Message to Fabric Visual

> **Audience:** Anyone who needs to understand exactly how a chart gets built. Whether you're debugging a bad push, adding a new visual type, or onboarding to the codebase — this doc walks you through the entire pipeline with real file:line references.
>
> **Last verified:** 2026-04-15 against `coassist-work-api:v12`

---

## Table of Contents

1. [The user story](#1-the-user-story)
2. [Pipeline at a glance](#2-pipeline-at-a-glance)
3. [Step-by-step with code references](#3-step-by-step-with-code-references)
4. [Anatomy of a modern PBIR `visual.json`](#4-anatomy-of-a-modern-pbir-visualjson)
5. [Modern PBIR vs legacy PBIR](#5-modern-pbir-vs-legacy-pbir-why-the-code-branches)
6. [Hardening lessons learned the hard way](#6-hardening-lessons-learned-the-hard-way)
7. [Testing the pipeline locally](#7-testing-the-pipeline-locally)
8. [Adding a new visual type](#8-adding-a-new-visual-type)

---

## 1. The user story

A user types this into Microsoft Teams:

> *"please edit the xzy report, it has a pie chart and i want a barchart next to it with the same data"*

Twenty seconds later they see in Power BI: a clustered bar chart sitting next to the original pie chart, bound to the same `DimDoctor.DoctorName` and `Sum(DimDoctor.ExperienceYears)` fields. Nobody opened Power BI Desktop, nobody downloaded a `.pbip` file, nobody touched a JSON editor.

This is what happens between those two events.

---

## 2. Pipeline at a glance

```
Teams message
     │
     ▼
┌──────────────────────────────────────┐
│ POST /api/teams/foundry/messages     │   src/api/routes/teams_routes.py:311
└──────────────────────────────────────┘
     │
     ▼
┌──────────────────────────────────────┐
│ MessageRouter._try_direct_visual     │   src/teams/message_router.py:237
│ (regex + LLM intent detection)       │
└──────────────────────────────────────┘
     │
     ▼
┌──────────────────────────────────────┐
│ ServiceRunner.add_visual_to_report   │   src/teams/services.py:921
│ (local vs Fabric flow dispatch)      │
└──────────────────────────────────────┘
     │
     ▼
┌──────────────────────────────────────┐
│ _add_visual_via_fabric               │   src/teams/services.py:974
│  ├─ pull_fabric_item_definition      │   src/teams/graph_client.py:637
│  ├─ hydrate temp dir as PBIP project │
│  ├─ _ensure_report_pages             │   services.py:1936
│  ├─ _summarise_existing_visuals      │   services.py:1727
│  ├─ ReportEditorService.create_visual│   src/report_editor/service.py:1096
│  ├─ _sync_pages_to_report_json       │   services.py:2216  (modern PBIR no-op)
│  ├─ _collect_fabric_parts            │   services.py:2321
│  ├─ push_fabric_item_definition      │   src/teams/graph_client.py:684
│  └─ _quality_control_visual          │   services.py:1816
└──────────────────────────────────────┘
     │
     ▼
Bar chart visible in Fabric / Power BI Service
```

Every step in that diagram is a real function in the codebase. The next section walks through each one.

---

## 3. Step-by-step with code references

### Step 1 — HTTP entry point

**File:** `src/api/routes/teams_routes.py:311`
**Function:** `handle_foundry_channel_message`

The Teams Foundry bridge POSTs the user's message here. The route extracts text, `conversation_id`, `user_id`, and any attachments, then derives a stable `session_key = "{conversation_id}:{user_id}"` and forwards the payload to `MessageRouter.process()`.

There are two route aliases for backwards compatibility:

| Route | Status |
|-------|--------|
| `POST /api/teams/foundry/messages` | **Current.** Use this. |
| `POST /api/teams/messages` | Alias. Forwards to the same handler. |

### Step 2 — Intent detection

**File:** `src/teams/message_router.py:237`
**Function:** `MessageRouter._try_direct_visual_action`

This is where we figure out *"the user wants a chart"*. There are two paths:

1. **Regex fast path** — patterns like `add a (bar|pie|column|line|area) chart` match directly. Fast, deterministic, no LLM cost.
2. **LLM intent path** — if the regex misses, the chat agent runs and decides whether to call `add_visual_to_report` as a function.

In both cases, the resolved arguments (visual type, target report name, fields) are passed to `ServiceRunner.add_visual_to_report`.

### Step 3 — Local vs Fabric dispatch

**File:** `src/teams/services.py:921`
**Function:** `ServiceRunner.add_visual_to_report`

```python
local_root = self._resolve_local_project(project_id)
if not local_root:
    return self._add_visual_via_fabric(...)   # cloud path
# else: local PBIP path
```

Two modes:

- **Local managed project** — if the user has a registered PBIP project on disk, edit it directly. Used by the local development workflow.
- **Fabric cloud report** — pull from Fabric → edit in temp dir → push back. Used by the Teams flow.

The xzy story takes the Fabric cloud path because xzy lives in a Fabric workspace, not on disk.

### Step 4 — Pull the report from Fabric

**File:** `src/teams/graph_client.py:637`
**Function:** `MicrosoftGraphClient.pull_fabric_item_definition`

Posts to `https://api.fabric.microsoft.com/v1/workspaces/{ws}/reports/{rid}/getDefinition` and either gets a 200 with the definition inline, or a 202 with a Location header to poll.

The function is hardened against transient connection failures (we learned this the hard way — see [§6](#6-hardening-lessons-learned-the-hard-way)):

- **Fresh `requests.Session()` per call** — no cross-call connection reuse.
- **`Connection: close` header** — disables HTTP keep-alive at the protocol level.
- **4-attempt retry with backoff** — 1s, 2s, 4s on `ConnectionError`, `ChunkedEncodingError`, `Timeout`, and 5xx responses.

The async polling helper `_poll_fabric_operation` (same file, line ~804) follows the same hardening pattern.

### Step 5 — Hydrate as a PBIP project on disk

**File:** `src/teams/services.py:974`
**Function:** `_add_visual_via_fabric`

The Fabric API returns the report as a list of `{path, payload (base64), payloadType}` parts. We need a real directory tree so `ReportEditorService` can read and write files normally:

```python
temp = Path(tempfile.mkdtemp(prefix='fabric-edit-'))
report_dir = temp / 'report'
for part in parts:
    target = report_dir / part['path']
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(base64.b64decode(part['payload']))
```

**Cache:** Subsequent edits on the same report within 5 minutes reuse the same temp dir via `_get_cached_report` (services.py:143) → `_invalidate_report_cache` (services.py:179). This keeps multi-step Teams conversations fast.

### Step 6 — Make sure the project is editable

**File:** `src/teams/services.py:1936`
**Function:** `_ensure_report_pages`

Modern PBIR reports already have `definition/pages/{pid}/page.json` and `definition/pages/{pid}/visuals/{vid}/visual.json`. This function is a no-op for them. For legacy PBIR reports (single `report.json` with a `sections` array), it converts the sections into the modern PBIP page directory layout so `ReportEditorService` can edit them with one code path.

### Step 7 — Summarize existing visuals for the LLM

**File:** `src/teams/services.py:1727`
**Function:** `_summarise_existing_visuals`

Before asking the LLM what fields the new chart should use, we read every existing visual on the page and produce a compact summary like:

```
- Page "Reports": pieChart (Category=DimDoctor.DoctorName, Y=Sum(DimDoctor.ExperienceYears))
```

The LLM sees this in context. That's why "*the same data*" in the user's request resolves to the right table and column — the LLM just copies what the pie chart is using.

This function reads from `visual.query.queryState` (the modern PBIR location), unwraps any `Sum(...)` / `Avg(...)` aggregation wrappers from `queryRef`, and emits role=field pairs. There used to be a bug here where it read from `vis.projections` (a key that doesn't exist in modern PBIR) — that's been fixed.

### Step 8 — Build the new visual

**File:** `src/report_editor/service.py:1096`
**Function:** `ReportEditorService.create_visual`

This is the heart of chart creation. It:

1. Normalizes the visual type string — `"bar chart"`, `"clustered bar chart"`, `"barchart"` all become `"clusteredBarChart"`.
2. Resolves the target page and table from the project.
3. Builds the `query.queryState` projection dict from the supplied `fields={"category": "DoctorName", "y": "ExperienceYears"}`.
4. Wraps numeric fields in a `Sum(...)` aggregation by default (you can override with explicit `agg=` syntax).
5. Generates a unique 20-char hex visual ID and computes a non-overlapping grid position next to existing visuals.
6. Writes `definition/pages/{pid}/visuals/{vid}/visual.json` with schema `2.8.0`, the `position` block, the `visual` block (visualType, query, drillFilterOtherVisuals, objects), and an empty `filterConfig`.
7. Optionally applies brand styling from `dashboard_guidelines/` if a style is passed in.

The output is a dict with `visual_type`, `page_name`, `visual_id`, and `path` for the caller to log and the QC step to verify.

### Step 9 — Theme handling

**File:** `src/report_editor/service.py:1346`
**Function:** `ReportEditorService.write_report_theme` (static)

For modern PBIR reports, this function early-returns. The reason is subtle: we used to inject a top-level `theme` property into `report.json`, but Fabric's modern PBIR schema (3.2.0) rejects unknown top-level properties:

> *"Property 'theme' has not been defined and the schema does not allow additional properties."*

So for modern PBIR we leave `report.json` alone. For legacy PBIR we still write `theme.json` and reference it from `report.json`. The detection logic:

```python
if (report_root / 'definition' / 'report.json').exists():
    rj = json.loads(...)
    if 'sections' not in rj:
        return  # modern PBIR — nothing to do
# legacy path continues...
```

### Step 10 — Sync pages back to report.json

**File:** `src/teams/services.py:2216`
**Function:** `_sync_pages_to_report_json` (static)

For legacy PBIR, this function reads the PBIP page directories and rewrites `report.json.sections[].visualContainers[]` from them. It's the inverse of `_ensure_report_pages`.

For modern PBIR, **it is a no-op** — early returns at the top after detecting the modern format. This used to be a destructive bug: the old code would (1) read PBIP visuals from `definition/pages/`, (2) write them as legacy `sections`, (3) **delete the `definition/pages/` directory**, and (4) push a broken hybrid up to Fabric. That bug is fixed; the modern PBIR detection is the fix.

### Step 11 — Collect the parts list

**File:** `src/teams/services.py:2321`
**Function:** `_collect_fabric_parts` (static)

Walks the temp directory recursively and produces the same `[{path, payload, payloadType}]` shape that we received in step 4, with every file base64-encoded. This is what we send back to `updateDefinition`.

### Step 12 — Push to Fabric

**File:** `src/teams/graph_client.py:684`
**Function:** `push_fabric_item_definition`

POSTs to `/v1/workspaces/{ws}/reports/{rid}/updateDefinition` with `{"definition": {"parts": [...]}}`. Almost always returns 202 with a Location header for an async operation. The `_poll_fabric_write_operation` helper (same file, ~line 727) polls every 3 seconds until the status reaches `succeeded` or `completed`, and **propagates errors back to the caller** — earlier the code swallowed them, so a failed push looked successful at the API layer. Fixed.

### Step 13 — Quality control verification

**File:** `src/teams/services.py:1816`
**Function:** `_quality_control_visual`

After the push succeeds, we sleep **2 seconds** to give Fabric's backend a moment to commit, then re-pull the report and confirm the new visual is really there. The QC scan walks every modern PBIR `visual.json` file, matches on `visualType`, and verifies that `query.queryState` is non-empty.

If verification passes, the bot sends a `✅ Quality check passed` message. If it fails or the re-pull errors, the user sees a `⚠️ QC Warning` with the reason — but the warning **does not roll back** the push. The push either succeeded or failed independently; QC is a sanity check, not a transaction.

---

## 4. Anatomy of a modern PBIR `visual.json`

This is what a single visual looks like on disk after `create_visual` writes it:

```json
{
  "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.8.0/schema.json",
  "name": "97172caa2b8c55b30e64",
  "position": {
    "x": 520, "y": 16,
    "width": 480, "height": 360,
    "z": 1, "tabOrder": 1
  },
  "visual": {
    "visualType": "clusteredBarChart",
    "query": {
      "queryState": {
        "Category": {
          "projections": [
            {
              "field": {
                "Column": {
                  "Expression": { "SourceRef": { "Entity": "DimDoctor" } },
                  "Property": "DoctorName"
                }
              },
              "queryRef": "DimDoctor.DoctorName",
              "nativeQueryRef": "DoctorName",
              "active": true
            }
          ]
        },
        "Y": {
          "projections": [
            {
              "field": {
                "Aggregation": {
                  "Expression": {
                    "Column": {
                      "Expression": { "SourceRef": { "Entity": "DimDoctor" } },
                      "Property": "ExperienceYears"
                    }
                  },
                  "Function": 0
                }
              },
              "queryRef": "Sum(DimDoctor.ExperienceYears)",
              "nativeQueryRef": "Sum of ExperienceYears"
            }
          ]
        }
      },
      "sortDefinition": { "sort": [], "isDefaultSort": true }
    },
    "drillFilterOtherVisuals": true,
    "objects": { "title": [{ "properties": { "show": { "expr": { "Literal": { "Value": "true" } } } } }] }
  },
  "filterConfig": { "filters": [] }
}
```

Key things to know:

| Path | Meaning |
|------|---------|
| `name` | The visual ID. Random 20-char hex. Must be unique within the page. |
| `position` | x/y/width/height in report pixels. `z` and `tabOrder` set draw order. |
| `visual.visualType` | The type string Power BI knows: `pieChart`, `clusteredBarChart`, `lineChart`, `card`, `table`, `slicer`, etc. |
| `visual.query.queryState` | The field bindings, keyed by **role** (Category, Y, Series, Values, etc.) |
| `field.Column` | Direct column reference. `Expression.SourceRef.Entity` = table, `Property` = column. |
| `field.Aggregation` | Wraps a column with an aggregation function. `Function: 0` is `Sum`, `1` is `Avg`, `2` is `Min`, `3` is `Max`, `4` is `Count`, `5` is `CountNonNull`. |
| `queryRef` | Human-readable label like `Sum(Table.Column)`. The LLM and our `_summarise_existing_visuals` both read this. |

---

## 5. Modern PBIR vs legacy PBIR — why the code branches

Fabric reports come in two formats and the code has to handle both because legacy reports exist in customer workspaces.

|  | Modern PBIR (3.2.0) | Legacy PBIR |
|---|---|---|
| `report.json` location | `definition/report.json` | root `report.json` |
| Schema | `https://...report/definition/3.2.0/schema.json` | `https://...report/1.0/schema.json` |
| `sections` key in `report.json` | **Absent** | Present (array of pages) |
| Visuals stored as | One file per visual at `definition/pages/{pid}/visuals/{vid}/visual.json` | Stringified `config` and `query` JSON inside `report.json.sections[].visualContainers[]` |
| Theme | `definition/report.json.themeCollection` | Top-level `theme` property + `theme.json` file |
| Pages metadata | `definition/pages/pages.json` + per-page `page.json` | Inferred from `sections[]` |

**Detection** — the code checks for the *absence* of `sections` in `report.json`:

```python
modern_report_json = report_dir / 'definition' / 'report.json'
if modern_report_json.exists():
    rj = json.loads(modern_report_json.read_text())
    is_modern_pbir = 'sections' not in rj
```

The xzy report is modern PBIR (schema 3.2.0). Most Fabric reports created in the last year will be.

---

## 6. Hardening lessons learned the hard way

Things that broke in production and how they were fixed. Read this before adding new code to the chart pipeline.

### 6.1 — `_sync_pages_to_report_json` was destroying modern PBIR reports

**Symptom:** Push appeared to succeed but the new bar chart never showed up in Fabric. Verification re-pull showed only the original pie chart.

**Root cause:** The function read PBIP visuals from `definition/pages/`, wrote them as legacy `report.json.sections[].visualContainers`, then **deleted the `definition/pages/` directory**. It pushed a broken hybrid (modern schema 3.2.0 `report.json` + legacy `sections` key + no pages directory). Fabric silently discarded the invalid sections.

**Fix:** Detect modern PBIR at the top of the function and early-return. (`services.py:2216`)

### 6.2 — Push errors were silently swallowed

**Symptom:** A failed push returned `None` (success) to the caller.

**Root cause:** `push_fabric_item_definition` polled the async operation but ignored the polling helper's return value entirely. Any non-200 status from the operation was lost.

**Fix:** Capture the polling helper result and propagate it:

```python
err = self._poll_fabric_write_operation(token, location)
if err:
    return f'Fabric updateDefinition operation failed: {err}'
```

### 6.3 — `_summarise_existing_visuals` read the wrong key

**Symptom:** LLM picked the wrong fields for new visuals because it never saw the existing ones. User saw "Fields: Category=Date" when they expected `DoctorName`.

**Root cause:** The function read `vis.projections` — which doesn't exist in modern PBIR. It should have read `vis.query.queryState`.

**Fix:** Read from `query.queryState` and unwrap `Sum(...)` aggregation prefixes from `queryRef` so the LLM sees the bare column name.

### 6.4 — Top-level `theme` property rejected by schema

**Symptom:** Push failed with `Property 'theme' has not been defined and the schema does not allow additional properties. Path 'theme', line 83, position 10`.

**Root cause:** `write_report_theme` injected a top-level `theme` key into modern PBIR `report.json`. The 3.2.0 schema only allows `themeCollection`, not `theme`.

**Fix:** Skip `write_report_theme` entirely for modern PBIR. Modern reports already have themes via `definition/report.json.themeCollection`.

### 6.5 — `ConnectionResetError(104, 'Connection reset by peer')` after push

**Symptom:** Push succeeded, bar chart was committed in Fabric, but the QC verification immediately after returned a connection-reset warning.

**Root cause:** The QC step pulls the report back from Fabric immediately after the long-running write operation completes. Fabric's frontend had closed the keep-alive socket server-side by then. Python's `requests` library reused the dead socket on the next call → RST.

**Fix:** Three-part defense in `pull_fabric_item_definition` and `_poll_fabric_operation`:

1. **Fresh `requests.Session()` per call** (no `requests.post(...)` at module level).
2. **`Connection: close` header** to disable HTTP keep-alive at the protocol level.
3. **4-attempt retry with exponential backoff** (1s, 2s, 4s) for `ConnectionError`, `ChunkedEncodingError`, `Timeout`, and 5xx responses.

Plus a 2-second grace delay before the QC pull in `_quality_control_visual` to give Fabric's backend a beat to commit.

### 6.6 — Visual schema version mismatch

**Symptom:** New visuals created with `create_visual` weren't editable in Power BI Desktop after pushing back through Fabric.

**Root cause:** `create_visual` wrote schema `2.6.0`. The actual current schema for `definition/pages/{pid}/visuals/{vid}/visual.json` is `2.8.0`.

**Fix:** Bumped the schema reference at `service.py:1234` to `2.8.0`.

---

## 7. Testing the pipeline locally

The chart pipeline can be tested end-to-end without going through Teams or Azure. Three scripts in `tools/dev-tests/` are the entry points:

| Script | Purpose |
|--------|---------|
| `tools/dev-tests/verify-xzy.py` | Pull the xzy test report and list its visuals + projections. Use this to check current state. |
| `tools/dev-tests/reset-xzy.py` | Remove the bar chart from xzy, leaving only the pie chart. Use this between test runs to start clean. |
| `tools/dev-tests/test-xzy-flow.py` | Full end-to-end: pull → hydrate → `create_visual` → sync → collect → push → re-pull verify. The fastest way to iterate on a code change. |

All three use `az account get-access-token --resource https://api.fabric.microsoft.com` to authenticate, so you must be logged in via `az login` with an account that has access to the test workspace.

**Workspace and report IDs** (set at the top of each script):

```python
WORKSPACE = "8c594253-020c-423a-b4b4-d57c9c2906d5"
REPORT_ID = "42e95ec3-3d10-414a-aa86-26fd760b9213"
```

**Typical iteration loop:**

```bash
python tools/dev-tests/verify-xzy.py        # see current state
python tools/dev-tests/reset-xzy.py         # remove existing bar chart
python tools/dev-tests/test-xzy-flow.py     # run the pipeline; success or failure prints inline
python tools/dev-tests/verify-xzy.py        # confirm the bar chart is in Fabric
```

The `tools/dev-tests/test-xzy-flow.py` script imports `ReportEditorService` and `ServiceRunner` directly, so any change to those modules is picked up on the next run with no rebuild.

---

## 8. Adding a new visual type

If you want to add support for, say, a `donutChart`, here's the full checklist:

1. **`ReportEditorService.create_visual`** at `src/report_editor/service.py:1096` — add the new type to the `_VISUAL_TYPE_ALIASES` dict so `"donut chart"` and `"donut"` both resolve to `"donutChart"`. Make sure the role mapping (Category, Values, etc.) is correct for that visual type — Power BI's role names differ between visuals (e.g., pie uses `Category`+`Y`, table uses `Values`).
2. **Default styling** in the same function — set sensible default width/height for the new type (e.g., 480×360 for charts, 240×120 for cards).
3. **`MessageRouter._try_direct_visual_action`** at `src/teams/message_router.py:237` — add the type to the regex pattern if you want the fast path to recognize it without an LLM call.
4. **`_quality_control_visual`** at `src/teams/services.py:1816` — no change needed. It scans by `visualType` string and any new type will be matched as long as `create_result['visual_type']` matches what's in the file.
5. **Test it** — copy `tools/dev-tests/test-xzy-flow.py`, change the `visual_type` argument in the `editor.create_visual(...)` call, and run it against a clean xzy report.
6. **Document it** — add a row to the visual type table below.

### Supported visual types (current)

| User says | Resolves to | Default size |
|-----------|-------------|--------------|
| pie chart, pie | `pieChart` | 480×360 |
| bar chart, clustered bar chart, barchart | `clusteredBarChart` | 480×360 |
| column chart, clustered column | `clusteredColumnChart` | 480×360 |
| line chart | `lineChart` | 600×360 |
| area chart | `areaChart` | 600×360 |
| card, kpi card | `card` | 240×120 |
| table | `tableEx` | 600×360 |
| matrix | `pivotTable` | 600×360 |
| slicer | `slicer` | 240×360 |

Check `_VISUAL_TYPE_ALIASES` in `service.py` for the canonical, up-to-date list.

---

## See also

- [docs/ARCHITECTURE.md](../ARCHITECTURE.md) — full system architecture and package map
- [docs/BIBLE.md](../BIBLE.md) — operator's bible with the full Fabric edit lifecycle
- [docs/guides/pbip_editing.md](pbip_editing.md) — lower-level PBIP file format reference
- [docs/guides/dashboard_guidelines/](dashboard_guidelines/) — brand styling rules applied to new visuals
- [docs/DEPLOYMENT.md](../DEPLOYMENT.md) — how to roll a code change to the live container app
