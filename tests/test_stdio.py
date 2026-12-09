"""The installed command, over a real stdio MCP connection. No BricsCAD needed."""

import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

pytestmark = pytest.mark.anyio


def server_command() -> str:
    return shutil.which("bricscad-mcp", path=str(Path(sys.executable).parent))


async def test_the_installed_command_serves_every_tool():
    async with Client(StdioServerParameters(command=server_command())) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert names == {
        "bricscad_list_versions", "bricscad_start", "bricscad_stop", "bricscad_connect", "bricscad_disconnect", "bricscad_status", "bricscad_run_lisp",
        "bricscad_open_drawing", "bricscad_close_drawing", "bricscad_drawing_info",
        "bricscad_list_layers", "bricscad_list_blocks", "bricscad_list_xrefs", "bricscad_list_layouts",
        "bricscad_query_entities", "bricscad_get_entity", "bricscad_read_attributes", "bricscad_find_text",
        "bricscad_audit_report",
        "bricscad_undo", "bricscad_erase_entities", "bricscad_set_layer", "bricscad_modify_entities", "bricscad_set_attributes", "bricscad_create_entities", "bricscad_save_drawing",
        "bricscad_export_dxf", "bricscad_plot_pdf", "bricscad_preview_image",
        "bricscad_batch_run",
        "bricscad_copy_entities", "bricscad_mirror_entities", "bricscad_offset_entities", "bricscad_trim_entities", "bricscad_fillet_entities", "bricscad_replace_text",
        "bricscad_define_block", "bricscad_explode_entities", "bricscad_rename", "bricscad_purge", "bricscad_get_block_properties", "bricscad_set_block_properties",
        "bricscad_quantities", "bricscad_block_schedule", "bricscad_compare_drawings",
        "bricscad_layout", "bricscad_list_viewports", "bricscad_add_viewport", "bricscad_set_viewport", "bricscad_page_setups", "bricscad_xref", "bricscad_get_drawing_properties", "bricscad_set_drawing_properties",
        "bricscad_get_selection", "bricscad_select_on_disconnect",
    }


async def test_python_dash_m_serves_the_same_tools():
    # The MCPB bundle starts the server as `python -I -m bricscad_mcp`.
    params = StdioServerParameters(command=sys.executable, args=["-I", "-m", "bricscad_mcp"])
    async with Client(params) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    async with Client(StdioServerParameters(command=server_command())) as client:
        assert names == {tool.name for tool in (await client.list_tools()).tools}


async def test_status_works_before_start_over_stdio():
    async with Client(StdioServerParameters(command=server_command())) as client:
        result = await client.call_tool("bricscad_status", {})
    assert result.structured_content["running"] is False


@pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX signals")
async def test_the_command_exits_cleanly_on_a_termination_signal():
    process = subprocess.Popen(
        [server_command()], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    time.sleep(2)
    process.terminate()
    assert process.wait(timeout=10) == 0
