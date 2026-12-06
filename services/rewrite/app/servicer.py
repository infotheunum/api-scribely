from __future__ import annotations

import json
import logging

import grpc
from common.integration_reasons import (
    REASON_REWRITE_BODY_TOO_SHORT,
    REASON_REWRITE_VALIDATION_FAILED,
    format_integration_error,
    is_body_too_short_message,
)
from common.theme_result_preview import RESULT_PREVIEW_METADATA_KEY
from common.token_usage import TokenUsage
from rewrite_app.db import new_session
from rewrite_app.dedup import confirm_same_event
from rewrite_app.enrich.enrichment import enrich_cluster
from rewrite_app.prompt.versions import get_active_prompt_version
from rewrite_app.rewrite.orchestrator import RewriteRejectedError, rewrite_cluster
from rewrite_app.rewrite.rotation import AllKeysExhaustedError
from rewrite_app.settings import RewriteSettings
from scribely.rewrite.v1 import rewrite_pb2, rewrite_pb2_grpc

logger = logging.getLogger(__name__)

_NOT_IMPLEMENTED_MSG = (
    "{} is not implemented yet — scribely-rewrite business logic lands in Phase 4 (ТЗ §6.6)"
)


def _persist_theme_job_preview(db, theme_job_id: str, preview: dict | None) -> None:
    """Write rejected rewrite text onto ThemeRewriteJob before abort (Queue UI)."""
    if not preview or not (theme_job_id or "").strip():
        return
    import uuid as _uuid

    from db.models import ThemeRewriteJob

    try:
        job_id = _uuid.UUID(theme_job_id.strip())
    except ValueError:
        logger.warning("theme_job_id invalid for result_preview: %s", theme_job_id)
        return
    job = db.get(ThemeRewriteJob, job_id)
    if job is None:
        logger.warning("theme_job missing for result_preview id=%s", job_id)
        return
    job.result_preview = preview
    try:
        # Failed theme rewrite still spent tokens — count them once here
        # (success path records via worker draft_apply).
        prompt = int(preview.get("llm_prompt_tokens") or 0)
        completion = int(preview.get("llm_completion_tokens") or 0)
        total = int(preview.get("llm_total_tokens") or 0) or (prompt + completion)
        if total > 0:
            from common.llm_token_totals import record_token_usage

            record_token_usage(
                db,
                TokenUsage(
                    prompt_tokens=max(0, prompt),
                    completion_tokens=max(0, completion),
                    total_tokens=max(0, total),
                ),
                calls=1,
            )
        db.commit()
        logger.info(
            "theme_job result_preview saved id=%s keys=%s tokens=%s",
            job_id,
            sorted(preview.keys()),
            total,
        )
    except Exception:
        db.rollback()
        logger.exception("theme_job result_preview commit failed id=%s", job_id)


def _abort_with_preview(
    context,
    *,
    code: grpc.StatusCode,
    detail: str,
    preview: dict | None,
    db=None,
    theme_job_id: str = "",
) -> None:
    """FAILED_PRECONDITION (+ persist rejected title/body for Queue)."""
    if preview:
        _persist_theme_job_preview(db, theme_job_id, preview)
        payload = json.dumps(preview, ensure_ascii=False).encode("utf-8")
        # Cap ~48KiB — enough for EN+RU bodies; metadata hard limits vary.
        if len(payload) > 48_000:
            trimmed = dict(preview)
            for key in ("body_ru", "body_en"):
                text = trimmed.get(key)
                if isinstance(text, str) and len(text) > 6000:
                    trimmed[key] = text[:6000] + "…"
            payload = json.dumps(trimmed, ensure_ascii=False).encode("utf-8")
        context.set_trailing_metadata(((RESULT_PREVIEW_METADATA_KEY, payload),))
    context.abort(code, detail)


def _manual_llm_force(llm_model: str, reasoning_effort: str) -> dict:
    """Map optional gRPC override fields to call_with_rotation kwargs."""
    mid = (llm_model or "").strip()
    if not mid:
        return {}
    from common.manual_llm_catalog import resolve_manual_model, resolve_reasoning_effort

    try:
        model = resolve_manual_model(mid)
        effort = resolve_reasoning_effort(model, reasoning_effort or None)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    return {
        "force_provider": model.provider,
        "force_model": model.id,
        "reasoning_effort": effort,
    }


def _abort_runtime_dead_letter(
    context,
    *,
    cluster_id: str,
    method: str,
    exc: RuntimeError,
    preview: dict | None = None,
    db=None,
    theme_job_id: str = "",
) -> None:
    """Tag validation / regenerate dead-letters so worker does not show keys_exhausted."""
    detail = str(exc)
    lower = detail.lower()
    if is_body_too_short_message(detail):
        _abort_with_preview(
            context,
            code=grpc.StatusCode.FAILED_PRECONDITION,
            detail=format_integration_error(REASON_REWRITE_BODY_TOO_SHORT, detail),
            preview=preview,
            db=db,
            theme_job_id=theme_job_id,
        )
    if any(
        token in lower
        for token in ("validation error", "body_en must", "body_ru must", "value error")
    ):
        _abort_with_preview(
            context,
            code=grpc.StatusCode.FAILED_PRECONDITION,
            detail=format_integration_error(REASON_REWRITE_VALIDATION_FAILED, detail),
            preview=preview,
            db=db,
            theme_job_id=theme_job_id,
        )
    logger.error("%s dead-letter for cluster %s: %s", method, cluster_id, exc)
    _abort_with_preview(
        context,
        code=grpc.StatusCode.INTERNAL,
        detail=format_integration_error(REASON_REWRITE_VALIDATION_FAILED, detail),
        preview=preview,
        db=db,
        theme_job_id=theme_job_id,
    )


def _llm_usage_proto(key_alias: str, model: str, usage: TokenUsage) -> rewrite_pb2.LlmUsage:
    return rewrite_pb2.LlmUsage(
        key_alias=key_alias,
        model=model,
        attempt=1,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=usage.total_tokens,
    )


def _sources_text(sources) -> str:
    lines = []
    for s in sources:
        outlet = s.source_name or "(издание не указано — не атрибутируй по названию)"
        lines.append(
            f"[{s.title}] ({outlet}, {s.language}, tier {s.tier}, {s.url})\n"
            f"{s.excerpt_or_full_text}"
        )
    return "\n\n".join(lines)


def _facts_text(facts) -> str:
    if not facts:
        return "(нет)"
    return "\n".join(f"- [{f.kind}] {f.text}" for f in facts)


def _flags_text(ctx) -> str:
    return (
        f"press_release={ctx.press_release}, regulated={ctx.regulated}, "
        f"market_sensitive={ctx.market_sensitive}, fact_conflict={ctx.fact_conflict}, "
        f"political_core={ctx.political_core}, promotional_or_partner={ctx.promotional_or_partner}"
        + (f" ({ctx.fact_conflict_note})" if ctx.fact_conflict_note else "")
    )


class RewriteServicer(rewrite_pb2_grpc.RewriteServiceServicer):
    """ТЗ §6.6. EnrichCluster/RewriteCluster/GetPromptVersion — real (Фаза
    4). SuggestTags/GenerateSeoPack/SuggestImageBrief standalone variants
    stay UNIMPLEMENTED — RewriteCluster already returns them inline in
    the same call (economizes free-tier LLM spend, ТЗ §4.4); the
    standalone versions exist for RegenerateDraft-style partial re-runs,
    not built in this phase. ResearchKeywords/GetRewriterStyle/
    SubmitEditFeedback are contract-only mocks (theunum.io vector store
    and keyword providers are explicitly post-MVP, ТЗ §4.14/§4.18)."""

    def _unimplemented(self, context: grpc.ServicerContext, method: str) -> None:
        context.abort(grpc.StatusCode.UNIMPLEMENTED, _NOT_IMPLEMENTED_MSG.format(method))

    def EnrichCluster(self, request, context):
        settings = RewriteSettings()
        db = new_session()
        try:
            sources_text = _sources_text(request.sources)
            try:
                force = _manual_llm_force(
                    getattr(request, "llm_model", "") or "",
                    getattr(request, "reasoning_effort", "") or "",
                )
                result, key_alias, model, token_usage = enrich_cluster(
                    db,
                    settings,
                    sources_text=sources_text,
                    **force,
                )
            except AllKeysExhaustedError as exc:
                context.abort(
                    grpc.StatusCode.UNAVAILABLE,
                    format_integration_error(
                        exc.code,
                        f"all OpenRouter keys exhausted: {exc}",
                    ),
                )
            except RuntimeError as exc:
                # Dead-letter (ТЗ §4.20): logged with full context instead of
                # a persisted quarantine table (which Phase 8's reporting
                # will need) — cluster stays unenriched, worker's queue
                # naturally retries it next tick since it never got marked done.
                _abort_runtime_dead_letter(
                    context, cluster_id=request.cluster_id, method="EnrichCluster", exc=exc
                )

            response = rewrite_pb2.EnrichClusterResponse(
                context=rewrite_pb2.ClusterContext(
                    cluster_id=request.cluster_id,
                    sources=request.sources,
                    facts=[
                        rewrite_pb2.ExtractedFact(kind=f.kind, text=f.text) for f in result.facts
                    ],
                    press_release=result.press_release,
                    regulated=result.regulated,
                    market_sensitive=result.market_sensitive,
                    fact_conflict=result.fact_conflict,
                    fact_conflict_note=result.fact_conflict_note,
                    political_core=result.political_core,
                    promotional_or_partner=result.promotional_or_partner,
                    exclusion_evidence=result.exclusion_evidence,
                    trace_id=request.trace_id,
                    llm_key_alias=key_alias,
                ),
                llm_usage=_llm_usage_proto(key_alias, model, token_usage),
            )
            logger.info(
                "EnrichCluster cluster=%s key=%s model=%s facts=%d tokens=%s",
                request.cluster_id,
                key_alias,
                model,
                len(result.facts),
                token_usage.total_tokens,
            )
            return response
        finally:
            db.close()

    def ConfirmDuplicate(self, request, context):
        settings = RewriteSettings()
        db = new_session()
        try:
            try:
                same_event, key_alias, model, usage = confirm_same_event(
                    db,
                    settings,
                    incoming_sources=request.incoming_sources,
                    candidate_sources=request.candidate_sources,
                )
            except AllKeysExhaustedError as exc:
                context.abort(
                    grpc.StatusCode.UNAVAILABLE,
                    format_integration_error(exc.code, f"all OpenRouter keys exhausted: {exc}"),
                )
            except RuntimeError as exc:
                context.abort(
                    grpc.StatusCode.FAILED_PRECONDITION,
                    format_integration_error(REASON_REWRITE_VALIDATION_FAILED, str(exc)),
                )
            logger.info(
                "ConfirmDuplicate same_event=%s key=%s model=%s tokens=%s",
                same_event,
                key_alias,
                model,
                usage.total_tokens,
            )
            from common.llm_token_totals import record_token_usage

            if usage.total_tokens or usage.prompt_tokens or usage.completion_tokens:
                record_token_usage(db, usage, calls=1, bucket="dedup")
                db.commit()
            return rewrite_pb2.ConfirmDuplicateResponse(
                same_event=same_event,
                llm_usage=_llm_usage_proto(key_alias, model, usage),
            )
        finally:
            db.close()

    def RewriteCluster(self, request, context):
        settings = RewriteSettings()
        db = new_session()
        try:
            prompt_version = get_active_prompt_version(db)
            sources_text = _sources_text(request.context.sources)
            facts_text = _facts_text(request.context.facts)
            flags_text = _flags_text(request.context)
            style_note = (
                f"Оверлей стиля рерайтера {request.style_overlay.assignee_user_id} "
                f"(contract/mock в MVP, ТЗ §4.14) — используй house style."
                if request.style_overlay.assignee_user_id
                else "Оверлей стиля не назначен — используй house style."
            )

            theme_job_id = getattr(request, "theme_job_id", "") or ""
            try:
                from common.rewrite_body_limits import is_unrewritable_source_body

                body_chars = sum(
                    len((s.excerpt_or_full_text or "").strip())
                    for s in request.context.sources
                )
                if is_unrewritable_source_body(body_chars):
                    from common.rewrite_body_limits import THEME_MIN_SOURCE_CHARS

                    raise RuntimeError(
                        f"source too thin for rewrite "
                        f"({body_chars}<{THEME_MIN_SOURCE_CHARS} body chars); "
                        "same floor as theme — need real article text, not RSS teaser"
                    )
                force = _manual_llm_force(
                    getattr(request, "llm_model", "") or "",
                    getattr(request, "reasoning_effort", "") or "",
                )
                result, key_alias, model, token_usage, review_report = rewrite_cluster(
                    db,
                    settings,
                    prompt_version,
                    sources_text=sources_text,
                    facts_text=facts_text,
                    flags_text=flags_text,
                    style_overlay_note=style_note,
                    prefer_key_alias=(request.context.llm_key_alias or None),
                    source_body_chars=body_chars,
                    **force,
                )
            except AllKeysExhaustedError as exc:
                context.abort(
                    grpc.StatusCode.UNAVAILABLE,
                    format_integration_error(
                        exc.code,
                        f"all OpenRouter keys exhausted: {exc}",
                    ),
                )
            except RewriteRejectedError as exc:
                _abort_runtime_dead_letter(
                    context,
                    cluster_id=request.context.cluster_id,
                    method="RewriteCluster",
                    exc=exc,
                    preview=exc.preview,
                    db=db,
                    theme_job_id=theme_job_id,
                )
            except RuntimeError as exc:
                _abort_runtime_dead_letter(
                    context,
                    cluster_id=request.context.cluster_id,
                    method="RewriteCluster",
                    exc=exc,
                    db=db,
                    theme_job_id=theme_job_id,
                )

            attribution_urls = [s.url for s in request.context.sources]
            draft = rewrite_pb2.DraftContent(
                title_en=result.title_en,
                body_en=result.body_en,
                title_ru=result.title_ru,
                body_ru=result.body_ru,
                title_en_variants=result.title_en_variants,
                title_ru_variants=result.title_ru_variants,
                attribution_urls=attribution_urls,
                sponsor_flag=result.sponsor_flag,
                press_release_flag=result.press_release_flag,
                disclaimer_flag=result.disclaimer_flag,
                fact_conflict=request.context.fact_conflict
                or int((review_report.get("summary") or {}).get("critical_count") or 0) > 0,
                suggested_category_slug=result.suggested_category_slug,
                tags=[rewrite_pb2.TagCandidate(slug=t.slug, name=t.name) for t in result.tags],
                seo_en=rewrite_pb2.SeoPack(**result.seo_en.model_dump()),
                seo_ru=rewrite_pb2.SeoPack(**result.seo_ru.model_dump()),
                image_brief=rewrite_pb2.ImageBrief(**result.image_brief.model_dump()),
                review_report_json=json.dumps(review_report, ensure_ascii=False),
            )
            logger.info(
                "RewriteCluster cluster=%s key=%s model=%s prompt_version=%s tokens=%s",
                request.context.cluster_id,
                key_alias,
                model,
                prompt_version.id,
                token_usage.total_tokens,
            )
            usage = _llm_usage_proto(key_alias, model, token_usage)
            return rewrite_pb2.RewriteClusterResponse(
                draft=draft,
                prompt_version_id=str(prompt_version.id),
                rewrite_usage=usage,
                translate_usage=usage,
            )
        finally:
            db.close()

    def GetPromptVersion(self, request, context):
        db = new_session()
        try:
            version = get_active_prompt_version(db)
            return rewrite_pb2.GetPromptVersionResponse(
                version=rewrite_pb2.PromptVersion(
                    id=str(version.id),
                    status=version.status,
                    notes=version.notes or "",
                    approved_by=str(version.approved_by) if version.approved_by else "",
                )
            )
        finally:
            db.close()

    def TranslateTitle(self, request, context):
        """One-line card title → RU. Keys live here; worker/api call this RPC."""
        from common.topic_title_ru import translate_title_to_ru

        raw = (request.title or "").strip()
        if not raw:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "empty title")
        settings = RewriteSettings()
        source_lang = (getattr(request, "source_lang", None) or "").strip() or None
        try:
            ru = translate_title_to_ru(
                raw,
                openai_api_key=settings.openai_api_key or None,
                qwen_api_key=settings.resolved_qwen_api_key() or None,
                qwen_base_url=settings.qwen_base_url or None,
                qwen_model=settings.qwen_model or None,
                model=settings.openai_model or None,
                source_lang=source_lang,
            )
        except Exception as exc:
            context.abort(
                grpc.StatusCode.UNAVAILABLE,
                f"title translate failed: {exc}",
            )
        return rewrite_pb2.TranslateTitleResponse(title=ru)

    def ResearchKeywords(self, request, context):
        # Wordstat/DataForSEO adapter is post-MVP (ТЗ §4.18) — mock
        # returns no insights so callers degrade to keyword-less SEO
        # rather than erroring.
        return rewrite_pb2.ResearchKeywordsResponse(insights=[])

    def SuggestTags(self, request, context):
        self._unimplemented(context, "SuggestTags")

    def GenerateSeoPack(self, request, context):
        self._unimplemented(context, "GenerateSeoPack")

    def SuggestImageBrief(self, request, context):
        self._unimplemented(context, "SuggestImageBrief")

    def RegenerateDraft(self, request, context):
        self._unimplemented(context, "RegenerateDraft")

    def SubmitEditFeedback(self, request, context):
        # theunum.io style-vector proxy is post-MVP (ТЗ §4.14) — mock
        # acknowledges receipt without upserting anything.
        return rewrite_pb2.SubmitEditFeedbackResponse(accepted=True)

    def GetRewriterStyle(self, request, context):
        return rewrite_pb2.GetRewriterStyleResponse(
            profile=rewrite_pb2.RewriterStyleProfile(user_id=request.user_id, available=False)
        )

    def UpsertRewriterStyle(self, request, context):
        # Same theunum.io proxy as SubmitEditFeedback — contract/mock in MVP.
        return rewrite_pb2.UpsertRewriterStyleResponse(accepted=True)
