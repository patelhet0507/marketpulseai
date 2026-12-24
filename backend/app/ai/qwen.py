"""Qwen structured event-extraction adapter (optional heavy dependency).

Loads a Qwen instruct model through transformers, requests strict JSON and
validates the response with Pydantic. Any malformed output raises instead of
being silently fixed - invalid model output must be visible in the logs.
"""

from __future__ import annotations

import importlib.util
import json
import re

from app.ai.base import InferenceModel, ModelContext
from app.core.config import get_settings
from app.schemas.predictions import AIPredictionOutput

_PROMPT = """You are a financial event analyst. Analyse the news event for the listed company.
Return ONLY a JSON object with exactly these fields:
event_category (string), ticker, exchange, company_name, sentiment (positive|negative|neutral|mixed),
direction (bullish|bearish|neutral|uncertain), impact_category (low|medium|high|critical),
probabilities {{bullish: float, bearish: float, neutral: float}} summing to 1,
expected_abnormal_return (float or null, fraction e.g. 0.01),
horizon_days (integer 1|3|5), model_confidence (0-1), evidence_quality (0-1), event_novelty (0-1),
explanation (string), source_urls (array), risk_factors (array), missing_information (array).
Do not invent facts. If information is insufficient, say so in missing_information and use direction=uncertain.

Company: {company} ({ticker}, {exchange})
Horizon: {horizon} trading day(s)
Headline: {headline}
Summary: {summary}
Source reliability: {reliability}; evidence quality: {evidence}; novelty: {novelty}
"""


class QwenModel(InferenceModel):
    key = "qwen"
    display_name = "Qwen2.5 structured extraction"
    version = "1.0.0"
    kind = "qwen"
    requires = ("transformers", "torch")

    _model = None
    _tokenizer = None

    def is_available(self) -> tuple[bool, str]:
        settings = get_settings()
        if not settings.enable_transformers:
            return False, "ENABLE_TRANSFORMERS is false"
        for module in self.requires:
            if importlib.util.find_spec(module) is None:
                return False, f"missing dependency: {module} (install requirements-ml.txt)"
        return True, "transformers + torch available"

    def _load(self):
        if QwenModel._model is None:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            settings = get_settings()
            QwenModel._tokenizer = AutoTokenizer.from_pretrained(settings.qwen_model_name)
            QwenModel._model = AutoModelForCausalLM.from_pretrained(
                settings.qwen_model_name,
                torch_dtype=torch.float32,
                device_map="auto",
            )
        return QwenModel._model, QwenModel._tokenizer

    @staticmethod
    def _extract_json(text: str) -> dict:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            raise ValueError("Qwen output contained no JSON object")
        return json.loads(match.group(0))

    def predict(self, context: ModelContext) -> AIPredictionOutput:
        available, reason = self.is_available()
        if not available:
            from app.core.errors import ModelUnavailable

            raise ModelUnavailable(reason)

        model, tokenizer = self._load()
        prompt = _PROMPT.format(
            company=context.instrument.company_name,
            ticker=context.instrument.ticker,
            exchange=context.instrument.exchange,
            horizon=context.horizon_days,
            headline=context.event.headline,
            summary=(context.event.summary or "")[:1500],
            reliability=context.event.source_reliability,
            evidence=context.event.evidence_quality,
            novelty=context.event.novelty,
        )
        messages = [{"role": "user", "content": prompt}]
        chat = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tokenizer(chat, return_tensors="pt").to(model.device)
        output = model.generate(
            **inputs,
            max_new_tokens=700,
            do_sample=False,
            temperature=None,
            top_p=None,
            pad_token_id=tokenizer.eos_token_id,
        )
        generated = tokenizer.decode(
            output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True
        )
        payload = self._extract_json(generated)

        # Fill server-known identity fields; the model must not override them.
        payload.update(
            {
                "ticker": context.instrument.ticker,
                "exchange": context.instrument.exchange,
                "company_name": context.instrument.company_name,
                "horizon_days": context.horizon_days,
                "model_name": "qwen-2.5-1.5b-instruct",
                "model_version": self.version,
                "is_calibrated": False,
            }
        )
        payload.setdefault("source_urls", [])
        if context.event.url and context.event.url.startswith("http"):
            payload["source_urls"] = [context.event.url]
        payload.setdefault("missing_information", [])
        payload.setdefault("risk_factors", [])
        payload.setdefault("explanation", "Qwen structured extraction (uncalibrated).")
        return AIPredictionOutput.model_validate(payload)
