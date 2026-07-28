"""`hermes kb` operator command, intentionally separate from agent memory."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from plugins.knowledge_base.dashvector.config import plugin_config_path, write_default_config
from plugins.knowledge_base.dashvector.service import KnowledgeBaseService


_MODEL_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,}", re.IGNORECASE)


def _excerpt(text: str, query: str, *, limit: int = 360) -> tuple[str, bool]:
    """Return a terminal-sized excerpt anchored near a matching model token."""
    if len(text) <= limit:
        return text, False
    lowered = text.casefold()
    anchor = 0
    for token in _MODEL_TOKEN_RE.findall(query.casefold()):
        position = lowered.find(token)
        if position >= 0:
            anchor = position
            break
    start = max(0, anchor - 80)
    end = min(len(text), start + limit)
    if end == len(text):
        start = max(0, end - limit)
    snippet = text[start:end].strip()
    if start:
        snippet = "..." + snippet
    if end < len(text):
        snippet += "..."
    return snippet, True


def register_cli(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="kb_action", required=True)
    commands.add_parser("init", help="Create plugin config and initialize the collection")
    add = commands.add_parser("add", help="Import or resume importing a local file")
    add.add_argument("path")
    add.add_argument("--force", action="store_true", help="Re-index even if file content is unchanged")
    commands.add_parser("status", help="Show collection and manifest diagnostics")
    commands.add_parser("list", help="List imported documents")
    search = commands.add_parser("search", help="Search scoped knowledge-base documents")
    search.add_argument("query")
    search.add_argument("--top-k", type=int, default=None)
    search.add_argument("--full", action="store_true", help="Print complete matching chunks instead of excerpts")
    remove = commands.add_parser("remove", help="Delete a document and its vectors")
    remove.add_argument("source_or_document_id")
    rebuild = commands.add_parser("rebuild", help="Re-import a document from its source path")
    rebuild.add_argument("source_or_document_id")


def kb_command(args: argparse.Namespace) -> int:
    if args.kb_action == "init":
        created = not plugin_config_path().exists()
        path = write_default_config()
        print(f"Knowledge-base config {'created' if created else 'already exists'}: {path}")
        try:
            print(json.dumps(KnowledgeBaseService.from_environment().initialize(), ensure_ascii=False, indent=2))
            return 0
        except Exception as exc:
            print(f"Configuration template is ready; collection initialization deferred: {type(exc).__name__}")
            return 0
    service = KnowledgeBaseService.from_environment()
    if args.kb_action == "add":
        result = service.add(args.path, force=args.force)
    elif args.kb_action == "status":
        result = service.status()
    elif args.kb_action == "list":
        result = {"documents": service.manifest.list_documents(scope=service._scope_key)}
    elif args.kb_action == "search":
        try:
            hits = service.search(args.query, top_k=args.top_k)
            result = {
                "ok": True,
                "results": [
                    {
                        "score": hit.score,
                        "citation": hit.citation,
                        "text": hit.text if args.full else _excerpt(hit.text, args.query)[0],
                        "truncated": False if args.full else _excerpt(hit.text, args.query)[1],
                    }
                    for hit in hits
                ],
            }
        except Exception as exc:
            result = {"ok": False, "error": type(exc).__name__}
    elif args.kb_action == "remove":
        result = service.remove(args.source_or_document_id)
    elif args.kb_action == "rebuild":
        result = service.rebuild(args.source_or_document_id)
    else:  # argparse keeps this unreachable, but leave a safe contract.
        result = {"ok": False, "error": "unknown_action"}
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result.get("ok", True) else 1
