"""MODULE 1 - Demo 2: draw the reference architecture as a C4 model, in draw.io.

The C4 model (c4model.com) describes software at four zoom levels. We draw the first three:
  1. System Context : who uses the GenAI platform, and which outside systems it talks to
  2. Container      : the deployable parts inside the platform (API, gateway, RAG, graph, agents, ...)
  3. Component      : the parts inside one container (the model gateway)
(Level 4, Code, is the Python itself.)

The diagram is generated from the lists below, so it stays in step with the code: change a list, run the
script again. No model calls, no cost.

Outputs (in runs/architecture/):
  crisil_genai_c4.drawio  open in draw.io: the VS Code extension "Draw.io Integration" (hediet.vscode-drawio),
                          the desktop app, or https://app.diagrams.net (File > Open from > Device).
                          Three pages, one per C4 level (tabs at the bottom).
  crisil_genai_c4.md      the same model as Mermaid C4 diagrams: GitHub and VS Code preview draw them.
  *.png                   only if the draw.io desktop app is installed (it is used to export pictures).

Run:  python m1_architecture/demo2_c4_drawio.py
"""
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.config import get_settings

OUT = get_settings().runs_dir / "architecture"

# ------------------------------------------------------------------ the model (edit these lists)
# kind: person | system | external | container | database | component | boundary
TRACK = {
    "llm": ("Azure OpenAI", "Azure AI Foundry", "gpt-5-mini (chat), text-embedding-3-small (vectors)"),
    "cloud": "Azure Container Apps / Crisil container platform",
    "agents": "Microsoft Agent Framework",
    "eval_vendor": "Azure AI Evaluation",
    "trace_vendor": "Application Insights",
}
LLM_NAME, LLM_TECH, LLM_DESC = TRACK["llm"]

CONTEXT = {
    "title": "Level 1 - System Context: Credit Research Copilot",
    "nodes": [
        ("analyst", "person", "Credit Analyst", "", "Asks questions, drafts credit memos, reviews early warnings", 40, 40),
        ("committee", "person", "Rating Committee", "", "Approves ratings; sees memos with sources", 40, 330),
        ("platform", "person", "AI Platform Team", "", "Runs the platform; owns evaluation, cost and risk", 900, 40),
        ("copilot", "system", "Credit Research Copilot", "GenAI platform",
         "Answers with citations, builds memos, flags early warnings, enforces policy", 440, 180),
        ("llm", "external", LLM_NAME, LLM_TECH, LLM_DESC, 900, 330),
        ("docs", "external", "Document Repository", "PDF filings", "Annual reports, rating rationales, notes", 440, 470),
        ("feeds", "external", "Announcements Feed", "Exchange filings", "Management changes, defaults, results", 40, 560),
        ("rating", "external", "Rating Publication System", "System of record",
         "Publishes ratings; the copilot may never write to it", 900, 560),
    ],
    "edges": [
        ("analyst", "copilot", "Asks questions, requests memos [HTTPS]"),
        ("committee", "copilot", "Reads memos and evidence"),
        ("platform", "copilot", "Configures, evaluates, monitors"),
        ("copilot", "llm", "Prompts and embeddings [HTTPS/JSON]"),
        ("copilot", "docs", "Reads and indexes"),
        ("copilot", "feeds", "Reads announcements"),
        ("copilot", "rating", "Blocked by policy (read-only)"),
    ],
}

CONTAINER = {
    "title": "Level 2 - Containers: inside the Credit Research Copilot",
    "boundary": ("Credit Research Copilot", 260, 20, 900, 640),
    "nodes": [
        ("analyst", "person", "Credit Analyst", "", "Uses the API from tools, notebooks, Excel", 20, 60),
        ("api", "container", "Capabilities API", "FastAPI, Docker", "One API for every team: /ask, /extract, /memo", 300, 60),
        ("guard", "container", "Guardrails", "NeMo Guardrails + policy.json", "Input/output checks, PII masking, tool policy", 620, 60),
        ("agents", "container", "Agent Runtime", TRACK["agents"], "Memo workflow with human approval; tool calls", 300, 240),
        ("rag", "container", "Retrieval Service", "Python, LlamaIndex", "Hybrid search + citations over filings", 620, 240),
        ("gateway", "container", "Model Gateway", "Python (common/llm.py)", "Routing, fallback, rate limits, cost log", 300, 420),
        ("eval", "container", "Evaluation", "RAGAS, Langfuse, " + TRACK["eval_vendor"], "Golden set, judges, release gate in CI", 920, 240),
        ("index", "database", "Vector + Keyword Index", "indexes/main (files)", "Chunks, embeddings, BM25", 620, 420),
        ("graph", "database", "Knowledge Graph", "Neo4j (or networkx)", "Companies, guarantees, lenders, directors", 920, 420),
        ("traces", "database", "Traces", "OpenTelemetry -> Langfuse / " + TRACK["trace_vendor"], "Tokens, latency, cost, scores", 620, 560),
        ("llm", "external", LLM_NAME, LLM_TECH, "Chat + embeddings", 20, 420),
    ],
    "edges": [
        ("analyst", "api", "JSON over HTTPS"),
        ("api", "guard", "Checks every request"),
        ("api", "agents", "Runs workflows"),
        ("api", "rag", "Asks questions"),
        ("agents", "rag", "search_filings tool"),
        ("agents", "graph", "company_graph tool"),
        ("rag", "index", "Reads"),
        ("agents", "gateway", "Model calls"),
        ("rag", "gateway", "Model calls"),
        ("gateway", "llm", "HTTPS"),
        ("gateway", "traces", "Spans + cost"),
        ("eval", "rag", "Runs golden set"),
    ],
}

COMPONENT = {
    "title": "Level 3 - Components: inside the Model Gateway",
    "boundary": ("Model Gateway (common/llm.py)", 260, 20, 640, 600),
    "nodes": [
        ("callers", "container", "Callers", "RAG, agents, API, frameworks via common/adapters.py", "Send chat, parse, embed", 20, 60),
        ("router", "component", "Router", "gateway_config.json", "Task -> model, temperature, max tokens", 300, 60),
        ("cache", "component", "Response Cache", "SQLite", "Identical prompt at temperature 0 -> no call", 600, 60),
        ("limiter", "component", "Rate Limiter", "sliding window", "Stays under requests-per-minute limits", 300, 240),
        ("fallback", "component", "Fallback", "primary -> secondary", "Retries, then the next model or key", 600, 240),
        ("logger", "component", "Cost and Trace Logger", "runs/traces.jsonl, OpenTelemetry", "Tokens, latency, cost, team", 300, 420),
        ("safety", "component", "Safety Handling", "finish reasons", "Turns blocked answers into a clear error", 600, 420),
        ("llm", "external", LLM_NAME, LLM_TECH, "Primary and fallback models", 950, 240),
        ("prices", "database", "Price Table", "gateway_config.json", "USD per 1M tokens per model", 950, 420),
    ],
    "edges": [
        ("callers", "router", "chat() / parse() / embed()"),
        ("router", "cache", "Look up"),
        ("router", "limiter", "Wait for a slot"),
        ("limiter", "fallback", "Call"),
        ("fallback", "llm", "HTTPS"),
        ("fallback", "safety", "Check finish reason"),
        ("fallback", "logger", "Record"),
        ("logger", "prices", "Price lookup"),
    ],
}

# ------------------------------------------------------------------ draw.io (mxGraph XML)
STYLE = {   # the standard C4 colours
    "person": "shape=mxgraph.c4.person2;whiteSpace=wrap;html=1;align=center;metaEdit=1;points=[[0.5,0,0],[1,0.5,0],"
              "[1,0.75,0],[0.75,1,0],[0.5,1,0],[0.25,1,0],[0,0.75,0],[0,0.5,0]];resizable=0;fillColor=#083F75;"
              "fontColor=#ffffff;strokeColor=#06315C;fontSize=11;",
    "system": "rounded=1;whiteSpace=wrap;html=1;arcSize=10;fillColor=#1061B0;fontColor=#ffffff;strokeColor=#0D5091;fontSize=11;",
    "external": "rounded=1;whiteSpace=wrap;html=1;arcSize=10;fillColor=#8C8496;fontColor=#ffffff;strokeColor=#736782;fontSize=11;",
    "container": "rounded=1;whiteSpace=wrap;html=1;arcSize=10;fillColor=#23A2D9;fontColor=#ffffff;strokeColor=#0E7DAD;fontSize=11;",
    "database": "shape=cylinder3;size=12;whiteSpace=wrap;html=1;boundedLbl=1;fillColor=#23A2D9;fontColor=#ffffff;"
                "strokeColor=#0E7DAD;fontSize=11;",
    "component": "rounded=1;whiteSpace=wrap;html=1;arcSize=10;fillColor=#63BEF2;fontColor=#000000;strokeColor=#2086C9;fontSize=11;",
    "boundary": "rounded=1;fontSize=12;whiteSpace=wrap;html=1;dashed=1;arcSize=2;fillColor=none;strokeColor=#666666;"
                "fontColor=#333333;labelBackgroundColor=none;align=left;verticalAlign=bottom;labelBorderColor=none;"
                "spacingTop=0;spacing=10;dashPattern=8 4;",
    "edge": "endArrow=blockThin;html=1;fontSize=10;fontColor=#404040;strokeWidth=1;endFill=1;strokeColor=#828282;"
            "elbow=vertical;startArrow=none;startFill=0;rounded=0;labelBackgroundColor=#ffffff;",
}
SIZE = {"person": (200, 180), "database": (220, 130)}
TYPE_WORD = {"person": "Person", "system": "Software System", "external": "External System",
             "container": "Container", "database": "Container: Database", "component": "Component"}


def label(kind, name, tech, desc):
    t = f"[{TYPE_WORD[kind]}{': ' + tech if tech else ''}]"
    return (f"<b style='font-size:13px'>{escape(name)}</b><br><span style='font-size:9px'>{escape(t)}</span>"
            f"<br><br>{escape(desc)}")


def page(diagram: dict, page_id: str) -> str:
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    if "boundary" in diagram:
        name, x, y, w, h = diagram["boundary"]
        cells.append(f'<mxCell id="b" value="{escape(name + " [Software System]", {chr(34): "&quot;"})}" '
                     f'style="{STYLE["boundary"]}" vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" '
                     f'width="{w}" height="{h}" as="geometry"/></mxCell>')
    for nid, kind, name, tech, desc, x, y in diagram["nodes"]:
        w, h = SIZE.get(kind, (220, 110))
        v = escape(label(kind, name, tech, desc), {'"': "&quot;"})
        cells.append(f'<mxCell id="{nid}" value="{v}" style="{STYLE[kind]}" vertex="1" parent="1">'
                     f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
    for i, (src, dst, text) in enumerate(diagram["edges"]):
        cells.append(f'<mxCell id="e{i}" value="{escape(text, {chr(34): "&quot;"})}" style="{STYLE["edge"]}" '
                     f'edge="1" parent="1" source="{src}" target="{dst}"><mxGeometry relative="1" as="geometry"/>'
                     f'</mxCell>')
    return (f'<diagram id="{page_id}" name="{escape(diagram["title"].split(":")[0])}"><mxGraphModel dx="1400" '
            f'dy="900" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" '
            f'pageScale="1" pageWidth="1300" pageHeight="800" math="0" shadow="0"><root>{"".join(cells)}</root>'
            f'</mxGraphModel></diagram>')


# ------------------------------------------------------------------ Mermaid C4 (renders on GitHub)
MERMAID_KIND = {"person": "Person", "system": "System", "external": "System_Ext", "container": "Container",
                "database": "ContainerDb", "component": "Component"}
MERMAID_DIAGRAM = {"Level 1": "C4Context", "Level 2": "C4Container", "Level 3": "C4Component"}


def mermaid(diagram: dict) -> str:
    level = diagram["title"].split(" - ")[0]
    lines = [MERMAID_DIAGRAM[level], f'    title {diagram["title"]}']
    inner = []
    for nid, kind, name, tech, desc, *_ in diagram["nodes"]:
        k = MERMAID_KIND[kind]
        if kind in ("person", "system", "external"):
            line = f'{k}({nid}, "{name}", "{desc}")'
        else:
            line = f'{k}({nid}, "{name}", "{tech}", "{desc}")'
        (inner if "boundary" in diagram and kind not in ("person", "external") and nid != "callers" else lines).append(
            "    " + line)
    if inner:
        bname = diagram["boundary"][0]
        lines.append(f'    System_Boundary(b, "{bname}") {{')
        lines += ["    " + x for x in inner]
        lines.append("    }")
    for src, dst, text in diagram["edges"]:
        lines.append(f'    Rel({src}, {dst}, "{text}")')
    return "\n".join(lines)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    diagrams = [CONTEXT, CONTAINER, COMPONENT]
    drawio = OUT / "crisil_genai_c4.drawio"
    drawio.write_text('<mxfile host="crisil-genai-labs" type="device">'
                      + "".join(page(d, f"c4-{i + 1}") for i, d in enumerate(diagrams)) + "</mxfile>",
                      encoding="utf-8")
    md = OUT / "crisil_genai_c4.md"
    md.write_text("# Credit Research Copilot - C4 model\n\nGenerated by m1_architecture/demo2_c4_drawio.py. "
                  "Edit the lists in that file, not this file.\n\n"
                  + "\n\n".join(f"## {d['title']}\n\n```mermaid\n{mermaid(d)}\n```" for d in diagrams) + "\n",
                  encoding="utf-8")

    print("\nThe C4 model has four zoom levels. We drew three of them:")
    for d in diagrams:
        kinds = {}
        for n in d["nodes"]:
            kinds[TYPE_WORD[n[1]]] = kinds.get(TYPE_WORD[n[1]], 0) + 1
        print(f"  {d['title']}")
        print(f"      {', '.join(f'{v} {k}' for k, v in kinds.items())}; {len(d['edges'])} relationships")
    print(f"\nWrote {drawio.relative_to(get_settings().runs_dir.parent)}  (open it in draw.io: 3 pages, tabs at the bottom)")
    print(f"Wrote {md.relative_to(get_settings().runs_dir.parent)}  (Mermaid version: GitHub and VS Code preview draw it)")

    app = shutil.which("drawio") or shutil.which("draw.io")
    mac_app = Path("/Applications/draw.io.app/Contents/MacOS/draw.io")
    if not app and mac_app.exists():
        app = str(mac_app)
    if app:
        for i in range(len(diagrams)):
            png = OUT / f"c4_level{i + 1}.png"
            subprocess.run([app, "-x", "-f", "png", "-p", str(i), "-o", str(png), str(drawio)],
                           capture_output=True, timeout=120)
            if png.exists():
                print(f"Exported {png.name}")
    else:
        print("\n(draw.io desktop app not found, so no PNG export. Optional: https://www.drawio.com/ - or just open "
              "the .drawio file in VS Code with the Draw.io Integration extension.)")

    print("\nRead the diagram like a reviewer:")
    print("  - Every arrow to the model API goes through the Model Gateway. That is EX-01 drawn as a picture.")
    print("  - The copilot -> Rating Publication System arrow is labelled 'Blocked by policy': the agent can draft,")
    print("    only a person can publish (EX-03, enforced in Module 6).")
    print("  - Try: add a 'Reranker' component to the Retrieval Service, run again, reopen the file.")


if __name__ == "__main__":
    main()
