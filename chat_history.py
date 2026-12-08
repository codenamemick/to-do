"""Persist chat turns before generation and keep completed replies in SQLite."""

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import UUID
import fcntl
import re

from flask import Blueprint, current_app, jsonify, request

from models import AIChat, AIChatTurn, db


@contextmanager
def chat_lock(chat_id):
    """Hold one generation at a time per chat, including across app processes."""
    directory = Path(current_app.instance_path) / "chat-locks"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / chat_id).open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def chat_summary(chat):
    return {"id": chat.id, "title": chat.title, "updated_at": chat.updated_at.isoformat()}


def chat_snapshot(chat, generating):
    return {
        **chat_summary(chat),
        "turns": [
            {
                "id": turn.request_id,
                "prompt": turn.prompt,
                "reply": turn.reply,
                "error": turn.error or (
                    "The reply was interrupted. You can retry it." if turn.reply is None and not generating else None
                ),
            }
            for turn in chat.turns
        ],
    }


def make_chat_history(generate_reply):
    routes = Blueprint("chat_history", __name__, url_prefix="/api/ai/chats")
    schema_lock = Lock()

    @routes.before_request
    def ensure_chat_tables():
        with schema_lock:
            if not current_app.extensions.get("chat_history_ready"):
                db.metadata.create_all(db.engine, tables=[AIChat.__table__, AIChatTurn.__table__])
                current_app.extensions["chat_history_ready"] = True

    @routes.get("")
    def list_chats():
        chats = AIChat.query.order_by(AIChat.updated_at.desc(), AIChat.id).all()
        return jsonify(chats=[chat_summary(chat) for chat in chats])

    @routes.get("/<uuid:chat_id>")
    def get_chat(chat_id):
        chat = db.session.get(AIChat, str(chat_id))
        if chat is None:
            return jsonify(error="Chat not found."), 404
        if chat.turns and chat.turns[-1].reply is None and not chat.turns[-1].error:
            with chat_lock(chat.id) as available:
                if available:
                    db.session.expire_all()
                return jsonify(chat=chat_snapshot(chat, generating=not available))
        return jsonify(chat=chat_snapshot(chat, generating=False))

    @routes.post("/<uuid:chat_id>/turns")
    def send_turn(chat_id):
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get("prompt"), str) or not data["prompt"].strip():
            return jsonify(error="Enter a message to send."), 400
        think = data.get("think", False)
        if not isinstance(think, bool) or not isinstance(data.get("request_id"), str):
            return jsonify(error="The chat request is invalid."), 400
        try:
            request_id = str(UUID(data["request_id"]))
        except ValueError:
            return jsonify(error="The chat request is invalid."), 400

        chat_id = str(chat_id)
        prompt = data["prompt"].strip()
        with chat_lock(chat_id) as acquired:
            if not acquired:
                return jsonify(error="Qwen is already replying in this chat."), 409

            chat = db.session.get(AIChat, chat_id)
            turn = AIChatTurn.query.filter_by(request_id=request_id).first()
            if turn and (turn.chat_id != chat_id or turn.prompt != prompt):
                return jsonify(error="This message already belongs to another request."), 409
            if turn and turn.reply is not None:
                return jsonify(chat=chat_snapshot(chat, generating=False))

            now = datetime.now(timezone.utc).replace(tzinfo=None)
            if chat is None:
                title = " ".join(prompt.split())
                if len(title) > 72:
                    title = title[:71].rstrip() + "…"
                chat = AIChat(id=chat_id, title=title or "New chat", updated_at=now)
                db.session.add(chat)
            elif turn and chat.turns[-1].id != turn.id:
                return jsonify(error="Only the latest unanswered message can be retried."), 409

            if turn is None:
                if chat.turns and chat.turns[-1].reply is None and not chat.turns[-1].error:
                    chat.turns[-1].error = "The reply was interrupted."
                context = {
                    key: data[key] for key in ("wiki_folder", "wiki_file")
                    if isinstance(data.get(key), str) and len(data[key]) <= 1024
                }
                if data.get("wiki_active") is True:
                    context["wiki_active"] = True
                turn = AIChatTurn(request_id=request_id, prompt=prompt, wiki_context=context)
                chat.turns.append(turn)
            turn.error = None
            chat.updated_at = now

            history = []
            recent_task_refs = []
            recent_drafts = []
            recent_wiki_files = []
            for previous in chat.turns:
                if previous.reply:
                    recent_task_refs = previous.reply.get("references") or recent_task_refs
                    recent_drafts = previous.reply.get("wiki_drafts") or recent_drafts
                    csv_paths = [path for path in previous.reply.get("wiki_paths", []) if path.lower().endswith(".csv")]
                    if not csv_paths and previous.reply.get("wiki_changed"):
                        # Recover the path from confirmed CSV writes saved before path metadata existed.
                        csv_paths = re.findall(r"^Saved Wiki CSV (.+\.csv) with \d+ data rows?\.$",
                                               previous.reply["reply"], re.I | re.M)
                    recent_wiki_files = csv_paths or recent_wiki_files
                    history.extend([
                        {"role": "user", "content": previous.prompt},
                        {"role": "assistant", "content": previous.reply["reply"]},
                    ])
            history.append({"role": "user", "content": turn.prompt})
            context = {
                **turn.wiki_context,
                "recent_task_refs": recent_task_refs,
                "recent_wiki_drafts": recent_drafts,
                "recent_wiki_files": recent_wiki_files,
                "active_chat_id": chat_id,
            }
            if isinstance(data.get("wiki_csv_preview"), str) and data.get("wiki_file") == context.get("wiki_file"):
                # Inspect on this request only. Unsaved file contents stay out of the chat database.
                context["wiki_csv_preview"] = data["wiki_csv_preview"]
            db.session.commit()

            # Leave the database available while Ollama works.
            response = current_app.make_response(generate_reply(history, think, context))
            result = response.get_json(silent=True) or {}
            if response.status_code == 200 and isinstance(result.get("reply"), str):
                turn.reply = result
            else:
                turn.error = result.get("error") or "Qwen couldn’t reply. Try again."
            chat.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
            db.session.commit()
            return jsonify(chat=chat_snapshot(chat, generating=False))

    @routes.delete("/<uuid:chat_id>")
    def delete_chat(chat_id):
        chat_id = str(chat_id)
        with chat_lock(chat_id) as acquired:
            if not acquired:
                return jsonify(error="Wait for Qwen to finish this reply before deleting the chat."), 409
            chat = db.session.get(AIChat, chat_id)
            if chat is not None:
                db.session.delete(chat)
                db.session.commit()
        return "", 204

    return routes
