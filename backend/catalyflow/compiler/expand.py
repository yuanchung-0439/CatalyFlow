from dataclasses import dataclass, field
from typing import Any

from lfx.base.prompts.api_utils import process_prompt_template

from catalyflow.compiler.catalog import component
from catalyflow.compiler.handles import encode_handle
from catalyflow.flowspec.model import Block, BlockType

JUDGE_MODEL = "qwen3:4b-instruct"
EMBEDDING_MODEL = "bge-m3"
KNOWLEDGE_TEMPLATE = "以下是知識庫中找到的參考資料：\n{context}\n\n問題：{question}"
JUDGE_TEMPLATE = (
    "請判斷以下內容是否符合條件，只回答「是」或「否」。\n條件：{condition}\n內容：{text}"
)
ROUTER_OPERATORS = {"contains": "contains", "equals": "equals", "regex": "regex"}
# lfx 的路由器用 re.match（只比對開頭）：模型的回答要以「是」開頭才走「是」，
# 「否，這不是…」「不是」都不算
JUDGE_YES = r"\W*是"
TOOL_COMPONENTS = {"calculator": "CalculatorComponent", "url_reader": "URLComponent"}

Endpoint = tuple[str, str]


@dataclass
class CompileContext:
    ollama_url: str
    knowledge_bases: dict[str, str] = field(default_factory=dict)
    database_url_for_vectors: str = ""


@dataclass
class Expansion:
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    entries: dict[str, list[Endpoint]]
    exits: dict[str, Endpoint]


def block_id_of(node_id: str) -> str:
    return node_id.split("__", 1)[0]


def make_node(node_id: str, name: str, position: dict[str, float], **values: Any) -> dict:
    definition = component(name)
    template = definition["template"]
    for key, value in values.items():
        template[key]["value"] = value
        if template[key].get("load_from_db"):
            template[key]["load_from_db"] = False
    return {
        "id": node_id,
        "type": "genericNode",
        "position": dict(position),
        "data": {"id": node_id, "type": name, "node": definition},
    }


def make_edge(source: dict, output: str, target: dict, field_name: str) -> dict:
    outputs = source["data"]["node"]["outputs"]
    out = next(o for o in outputs if o["name"] == output)
    target_field = target["data"]["node"]["template"][field_name]
    source_handle = {
        "dataType": source["data"]["type"],
        "id": source["id"],
        "name": output,
        "output_types": out.get("types") or [out.get("selected")],
    }
    target_handle = {
        "fieldName": field_name,
        "id": target["id"],
        "inputTypes": target_field.get("input_types"),
        "type": target_field.get("type"),
    }
    return {
        "id": f"{source['id']}.{output}->{target['id']}.{field_name}",
        "source": source["id"],
        "target": target["id"],
        "sourceHandle": encode_handle(source_handle),
        "targetHandle": encode_handle(target_handle),
        "data": {"sourceHandle": source_handle, "targetHandle": target_handle},
    }


def connect(source: Expansion, source_port: str, target: Expansion, target_port: str) -> list[dict]:
    """把 CatalyFlow 的一條連線轉成一或多條 Langflow 邊。"""
    src_id, output = source.exits[source_port]
    src = _find(source, src_id)
    return [
        make_edge(src, output, _find(target, tgt_id), field_name)
        for tgt_id, field_name in target.entries[target_port]
    ]


def _find(expansion: Expansion, node_id: str) -> dict:
    return next(n for n in expansion.nodes if n["id"] == node_id)


def _offset(position: dict[str, float], dx: float = 0, dy: float = 0) -> dict[str, float]:
    return {"x": position.get("x", 0) + dx, "y": position.get("y", 0) + dy}


def _as_tool(node: dict) -> dict:
    definition = node["data"]["node"]
    definition["tool_mode"] = True
    definition["outputs"] = [
        {
            "name": "component_as_tool",
            "display_name": "Toolset",
            "method": "to_toolkit",
            "types": ["Tool"],
            "selected": "Tool",
            "cache": True,
            "allows_loop": False,
            "tool_mode": True,
            "hidden": None,
            "required_inputs": None,
            "group_outputs": False,
            "value": "__UNDEFINED__",
        }
    ]
    return node


def _prompt_node(node_id: str, position: dict[str, float], template: str) -> dict:
    node = make_node(node_id, "Prompt Template", position, template=template)
    definition = node["data"]["node"]
    process_prompt_template(
        template=template,
        name="template",
        custom_fields=definition.setdefault("custom_fields", {}),
        frontend_node_template=definition["template"],
    )
    return node


def expand_block(block: Block, ctx: CompileContext) -> Expansion:
    s, pos, bid = block.settings, block.position, block.id
    match block.type:
        case BlockType.INPUT | BlockType.SCHEDULE:
            chat = make_node(f"{bid}__chat", "ChatInput", pos)
            return Expansion([chat], [], {}, {"out": (chat["id"], "message")})
        case BlockType.OUTPUT:
            chat = make_node(f"{bid}__chat", "ChatOutput", pos)
            return Expansion([chat], [], {"in": [(chat["id"], "input_value")]}, {})
        case BlockType.DOC_PARSE:
            ocr = "rapidocr" if s.get("ocr") else "None"  # rapidocr 隨 docling 安裝
            docling = make_node(
                f"{bid}__docling",
                "DoclingInline",
                pos,
                ocr_engine=ocr,
                delete_server_file_after_processing=False,
            )
            export = make_node(
                f"{bid}__export",
                "ExportDoclingDocument",
                _offset(pos, 260),
                export_format="Markdown",
            )
            text = make_node(
                f"{bid}__text",
                "ParserComponent",
                _offset(pos, 520),
                mode="Parser",
                pattern="{text}",
                sep="\n\n",
            )
            edges = [
                make_edge(docling, "dataframe", export, "data_inputs"),
                make_edge(export, "dataframe", text, "input_data"),
            ]
            return Expansion(
                [docling, export, text],
                edges,
                {"in": [(docling["id"], "file_path")]},
                {"out": (text["id"], "parsed_text")},
            )
        case BlockType.AGENT:
            model = make_node(
                f"{bid}__model",
                "OllamaModel",
                _offset(pos, -260, 160),
                base_url=ctx.ollama_url,
                model_name=s["model"],
                temperature=float(s.get("temperature", 0.2)),
            )
            agent = make_node(
                f"{bid}__agent",
                "Agent",
                pos,
                system_prompt=s.get("instructions", ""),
                max_iterations=8,
                add_current_date_tool=False,
            )
            return Expansion(
                [model, agent],
                [make_edge(model, "model_output", agent, "model")],
                {"in": [(agent["id"], "input_value")], "tools": [(agent["id"], "tools")]},
                {"out": (agent["id"], "response")},
            )
        case BlockType.TOOL:
            tool = _as_tool(make_node(f"{bid}__tool", TOOL_COMPONENTS[s["tool_kind"]], pos))
            return Expansion([tool], [], {}, {"out": (tool["id"], "component_as_tool")})
        case BlockType.KNOWLEDGE:
            embed = make_node(
                f"{bid}__embed",
                "OllamaEmbeddings",
                _offset(pos, -260, 160),
                base_url=ctx.ollama_url,
                model_name=EMBEDDING_MODEL,
            )
            store = make_node(
                f"{bid}__store",
                "pgvector",
                pos,
                collection_name=ctx.knowledge_bases.get(s["knowledge_base_id"], ""),
                pg_server_url=ctx.database_url_for_vectors,
                number_of_results=int(s.get("top_k", 4)),
                should_cache_vector_store=False,
            )
            context = make_node(
                f"{bid}__context",
                "ParserComponent",
                _offset(pos, 260),
                mode="Parser",
                pattern="{text}",
                sep="\n---\n",
            )
            prompt = _prompt_node(f"{bid}__prompt", _offset(pos, 520), KNOWLEDGE_TEMPLATE)
            edges = [
                make_edge(embed, "embeddings", store, "embedding"),
                make_edge(store, "dataframe", context, "input_data"),
                make_edge(context, "parsed_text", prompt, "context"),
            ]
            return Expansion(
                [embed, store, context, prompt],
                edges,
                {"in": [(store["id"], "search_query"), (prompt["id"], "question")]},
                {"out": (prompt["id"], "prompt")},
            )
        case BlockType.CONDITION:
            return _expand_condition(block, ctx)
    raise ValueError(f"{block.type} 積木尚未支援編譯")


def _match_text(mode: str, value: str) -> str:
    """正規表示式改成在整段文字中搜尋（lfx 的 re.match 只比對開頭）。"""
    return f"(?s).*?(?:{value})" if mode == "regex" else value


def _expand_condition(block: Block, ctx: CompileContext) -> Expansion:
    s, pos, bid = block.settings, block.position, block.id
    exits = {"true": (f"{bid}__router", "true_result"), "false": (f"{bid}__router", "false_result")}
    if s["mode"] != "llm_judge":
        router = make_node(
            f"{bid}__router",
            "ConditionalRouter",
            pos,
            operator=ROUTER_OPERATORS[s["mode"]],
            match_text=_match_text(s["mode"], str(s["value"])),
            case_sensitive=False,
        )
        # 未接 true/false_case_message 時路由器輸出空字串，所以原文也要接進去
        entries = {
            "in": [
                (router["id"], "input_text"),
                (router["id"], "true_case_message"),
                (router["id"], "false_case_message"),
            ]
        }
        return Expansion([router], [], entries, exits)
    condition = str(s["value"]).replace("{", "{{").replace("}", "}}")
    prompt = _prompt_node(
        f"{bid}__judge_prompt",
        _offset(pos, -520),
        JUDGE_TEMPLATE.replace("{condition}", condition),
    )
    model = make_node(
        f"{bid}__judge_model",
        "OllamaModel",
        _offset(pos, -260),
        base_url=ctx.ollama_url,
        model_name=JUDGE_MODEL,
        temperature=0.0,
    )
    router = make_node(
        f"{bid}__router",
        "ConditionalRouter",
        pos,
        operator="regex",
        match_text=JUDGE_YES,
        case_sensitive=False,
    )
    edges = [
        make_edge(prompt, "prompt", model, "input_value"),
        make_edge(model, "text_output", router, "input_text"),
    ]
    entries = {
        "in": [
            (prompt["id"], "text"),
            (router["id"], "true_case_message"),
            (router["id"], "false_case_message"),
        ]
    }
    return Expansion([prompt, model, router], edges, entries, exits)
