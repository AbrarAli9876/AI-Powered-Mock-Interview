
import logging
import os
import random
import re
import time
from typing import Any

from google import genai
from google.genai import types

from app.ai.final_report_generator import FinalReportGenerator
from app.ai.final_report_prompts import build_final_report_prompt
from app.ai.prompts import build_evaluation_prompt
from app.config import settings
from app.schemas.evaluation import InterviewEvaluation
from app.schemas.final_report import FinalInterviewReport


logger = logging.getLogger(__name__)


class _FailoverModels:
    def __init__(self, owner: "GeminiEvaluationClient"):
        self._owner = owner

    def generate_content(self, **kwargs: Any) -> Any:
        return self._owner._generate_content_with_failover(**kwargs)


class _FailoverClient:
    def __init__(self, owner: "GeminiEvaluationClient"):
        self.models = _FailoverModels(owner)


class GeminiEvaluationClient:
    """
    Gemini client with:
    - Multiple API key failover
    - Automatic retries
    - Exponential backoff
    - Configurable model fallback
    - Structured evaluation responses
    """

    RETRYABLE_STATUSES = {
        401, 403, 408, 429, 500, 502, 503, 504
    }

    TRANSIENT_STATUSES = {
        408, 429, 500, 502, 503, 504
    }

    RETRYABLE_PHRASES = (
        "resource_exhausted",
        "quota exceeded",
        "quota has been exceeded",
        "rate limit",
        "rate_limit",
        "too many requests",
        "api key not valid",
        "invalid api key",
        "permission denied",
        "unauthorized",
        "service unavailable",
        "temporarily unavailable",
        "internal server error",
        "deadline exceeded",
        "timed out",
        "timeout",
        "connecterror",
        "connection error",
        "connection failed",
        "connection refused",
        "connection reset",
        "getaddrinfo failed",
        "name or service not known",
        "temporary failure in name resolution",
        "failed to resolve",
        "network is unreachable",
        "network error",
        "high demand",
        "overloaded",
    )

    MAX_RETRIES = 3
    INITIAL_RETRY_DELAY = 2
    MAX_RETRY_DELAY = 10

    def __init__(self):
        primary_key = getattr(
            settings,
            "GEMINI_EVALUATION_API_KEY",
            None,
        )

        configured_keys = [
            primary_key,
            os.getenv("GEMINI_EVALUATION_API_KEY_2"),
            os.getenv("GEMINI_EVALUATION_API_KEY_3"),
        ]

        extra_keys = os.getenv(
            "GEMINI_EVALUATION_API_KEYS",
            "",
        )

        if extra_keys:
            configured_keys.extend(
                key.strip()
                for key in extra_keys.split(",")
                if key.strip()
            )

        self.api_keys = list(
            dict.fromkeys(
                key.strip()
                for key in configured_keys
                if isinstance(key, str) and key.strip()
            )
        )

        if not self.api_keys:
            raise RuntimeError(
                "No Gemini evaluation API keys are configured. "
                "Set GEMINI_EVALUATION_API_KEY in the backend environment."
            )

        self.clients = [
            genai.Client(api_key=key)
            for key in self.api_keys
        ]

        self.model = settings.GEMINI_EVALUATION_MODEL

        fallback_models = os.getenv(
            "GEMINI_EVALUATION_FALLBACK_MODELS",
            "",
        )

        self.models = list(
            dict.fromkeys(
                [self.model]
                + [
                    model.strip()
                    for model in fallback_models.split(",")
                    if model.strip()
                ]
            )
        )

        self.client = _FailoverClient(self)

        logger.info(
            "Gemini initialized with %s API key slot(s) "
            "and %s model(s).",
            len(self.clients),
            len(self.models),
        )

    @classmethod
    def _get_status_code(cls, exc: Exception) -> int | None:
        candidates = [
            getattr(exc, "status_code", None),
            getattr(exc, "code", None),
        ]

        response = getattr(exc, "response", None)

        if response is not None:
            candidates.append(
                getattr(response, "status_code", None)
            )

        for candidate in candidates:
            try:
                status = int(candidate)
                if status in cls.RETRYABLE_STATUSES:
                    return status
            except (TypeError, ValueError, OverflowError):
                continue

        message = str(exc)

        match = re.search(
            r"(?<!\d)(401|403|408|429|500|502|503|504)(?!\d)",
            message,
        )

        return int(match.group(1)) if match else None

    @classmethod
    def _is_retryable_error(cls, exc: Exception) -> bool:
        status = cls._get_status_code(exc)

        if status in cls.RETRYABLE_STATUSES:
            return True

        message = str(exc).lower()

        return any(
            phrase in message
            for phrase in cls.RETRYABLE_PHRASES
        )

    @classmethod
    def _is_transient_error(cls, exc: Exception) -> bool:
        status = cls._get_status_code(exc)

        if status in cls.TRANSIENT_STATUSES:
            return True

        message = str(exc).lower()

        transient_phrases = (
            "service unavailable",
            "temporarily unavailable",
            "high demand",
            "overloaded",
            "internal server error",
            "deadline exceeded",
            "timed out",
            "timeout",
            "connection error",
            "connection reset",
            "network error",
        )

        return any(
            phrase in message
            for phrase in transient_phrases
        )

    def _generate_content_with_failover(
        self,
        **kwargs: Any,
    ) -> Any:
        """
        Try the primary model and configured fallback models.
        Retry transient failures using exponential backoff.
        Rotate API keys when necessary.
        """

        last_error = None

        for model_index, model_name in enumerate(self.models):

            logger.info(
                "Attempting Gemini model: %s",
                model_name,
            )

            for key_index, client in enumerate(self.clients):

                key_number = key_index + 1

                for attempt in range(self.MAX_RETRIES):

                    request_kwargs = dict(kwargs)
                    request_kwargs["model"] = model_name

                    try:
                        response = client.models.generate_content(
                            **request_kwargs
                        )

                        logger.info(
                            "Gemini request succeeded using model %s "
                            "and API key slot %s.",
                            model_name,
                            key_number,
                        )

                        return response

                    except Exception as exc:
                        last_error = exc

                        if not self._is_retryable_error(exc):
                            logger.exception(
                                "Non-retryable Gemini error. "
                                "Model: %s, key slot: %s",
                                model_name,
                                key_number,
                            )
                            raise

                        is_transient = self._is_transient_error(exc)

                        if is_transient and attempt < self.MAX_RETRIES - 1:
                            delay = min(
                                self.INITIAL_RETRY_DELAY * (2 ** attempt),
                                self.MAX_RETRY_DELAY,
                            )

                            delay += random.uniform(0, 1)

                            logger.warning(
                                "Gemini temporary failure. "
                                "Model: %s, key slot: %s, "
                                "retry: %s/%s, waiting %.2f seconds.",
                                model_name,
                                key_number,
                                attempt + 1,
                                self.MAX_RETRIES,
                                delay,
                            )

                            time.sleep(delay)
                            continue

                        logger.warning(
                            "Gemini failed. Model: %s, "
                            "key slot: %s, error type: %s.",
                            model_name,
                            key_number,
                            type(exc).__name__,
                        )

                        break

            if model_index < len(self.models) - 1:
                logger.warning(
                    "All API key attempts failed for model %s. "
                    "Switching to fallback model %s.",
                    model_name,
                    self.models[model_index + 1],
                )

        if last_error is not None:
            raise RuntimeError(
                "Gemini evaluation is temporarily unavailable. "
                "All configured API keys and models were attempted. "
                "Please try again shortly."
            ) from last_error

        raise RuntimeError(
            "Gemini request failed because no API keys or models "
            "were available."
        )

    def evaluate_answer(
        self,
        question: str,
        expected_answer: str,
        candidate_answer: str,
    ) -> InterviewEvaluation:

        prompt = build_evaluation_prompt(
            question=question,
            expected_answer=expected_answer,
            candidate_answer=candidate_answer,
        )

        response = self._generate_content_with_failover(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=InterviewEvaluation,
                temperature=0.2,
            ),
        )

        if response.parsed is not None:
            if isinstance(
                response.parsed,
                InterviewEvaluation,
            ):
                return response.parsed

            return InterviewEvaluation.model_validate(
                response.parsed
            )

        response_text = response.text

        if not response_text or not response_text.strip():
            raise ValueError(
                "Gemini returned an empty answer evaluation."
            )

        return InterviewEvaluation.model_validate_json(
            response_text
        )

    def generate_final_report(
        self,
        topic: str,
        starting_difficulty: str,
        final_difficulty: str,
        overall_score: float,
        difficulty_progression: str,
        answers_text: str,
    ) -> FinalInterviewReport:

        prompt = build_final_report_prompt(
            topic=topic,
            starting_difficulty=starting_difficulty,
            final_difficulty=final_difficulty,
            overall_score=overall_score,
            difficulty_progression=difficulty_progression,
            answers_text=answers_text,
        )

        generator = FinalReportGenerator(
            client=self.client,
            model=self.model,
        )

        return generator.generate(prompt)
