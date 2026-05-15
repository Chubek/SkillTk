#!/usr/bin/env python3

"""
skilltk.py

Declarative AI Skill generator.

Commands:
    skilltk.py init [--yaml | --json]
    skilltk.py generate

Requirements:
    pip install openai python-dotenv pyyaml

Environment:
    OPENAI_API_KEY=...

Example:
    ./skilltk.py init --yaml
    ./skilltk.py generate
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI

try:
    import yaml
except ImportError:
    yaml = None


# ============================================================
# Templates
# ============================================================

DEFAULT_MANIFEST = {
    "$version": "1.0.0",
    "$schema": "https://example.com/schemas/skilltk.schema.json",

    "metadata": {
        "name": "example-skill",
        "description": (
            "Example generated skill."
        )
    },

    "config": {
        "provider": "openai",
        "backend": "https://api.openai.com/v1",
        "model": "gpt-5.5",
        "output_dir": "./generated-skill",
        "dotenv": ".env"
    },

    "generation": {
        "init_prompt": "default",
        "temperature": 0.3,
        "top_p": 1.0,
        "max_tokens": 4000,
        "seed": 42,
        "cache": True
    },

    "files": [
        {
            "path": "SKILL.md",

            "sections": [
                {
                    "id": "overview",
                    "title": "Overview",
                    "mode": "generate",

                    "prompt": (
                        "Generate a professional overview "
                        "for this AI skill."
                    )
                },

                {
                    "id": "usage",
                    "title": "Usage",
                    "mode": "self",

                    "content": (
                        "Explain how to use this skill."
                    )
                }
            ]
        },

        {
            "path": "scripts/example.py",

            "language": "python",

            "source": {
                "mode": "generate",

                "prompt": (
                    "Generate a Python helper script."
                )
            }
        }
    ],

    "resources": [
        {
            "type": "copy",
            "from": "~/foo",
            "to": "foo"
        }
    ],
    "dependencies": [
        {
            "id": "example-lib",
            "name": "ExampleLib",
            "type": "library",
            "description": "Example dependency used by generated scripts.",
            "retrieval-script": "mkdir -p example-lib && echo 'example' > example-lib/README.txt"
        }
    ],

    "hooks": {
        "post-generate": [
            "chmod +x scripts/*.py"
        ]
    },

    "agents": [
        {
            "provider": "openai",
            "mode": "generate"
        }
    ]
}


# ============================================================
# Utilities
# ============================================================

def die(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def load_manifest() -> tuple[dict[str, Any], pathlib.Path]:
    yaml_path = pathlib.Path("MANIFEST.yaml")
    json_path = pathlib.Path("MANIFEST.json")

    if yaml_path.exists():
        if yaml is None:
            die("PyYAML not installed.")
        with yaml_path.open("r") as f:
            return yaml.safe_load(f), yaml_path

    if json_path.exists():
        with json_path.open("r") as f:
            return json.load(f), json_path

    die("No MANIFEST.yaml or MANIFEST.json found.")


def save_manifest(
    manifest: dict[str, Any],
    path: pathlib.Path
) -> None:
    if path.suffix == ".yaml":
        if yaml is None:
            die("PyYAML not installed.")
        with path.open("w") as f:
            yaml.dump(manifest, f, sort_keys=False)
        return

    if path.suffix == ".json":
        with path.open("w") as f:
            json.dump(manifest, f, indent=2)
        return

    die(f"Unsupported manifest format: {path}")


def ensure_parent(path: pathlib.Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def write_text_file(path: pathlib.Path, content: str) -> None:
    ensure_parent(path)

    with path.open("w") as f:
        f.write(content)


def read_text(path: pathlib.Path) -> str:
    with path.open("r") as f:
        return f.read()


def format_dependency(dep: dict[str, Any]) -> str:
    return (
        f"{dep['id']}: {dep.get('name', dep['id'])} "
        f"({dep.get('type', 'library')}) - {dep.get('description', '')}"
    )


# ============================================================
# OpenAI
# ============================================================

def create_client(config: dict[str, Any]) -> OpenAI:
    dotenv_path = config.get("dotenv", ".env")

    load_dotenv(dotenv_path)

    api_key = os.getenv("OPENAI_API_KEY")

    if not api_key:
        die("OPENAI_API_KEY not found.")

    return OpenAI(
        api_key=api_key,
        base_url=config["backend"]
    )


def generate_text(
    client: OpenAI,
    model: str,
    prompt: str,
    generation: dict[str, Any]
) -> str:

    response = client.responses.create(
        model=model,

        input=prompt,

        temperature=generation.get("temperature", 0.3),

        top_p=generation.get("top_p", 1.0),

        max_output_tokens=generation.get(
            "max_tokens",
            4000
        )
    )

    return response.output_text.strip()


# ============================================================
# Generation
# ============================================================

def merge_generation(
    base: dict[str, Any],
    override: dict[str, Any] | None
) -> dict[str, Any]:

    result = dict(base)

    if override:
        result.update(override)

    return result


def resolve_dependency_tokens(
    prompt: str,
    dependencies_index: dict[str, dict[str, Any]],
    dependencies_dir: pathlib.Path
) -> str:
    # Expand dependency macros in prompts before LLM calls.
    for dep_id, dep in dependencies_index.items():
        token = f"$dep({dep_id})"
        if token in prompt:
            prompt = prompt.replace(token, format_dependency(dep))

    marker = "$depfile("
    while marker in prompt:
        start = prompt.find(marker)
        end = prompt.find(")", start)
        if end == -1:
            break
        expr = prompt[start + len(marker):end]
        parts = [p.strip() for p in expr.split(",", 1)]
        if len(parts) != 2:
            replacement = "[invalid $depfile usage]"
        else:
            dep_id, rel_path = parts
            dep = dependencies_index.get(dep_id)
            if not dep:
                replacement = f"[missing dependency: {dep_id}]"
            else:
                path = dependencies_dir / dep_id / rel_path
                if not path.exists() or not path.is_file():
                    replacement = f"[missing dependency file: {dep_id}/{rel_path}]"
                else:
                    replacement = (
                        f"\n\n[Dependency File: {dep_id}/{rel_path}]\n"
                        f"{read_text(path)}\n"
                    )
        prompt = prompt[:start] + replacement + prompt[end + 1:]
    return prompt


def run_preprocess(
    client: OpenAI,
    model: str,
    preprocess: dict[str, Any],
    generation: dict[str, Any],
    dependencies_index: dict[str, dict[str, Any]],
    dependencies_dir: pathlib.Path
) -> str:
    # Preprocess is a first-stage prompt synthesis pass.
    strategy = preprocess.get("strategy", "synthesize")
    instructions = preprocess.get("instructions", "").strip()
    context = preprocess.get("context", [])

    context_lines = []
    for entry in context:
        context_lines.append(f"- {entry}")

    prompt_parts = [
        "You are generating the final generation prompt for an artifact.",
        "Return only the generated prompt text.",
        f"Strategy: {strategy}"
    ]

    if instructions:
        prompt_parts.extend([
            "",
            "Instructions:",
            instructions
        ])

    if context_lines:
        prompt_parts.extend([
            "",
            "Context:",
            "\n".join(context_lines)
        ])

    preprocess_prompt = "\n".join(prompt_parts)
    preprocess_prompt = resolve_dependency_tokens(
        preprocess_prompt,
        dependencies_index,
        dependencies_dir
    )

    return generate_text(
        client,
        generation.get("model", model),
        preprocess_prompt,
        generation
    )


def resolve_prompt(
    client: OpenAI,
    model: str,
    item: dict[str, Any],
    generation: dict[str, Any],
    dependencies_index: dict[str, dict[str, Any]],
    dependencies_dir: pathlib.Path
) -> str:
    prompt = item["prompt"]
    prompt = resolve_dependency_tokens(
        prompt,
        dependencies_index,
        dependencies_dir
    )

    if prompt != "preprocess":
        return prompt

    preprocess = item.get("preprocess")
    if not preprocess:
        die("prompt is 'preprocess' but preprocess block is missing.")

    preprocess_generation = merge_generation(
        generation,
        preprocess.get("generation")
    )

    return run_preprocess(
        client,
        model,
        preprocess,
        preprocess_generation,
        dependencies_index,
        dependencies_dir
    )


def render_section(
    client: OpenAI,
    model: str,
    section: dict[str, Any],
    generation_defaults: dict[str, Any],
    dependencies_index: dict[str, dict[str, Any]],
    dependencies_dir: pathlib.Path
) -> str:

    mode = section["mode"]

    generation = merge_generation(
        generation_defaults,
        section.get("generation")
    )

    if mode == "self":
        return section["content"]

    if mode in ("generate", "preprocess"):
        prompt = resolve_prompt(
            client,
            model,
            section,
            generation,
            dependencies_index,
            dependencies_dir
        )

        return generate_text(
            client,
            generation.get("model", model),
            prompt,
            generation
        )

    if mode == "enrich":
        content = section["content"]

        prompt = (
            "Improve and enrich the following text.\n\n"
            f"{content}"
        )

        return generate_text(
            client,
            generation.get("model", model),
            prompt,
            generation
        )

    if mode == "template":
        template = section["template"]

        variables = section.get("variables", {})

        rendered = template

        for key, value in variables.items():
            rendered = rendered.replace(
                f"{{{{{key}}}}}",
                str(value)
            )

        return rendered

    die(f"Unknown section mode: {mode}")


def render_sections_file(
    client: OpenAI,
    model: str,
    file_spec: dict[str, Any],
    generation_defaults: dict[str, Any],
    dependencies_index: dict[str, dict[str, Any]],
    dependencies_dir: pathlib.Path
) -> str:

    output = []

    for section in file_spec["sections"]:
        output.append(
            f"# {section['title']}\n"
        )

        body = render_section(
            client,
            model,
            section,
            generation_defaults,
            dependencies_index,
            dependencies_dir
        )

        output.append(body)
        output.append("\n")

    return "\n".join(output)


def render_source(
    client: OpenAI,
    model: str,
    source: dict[str, Any],
    generation_defaults: dict[str, Any],
    dependencies_index: dict[str, dict[str, Any]],
    dependencies_dir: pathlib.Path
) -> str:

    mode = source["mode"]

    generation = merge_generation(
        generation_defaults,
        source.get("generation")
    )

    if mode == "self":
        return source["content"]

    if mode in ("generate", "preprocess"):
        prompt = resolve_prompt(
            client,
            model,
            source,
            generation,
            dependencies_index,
            dependencies_dir
        )

        return generate_text(
            client,
            generation.get("model", model),
            prompt,
            generation
        )

    if mode == "enrich":
        prompt = (
            "Improve and enrich the following code/text.\n\n"
            f"{source['content']}"
        )

        return generate_text(
            client,
            generation.get("model", model),
            prompt,
            generation
        )

    if mode == "template":
        template = source["template"]

        variables = source.get("variables", {})

        rendered = template

        for key, value in variables.items():
            rendered = rendered.replace(
                f"{{{{{key}}}}}",
                str(value)
            )

        return rendered

    die(f"Unknown source mode: {mode}")


def process_resources(
    resources: list[dict[str, Any]],
    output_dir: pathlib.Path
) -> None:

    for resource in resources:
        rtype = resource["type"]

        if rtype == "copy":
            src = pathlib.Path(
                os.path.expanduser(resource["from"])
            )

            dst = output_dir / resource["to"]

            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                ensure_parent(dst)
                shutil.copy2(src, dst)

        elif rtype == "git-clone":
            repo = resource["repository"]

            dst = output_dir / resource.get(
                "to",
                pathlib.Path(repo).stem
            )

            cmd = [
                "git",
                "clone",
                repo,
                str(dst)
            ]

            branch = resource.get("branch")

            if branch:
                cmd.extend(["--branch", branch])

            subprocess.run(cmd, check=True)

        else:
            die(f"Unknown resource type: {rtype}")


def run_hooks(
    hooks: list[str],
    cwd: pathlib.Path
) -> None:

    for hook in hooks:
        subprocess.run(
            hook,
            shell=True,
            cwd=cwd,
            check=True
        )


def process_agents(
    agents: list[dict[str, Any]],
    output_dir: pathlib.Path
) -> None:
    if not agents:
        return

    agents_dir = output_dir / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)

    for index, agent in enumerate(agents, start=1):
        # Keep agent output deterministic and filesystem-safe.
        provider = str(agent.get("provider", "agent")).strip() or "agent"
        mode = str(agent.get("mode", "mode")).strip() or "mode"
        safe_provider = provider.replace("/", "-").replace(" ", "-")
        safe_mode = mode.replace("/", "-").replace(" ", "-")

        path = agents_dir / f"{index:02d}-{safe_provider}-{safe_mode}.json"
        write_text_file(path, json.dumps(agent, indent=2))


def process_dependencies(
    dependencies: list[dict[str, Any]],
    output_dir: pathlib.Path
) -> tuple[dict[str, dict[str, Any]], pathlib.Path]:
    dependencies_dir = output_dir / "dependencies"
    dependencies_dir.mkdir(parents=True, exist_ok=True)

    index: dict[str, dict[str, Any]] = {}
    lines = ["# Dependencies", ""]

    for dep in dependencies:
        dep_id = dep["id"]
        index[dep_id] = dep
        lines.append(f"- {format_dependency(dep)}")

        dep_dir = dependencies_dir / dep_id
        dep_dir.mkdir(parents=True, exist_ok=True)
        retrieval_script = dep.get("retrieval-script")
        if retrieval_script:
            subprocess.run(
                retrieval_script,
                shell=True,
                cwd=dep_dir,
                check=True
            )

    write_text_file(
        dependencies_dir / "DEPENDENCIES.md",
        "\n".join(lines) + "\n"
    )
    return index, dependencies_dir


def preprocess_manifest() -> None:
    manifest, manifest_path = load_manifest()

    config = manifest["config"]
    generation_defaults = manifest.get("generation", {})
    dependencies = manifest.get("dependencies", [])
    dependencies_index = {dep["id"]: dep for dep in dependencies}
    dependencies_dir = pathlib.Path("dependencies")
    dependencies_dir.mkdir(parents=True, exist_ok=True)

    client = create_client(config)
    model = config["model"]

    for file_spec in manifest["files"]:
        if "sections" in file_spec:
            for section in file_spec["sections"]:
                if section.get("mode") != "preprocess":
                    continue

                generation = merge_generation(
                    generation_defaults,
                    section.get("generation")
                )

                meta_prompt = section["prompt"]
                meta_prompt = resolve_dependency_tokens(
                    meta_prompt,
                    dependencies_index,
                    dependencies_dir
                )
                final_prompt = generate_text(
                    client,
                    generation.get("model", model),
                    meta_prompt,
                    generation
                )

                section["prompt"] = final_prompt
                section["mode"] = "generate"
                section.pop("preprocess", None)

        elif "source" in file_spec:
            source = file_spec["source"]
            if source.get("mode") != "preprocess":
                continue

            generation = merge_generation(
                generation_defaults,
                source.get("generation")
            )

            meta_prompt = source["prompt"]
            meta_prompt = resolve_dependency_tokens(
                meta_prompt,
                dependencies_index,
                dependencies_dir
            )
            final_prompt = generate_text(
                client,
                generation.get("model", model),
                meta_prompt,
                generation
            )

            source["prompt"] = final_prompt
            source["mode"] = "generate"
            source.pop("preprocess", None)

    backup_path = manifest_path.with_name(
        f"_{manifest_path.name}"
    )
    shutil.move(str(manifest_path), str(backup_path))
    save_manifest(manifest, manifest_path)

    print(f"Backed up: {backup_path}")
    print(f"Wrote preprocessed manifest: {manifest_path}")


def generate() -> None:
    manifest, _ = load_manifest()

    config = manifest["config"]

    generation_defaults = manifest.get(
        "generation",
        {}
    )

    output_dir = pathlib.Path(
        os.path.expanduser(config["output_dir"])
    )

    output_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    dependencies_index, dependencies_dir = process_dependencies(
        manifest.get("dependencies", []),
        output_dir
    )

    client = create_client(config)

    model = config["model"]

    # --------------------------------------------------------
    # Files
    # --------------------------------------------------------

    for file_spec in manifest["files"]:
        path = output_dir / file_spec["path"]

        print(f"Generating: {path}")

        if "sections" in file_spec:
            content = render_sections_file(
                client,
                model,
                file_spec,
                generation_defaults,
                dependencies_index,
                dependencies_dir
            )

        elif "source" in file_spec:
            content = render_source(
                client,
                model,
                file_spec["source"],
                generation_defaults,
                dependencies_index,
                dependencies_dir
            )

        else:
            die(
                f"Invalid file spec: {file_spec}"
            )

        write_text_file(path, content)

    skill_md = output_dir / "SKILL.md"
    if skill_md.exists() and manifest.get("dependencies"):
        dep_lines = ["", "## Dependencies", ""]
        for dep in manifest["dependencies"]:
            dep_lines.append(f"- {format_dependency(dep)}")
        with skill_md.open("a") as f:
            f.write("\n".join(dep_lines) + "\n")

    # --------------------------------------------------------
    # Resources
    # --------------------------------------------------------

    process_resources(
        manifest.get("resources", []),
        output_dir
    )

    # --------------------------------------------------------
    # Agents
    # --------------------------------------------------------

    process_agents(
        manifest.get("agents", []),
        output_dir
    )

    # --------------------------------------------------------
    # Hooks
    # --------------------------------------------------------

    hooks = manifest.get("hooks", {})

    post_hooks = hooks.get(
        "post-generate",
        []
    )

    run_hooks(post_hooks, output_dir)

    print("\nGeneration complete.")


# ============================================================
# Init
# ============================================================

def init_manifest(use_yaml: bool) -> None:

    if use_yaml:
        if yaml is None:
            die("PyYAML not installed.")

        path = pathlib.Path("MANIFEST.yaml")

        if path.exists():
            die("MANIFEST.yaml already exists.")

        with path.open("w") as f:
            yaml.dump(
                DEFAULT_MANIFEST,
                f,
                sort_keys=False
            )

    else:
        path = pathlib.Path("MANIFEST.json")

        if path.exists():
            die("MANIFEST.json already exists.")

        with path.open("w") as f:
            json.dump(
                DEFAULT_MANIFEST,
                f,
                indent=2
            )

    print(f"Created: {path}")


# ============================================================
# CLI
# ============================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skilltk.py"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True
    )

    # init
    init_parser = subparsers.add_parser(
        "init"
    )

    group = init_parser.add_mutually_exclusive_group()

    group.add_argument(
        "--yaml",
        action="store_true"
    )

    group.add_argument(
        "--json",
        action="store_true"
    )

    # generate
    subparsers.add_parser(
        "generate"
    )
    subparsers.add_parser(
        "preprocess"
    )

    return parser


def main() -> None:
    parser = build_parser()

    args = parser.parse_args()

    if args.command == "init":
        use_yaml = not args.json

        init_manifest(use_yaml)

    elif args.command == "generate":
        generate()

    elif args.command == "preprocess":
        preprocess_manifest()

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
