"""
🔧 工具实现 — 按领域分模块
"""

from tools.search import handle_search_papers, handle_query_papers, handle_list_papers, handle_list_indexed, handle_delete_paper
from tools.read_pdf import handle_read_pdf
from tools.paper_card import handle_generate_paper_card
from tools.paper_relations import (
    handle_delete_paper_relation,
    handle_list_paper_relations,
    handle_save_paper_relation,
)
from tools.describe import handle_describe_image
from tools.paper_images import handle_list_paper_images
from tools.profile_tool import handle_read_profile, handle_update_profile
from infra.cancellation import raise_if_cancelled
from tools.catalog import TOOL_NAMES, get_tool_definition
from tools.results import RESULT_TOOLS
from tools.memory import MEMORY_TOOLS, handle_memory


from papers.translations import manage_translation

_TOOL_HANDLERS = {
    "manage_paper_translation": manage_translation,
    "search_papers": handle_search_papers,
    "read_pdf": handle_read_pdf,
    "generate_paper_card": handle_generate_paper_card,
    "list_paper_relations": handle_list_paper_relations,
    "save_paper_relation": handle_save_paper_relation,
    "delete_paper_relation": handle_delete_paper_relation,
    "describe_image": handle_describe_image,
    "list_paper_images": handle_list_paper_images,
    "query_papers": handle_query_papers,
    "list_papers": handle_list_papers,
    "list_indexed_papers": handle_list_indexed,
    "delete_paper": handle_delete_paper,
    "update_profile": handle_update_profile,
    "read_profile": handle_read_profile,
}

# Result retrieval must pass the runtime's session and capability boundary.
_TOOL_HANDLERS.update({name: lambda *_a, **_k: '❌ 请通过当前会话的 ToolRuntime 读取已保存结果。' for name in RESULT_TOOLS})

_EXECUTABLE_TOOL_NAMES = frozenset({*_TOOL_HANDLERS, *MEMORY_TOOLS})
if TOOL_NAMES != _EXECUTABLE_TOOL_NAMES:
    raise RuntimeError("工具目录与执行分发器不一致")


def execute_tool(
    name: str,
    args: dict,
    paper_store=None,
    vision_model: str = "",
    profile_manager=None,
    memory_store=None,
    session_id: str = "",
    llm_client=None,
    model: str = "",
    cancel_event=None,
    memory_turn=None,
) -> str:
    """工具分发入口"""
    raise_if_cancelled(cancel_event, "工具调用已取消")
    if name in MEMORY_TOOLS:
        result = handle_memory(name, args, memory_store, session_id, memory_turn)
        raise_if_cancelled(cancel_event, "工具调用已取消")
        return result
    handler = _TOOL_HANDLERS.get(name)
    if handler:
        result = handler(
            args, paper_store=paper_store, vision_model=vision_model,
            profile_manager=profile_manager, memory_store=memory_store,
            llm_client=llm_client, model=model,
            cancel_event=cancel_event,
        )
        raise_if_cancelled(cancel_event, "工具调用已取消")
        return result
    # External (MCP-provided) tools are dispatched through the catalog rather
    # than through a second path here, so they reach the model and the caller
    # through exactly the same boundary as the built-in ones.
    definition = get_tool_definition(name)
    if definition is not None and definition.handler is not None:
        result = definition.handler(args)
        raise_if_cancelled(cancel_event, "工具调用已取消")
        return result
    return f"❌ 未知工具: {name}"
