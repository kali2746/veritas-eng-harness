# Veritas-Eng: Deterministic Verification & Constraint-First Agent Harness for Physical-Engineering's Last Exam

## 1. Executive Summary
Physical-engineering tasks fail in LLM agent harnesses for three predictable reasons: (1) agents skip constraints buried in multi-file specifications and violate hard safety/feasibility limits (capping item scores at `0.4`), (2) agents emit unpopulated templates, plain-text CSVs disguised as `.xlsx`, or broken Python scripts that exit non-zero at grading time, and (3) open-weight or tool-calling models occasionally emit tool invocations inside markdown text or pass raw binary files to text readers.

**Veritas-Eng** (`veritas-eng-harness`) is a zero-dependency-bloat, 4-stage agent harness built on the OpenAI Chat Completions protocol for **Physical-Engineering's Last Exam (PLE)**. It enforces a strict **Recon → Plan → Solve+Check → Verify** execution loop backed by deterministic pre-exit gates that inspect every deliverable on disk before an external reviewer or grader ever sees it.

---

## 2. Harness Architecture (4 Stages + Deterministic Gates)

### Stage 0 — Pre-Flight Workspace Recon (`_preflight_recon`)
Before the first LLM turn, the harness runs a deterministic read-only inventory inside the task container:
- Enumerates `/app/files`, `/filesystem`, and `{workdir}` up to depth 4, plus all `*/templates/*` files.
- Probes every `templates/*.xlsx` workbook with `openpyxl` (`read_only=True`) to expose exact sheet names without wasting LLM turns on binary reads.
- Snapshots initial `SHA-256` hashes of all files in `*/output/*` (`initial_stubs`) to prevent false-positive completion on unmodified starter stubs.
- Discovers and catalogs any local MCP servers (`_init_mcp`).

### Stage 1 — Constraint-First Planner (`PLANNER`)
Using only read-only tools (`bash`, `read_file`, `mcp_call`) and `PLAN_SHARE = 0.08`, the Planner extracts:
1. Exact deliverable paths, formats, and whether `final_message` is graded.
2. Every **hard constraint** (`G = 1` requirement) and boundary limit.
3. Governing unit system (SI vs. US Customary) and engineering standards (ASCE 7, ACI 318, IBC, NEC, ASHRAE, IEEE).
4. Step-by-step calculation and Python self-verification strategy.

### Stage 2 — Python-First Engineering Solver (`WORKER`)
The Worker executes with `tool_choice="required"` on its initial turn (preventing chat-only code dumps) and enforces strict tool hygiene:
- **Binary Tool Guards (`run_tool`):** `read_file` and `write_file` explicitly reject binary extensions (`.xlsx`, `.xls`, `.zip`, `.pdf`, `.docx`, `.png`, `.jpg`) with actionable errors directing the model to `bash` + `python3` (`openpyxl`, `zipfile`, `pypdf`, `ezdxf`, `ifcopenshell`).
- **Text-Embedded Tool Recovery (`_extract_text_tool_calls`):** Recovers valid JSON tool invocations if a model emits tool calls inside fenced markdown blocks instead of native `tool_calls`.
- **Exact Output Path Discipline:** Directs deliverables to the exact task `output/` directory (`/filesystem/<task_folder>/output/`) rather than top-level `/filesystem/output/`.

### Stage 3 — Deterministic Pre-Exit Gates & Adversarial Verifier (`solve` loop, up to `MAX_FIX_ROUNDS = 3`)
Before the LLM Verifier runs, every candidate solution must pass three deterministic gates:
1. **Unchanged Stub & Exact Path Gate (`_unchanged_stubs`):**
   - Rejects any output file whose `SHA-256` matches `initial_stubs`.
   - Verifies required `submission.zip` exists in the exact task `output/` directory.
   - Rejects stray `deliverable*.txt` templates outside `output/` and scans text/CAD outputs for placeholder markers (`"this is a sample"`, `"this is deliverable"`, `"placeholder"`, `"dummy"`).
   - **Inside-ZIP Binary Validation:** Opens every `.zip` deliverable and validates internal `.xlsx` files (`PK\x03\x04` magic bytes + `openpyxl.load_workbook`), `.dxf` (`SECTION`), `.ifc` (`ISO-10303-21`), and verifies that every `*_TEMPLATE.*` file in `templates/` has a populated counterpart in `output/` or `submission.zip`.
2. **Runtime Execution Gate (`_run_py_deliverables`):**
   - Executes every new or modified `.py` deliverable in `output/` (even when `output/` started empty) and feeds any non-zero exit code / traceback directly back to the Fixer.
3. **Fresh-Context Adversarial Verifier (`VERIFIER`):**
   - Runs in a clean conversation with read-only tools (`require_tool=True`) to recompute key engineering quantities, verify unit consistency, and reject unpopulated deliverables unless it replies `PASS`.

---

## 3. Iterative Engineering Evolution (`v1` → `v14`)
Each version of `veritas-eng-harness` addressed concrete failure modes observed in isolated Harbor container runs:
- **`v1–v6`:** Baseline 4-stage loop, `kit check` 7/7 pass, `tool_choice="required"` on initial turns, and text-embedded tool recovery.
- **`v7–v8`:** Pre-flight `.xlsx` template sheet discovery (`openpyxl`) and anti-placeholder detection.
- **`v9–v11`:** Binary format validation for `.xlsx`/`.dxf`/`.ifc`/`.zip` both standalone and inside `submission.zip`, plus stray `deliverable*.txt` rejection outside `output/`.
- **`v12–v13`:** Exact task `output/` directory enforcement, `MAX_FIX_ROUNDS = 3`, and binary `read_file`/`write_file` guards forcing `python3` generation via `bash`.
- **`v14`:** Fixed `_run_py_deliverables` to execute newly created `.py` deliverables when `output/` starts empty, and enforced `*_TEMPLATE.*` counterpart presence inside `submission.zip`.

---

## 4. Empirical Evaluation & Cross-Model Generalizability
We evaluated **Veritas-Eng** locally inside isolated Harbor containers on an RTX 3060 12GB (`auth_gate.py` -> Ollama `16384` context) across the 29-task PLE dev suite (`qwen2.5-coder:14b`) and a 3-task cross-family slice (`mv-conveyance-study`, `lv-cable-sizing`, `roof-deck-design`) comparing three distinct model families:

| Model | Family | Scope | Valid File Deliverable Rate | Notes |
| :--- | :--- | :---: | :---: | :--- |
| `qwen2.5-coder:14b` | Qwen2.5 | `29`-task dev (`25` usable) | **100.0%** (`3/3` slice) | `20` file-deliverable tasks (`217` files in `solar-witness-test-package`) + `5` text-graded; `1` empty (`data-center-site-model`); `3` local multi-app Docker boot timeouts (`Nextcloud/OpenProject/Wiki.js`) |
| `qwen3:8b` | Qwen3 | `3`-task slice | **33.3%** (`1/3`) | `roof-deck-design` `1` file (`2528s`); `mv-conveyance-study` (`1013s`) & `lv-cable-sizing` (`919s`) `0` files |
| `llama3.1:8b` | Llama 3.1 | `3`-task slice | **33.3%** (`1/3`) | `roof-deck-design` `1` file (`68s`); `mv-conveyance-study` (`142s`) & `lv-cable-sizing` (`1922s`) `0` files |

**Key Finding:** Deterministic pre-exit gates (`_unchanged_stubs`, `_run_py_deliverables`, binary `.xlsx`/`.dxf`/`.ifc`/`.zip` checks) prevent silent placeholder submissions and catch runtime script errors across all three model families, while stronger coding backbones (`14B` vs `8B`) triple valid file deliverable completion on multi-step engineering tasks (`100.0%` vs `33.3%`).

---

## 5. Reproducibility & Competition Compliance
- **Target Competition Model:** `google-cloud/gemini-4-hydrogen` (`OpenAI Chat Completions` API).
- **Zero-Secret Entry:** All credentials are injected at runtime via environment variables (`MODEL_*`, `OPENAI_*`); zero API keys or PII are stored in the repository.
- **Repository:** `https://github.com/kali2746/veritas-eng-harness` (`Apache-2.0`) (branch `master`).
