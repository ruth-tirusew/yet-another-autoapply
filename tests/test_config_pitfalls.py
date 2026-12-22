"""Config footguns: chat-only providers vs embeddings, and settings saves that erase keys."""

from __future__ import annotations

import pytest

from src.config_store import get_collection, save_collection
from src.matching.vectors import embedding_settings
from src.tenant import set_tenant_user_id
from src.web.services.config_service import save_models_config
from tests.web_helpers import auth_client  # noqa: F401


@pytest.mark.parametrize("provider", ["anthropic", "groq"])
def test_chat_only_providers_keep_embeddings_on_local_ollama(auth_client, provider):
    set_tenant_user_id(1)
    models = get_collection("models", user_id=1)
    save_collection("models", {**models, "provider": provider}, user_id=1)

    assert embedding_settings(1) == ("ollama", "mxbai-embed-large")


def test_saving_the_models_form_keeps_keys_it_has_no_field_for(auth_client):
    set_tenant_user_id(1)
    models = get_collection("models", user_id=1)
    save_collection("models", {**models, "ollama_think": True}, user_id=1)

    save_models_config(
        {"provider": "ollama", "default_model": "a:1b", "quality_model": "b:2b", "grading_model": "", "ollama_host": "http://h:1"}
    )

    saved = get_collection("models", user_id=1)
    assert saved["quality"] == "b:2b" and saved["ollama_host"] == "http://h:1"
    assert saved["ollama_think"] is True
