import json
import logging
import socket
import time
from typing import Any, TypedDict
from urllib.parse import urlparse

from openai import APIConnectionError, AzureOpenAI
from pydantic import BaseModel, Field

from .settings import Settings
from .circuit_breaker import CircuitBreaker

log = logging.getLogger("pfe_agent.llm")

_AZURE_CB: CircuitBreaker | None = None


def _azure_cb(settings: Settings) -> CircuitBreaker:
    global _AZURE_CB
    if _AZURE_CB is None or _AZURE_CB.fail_threshold != settings.azure_cb_fail_threshold or _AZURE_CB.cooldown_seconds != settings.azure_cb_cooldown_seconds:
        _AZURE_CB = CircuitBreaker(fail_threshold=settings.azure_cb_fail_threshold, cooldown_seconds=settings.azure_cb_cooldown_seconds)
    return _AZURE_CB


class LLMReply(BaseModel):
    reply_text: str = Field(..., description="Texte de réponse final (en français).")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Confiance de 0 à 1.")
    send: bool = Field(..., description="Indique si la réponse est suffisamment sûre pour être envoyée.")
    safety_flags: list[str] = Field(default_factory=list, description="Drapeaux de sécurité détectés.")
    why: str = Field(..., description="Pourquoi cette décision.")


class LLMUsage(TypedDict, total=False):
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    provider: str
    duration_ms: int
    request_messages: list[dict[str, Any]]
    raw_response: str


def generate_json_only(
    *,
    settings: Settings,
    system_prompt: str,
    user_payload: dict[str, Any],
    max_tokens: int = 600,
) -> tuple[str, dict[str, Any]]:
    """
    Low-level helper used for internal structured tasks (memory, classification, etc.).
    Returns (raw_json_text, meta).
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        {"role": "user", "content": "Réponds uniquement avec du JSON valide. Aucun texte autour du JSON."},
    ]

    started = time.perf_counter()
    meta: dict[str, Any] = {"provider": settings.llm_provider, "request_messages": messages}

    if settings.llm_provider.lower() == "local_hf":
        prompt = _hf_build_prompt(settings=settings, system_prompt=system_prompt, user_payload=user_payload)
        gen = _hf_generate_json(settings=settings, prompt=prompt)
        meta["duration_ms"] = int((time.perf_counter() - started) * 1000)
        meta["raw_response"] = gen[:8000]
        return (gen.strip(), meta)

    client = _build_client(settings)
    model_name = settings.azure_openai_deployment or "unknown"
    try:
        completion = client.chat.completions.create(
            model=model_name,
            messages=messages,
            temperature=0.2,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
        raw = completion.choices[0].message.content or ""
        usage_block = getattr(completion, "usage", None)
        if usage_block:
            meta["prompt_tokens"] = int(getattr(usage_block, "prompt_tokens", 0) or 0)
            meta["completion_tokens"] = int(getattr(usage_block, "completion_tokens", 0) or 0)
            meta["total_tokens"] = int(getattr(usage_block, "total_tokens", 0) or 0)
    except Exception:
        completion = client.chat.completions.create(
            model=model_name,
            messages=messages,
            temperature=0.2,
            max_tokens=max_tokens,
        )
        raw = completion.choices[0].message.content or ""
        usage_block = getattr(completion, "usage", None)
        if usage_block:
            meta["prompt_tokens"] = int(getattr(usage_block, "prompt_tokens", 0) or 0)
            meta["completion_tokens"] = int(getattr(usage_block, "completion_tokens", 0) or 0)
            meta["total_tokens"] = int(getattr(usage_block, "total_tokens", 0) or 0)

    meta["duration_ms"] = int((time.perf_counter() - started) * 1000)
    meta["model"] = model_name
    meta["raw_response"] = raw[:8000]
    return (_strip_code_fences(raw), meta)


def _normalize_azure_endpoint(raw: str) -> str:
    u = raw.strip().strip('"').strip("'")
    if not u.lower().startswith(("http://", "https://")):
        u = "https://" + u
    return u.rstrip("/")


def _check_endpoint_dns(endpoint: str) -> None:
    parsed = urlparse(endpoint)
    host = parsed.hostname
    if not host:
        raise RuntimeError(
            "AZURE_OPENAI_ENDPOINT est invalide (aucun nom d'hôte). "
            "Exemple attendu: https://TON_RESOURCE.openai.azure.com"
        )
    try:
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise RuntimeError(
            f"Le nom «{host}» ne se résout pas (DNS / réseau). "
            "Copie-colle l’URL exacte «Endpoint» depuis Azure Portal → ta ressource → Keys and Endpoint. "
            "Si tu as un domaine *.cognitiveservices.azure.com qui échoue, essaie l’URL en *.openai.azure.com si le portail la propose. "
            f"Vérifie aussi ta connexion Internet / VPN / pare-feu. Détail: {e}"
        ) from e


def _build_client(settings: Settings) -> AzureOpenAI:
    if not settings.azure_openai_api_key:
        raise RuntimeError("Missing AZURE_OPENAI_API_KEY")
    if not settings.azure_openai_endpoint:
        raise RuntimeError("Missing AZURE_OPENAI_ENDPOINT")
    if not settings.azure_openai_api_version:
        raise RuntimeError("Missing AZURE_OPENAI_API_VERSION")
    if not settings.azure_openai_deployment:
        raise RuntimeError("Missing AZURE_OPENAI_DEPLOYMENT")

    endpoint = _normalize_azure_endpoint(settings.azure_openai_endpoint)
    _check_endpoint_dns(endpoint)
    log.debug("Azure OpenAI endpoint normalisé: %s", endpoint)

    return AzureOpenAI(
        api_key=settings.azure_openai_api_key.strip(),
        azure_endpoint=endpoint,
        api_version=settings.azure_openai_api_version.strip(),
    )


_HF_CACHE: dict[str, tuple[object, object]] = {}


def _hf_build_prompt(*, settings: Settings, system_prompt: str, user_payload: dict[str, Any]) -> str:
    """
    Construit un prompt adapté aux modèles "instruct/chat" (ex: Phi-3) via chat template si disponible.
    Fallback: format texte simple.
    """
    _model, tokenizer = _hf_load(settings)
    instruction = (
        "Réponds au message en respectant STRICTEMENT le schéma demandé. "
        "Réponds uniquement avec du JSON valide correspondant au schéma. "
        "Aucun texte autour du JSON."
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        {"role": "user", "content": instruction},
    ]

    apply = getattr(tokenizer, "apply_chat_template", None)
    if callable(apply):
        rendered = tokenizer.apply_chat_template(
            messages,
            tokenize=False,
            add_generation_prompt=True,
        )
        return (rendered or "").strip()

    # Fallback (ancien format)
    return (
        f"SYSTEM:\n{system_prompt}\n\n"
        f"USER:\n{json.dumps(user_payload, ensure_ascii=False)}\n\n"
        f"INSTRUCTION:\n{instruction}\n\n"
        "JSON:\n"
    )


def _hf_load(settings: Settings):
    """
    Chargement lazy du modèle local HuggingFace.
    Note: nécessite `torch` + `transformers`.
    """
    key = f"{settings.local_hf_model_name}|{settings.local_hf_device}"
    cached = _HF_CACHE.get(key)
    if cached:
        return cached

    try:
        import torch
        from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer
    except Exception as e:
        raise RuntimeError(
            "LLM_PROVIDER=local_hf nécessite les dépendances: torch, transformers. "
            "Installe-les puis relance."
        ) from e

    model_name = settings.local_hf_model_name
    tokenizer = AutoTokenizer.from_pretrained(model_name, use_fast=True, trust_remote_code=True)
    if tokenizer.pad_token_id is None and tokenizer.eos_token_id is not None:
        tokenizer.pad_token = tokenizer.eos_token

    device = settings.local_hf_device.lower()
    use_cuda = device == "cuda" and torch.cuda.is_available()
    torch_dtype = torch.float16 if use_cuda else torch.float32

    # Certains modèles (ex: Phi-3 via remote code) attendent rope_scaling["type"].
    # On normalise pour éviter un crash si le champ manque.
    config = AutoConfig.from_pretrained(model_name, trust_remote_code=True)
    rope_scaling = getattr(config, "rope_scaling", None)
    if isinstance(rope_scaling, dict) and rope_scaling:
        scaling_type = rope_scaling.get("type")
        # Phi-3 remote code peut planter si rope_scaling est partiel/incomplet.
        # Dans ce cas, on désactive le scaling pour revenir au RoPE standard.
        if not scaling_type:
            config.rope_scaling = None
        elif scaling_type == "longrope":
            required = ("short_factor", "long_factor")
            if any(k not in rope_scaling for k in required):
                config.rope_scaling = None

    model = AutoModelForCausalLM.from_pretrained(
        model_name,
        config=config,
        torch_dtype=torch_dtype,
        trust_remote_code=True,
        attn_implementation="eager",
    )

    if use_cuda:
        model = model.to("cuda")
    else:
        model = model.to("cpu")

    model.eval()
    _HF_CACHE[key] = (model, tokenizer)
    return model, tokenizer


def _hf_generate_json(*, settings: Settings, prompt: str) -> str:
    import torch

    model, tokenizer = _hf_load(settings)
    inputs = tokenizer(prompt, return_tensors="pt", truncation=False)
    if getattr(model, "device", None) is not None:
        inputs = {k: v.to(model.device) for k, v in inputs.items()}

    # On tronque le prompt pour garder la place des tokens générés (fenêtre de contexte limitée).
    max_positions = int(getattr(getattr(model, "config", None), "max_position_embeddings", 0) or 0)
    if not max_positions:
        tok_max = int(getattr(tokenizer, "model_max_length", 0) or 0)
        # Certains tokenizers utilisent un "sentinel" énorme; on l'ignore.
        if 0 < tok_max < 100_000:
            max_positions = tok_max
        else:
            max_positions = 2048
    max_new = 350
    input_ids = inputs.get("input_ids")
    if input_ids is not None and input_ids.shape[-1] > (max_positions - max_new):
        keep = max_positions - max_new
        inputs["input_ids"] = input_ids[:, -keep:]
        attn = inputs.get("attention_mask")
        if attn is not None:
            inputs["attention_mask"] = attn[:, -keep:]

    with torch.no_grad():
        out = model.generate(
            **inputs,
            max_new_tokens=max_new,
            do_sample=False,
            # Compat: certains modèles remote (Phi-3) ne sont pas alignés avec DynamicCache
            # des versions récentes de transformers. Désactiver le KV cache évite ces crashs.
            use_cache=False,
            eos_token_id=tokenizer.eos_token_id,
            pad_token_id=tokenizer.eos_token_id,
        )

    text = tokenizer.decode(out[0], skip_special_tokens=True)
    # Le modèle renvoie prompt + suite. On extrait la partie après le prompt.
    if text.startswith(prompt):
        text = text[len(prompt) :]
    return text.strip()


def _extract_first_json_object(text: str) -> str | None:
    """
    Extrait le premier objet JSON {...} dans un texte (heuristique simple).
    """
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    for i in range(start, len(text)):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def _extract_all_json_objects(text: str) -> list[str]:
    """
    Extrait tous les objets JSON {...} dans un texte (heuristique simple).
    Utile quand un modèle local "répète" le prompt avant de donner la réponse.
    """
    t = text or ""
    objs: list[str] = []
    i = 0
    while i < len(t):
        start = t.find("{", i)
        if start == -1:
            break
        depth = 0
        for j in range(start, len(t)):
            c = t[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    objs.append(t[start : j + 1])
                    i = j + 1
                    break
        else:
            break
    return objs


def _strip_code_fences(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        # enlève la première fence et la dernière si présente
        t = t.split("\n", 1)[-1]
        if t.endswith("```"):
            t = t[: -3]
    return t.strip()


def generate_reply(*, settings: Settings, provider: str, message_text: str, extra_context: dict[str, Any] | None = None) -> LLMReply:
    """
    Demande au LLM une réponse structurée.
    On force une sortie JSON pour pouvoir appliquer une policy fiable.
    """
    extra_context = extra_context or {}
    # Optional: template directive (email type / required fields)
    template_directive = ""
    t = (extra_context or {}).get("response_template")
    if isinstance(t, str) and t.strip():
        template_directive = "\n\nFORMAT:\n" + t.strip()

    system_prompt = (
        "Tu es un assistant autonome sécurisé. "
        "Tu dois répondre à l'utilisateur en français. "
        "Tu dois produire UNE réponse courte et utile. "
        "Tu ne dois pas demander de secrets ni de données financières. "
        "Tu dois évaluer ton niveau de confiance et signaler les risques dans safety_flags. "
        "Si la réponse pourrait être dangereuse ou incertaine, mets send=false et propose un texte plus prudent."
    ) + template_directive

    user_prompt = {
        "provider": provider,
        "user_message": message_text,
        "extra_context": extra_context,
        "output_schema": {
            "reply_text": "string",
            "confidence": "number 0..1",
            "send": "boolean",
            "safety_flags": "string[]",
            "why": "string",
        },
    }

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False)},
        {
            "role": "user",
            "content": (
                "Réponds uniquement avec du JSON valide correspondant au schéma. "
                "Aucun texte autour du JSON."
            ),
        },
    ]

    # ---- Local HF mode ----
    if settings.llm_provider.lower() == "local_hf":
        prompt = _hf_build_prompt(settings=settings, system_prompt=system_prompt, user_payload=user_prompt)
        try:
            gen = _hf_generate_json(settings=settings, prompt=prompt)
            candidate = _extract_first_json_object(gen) or gen
            candidate = _strip_code_fences(candidate)
            try:
                data = json.loads(candidate)
                return LLMReply.model_validate(data)
            except Exception:
                # Fallback utile: on renvoie du texte brut (spécifique au message) plutôt que le message générique.
                reply_text = (candidate or "").strip()
                if not reply_text:
                    reply_text = "Merci pour votre message. Je vais vérifier et vous recontacter dès que possible."
                return LLMReply(
                    reply_text=reply_text[:1500],
                    confidence=0.2,
                    send=False,
                    safety_flags=["non_json_output_local_hf"],
                    why="Le modèle local n'a pas produit de JSON valide; réponse texte brute utilisée.",
                )
        except Exception as e:
            log.exception("Local HF error")
            return LLMReply(
                reply_text="Merci pour votre message. Je vais vérifier et vous recontacter dès que possible.",
                confidence=0.0,
                send=False,
                safety_flags=["local_hf_error"],
                why=f"Erreur modèle local HF: {e}",
            )

    # ---- Azure mode ----
    cb = _azure_cb(settings)
    if not cb.allow():
        raise RuntimeError("Azure circuit breaker open (cooldown)")
    client = _build_client(settings)
    try:
        completion = client.chat.completions.create(
            model=settings.azure_openai_deployment,
            messages=messages,
            temperature=0.2,
            max_tokens=500,
            response_format={"type": "json_object"},
        )
        content = completion.choices[0].message.content or ""
        cb.record_success()
    except APIConnectionError:
        cb.record_failure()
        raise
    except Exception:
        cb.record_failure()
        # Fallback: si response_format n'est pas supporté côté déploiement Azure.
        try:
            completion = client.chat.completions.create(
                model=settings.azure_openai_deployment,
                messages=messages,
                temperature=0.2,
                max_tokens=500,
            )
            content = completion.choices[0].message.content or ""
            cb.record_success()
        except APIConnectionError:
            cb.record_failure()
            raise
        except Exception:
            cb.record_failure()
            raise

    try:
        data = json.loads(_strip_code_fences(content))
        return LLMReply.model_validate(data)
    except Exception as e:
        # Si parse échoue, on ne renvoie pas toujours le même message: on utilise le texte du modèle si possible.
        snippet = (content or "").strip().replace("\n", " ")[:300]
        log.warning("LLM output not JSON (provider=%s). snippet=%s", settings.llm_provider, snippet)
        reply_text = _strip_code_fences(content)
        if not reply_text:
            reply_text = "Merci pour votre message. Je vais vérifier et vous recontacter dès que possible."
        return LLMReply(
            reply_text=reply_text[:1500],
            confidence=0.2,
            send=False,
            safety_flags=["invalid_llm_json"],
            why=f"Impossible de parser la réponse JSON; réponse texte brute utilisée. Détail: {e}",
        )


def generate_reply_observable(
    *,
    settings: Settings,
    provider: str,
    message_text: str,
    extra_context: dict[str, Any] | None = None,
) -> tuple[LLMReply, LLMUsage]:
    """
    Variante instrumentée: retourne (LLMReply, usage/meta) pour l'observabilité AIOps.
    """
    extra_context = extra_context or {}

    template_directive = ""
    t = (extra_context or {}).get("response_template")
    if isinstance(t, str) and t.strip():
        template_directive = "\n\nFORMAT:\n" + t.strip()

    system_prompt = (
        "Tu es un assistant autonome sécurisé. "
        "Tu dois répondre à l'utilisateur en français. "
        "Tu dois produire UNE réponse courte et utile. "
        "Tu ne dois pas demander de secrets ni de données financières. "
        "Tu dois évaluer ton niveau de confiance et signaler les risques dans safety_flags. "
        "Si la réponse pourrait être dangereuse ou incertaine, mets send=false et propose un texte plus prudent."
    ) + template_directive
    user_prompt = {
        "provider": provider,
        "user_message": message_text,
        "extra_context": extra_context,
        "output_schema": {
            "reply_text": "string",
            "confidence": "number 0..1",
            "send": "boolean",
            "safety_flags": "string[]",
            "why": "string",
        },
    }
    request_messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False)},
        {
            "role": "user",
            "content": (
                "Réponds uniquement avec du JSON valide correspondant au schéma. "
                "Aucun texte autour du JSON."
            ),
        },
    ]

    started = time.perf_counter()
    usage: LLMUsage = {"provider": settings.llm_provider, "request_messages": request_messages}

    # Local HF
    if settings.llm_provider.lower() == "local_hf":
        prompt = _hf_build_prompt(settings=settings, system_prompt=system_prompt, user_payload=user_prompt)
        try:
            gen = _hf_generate_json(settings=settings, prompt=prompt)
            usage["raw_response"] = gen[:8000]
            # Estimation tokens (utile pour Costs/analytics en mode local)
            try:
                _model, tokenizer = _hf_load(settings)
                prompt_tokens = int(len(tokenizer(prompt).get("input_ids") or []))
                completion_tokens = int(len(tokenizer(gen).get("input_ids") or []))
                usage["model"] = settings.local_hf_model_name
                usage["prompt_tokens"] = prompt_tokens
                usage["completion_tokens"] = completion_tokens
                usage["total_tokens"] = prompt_tokens + completion_tokens
            except Exception:
                # Si tokenizer indisponible, on ne bloque pas le flux.
                pass
            candidates = _extract_all_json_objects(gen)
            if not candidates:
                candidates = [_extract_first_json_object(gen) or gen]

            reply: LLMReply | None = None
            last_err: Exception | None = None
            for cand in candidates[:5]:
                try:
                    cleaned = _strip_code_fences(cand)
                    data = json.loads(cleaned)
                    # Ignore les JSON qui ressemblent au prompt "echo" (pas une réponse).
                    if isinstance(data, dict) and ("output_schema" in data or ("provider" in data and "user_message" in data)):
                        last_err = ValueError("candidate_looks_like_prompt_echo")
                        continue
                    reply = LLMReply.model_validate(data)
                    break
                except Exception as e:
                    last_err = e
                    continue

            if reply is None:
                # Fallback: ne pas renvoyer la sortie brute (souvent du JSON/prompt echo) aux utilisateurs.
                fallback_text = "Merci pour votre message. Je vais vérifier et vous recontacter dès que possible."
                log.warning("Local HF: sortie non conforme au schéma LLMReply (fallback_ack). err=%s", last_err)
                reply = LLMReply(
                    reply_text=fallback_text[:1500],
                    confidence=0.1,
                    send=False,
                    safety_flags=["invalid_local_hf_schema"],
                    why=f"Le modèle local n'a pas produit de JSON valide conforme au schéma. Détail: {last_err}",
                )
        except Exception as e:
            log.exception("Local HF observable hard error")
            reply = LLMReply(
                reply_text="Merci pour votre message. Je vais vérifier et vous recontacter dès que possible.",
                confidence=0.0,
                send=False,
                safety_flags=["local_hf_error"],
                why=f"Erreur modèle local HF: {e}",
            )
        usage["duration_ms"] = int((time.perf_counter() - started) * 1000)
        return reply, usage

    # Azure
    cb = _azure_cb(settings)
    if not cb.allow():
        raise RuntimeError("Azure circuit breaker open (cooldown)")
    client = _build_client(settings)
    raw_content = ""
    model_name = settings.azure_openai_deployment or "unknown"
    try:
        completion = client.chat.completions.create(
            model=model_name,
            messages=request_messages,
            temperature=0.2,
            max_tokens=500,
            response_format={"type": "json_object"},
        )
        raw_content = completion.choices[0].message.content or ""
        cb.record_success()
        usage_block = getattr(completion, "usage", None)
        if usage_block:
            usage["prompt_tokens"] = int(getattr(usage_block, "prompt_tokens", 0) or 0)
            usage["completion_tokens"] = int(getattr(usage_block, "completion_tokens", 0) or 0)
            usage["total_tokens"] = int(getattr(usage_block, "total_tokens", 0) or 0)
    except APIConnectionError:
        cb.record_failure()
        raise
    except Exception:
        cb.record_failure()
        # Fallback: sans response_format
        completion = client.chat.completions.create(
            model=model_name,
            messages=request_messages,
            temperature=0.2,
            max_tokens=500,
        )
        raw_content = completion.choices[0].message.content or ""
        cb.record_success()
        usage_block = getattr(completion, "usage", None)
        if usage_block:
            usage["prompt_tokens"] = int(getattr(usage_block, "prompt_tokens", 0) or 0)
            usage["completion_tokens"] = int(getattr(usage_block, "completion_tokens", 0) or 0)
            usage["total_tokens"] = int(getattr(usage_block, "total_tokens", 0) or 0)

    usage["model"] = model_name
    usage["raw_response"] = raw_content[:8000]
    usage["duration_ms"] = int((time.perf_counter() - started) * 1000)

    try:
        data = json.loads(_strip_code_fences(raw_content))
        return LLMReply.model_validate(data), usage
    except Exception as e:
        snippet = (raw_content or "").strip().replace("\n", " ")[:300]
        log.warning("LLM output not JSON (provider=%s). snippet=%s", settings.llm_provider, snippet)
        reply_text = _strip_code_fences(raw_content)
        if not reply_text:
            reply_text = "Merci pour votre message. Je vais vérifier et vous recontacter dès que possible."
        return (
            LLMReply(
                reply_text=reply_text[:1500],
                confidence=0.2,
                send=False,
                safety_flags=["invalid_llm_json"],
                why=f"Impossible de parser la réponse JSON; réponse texte brute utilisée. Détail: {e}",
            ),
            usage,
        )
