"""Enforce MCP surface, docstring, prompt, README, and packaging contracts."""

import ast
import inspect
import json
from pathlib import Path
import re

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 (pytest depends on tomli)
    import tomli as tomllib

import mcp_server_google_flights
from mcp_server_google_flights import server

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_PATH = REPO_ROOT / "src" / "mcp_server_google_flights" / "server.py"
README_PATH = REPO_ROOT / "README.md"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
REQUIREMENTS_PATH = REPO_ROOT / "requirements.txt"

_DATE_PARAM_NAMES = {
    "date",
    "departure_date",
    "return_date",
    "start_date_str",
    "end_date_str",
}


def _registered_tools():
    return server.mcp._tool_manager._tools


def _registered_prompts():
    return server.mcp._prompt_manager._prompts


def _registered_resource_uris():
    resources = set(server.mcp._resource_manager._resources.keys())
    templates = set(server.mcp._resource_manager._templates.keys())
    return resources | templates


def _all_tool_parameter_names():
    params = set()
    for tool in _registered_tools().values():
        params.update(inspect.signature(tool.fn).parameters.keys())
    return params


def _extract_section(markdown: str, heading: str) -> str:
    pattern = rf"^{re.escape(heading)}\s*$(.*?)(?=^#{{1,3}}\s|\Z)"
    match = re.search(pattern, markdown, flags=re.MULTILINE | re.DOTALL)
    assert match is not None, f"Missing {heading!r} section in README.md"
    return match.group(1)


def _server_getenv_keys() -> set[str]:
    tree = ast.parse(SERVER_PATH.read_text(encoding="utf-8"))
    keys = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "os"
            and node.func.attr == "getenv"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            keys.add(node.args[0].value)
    return keys


def test_tool_docstrings_document_every_parameter():
    for name, tool in _registered_tools().items():
        signature_params = list(inspect.signature(tool.fn).parameters.keys())
        doc = inspect.getdoc(tool.fn) or ""
        args_match = re.search(r"^Args:\n(.*?)(?:\n\n|\Z)", doc, flags=re.MULTILINE | re.DOTALL)
        assert args_match is not None, f"Tool {name!r} docstring is missing an Args: section"

        documented_params = re.findall(r"^    (\w+):", args_match.group(1), flags=re.MULTILINE)
        assert documented_params == signature_params, (
            f"Tool {name!r} docstring Args do not match its signature: "
            f"missing={sorted(set(signature_params) - set(documented_params))}, "
            f"extra={sorted(set(documented_params) - set(signature_params))}"
        )


def test_tool_example_args_match_signatures_and_iso_dates():
    for name, tool in _registered_tools().items():
        valid_params = set(inspect.signature(tool.fn).parameters.keys())
        doc = inspect.getdoc(tool.fn) or ""
        example_match = re.search(r"^Example Args:\n(.*)", doc, flags=re.MULTILINE | re.DOTALL)
        assert example_match is not None, f"Tool {name!r} docstring is missing Example Args:"

        examples = [
            line.strip()
            for line in example_match.group(1).splitlines()
            if line.strip().startswith("{")
        ]
        assert examples, f"Tool {name!r} has no JSON examples under Example Args:"

        for raw in examples:
            parsed = json.loads(raw)
            unknown_keys = set(parsed) - valid_params
            assert not unknown_keys, f"Tool {name!r} example has unknown keys {sorted(unknown_keys)}: {raw}"
            for key, value in parsed.items():
                if key in _DATE_PARAM_NAMES and isinstance(value, str):
                    server.parse_iso_date(value)


def test_prompts_only_reference_registered_tools_and_parameters():
    tool_names = set(_registered_tools().keys())
    param_names = _all_tool_parameter_names()
    allowed_identifiers = tool_names | param_names

    for prompt_name, prompt in _registered_prompts().items():
        text = prompt.fn()
        for token in re.findall(r"`([^`]+)`", text):
            if "=" in token:
                key = token.split("=", 1)[0].strip()
                if re.fullmatch(r"[a-z][a-z0-9_]*", key):
                    assert key in param_names, (
                        f"Prompt {prompt_name!r} references unknown tool parameter `{token}`"
                    )
            elif re.fullmatch(r"[a-z][a-z0-9]*_[a-z0-9_]+", token):
                assert token in allowed_identifiers, (
                    f"Prompt {prompt_name!r} references unregistered tool `{token}`"
                )


def test_readme_matches_registered_mcp_surface_and_env_vars():
    readme = README_PATH.read_text(encoding="utf-8")

    tools_section = _extract_section(readme, "## Tools")
    readme_tools = set(re.findall(r"^\|\s*`([^`]+)`\s*\|", tools_section, flags=re.MULTILINE))
    assert readme_tools == set(_registered_tools().keys()), (
        "Update the ## Tools table in README.md to match registered @mcp.tool() names"
    )

    resources_section = _extract_section(readme, "### Resources")
    readme_resources = set(re.findall(r"^-\s*`([^`]+)`", resources_section, flags=re.MULTILINE))
    assert readme_resources == _registered_resource_uris(), (
        "Update the ### Resources list in README.md to match registered @mcp.resource() URIs"
    )

    prompts_section = _extract_section(readme, "### Prompts")
    count_match = re.search(r"(\d+)\s+built-in travel planning prompts:", prompts_section)
    assert count_match is not None, "README.md ### Prompts must state the prompt count"
    registered_prompts = set(_registered_prompts().keys())
    assert int(count_match.group(1)) == len(registered_prompts), (
        f"README.md says {count_match.group(1)} prompts, but {len(registered_prompts)} are registered"
    )
    readme_prompts = set(re.findall(r"`([a-z][a-z0-9_]+)`", prompts_section))
    assert readme_prompts == registered_prompts, (
        "Update the ### Prompts list in README.md to match registered @mcp.prompt() names"
    )

    env_section = _extract_section(readme, "## Environment Variables")
    readme_env_vars = set(re.findall(r"^\|\s*`([A-Z][A-Z0-9_]+)`\s*\|", env_section, flags=re.MULTILINE))
    assert readme_env_vars == _server_getenv_keys(), (
        "Update the ## Environment Variables table in README.md to match os.getenv() keys in server.py"
    )


def test_packaging_metadata_matches_pyproject():
    pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    project = pyproject["project"]

    assert mcp_server_google_flights.__version__ == project["version"], (
        "Keep mcp_server_google_flights.__version__ in sync with pyproject.toml [project].version"
    )

    requirements = [
        line.strip()
        for line in REQUIREMENTS_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert requirements == project["dependencies"], (
        "Keep requirements.txt in sync with pyproject.toml [project].dependencies"
    )
