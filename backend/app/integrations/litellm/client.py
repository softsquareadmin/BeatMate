"""Direct LiteLLM Python SDK integration; no proxy service or gateway credentials."""

import base64
import importlib
import json
import os
import threading
import time
from pathlib import Path

import yaml
from dotenv import dotenv_values

from backend.app.core.errors import AppError
from backend.app.core.settings import ROOT, get_settings
from backend.app.integrations.litellm.catalog import PROVIDERS, ProviderCatalog, model_metadata
from backend.app.integrations.litellm.failure_details import rate_limit_details, rate_limit_guidance
from backend.app.integrations.litellm.response_schema import response_json_schema


class LLMError(AppError):
    def __init__(self, message, transient=False, http_status=None):
        super().__init__(message, 503, "llm_error")
        self.transient = transient
        self.http_status = http_status
        self.metrics = {}


class LLMClient:
    def __init__(self, settings=None, sdk=None):
        self._explicit_settings = settings is not None
        self.settings = settings or get_settings()
        self._sdk = sdk
        self._cache = None
        self._expires = 0
        self._lock = threading.Lock()
        self.catalog = ProviderCatalog(self)

    @property
    def sdk(self):
        if self._sdk is None:
            os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
            try:
                self._sdk = importlib.import_module("litellm")
            except ImportError as error:
                raise LLMError(
                    "Install requirements.txt in the backend/worker environment to enable the LiteLLM SDK."
                ) from error
        return self._sdk

    def declarations(self):
        path = Path(self.settings.model_config_file)
        if not path.is_absolute():
            path = ROOT / path
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not data:
                raise ValueError()
            for item in data.values():
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("model"), str)
                    or "/" not in item["model"]
                    or not isinstance(item.get("api_key_env"), str)
                ):
                    raise ValueError()
            return data
        except (OSError, ValueError, yaml.YAMLError) as error:
            raise LLMError(
                "Invalid model registry. Configure MODEL_CONFIG_FILE with provider-prefixed models and api_key_env names."
            ) from error

    def credential(self, entry):
        name = entry["api_key_env"]
        # Injected settings stay isolated for tests/custom clients. Production
        # credentials are resolved live so startup-cached empty keys cannot mask .env edits.
        if self._explicit_settings and hasattr(self.settings, name.lower()):
            return getattr(self.settings, name.lower())
        return os.environ.get(name) or dotenv_values(ROOT / ".env").get(name) or ""

    def discover(self, refresh=False):
        with self._lock:
            if not refresh and self._cache is not None and time.monotonic() < self._expires:
                return self._cache
            models = [self.describe_model(alias, entry) for alias, entry in self.declarations().items()]
            self._cache = {
                "sdk_available": True,
                "connected": any(m["credential_configured"] for m in models),
                "models": models,
                "cache_seconds": 60,
                "access_verified": False,
                "message": "Local metadata; provider access is checked when loading provider model lists.",
            }
            self._expires = time.monotonic() + 60
            return self._cache

    def describe_model(self, alias, entry):
        if self._sdk is not None:
            try:
                metadata = self._sdk.get_model_info(entry["model"])
            except Exception:
                metadata = {}
        else:
            metadata = model_metadata(entry["model"])
        overrides = entry.get("capabilities", {})

        def capability(key):
            return overrides.get(key, metadata.get(key)) is True

        structured = capability("supports_response_schema")
        output = overrides.get("text_output", metadata.get("mode") in {"chat", "completion"}) is True
        context = overrides.get("max_input_tokens") or metadata.get("max_input_tokens") or 0
        efforts = []
        if capability("supports_reasoning"):
            efforts = [
                level for level in ("none", "minimal", "low", "medium", "high", "xhigh", "max")
                if overrides.get(
                    f"supports_{level}_reasoning_effort",
                    metadata.get(f"supports_{level}_reasoning_effort", level in {"low", "medium", "high"}),
                ) is True
            ]
        # Gemini's installed SDK adapter accepts these levels; it does not map xhigh/max.
        if entry["model"].startswith("gemini/"):
            efforts = [level for level in efforts if level in {"low", "medium", "high"}]
        return {
            "alias": alias,
            "model": entry["model"],
            "display_name": entry.get("display_name", alias),
            "provider": entry["model"].split("/", 1)[0],
            "reasoning_efforts": efforts,
            "default_reasoning_effort": entry.get("reasoning_effort"),
            "credential_configured": bool(self.credential(entry)),
            "audio_eligible": capability("supports_audio_input") and structured and output,
            "reasoning_eligible": structured
            and output
            and context >= self.settings.min_reasoning_context_tokens,
            "capabilities": {
                "audio_input": capability("supports_audio_input"),
                "structured_output": structured,
                "text_output": output,
                "max_input_tokens": context,
            },
            "metadata_source": "declaration" if overrides else "sdk",
            "transport": entry.get(
                "transport", "provider_files" if entry["model"].startswith("gemini/") else "inline"
            ),
            "audio_formats": entry.get(
                "audio_formats",
                ["mp3", "wav", "m4a", "mp4", "ogg"]
                if entry["model"].startswith("gemini/")
                else ["mp3", "wav"],
            ),
            "max_output_tokens": entry.get(
                "max_output_tokens", min(metadata.get("max_output_tokens") or 16384, 65536)
            ),
        }

    def entry(self, alias):
        entry = self.declarations().get(alias)
        if entry:
            return entry
        provider, separator, name = alias.partition("/")
        if separator and name and provider in PROVIDERS:
            return {"model": alias, "api_key_env": PROVIDERS[provider][1]}
        raise LLMError(f"Unknown model alias '{alias}'. Refresh model settings.")

    def require_model(self, alias, stage):
        key = "audio_eligible" if stage in {"pass1", "verification"} else "reasoning_eligible"
        model = self.describe_model(alias, self.entry(alias))
        if not model or not model[key]:
            raise LLMError(
                f"Model alias '{alias}' is unavailable or lacks {stage} capabilities. Update the model registry and refresh models."
            )
        return model

    def options(self, alias):
        entry = self.entry(alias)
        credential = self.credential(entry)
        if not credential:
            raise LLMError(
                f"Set {entry['api_key_env']} in the backend/worker environment before processing recordings."
            )
        return {
            "model": entry["model"],
            "api_key": credential,
            "timeout": self.settings.ai_timeout_seconds,
            "num_retries": 0,
        }

    def validate_reasoning_effort(self, alias, effort):
        if effort is not None and effort not in self.describe_model(alias, self.entry(alias))["reasoning_efforts"]:
            raise AppError(f"Model '{alias}' does not support reasoning effort '{effort}'.")

    def complete(self, alias, messages, schema, max_tokens, reasoning_effort=None):
        options = self.options(alias)
        self.validate_reasoning_effort(alias, reasoning_effort)
        effort = reasoning_effort if reasoning_effort is not None else self.entry(alias).get("reasoning_effort")
        if effort is not None:
            options["reasoning_effort"] = effort
        # OpenAI's max effort is Responses-only. The SDK bridge preserves our
        # chat-shaped input/output while translating the schema and usage fields.
        if effort == "max" and options["model"].startswith("openai/"):
            name = options["model"].removeprefix("openai/").removeprefix("responses/")
            options["model"] = "openai/responses/" + name
        try:
            response = self.sdk.completion(
                **options,
                messages=messages,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema.__name__,
                        "strict": True,
                        "schema": response_json_schema(schema, options["model"]),
                    },
                },
                max_tokens=max_tokens,
                stream=False,
                drop_params=False,
            )
        except Exception as error:
            status = getattr(error, "status_code", None)
            transient = status in {408, 429, 500, 502, 503, 504} or type(error).__name__ in {
                "Timeout",
                "APIConnectionError",
            }
            details = rate_limit_details(error) if status == 429 else {}
            if status == 429:
                guidance = rate_limit_guidance(options["model"], details)
            elif status in {401, 403}:
                guidance = "Check the provider API key, model access and account permissions."
            elif status == 402:
                guidance = "Check the provider account's credits and billing before testing again."
            elif transient:
                guidance = "The provider is temporarily unavailable. Retry manually after service recovers."
            else:
                guidance = "Check provider credentials, model access and audio/schema compatibility."
            failure = LLMError(
                f"LiteLLM SDK inference failed for {options['model']} "
                f"({type(error).__name__}{', HTTP ' + str(status) if status else ''}). {guidance}",
                transient,
                status,
            )
            failure.metrics = {"details": {
                "request_model": options["model"],
                "http_status": status,
                **details,
                **({"reasoning_effort": effort} if effort is not None else {}),
            }}
            raise failure from error
        metrics = {}
        try:
            data = response if isinstance(response, dict) else response.model_dump()
            usage = data.get("usage") or {}
            hidden = getattr(response, "_hidden_params", {}) or {}
            cost = hidden.get("response_cost")
            estimated = False
            if cost is None:
                try:
                    cost = self.sdk.completion_cost(completion_response=response, model=options["model"])
                    estimated = cost is not None
                except Exception:
                    pass
            metrics = {
                "provider_model": data.get("model"),
                "input_tokens": usage.get("prompt_tokens"),
                "output_tokens": usage.get("completion_tokens"),
                "cost": cost,
                "details": {
                    "usage": usage,
                    "request_id": data.get("id"),
                    "cost_type": "estimated"
                    if estimated
                    else "reported"
                    if cost is not None
                    else "unavailable",
                    **({"reasoning_effort": effort} if effort is not None else {}),
                },
            }
            choice = data["choices"][0]
            if choice.get("finish_reason") != "stop":
                raise LLMError(
                    "AI response was truncated, blocked or unfinished. Use a shorter recording or a larger model output limit."
                )
            content = choice["message"].get("content")
            if not content:
                raise LLMError("AI response was empty or refused; no report was created.")
            return schema.model_validate_json(content), metrics
        except LLMError as error:
            error.metrics = metrics
            raise
        except (ValueError, KeyError, IndexError, TypeError) as error:
            failure = LLMError(
                "AI returned invalid structured output; validation failed and no report was created."
            )
            failure.metrics = metrics
            raise failure from error

    def audio_part(self, data, audio_format):
        return {
            "type": "input_audio",
            "input_audio": {"data": base64.b64encode(data).decode(), "format": audio_format},
        }

    def upload_file(self, alias, data, audio_format):
        options = self.options(alias)
        model = options.pop("model")
        provider = model.split("/", 1)[0]
        mime = {
            "mp3": "audio/mpeg",
            "wav": "audio/wav",
            "ogg": "audio/ogg",
            "m4a": "audio/mp4",
            "mp4": "video/mp4",
        }[audio_format]
        try:
            response = self.sdk.create_file(
                file=("recording." + audio_format, data, mime),
                purpose="user_data",
                custom_llm_provider=provider,
                **options,
            )
            file_id = response["id"] if isinstance(response, dict) else response.id
            return json.dumps({"alias": alias, "provider": provider, "id": file_id, "mime_type": mime})
        except Exception as error:
            status = getattr(error, "status_code", None)
            transient = status in {408, 429, 500, 502, 503, 504} or type(error).__name__ in {
                "Timeout",
                "APIConnectionError",
            }
            if status == 402:
                guidance = (
                    "Gemini billing requires attention. Check your project's prepaid credits and billing "
                    "at https://ai.studio/projects, then retry processing."
                    if provider == "gemini"
                    else "Check the provider account's credits and billing, then retry processing."
                )
            elif status in {401, 403}:
                guidance = "Check the provider API key and its permissions."
            elif status == 413:
                guidance = "The provider rejected the file size. Upload a smaller recording."
            elif status == 429:
                guidance = "The provider's rate limit or quota was reached. Check quota and retry shortly."
            elif transient:
                guidance = "The provider is temporarily unavailable. Retry processing shortly."
            else:
                guidance = "Check provider credentials and file-input support for the selected provider and model."
            raise LLMError(
                f"LiteLLM SDK file upload failed for {model} "
                f"({type(error).__name__}{', HTTP ' + str(status) if status else ''}). {guidance}",
                transient,
                status,
            ) from error

    def file_part(self, reference):
        record = json.loads(reference)
        return {
            "type": "file",
            "file": {
                "file_id": record["id"],
                **({"format": record["mime_type"]} if record.get("mime_type") else {}),
            },
        }

    def wait_for_file(self, reference):
        record = json.loads(reference)
        if record["provider"] != "gemini":
            return
        options = self.options(record["alias"])
        options.pop("model")
        deadline = time.monotonic() + min(120, self.settings.ai_timeout_seconds)
        while time.monotonic() < deadline:
            try:
                response = self.sdk.file_retrieve(
                    file_id=record["id"],
                    custom_llm_provider=record["provider"],
                    **options,
                )
            except Exception as error:
                raise LLMError(
                    "Could not check the uploaded audio file's processing status.", transient=True
                ) from error
            status = response.get("status") if isinstance(response, dict) else response.status
            if status == "processed":
                return
            if status == "error":
                raise LLMError("The provider could not process this recording.")
            time.sleep(1)
        raise LLMError(
            "The provider is still preparing this recording. Retry processing shortly.", transient=True
        )

    def delete_file(self, reference):
        try:
            record = json.loads(reference)
            options = self.options(record["alias"])
            options.pop("model")
            self.sdk.file_delete(file_id=record["id"], custom_llm_provider=record["provider"], **options)
        except Exception as error:
            if getattr(error, "status_code", None) == 404:
                return
            raise LLMError(
                "Provider file cleanup failed; the worker will retry. Legacy proxy file references require the original proxy for cleanup."
            ) from error


llm = LLMClient()
