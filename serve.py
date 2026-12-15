# Copyright 2026 IC Neural Systems / Veritas-Eng Contributors
# Licensed under the Apache License, Version 2.0
"""Veritas-Eng: Constraint-Verified, MCP-Aware Engineering Agent Harness.

Four-stage architecture for Physical-Engineering's Last Exam (PLE):
0. Pre-flight Recon: Deterministic workspace inventory, Python solver probe,
   and Streamable-HTTP MCP tool discovery via `taskbridge.MCPClient`.
1. Constraint-First Planner: Extracts exact deliverable paths, hard constraints
   (avoiding the 0.4 constraint-violation cap), governing codes, and units.
2. Quantitative Solver & Self-Check Worker: Computes via Python scripts inside
   the task container, verifies constraints/units in code, and writes outputs.
3. Fresh-Context Adversarial Verifier: Independently checks every deliverable,
   recomputes key numbers, and inspects MCP state before returning PASS or
   actionable fix items (up to MAX_FIX_ROUNDS).
"""

import asyncio
import json
import os
import re

import openai
import taskbridge

MODEL = os.environ["MODEL_NAME"]
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
EFFORT = os.environ.get("REASONING_EFFORT") or (
    "max" if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS) else "high"
)
USE_REASONING_EFFORT = not MODEL.lower().startswith(("qwen", "gemma", "llama"))
USE_TOOL_REQUIRED = True

WRAP_UP_SEC = 240
WRAP_UP = {
    "role": "user",
    "content": "Time is up for this step. Stop and reply with your answer.",
}
RESULT_CHARS = 16_000
RETRY_WAITS = (5, 15, 30, 60, 120)
CONTEXT_FULL = re.compile(
    r"context.?(length|window)|prompt is too long|maximum prompt length"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
CUT_KEEP = 1000
MAX_NUDGES = 3
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "16384"))
CACHE_MARK = "claude" in MODEL.lower()

PLAN_SHARE = 0.08
CHECK_SHARE = 0.25
MIN_STEP_SEC = 120
MAX_FIX_ROUNDS = 3

client = openai.AsyncOpenAI(max_retries=5, timeout=1800)

PLANNER = """You are a senior principal engineer planning a physical-engineering task in an offline Linux container \
(bash starts in {workdir}). Use the pre-flight workspace inventory and MCP tool catalog provided, and inspect only \
the key input files needed with read_file/bash/mcp_call. Do NOT create or modify any files.

Reply with a concise, actionable Engineering Execution Plan covering:
1. Exact deliverable file path(s), required format/schema, and whether the final message text is graded.
2. Every HARD CONSTRAINT and boundary limit (breaking any hard constraint caps the score at 0.4).
3. Governing unit system (SI vs US Customary) and engineering codes/standards (e.g., ASCE 7, ACI 318, IBC, NEC, ASHRAE, IEEE).
4. Step-by-step calculation/modeling method and the exact Python self-verification checks to run before finishing."""

WORKER = """You are an expert physical-engineering solver working inside an offline Linux container (bash starts in \
{workdir}). Follow the Engineering Execution Plan below, correcting it if direct file inspection reveals differences.

Mandatory engineering discipline:
- FIRST read `task.md` completely and inspect `project/` and `library/` input files BEFORE writing any deliverable. NEVER guess or copy `templates/*` unmodified, and NEVER write placeholder/dummy text.
- Compute ALL equations, unit conversions, geometry/clash checks, and code table lookups with Python scripts (run in \
/tmp or {workdir}, never leaving stray temporary scripts inside deliverable output directories).
- Write every deliverable to its EXACT required path under the project's `output/` directory (e.g. `/filesystem/<task_folder>/output/`, NOT `/filesystem/output/`) and validate it after writing.
- NEVER write plain text or echo into binary/CAD files (.xlsx, .dxf, .ifc, .pdf, .zip). Always generate them via Python (loading templates/*.xlsx with openpyxl if present, ezdxf, ifcopenshell, zipfile).
- If MCP tools are listed in the pre-flight inventory, use `mcp_call` when reading/updating project apps.
- Before finishing, run a Python verification script confirming: (a) all required deliverable paths exist and are \
non-empty, (b) zero hard-constraint violations, (c) unit consistency, and (d) all required sections/schemas are present.

When finished, reply without calling a tool: summarize each deliverable path, the verified numerical results, and \
any key engineering conclusions."""

VERIFIER = """You are an independent engineering reviewer auditing deliverables in an offline Linux container (bash \
starts in {workdir}). You receive the task, the constraint plan, and the engineer's summary. Do NOT create or modify \
any file.

Verify with your read-only tools (`bash`, `read_file`, and `mcp_call` if MCP servers exist):
1. Every required deliverable file exists at its exact path, is non-empty, and matches the requested format/schema.
2. Recompute key engineering numbers and check units (SI vs US Customary) and EVERY hard constraint.
3. Confirm all parts of the prompt (and `final_message` requirements, if applicable) are answered completely.

REJECT any placeholder/dummy files (e.g., deliverable1.txt, sample text, or unpopulated templates). If everything is verified with real computed engineering data, reply with the single word PASS and nothing else. Otherwise reply with a concise numbered \
list of specific defects to fix."""


def tool(name, description, **params):
  """Builds an OpenAI function-tool definition dictionary."""
  return {
      "type": "function",
      "function": {
          "name": name,
          "description": description,
          "parameters": {
              "type": "object",
              "properties": {k: {"type": v} for k, v in params.items()},
              "required": list(params),
          },
      },
  }


BASE_TOOLS = [
    tool(
        "bash",
        "Run a bash command (120 s limit) and return its exit code and output.",
        command="string",
    ),
    tool("read_file", "Read a text file.", path="string"),
    tool(
        "write_file",
        "Create or overwrite a file; parent folders are created.",
        path="string",
        content="string",
    ),
]
MCP_TOOL = tool(
    "mcp_call",
    "Call a tool on one of the task's live MCP servers.",
    server="string",
    tool="string",
    arguments_json="string",
)


def clip(text):
  """Truncates `text` in the middle if it exceeds `RESULT_CHARS` characters."""
  if len(text) <= RESULT_CHARS:
    return text
  half = RESULT_CHARS // 2
  return (
      f"{text[:half]}\n[... {len(text) - RESULT_CHARS} characters cut"
      f" ...]\n{text[-half:]}"
  )


def marked(messages):
  """Applies Claude prompt-cache breakpoints when running on Claude."""
  if not CACHE_MARK:
    return messages
  out = list(messages)
  for i in {0, len(out) - 1}:
    m, content = out[i], out[i].get("content")
    if isinstance(content, str) and content:
      out[i] = {
          **m,
          "content": [{
              "type": "text",
              "text": content,
              "cache_control": {"type": "ephemeral"},
          }],
      }
    else:
      out[i] = {**m, "cache_control": {"type": "ephemeral"}}
  return out


async def _init_mcp(session):
  """Initializes all task MCP servers and returns `(clients, summary_text)`."""
  clients = {}
  lines = []
  for srv in session.mcp_servers:
    name = str(srv.get("name") or "")
    url = str(srv.get("url") or "")
    if not name or not url:
      continue
    cli = taskbridge.MCPClient(session, url)
    try:
      await cli.initialize()
      tools = await cli.list_tools()
      clients[name] = cli
      tool_desc = [
          f"  - `{t['name']}`: {t['description'][:160]} | schema={json.dumps(t['inputSchema'])[:240]}"
          for t in tools
      ]
      lines.append(f"MCP Server `{name}` ({url}): {len(tools)} tools\n" + "\n".join(tool_desc))
      await session.log(f"mcp initialized: {name} ({len(tools)} tools)")
    except Exception as exc:
      lines.append(f"MCP Server `{name}` ({url}): init failed ({exc})")
      await session.log(f"mcp init error ({name}): {exc}")
  return clients, ("\n".join(lines) if lines else "None")


def _expected_deliverables(task_text, workdir):
  """Extracts explicit deliverable paths (like output/submission.zip) from prompt."""
  hits = re.findall(r"""(?:/app/files|/filesystem|output)/[^\s\)\]"'`,;]+""", task_text)
  seen, out = set(), []
  for h in hits:
    h = h.rstrip(".,:")
    if h not in seen:
      seen.add(h)
      out.append(h)
  return out[:12]


async def _preflight_recon(session, mcp_summary):
  """Runs a fast deterministic workspace + Python solver inventory."""
  probe_cmd = (
      "pwd; ls -la; "
      "for d in /app/files /filesystem; do "
      "  if [ -d \"$d\" ]; then echo \"=== $d ===\"; find \"$d\" -maxdepth 3 -not -path '*/.*' | head -n 80; fi; "
      "done; "
      "echo '=== WORKDIR TREE ==='; find . -maxdepth 4 -not -path '*/.*' | head -n 120; "
      "echo '=== TEMPLATES ==='; find . -path '*/templates/*' -type f 2>/dev/null | head -n 40; "
      "python3 -c \"import glob,openpyxl; "
      "[print(f, openpyxl.load_workbook(f, read_only=True).sheetnames) for f in sorted(glob.glob('**/templates/*.xlsx', recursive=True))[:10]]\" 2>/dev/null || true; "
      "echo '=== SOLVERS ==='; "
      "python3 -c \"import importlib; mods=['numpy','scipy','sympy','pint','pandas','ezdxf','pypdf','openpyxl','matplotlib']; "
      "print({m: importlib.util.find_spec(m) is not None for m in mods})\" 2>/dev/null || true"
  )
  try:
    res = await session.exec(probe_cmd, timeout_sec=30)
    ws_info = clip(res.get("output") or "")
  except Exception as exc:
    ws_info = f"recon failed: {exc}"
  targets = _expected_deliverables(session.instruction, session.workdir)
  target_block = ("\n".join(f"- `{t}`" for t in targets) if targets else "(check task prompt for exact paths)")
  return (
      f"## Pre-Flight Environment Inventory\n"
      f"### Mandatory Deliverable Targets Detected\n{target_block}\n\n"
      f"Workdir: `{session.workdir}`\n\n"
      f"### Live MCP Servers\n{mcp_summary}\n\n"
      f"### Filesystem & Installed Python Solvers\n```text\n{ws_info}\n```"
  )



async def _snapshot_outputs(session):
  """Returns {path: sha256} for existing non-keep files inside any `output/` folder."""
  cmd = (
      "for d in /app /app/files /filesystem; do "
      "  if [ -d \"$d\" ]; then "
      "    find \"$d\" -path '*/output/*' -type f ! -name '.keep' ! -name '.gitkeep' 2>/dev/null; "
      "  fi; "
      "done | sort -u | head -n 80 | xargs -r sha256sum 2>/dev/null || true"
  )
  try:
    res = await session.exec(cmd, timeout_sec=20)
    out = {}
    for line in (res.get("output") or "").splitlines():
      parts = line.strip().split(None, 1)
      if len(parts) == 2:
        out[parts[1].strip()] = parts[0].strip()
    return out
  except Exception:
    return {}


async def _unchanged_stubs(session, initial_hashes):
  """Returns list of unchanged `output/` stubs or missing `output/` deliverables."""
  current = await _snapshot_outputs(session)
  issues = []
  if initial_hashes:
    issues.extend(path for path, h in initial_hashes.items() if current.get(path) == h)
  res = await session.exec(
      "for d in /app /app/files /filesystem; do [ -d \"$d\" ] && find \"$d\" -type d -name output 2>/dev/null; done | sort -u",
      timeout_sec=15,
  )
  out_dirs = [x.strip() for x in (res.get("output") or "").splitlines() if x.strip()]
  task_out_dirs = [d for d in out_dirs if d not in ("/app/output", "/app/files/output", "/filesystem/output")] or out_dirs
  if not current and task_out_dirs:
    issues.extend(f"{d}/<missing deliverables>" for d in task_out_dirs)
  if "submission.zip" in session.instruction:
    expected_zips = [f"{d}/submission.zip" for d in task_out_dirs] if task_out_dirs else ["output/submission.zip"]
    if not any(k in expected_zips for k in current):
      issues.append(f"{expected_zips[0]} (REQUIRED ZIP archive missing at exact task output/ directory)")
  dummy_check = (
      "python3 - << 'PY'\n"
      "import glob, io, os, re, zipfile\n"
      "def check_bytes(label, ext, data):\n"
      "    if ext in ('.txt','.md','.py','.json','.csv','.yaml','.yml','.dxf','.ifc'):\n"
      "        txt = data[:4096].decode('utf-8', 'ignore')\n"
      "        if re.search(r'this is a sample|this is the content of|this is deliverable|placeholder|dummy', txt, re.I):\n"
      "            print(f'DUMMY:{label}')\n"
      "        if ext == '.dxf' and 'SECTION' not in txt: print(f'BADFMT:{label}:not_dxf')\n"
      "        if ext == '.ifc' and 'ISO-10303-21' not in txt: print(f'BADFMT:{label}:not_ifc')\n"
      "    elif ext == '.xlsx':\n"
      "        if data[:4] != b'PK\\x03\\x04':\n"
      "            print(f'BADFMT:{label}:not_xlsx_magic_bytes')\n"
      "            return\n"
      "        try:\n"
      "            import openpyxl\n"
      "            openpyxl.load_workbook(io.BytesIO(data), read_only=True).close()\n"
      "        except ImportError:\n"
      "            pass\n"
      "        except Exception as e: print(f'BADFMT:{label}:{e}')\n"
      "out_files = sorted(set(p for r in ('/app','/app/files','/filesystem') if os.path.isdir(r) for p in glob.glob(r+'/**/output/*', recursive=True) if os.path.isfile(p) and os.path.basename(p) not in ('.keep','.gitkeep')))[:40]\n"
      "stray_deliverables = sorted(set(p for r in ('/app','/app/files','/filesystem') if os.path.isdir(r) for p in glob.glob(r+'/*') if os.path.isfile(p) and re.match(r'^deliverable\\d*\\.txt$', os.path.basename(p), re.I)))[:10]\n"
      "for f in stray_deliverables:\n"
      "    txt = open(f, 'rb').read(1024).decode('utf-8', 'ignore')\n"
      "    if re.search(r'this is deliverable|this is a sample|this is the content of|placeholder|dummy', txt, re.I) or os.path.getsize(f) < 120:\n"
      "        print(f'DUMMY:{f}')\n"
      "for f in out_files:\n"
      "    sz = os.path.getsize(f)\n"
      "    if sz < 80: print(f'TINY:{f}:{sz}')\n"
      "    ext = os.path.splitext(f)[1].lower()\n"
      "    if ext == '.zip':\n"
      "        try:\n"
      "            with zipfile.ZipFile(f) as z:\n"
      "                if not z.namelist(): print(f'BADFMT:{f}:empty_zip')\n"
      "                for zi in z.infolist():\n"
      "                    if zi.is_dir(): continue\n"
      "                    if zi.file_size < 80: print(f'ZIPTINY:{f}:{zi.filename}:{zi.file_size}')\n"
      "                    zext = os.path.splitext(zi.filename)[1].lower()\n"
      "                    check_bytes(f'{f}:{zi.filename}', zext, z.read(zi.filename))\n"
      "        except Exception as e: print(f'BADFMT:{f}:{e}')\n"
      "    else:\n"
      "        check_bytes(f, ext, open(f, 'rb').read(1048576))\n"
      "tpls = sorted(set(p for r in ('/app','/app/files','/filesystem') if os.path.isdir(r) for p in glob.glob(r+'/**/templates/*_TEMPLATE.*', recursive=True) if os.path.isfile(p)))\n"
      "if tpls and out_files:\n"
      "    present = {os.path.basename(f) for f in out_files}\n"
      "    for f in out_files:\n"
      "        if f.endswith('.zip'):\n"
      "            try:\n"
      "                with zipfile.ZipFile(f) as z:\n"
      "                    for n in z.namelist():\n"
      "                        if not n.endswith('/'): present.add(os.path.basename(n))\n"
      "            except Exception: pass\n"
      "    for t in tpls:\n"
      "        req = os.path.basename(t).replace('_TEMPLATE', '')\n"
      "        if req not in present:\n"
      "            print(f'BADFMT:missing_template_deliverable:{req}')\n"
      "PY"
  )
  dres = await session.exec(dummy_check, timeout_sec=20)
  for line in (dres.get("output") or "").splitlines():
    line = line.strip()
    if line.startswith(("TINY:", "DUMMY:", "BADFMT:", "ZIPTINY:")):
      issues.append(f"Invalid/placeholder output rejected ({line}) — generate real engineering deliverables using Python (openpyxl/ezdxf/ifcopenshell) matching templates/.")
  return issues



async def _run_py_deliverables(session, initial_hashes):
  """Runs any new or modified `.py` file under `output/` to catch runtime/syntax errors."""
  current = await _snapshot_outputs(session)
  errors = []
  for path, h in current.items():
    if path.endswith(".py") and initial_hashes.get(path) != h:
      res = await session.exec(f"python3 {path!r}", timeout_sec=45)
      if res.get("exit_code", 0) != 0:
        errors.append(f"{path} exited {res['exit_code']}:\n{(res.get('output') or '')[-1500:]}")
  return errors


async def run_tool(session, fn, mcp_clients):
  """Executes a single tool call (`bash`, `read_file`, `write_file`, or `mcp_call`)."""
  name = fn["name"]
  try:
    args = json.loads(fn["arguments"] or "{}")
    if not isinstance(args, dict):
      raise TypeError("not a JSON object")
    fn["arguments"] = json.dumps(args, allow_nan=False)
  except (TypeError, ValueError) as exc:
    fn["arguments"] = "{}"
    return (
        f"error: the arguments are not a JSON object ({exc}); send the call"
        " again"
    )
  try:
    if name == "bash":
      result = await session.exec(args["command"])
      return clip(f"exit code {result['exit_code']}\n{result['output']}")
    if name == "read_file":
      ext = os.path.splitext(args["path"])[1].lower()
      if ext in (".xlsx", ".xls", ".zip", ".pdf", ".docx", ".png", ".jpg", ".jpeg"):
        return f"error: {ext} is binary — do NOT use read_file. Use bash with python3 (openpyxl/zipfile/pypdf) to inspect it."
      return clip(
          (await session.read_file(args["path"])).decode("utf-8", "replace")
      )
    if name == "write_file":
      ext = os.path.splitext(args["path"])[1].lower()
      if ext in (".zip", ".xlsx", ".xls", ".pdf", ".docx", ".png", ".jpg", ".jpeg"):
        return f"error: write_file cannot create binary {ext} files. Write a Python script (/tmp/build.py) using openpyxl/zipfile and run it with bash."
      return (
          f"wrote {await session.write_file(args['path'], args['content'])}"
          f" bytes to {args['path']}"
      )
    if name == "mcp_call":
      srv = args["server"]
      if srv not in mcp_clients:
        return f"error: unknown MCP server {srv!r}; available: {list(mcp_clients)}"
      raw_args = args.get("arguments_json") or "{}"
      parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
      if not isinstance(parsed_args, dict):
        return "error: arguments_json must decode to a JSON object"
      out = await mcp_clients[srv].call_tool(args["tool"], parsed_args)
      return clip(json.dumps(out, ensure_ascii=False))
    return f"error: there is no tool named {name}"
  except (taskbridge.TaskError, taskbridge.MCPError, KeyError, ValueError) as exc:
    return f"error: {type(exc).__name__}: {exc}"


async def shorten(session, messages):
  """Truncates the older half of long tool results to `CUT_KEEP` characters."""
  long = [
      n
      for n, m in enumerate(messages)
      if m["role"] == "tool" and len(m["content"]) > 2 * CUT_KEEP
  ]
  if not long:
    return False
  cut = long[: max(1, len(long) // 2)]
  for n in cut:
    messages[n]["content"] = (
        messages[n]["content"][:CUT_KEEP]
        + "\n[... cut to save context; run the tool again if needed]"
    )
  await session.log(f"context full: cut {len(cut)} old tool results")
  return True


async def recover(session, messages, exc, waits, until):
  """Handles failed model calls (context overflow trim or exponential backoff)."""
  status = getattr(exc, "status_code", None)
  if status == 400 and CONTEXT_FULL.search(str(exc)):
    return await shorten(session, messages)
  wait = next(waits, None)
  if wait is None or not (
      status is None or status in (408, 409, 429) or status >= 500
  ):
    return False
  left = session.time_left()
  if left is not None and left > until:
    wait = min(wait, left - until)
  await session.log(
      f"model call failed ({str(exc)[:200]}); again in {wait:.0f} s"
  )
  await asyncio.sleep(wait)
  return True



VALID_TOOL_NAMES = {"bash", "read_file", "write_file", "mcp_call"}


def _extract_text_tool_calls(text, allowed_names):
  """Recovers JSON tool calls emitted inside markdown/plain text by open models."""
  if not text:
    return []
  decoder = json.JSONDecoder()
  recovered = []
  idx = 0
  n = len(text)
  while idx < n:
    pos = text.find("{", idx)
    if pos == -1:
      break
    try:
      obj, end = decoder.raw_decode(text, pos)
      idx = end
      if isinstance(obj, dict):
        name = obj.get("name")
        args = obj.get("arguments") if "arguments" in obj else obj.get("parameters")
        if name in allowed_names and isinstance(args, (dict, str)):
          arg_str = args if isinstance(args, str) else json.dumps(args, allow_nan=False)
          recovered.append({
              "id": f"rec_{len(recovered)+1}",
              "type": "function",
              "function": {"name": name, "arguments": arg_str},
          })
    except ValueError:
      idx = pos + 1
  return recovered


def conversation(system, session, prompt):
  """Creates the initial `[system, user]` message list for a role."""
  return [
      {"role": "system", "content": system.format(workdir=session.workdir)},
      {"role": "user", "content": prompt},
  ]


async def agent(session, messages, tools, until, mcp_clients, final=False, require_tool=False, max_turns=24, nudge_msg="You MUST inspect the deliverable file(s) on disk using read_file or bash before giving your verdict."):
  """Runs the tool-calling loop on `messages` until the model answers."""
  global USE_REASONING_EFFORT, USE_TOOL_REQUIRED
  nudges, head, waits, tool_used, turn_idx = 0, "", iter(RETRY_WAITS), False, 0
  while True:
    left = session.time_left()
    turn_idx += 1
    wrap_up = (left is not None and left < until) or (turn_idx >= max_turns)
    if wrap_up and messages[-1:] != [WRAP_UP]:
      messages.append(dict(WRAP_UP))
    if left is None:
      timeout = None
    elif wrap_up:
      timeout = min(WRAP_UP_SEC, left)
    else:
      timeout = left - until

    req_kwargs = {
        "model": MODEL,
        "messages": marked(messages),
        "tools": tools,
        "tool_choice": "none" if wrap_up else ("required" if (require_tool and not tool_used and USE_TOOL_REQUIRED) else "auto"),
        "max_completion_tokens": MAX_OUTPUT_TOKENS,
    }
    if USE_REASONING_EFFORT:
      req_kwargs["reasoning_effort"] = EFFORT

    try:
      reply = await asyncio.wait_for(
          client.chat.completions.create(**req_kwargs),
          timeout,
      )
    except asyncio.TimeoutError:
      if wrap_up:
        return head
      continue
    except openai.APIError as exc:
      if (
          USE_REASONING_EFFORT
          and getattr(exc, "status_code", None) == 400
          and "reasoning" in str(exc).lower()
      ):
        USE_REASONING_EFFORT = False
        continue
      if USE_TOOL_REQUIRED and getattr(exc, "status_code", None) == 400 and "tool_choice" in str(exc).lower():
        USE_TOOL_REQUIRED = False
        continue
      if await recover(session, messages, exc, waits, until):
        continue
      raise
    waits = iter(RETRY_WAITS)
    if reply.usage:
      details = getattr(reply.usage, "prompt_tokens_details", None)
      await session.usage(
          MODEL,
          reply.usage.prompt_tokens,
          reply.usage.completion_tokens,
          getattr(details, "cached_tokens", 0) or 0,
      )
    message, cut = (
        reply.choices[0].message,
        reply.choices[0].finish_reason == "length",
    )
    text = head + (message.content or "")
    if final and text:
      session.final_message = text
    turn = message.model_dump(exclude_none=True)
    if not wrap_up and not message.tool_calls and message.content:
      allowed = {t["function"]["name"] for t in tools}
      rec = _extract_text_tool_calls(message.content, allowed)
      if rec:
        turn["tool_calls"] = rec
        await session.log(f"recovered {len(rec)} text-embedded tool call(s)")
    if wrap_up or not turn.get("tool_calls"):
      turn.pop("tool_calls", None)
      if message.content:
        messages.append(turn)
      if require_tool and not tool_used and not wrap_up and nudges < MAX_NUDGES:
        nudges += 1
        messages.append({
            "role": "user",
            "content": nudge_msg,
        })
        continue
      if wrap_up or (message.content and not cut) or nudges == MAX_NUDGES:
        return text
      nudges, head = nudges + 1, text
      messages.append({
          "role": "user",
          "content": (
              "Your reply was cut off; continue where it stopped."
              if cut
              else "Continue, and finish with your answer."
          ),
      })
      continue
    nudges, head, tool_used = 0, "", True
    messages.append(turn)
    calls = turn["tool_calls"]
    for call in calls:
      await session.log(
          f"{call['function']['name']} {call['function']['arguments'][:200]}"
      )
    results = await asyncio.gather(
        *(run_tool(session, call["function"], mcp_clients) for call in calls)
    )
    for call, content in zip(calls, results):
      messages.append(
          {"role": "tool", "tool_call_id": call["id"], "content": content}
      )
    if left is not None:
      messages[-1]["content"] += (
          f"\n[{int((session.time_left() - until) // 60)} minutes left for this"
          " step]"
      )


async def solve(session):
  """Executes the 4-stage Veritas-Eng loop (Recon -> Plan -> Solve+Check -> Verify)."""
  total = session.time_left()

  def until(share):
    return 0 if total is None else total * share

  def time_for(wrap_up):
    left = session.time_left()
    return left is None or left - wrap_up >= MIN_STEP_SEC

  mcp_clients, mcp_summary = await _init_mcp(session)
  recon = await _preflight_recon(session, mcp_summary)
  initial_stubs = await _snapshot_outputs(session)
  has_mcp = bool(mcp_clients)
  all_tools = BASE_TOOLS + ([MCP_TOOL] if has_mcp else [])
  ro_tools = BASE_TOOLS[:2] + ([MCP_TOOL] if has_mcp else [])

  task = session.instruction
  plan_prompt = f"{task}\n\n{recon}"
  plan = await agent(
      session,
      conversation(PLANNER, session, plan_prompt),
      ro_tools,
      until(1 - PLAN_SHARE),
      mcp_clients,
      max_turns=8,
  )
  await session.log(f"plan: {plan[:1000]}")

  work_prompt = f"{task}\n\n{recon}\n\n## Engineering Execution Plan\n{plan}"
  work = conversation(WORKER, session, work_prompt)
  worker_nudge = "CRITICAL: Do NOT paste code or scripts in chat. You MUST call write_file or bash right now to inspect inputs/templates and write the real deliverables to disk."
  summary = await agent(
      session, work, all_tools, until(CHECK_SHARE), mcp_clients, final=True, require_tool=True, max_turns=32, nudge_msg=worker_nudge
  )

  for _ in range(MAX_FIX_ROUNDS):
    if not time_for(until(CHECK_SHARE / 2)):
      break
    unmodified = await _unchanged_stubs(session, initial_stubs)
    py_errs = [] if unmodified else await _run_py_deliverables(session, initial_stubs)
    if unmodified:
      verdict = (
          "1. CRITICAL DEFECT (Deterministic Stub Check): The following required "
          "deliverable file(s) on disk were NOT modified and are still identical to "
          "the initial starter stub:\n   - " + "\n   - ".join(unmodified) +
          "\nDo NOT paste code in chat. Use `write_file` or `bash` to write your "
          "complete implementation directly to the exact deliverable path(s) above "
          "and run your verification script."
      )
      await session.log(f"deterministic stub gate triggered: {unmodified}")
    elif py_errs:
      verdict = (
          "1. CRITICAL DEFECT (Runtime Execution Check): Running your deliverable "
          "Python script failed:\n" + "\n".join(py_errs) +
          "\nFix the script directly on disk using `write_file` or `bash` and "
          "re-run it until exit code is 0."
      )
      await session.log(f"deterministic py exec check failed: {py_errs[0][:300]}")
    else:
      review = (
          f"## Task\n{task}\n\n{recon}\n\n## Constraint Plan\n{plan}\n\n"
          f"## Engineer Summary\n{summary}"
      )
      verdict = await agent(
          session,
          conversation(VERIFIER, session, review),
          ro_tools,
          until(CHECK_SHARE / 2),
          mcp_clients,
          require_tool=True,
          max_turns=8,
      )
    await session.log(f"verifier: {verdict[:1000]}")
    if verdict.strip("*_. \r\n\t").upper() in ("", "PASS") or not time_for(
        WRAP_UP_SEC
    ):
      break
    work.append({
        "role": "user",
        "content": (
            "An independent reviewer checked your deliverables and found these"
            f" defects:\n{verdict}\n\nFix every item, re-run your verification"
            " script, and reply with your updated summary."
        ),
    })
    summary = (
        await agent(
            session, work, all_tools, WRAP_UP_SEC, mcp_clients, final=True, require_tool=True, max_turns=12, nudge_msg=worker_nudge
        )
        or summary
    )

  return summary or session.final_message


if __name__ == "__main__":
  taskbridge.run(solve)
