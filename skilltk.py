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


def ensure_parent(path: pathlib.Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def write_text_file(path: pathlib.Path, content: str) -> None:
    ensure_parent(path)

    with path.open("w") as f:
        f.write(content)


def read_text(path: pathlib.Path) -> str:
    with path.open("r") as f:
        return f.read()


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


def run_preprocess(
    client: OpenAI,
    model: str,
    preprocess: dict[str, Any],
    generation: dict[str, Any]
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
    generation: dict[str, Any]
) -> str:
    prompt = item["prompt"]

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
        preprocess_generation
    )


def render_section(
    client: OpenAI,
    model: str,
    section: dict[str, Any],
    generation_defaults: dict[str, Any]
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
            generation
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
    generation_defaults: dict[str, Any]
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
            generation_defaults
        )

        output.append(body)
        output.append("\n")

    return "\n".join(output)


def render_source(
    client: OpenAI,
    model: str,
    source: dict[str, Any],
    generation_defaults: dict[str, Any]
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
            generation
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
                generation_defaults
            )

        elif "source" in file_spec:
            content = render_source(
                client,
                model,
                file_spec["source"],
                generation_defaults
            )

        else:
            die(
                f"Invalid file spec: {file_spec}"
            )

        write_text_file(path, content)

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

    return parser


def main() -> None:
    parser = build_parser()

    args = parser.parse_args()

    if args.command == "init":
        use_yaml = not args.json

        init_manifest(use_yaml)

    elif args.command == "generate":
        generate()

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
