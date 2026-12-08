from __future__ import annotations

import uuid
from datetime import datetime

from api_app.auth.integration import require_integration_token_dep
from api_app.db import get_db
from api_app.integrations.freshness import FreshnessPreset, resolve_export_time_cutoffs
from api_app.integrations.pipeline_status import build_list_meta, build_pipeline_status
from api_app.routers.drafts import DEFAULT_QUEUE_STATUSES, DraftDetail
from common.export_language import ExportLanguage, project_export_item, resolve_export_language
from common.integration_export_schema import build_export_schema_payload
from common.integration_export_settings import (
    merge_export_freshness_query,
    merge_export_limit_query,
)
from common.rewrite_body_format import body_to_html
from common.tracing import get_trace_id
from db.models import AuditLog, Draft, DraftExportLog, NewsCluster, RawItem
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    HTTPException,
    Query,
    Request,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

router = APIRouter(
    prefix="/integrations/theunum/v1",
    tags=["integrations-theunum"],
    dependencies=[Depends(require_integration_token_dep)],
)

DEFAULT_EXPORT_STATUSES = [s.value for s in DEFAULT_QUEUE_STATUSES]


class IntegrationDraftExport(DraftDetail):
    consumed_at: datetime | None = None
    body_en_html: str = ""
    body_ru_html: str = ""


def _to_integration_export(
    draft: Draft,
    export_log: DraftExportLog | None,
    *,
    language: ExportLanguage = "all",
    db: Session | None = None,
) -> IntegrationDraftExport:
    detail = DraftDetail.from_model(draft)
    payload = project_export_item(
        {
            **detail.model_dump(),
            "body_en_html": body_to_html(detail.body_en),
            "body_ru_html": body_to_html(detail.body_ru),
            "consumed_at": export_log.consumed_at if export_log else None,
        },
        language,
    )
    return IntegrationDraftExport(**payload)


class DraftListResponse(BaseModel):
    items: list[IntegrationDraftExport]
    next_cursor: str | None
    has_more: bool
    meta: dict


class MarkConsumedItem(BaseModel):
    draft_id: uuid.UUID
    theunum_reference_id: str | None = None


class MarkConsumedBody(BaseModel):
    theunum_reference_id: str | None = None


class MarkConsumedBatch(BaseModel):
    items: list[MarkConsumedItem] = Field(default_factory=list)


class MarkConsumedResponse(BaseModel):
    marked: int
    draft_ids: list[str]


def _load_draft(db: Session, draft_id: uuid.UUID) -> Draft:
    load_sources = (
        joinedload(Draft.cluster).joinedload(NewsCluster.raw_items).joinedload(RawItem.source)
    )
    draft = db.get(
        Draft,
        draft_id,
        options=[
            load_sources,
            joinedload(Draft.export_log),
            joinedload(Draft.prompt_version),
        ],
    )
    if draft is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "draft not found")
    return draft


def _drafts_query(
    db: Session,
    *,
    statuses: list[str],
    consumed: bool | None,
    since: datetime | None,
    generated_since: datetime | None,
    created_since: datetime | None,
    cursor: uuid.UUID | None,
    generation_mode: str | None = None,
):
    stmt = (
        select(Draft)
        .outerjoin(DraftExportLog, DraftExportLog.draft_id == Draft.id)
        .options(
            joinedload(Draft.cluster).joinedload(NewsCluster.raw_items).joinedload(RawItem.source),
            joinedload(Draft.export_log),
            joinedload(Draft.prompt_version),
        )
        .where(Draft.status.in_(statuses))
    )
    if generation_mode:
        stmt = stmt.where(Draft.generation_mode == generation_mode)
    # None = no consume filter (re-pull today's queue until theunum promote).
    if consumed is True:
        stmt = stmt.where(DraftExportLog.draft_id.is_not(None))
    elif consumed is False:
        stmt = stmt.where(DraftExportLog.draft_id.is_(None))
    if since is not None:
        stmt = stmt.where(Draft.updated_at >= since)
    if generated_since is not None:
        stmt = stmt.where(Draft.content_generated_at >= generated_since)
    if created_since is not None:
        stmt = stmt.where(Draft.created_at >= created_since)
    if cursor is not None:
        cursor_draft = db.get(Draft, cursor)
        if cursor_draft is not None:
            # Newest-first page: walk toward older content_generated_at.
            stmt = stmt.where(
                (Draft.content_generated_at < cursor_draft.content_generated_at)
                | (
                    (Draft.content_generated_at == cursor_draft.content_generated_at)
                    & (Draft.id < cursor_draft.id)
                )
            )
    return stmt.order_by(Draft.content_generated_at.desc(), Draft.id.desc())


def _list_export_drafts_impl(
    request: Request,
    db: Session,
    *,
    statuses: list[str],
    consumed: bool | None,
    since: datetime | None,
    generated_since: datetime | None,
    freshness: FreshnessPreset | None,
    max_age_hours: int | None,
    cursor: uuid.UUID | None,
    limit: int | None,
    language: ExportLanguage = "all",
    generation_mode: str | None = None,
) -> DraftListResponse:
    generated_since, freshness, max_age_hours, freshness_source = merge_export_freshness_query(
        db,
        generated_since=generated_since,
        freshness=freshness,
        max_age_hours=max_age_hours,
    )
    effective_limit, limit_source = merge_export_limit_query(db, limit=limit)
    try:
        cutoffs = resolve_export_time_cutoffs(
            generated_since=generated_since,
            freshness=freshness,
            max_age_hours=max_age_hours,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    stmt = _drafts_query(
        db,
        statuses=statuses,
        consumed=consumed,
        since=since,
        generated_since=cutoffs.content_generated_since,
        created_since=cutoffs.created_since,
        cursor=cursor,
        generation_mode=generation_mode,
    )
    drafts = db.scalars(stmt.limit(effective_limit + 1)).unique().all()
    has_more = len(drafts) > effective_limit
    page = drafts[:effective_limit]
    next_cursor = str(page[-1].id) if has_more and page else None

    items = [
        _to_integration_export(
            draft,
            draft.export_log if draft.export_log else None,
            language=language,
            db=db,
        )
        for draft in page
    ]

    channel = getattr(request.app.state, "rewrite_channel", None)
    meta = build_list_meta(db, rewrite_channel=channel, item_count=len(items))
    if cutoffs.content_generated_since is not None:
        meta["content_generated_since"] = cutoffs.content_generated_since.isoformat()
    if cutoffs.created_since is not None:
        meta["created_since"] = cutoffs.created_since.isoformat()
    if freshness is not None:
        meta["freshness"] = freshness
    if max_age_hours is not None:
        meta["max_age_hours"] = max_age_hours
    meta["freshness_source"] = freshness_source
    meta["limit"] = effective_limit
    meta["limit_source"] = limit_source
    meta["language"] = language
    return DraftListResponse(
        items=items,
        next_cursor=next_cursor,
        has_more=has_more,
        meta=meta,
    )


@router.get("/export-schema")
def export_schema(db: Session = Depends(get_db)) -> dict:
    """Filter catalog + admin defaults for VPS cron / theunum admin UI."""
    return build_export_schema_payload(db)


@router.get("/status")
def integration_status(request: Request, db: Session = Depends(get_db)) -> dict:
    channel = getattr(request.app.state, "rewrite_channel", None)
    return build_pipeline_status(db, rewrite_channel=channel)


@router.get("/drafts", response_model=DraftListResponse)
def list_export_drafts(
    request: Request,
    db: Session = Depends(get_db),
    status_filter: list[str] | None = Query(None, alias="status"),
    consumed: bool | None = Query(
        None,
        description=(
            "Omit = all drafts in period (ignore mark-consumed). "
            "false = only not yet mark-consumed. true = only mark-consumed."
        ),
    ),
    since: datetime | None = Query(None),
    generated_since: datetime | None = Query(
        None,
        description="Only drafts whose AI rewrite/regen ran at or after this time (ISO8601)",
    ),
    freshness: FreshnessPreset | None = Query(
        None,
        description="today / 48h filter draft.created_at (UTC midnight / rolling 48h)",
    ),
    max_age_hours: int | None = Query(
        None,
        ge=1,
        le=168,
        description="Only drafts with AI rewrite within the last N hours (content_generated_at)",
    ),
    cursor: uuid.UUID | None = Query(None),
    limit: int | None = Query(None, ge=1, le=100),
    language: str | None = Query(
        None,
        description=(
            "ru | en | all — locale projection. Omit = rewrite.output_locales (default ru-only)."
        ),
    ),
    generation_mode: str | None = Query(
        None,
        description="Filter: auto | manual (Актуальная тема)",
    ),
) -> DraftListResponse:
    statuses = status_filter or DEFAULT_EXPORT_STATUSES
    export_language = resolve_export_language(db, language)
    if generation_mode is not None and generation_mode not in ("auto", "manual"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "generation_mode must be auto|manual",
        )
    return _list_export_drafts_impl(
        request,
        db,
        statuses=statuses,
        consumed=consumed,
        since=since,
        generated_since=generated_since,
        freshness=freshness,
        max_age_hours=max_age_hours,
        cursor=cursor,
        limit=limit,
        language=export_language,
        generation_mode=generation_mode,
    )


@router.get("/drafts/today", response_model=DraftListResponse)
def list_export_drafts_today(
    request: Request,
    db: Session = Depends(get_db),
    status_filter: list[str] | None = Query(None, alias="status"),
    consumed: bool | None = Query(
        None,
        description=(
            "Omit = all today's drafts (ignore mark-consumed). "
            "false = only not yet mark-consumed. true = only mark-consumed."
        ),
    ),
    cursor: uuid.UUID | None = Query(None),
    limit: int | None = Query(None, ge=1, le=100),
    language: str | None = Query(
        None,
        description=(
            "ru | en | all — locale projection. Omit = rewrite.output_locales (default ru-only)."
        ),
    ),
) -> DraftListResponse:
    """Shortcut: queue drafts with created_at >= UTC midnight today."""
    statuses = status_filter or DEFAULT_EXPORT_STATUSES
    return _list_export_drafts_impl(
        request,
        db,
        statuses=statuses,
        consumed=consumed,
        since=None,
        generated_since=None,
        freshness="today",
        max_age_hours=None,
        cursor=cursor,
        limit=limit,
        language=resolve_export_language(db, language),
    )


@router.get("/drafts/{draft_id}", response_model=IntegrationDraftExport)
def get_export_draft(
    draft_id: uuid.UUID,
    db: Session = Depends(get_db),
    language: str | None = Query(
        None,
        description="ru | en | all; omit = rewrite.output_locales",
    ),
) -> IntegrationDraftExport:
    draft = _load_draft(db, draft_id)
    export_log = db.get(DraftExportLog, draft_id)
    return _to_integration_export(
        draft,
        export_log,
        language=resolve_export_language(db, language),
        db=db,
    )


def _mark_one(db: Session, item: MarkConsumedItem) -> uuid.UUID | None:
    draft = db.get(Draft, item.draft_id)
    if draft is None:
        return None
    existing = db.get(DraftExportLog, item.draft_id)
    if existing is None:
        db.add(
            DraftExportLog(
                draft_id=item.draft_id,
                theunum_reference_id=item.theunum_reference_id,
                trace_id=draft.trace_id,
            )
        )
        db.add(
            AuditLog(
                action="theunum_consumed",
                entity_type="Draft",
                entity_id=str(item.draft_id),
                details={
                    "theunum_reference_id": item.theunum_reference_id,
                    "source": "integration_api",
                },
                trace_id=get_trace_id(),
            )
        )
    elif item.theunum_reference_id and not existing.theunum_reference_id:
        existing.theunum_reference_id = item.theunum_reference_id
    return item.draft_id


@router.post("/drafts/{draft_id}/mark-consumed", response_model=MarkConsumedResponse)
def mark_consumed_one(
    draft_id: uuid.UUID,
    body: MarkConsumedBody = Body(default_factory=MarkConsumedBody),
    db: Session = Depends(get_db),
) -> MarkConsumedResponse:
    ref = body.theunum_reference_id
    marked_id = _mark_one(db, MarkConsumedItem(draft_id=draft_id, theunum_reference_id=ref))
    if marked_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "draft not found")
    db.commit()
    return MarkConsumedResponse(marked=1, draft_ids=[str(marked_id)])


@router.post("/drafts/mark-consumed", response_model=MarkConsumedResponse)
def mark_consumed_batch(
    body: MarkConsumedBatch, db: Session = Depends(get_db)
) -> MarkConsumedResponse:
    if not body.items:
        return MarkConsumedResponse(marked=0, draft_ids=[])
    marked_ids: list[str] = []
    for item in body.items:
        draft_id = _mark_one(db, item)
        if draft_id is not None:
            marked_ids.append(str(draft_id))
    db.commit()
    return MarkConsumedResponse(marked=len(marked_ids), draft_ids=marked_ids)


class ManualBurstIn(BaseModel):
    quota: int = Field(default=25, ge=1, le=200)
    ttl_hours: int = Field(default=3, ge=1, le=12)


class ManualBurstOut(BaseModel):
    quota: int
    created: int
    remaining: int
    expires_at: str
    requested_at: str | None
    requested_by: str | None
    active: bool


@router.get("/pipeline/generation-hours")
def integration_generation_hours(db: Session = Depends(get_db)) -> dict:
    """Same payload as admin GET /admin/pipeline/generation-hours — M2M token auth."""
    from common.generation_hours import generation_hours_as_dict, load_generation_hours

    return generation_hours_as_dict(load_generation_hours(db), db=db)


class GenerationDayIn(BaseModel):
    weekday: int = Field(..., ge=0, le=6)
    enabled: bool = True
    start_hour: int = Field(6, ge=0, le=23)
    end_hour: int = Field(18, ge=1, le=24)


class GenerationHoursIn(BaseModel):
    enabled: bool = True
    timezone: str = "Europe/Minsk"
    weekend_daily_limit: int = Field(25, ge=1, le=500)
    weekday_daily_limit: int | None = Field(None, ge=1, le=1000)
    days: list[GenerationDayIn] | None = None
    start_hour: int = Field(6, ge=0, le=23)
    end_hour: int = Field(18, ge=1, le=24)
    working_days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])


@router.put("/pipeline/generation-hours")
def integration_upsert_generation_hours(
    body: GenerationHoursIn,
    db: Session = Depends(get_db),
) -> dict:
    """Update generation window + daily caps via THEUNUM_INTEGRATION_TOKEN."""
    from common.generation_hours import (
        WEEKDAY_DAILY_LIMIT_KEY,
        DayWindow,
        default_schedule,
        generation_hours_as_dict,
        load_generation_hours,
        save_generation_hours,
    )
    from db.app_settings import set_setting

    previous = generation_hours_as_dict(load_generation_hours(db), db=db)
    if body.days is not None:
        by_weekday = {d.weekday: d for d in body.days}
        base = list(default_schedule())
        days = []
        for i, fallback in enumerate(base):
            item = by_weekday.get(i)
            if item is None:
                days.append(fallback)
            else:
                days.append(
                    DayWindow(
                        enabled=item.enabled,
                        start_hour=item.start_hour,
                        end_hour=item.end_hour,
                    )
                )
        save_generation_hours(
            db,
            enabled=body.enabled,
            timezone_name=body.timezone,
            days=days,
            weekend_daily_limit=body.weekend_daily_limit,
            updated_by=None,
        )
    else:
        save_generation_hours(
            db,
            enabled=body.enabled,
            timezone_name=body.timezone,
            start_hour=body.start_hour,
            end_hour=body.end_hour,
            working_days=body.working_days,
            weekend_daily_limit=body.weekend_daily_limit,
            updated_by=None,
        )
    if body.weekday_daily_limit is not None:
        set_setting(
            db,
            WEEKDAY_DAILY_LIMIT_KEY,
            int(body.weekday_daily_limit),
            description="Weekday daily draft quota.",
            updated_by=None,
        )
    after = generation_hours_as_dict(load_generation_hours(db), db=db)
    db.add(
        AuditLog(
            action="theunum_generation_hours_update",
            entity_type="AppSetting",
            entity_id="pipeline.generation_hours",
            details={"before": previous, "after": after, "source": "integration_api"},
            trace_id=get_trace_id(),
        )
    )
    db.commit()
    return after


@router.post("/pipeline/manual-burst", response_model=ManualBurstOut)
def integration_start_manual_burst(
    body: ManualBurstIn,
    db: Session = Depends(get_db),
) -> ManualBurstOut:
    """Start generation burst via THEUNUM_INTEGRATION_TOKEN (no Scribely admin login)."""
    from common.generation_hours import manual_burst_as_dict, request_manual_burst

    request_manual_burst(
        db,
        quota=body.quota,
        ttl_hours=body.ttl_hours,
        requested_by=None,
    )
    db.add(
        AuditLog(
            action="theunum_manual_burst_start",
            entity_type="AppSetting",
            entity_id="pipeline.manual_generation_burst",
            details={"quota": body.quota, "ttl_hours": body.ttl_hours, "source": "integration_api"},
            trace_id=get_trace_id(),
        )
    )
    db.commit()
    payload = manual_burst_as_dict(db)
    assert payload is not None
    return ManualBurstOut(**payload)


@router.delete("/pipeline/manual-burst")
def integration_stop_manual_burst(db: Session = Depends(get_db)) -> dict:
    from common.generation_hours import cancel_manual_burst

    cancel_manual_burst(db, updated_by=None)
    db.add(
        AuditLog(
            action="theunum_manual_burst_cancel",
            entity_type="AppSetting",
            entity_id="pipeline.manual_generation_burst",
            details={"source": "integration_api"},
            trace_id=get_trace_id(),
        )
    )
    db.commit()
    return {"cancelled": True}


class DispatchPacingOut(BaseModel):
    target_per_hour: int
    max_item_age_hours: int


class DispatchPacingIn(BaseModel):
    target_per_hour: int = Field(..., ge=1, le=50)
    max_item_age_hours: int = Field(..., ge=1, le=168)


def _dispatch_pacing_payload(db: Session) -> dict[str, int]:
    from db.app_settings import get_setting

    return {
        "target_per_hour": max(1, min(50, int(get_setting(db, "dispatch.target_per_hour", 13)))),
        "max_item_age_hours": max(
            1, min(168, int(float(get_setting(db, "ingestion.max_item_age_hours", 24))))
        ),
    }


@router.get("/pipeline/dispatch-pacing", response_model=DispatchPacingOut)
def integration_get_dispatch_pacing(db: Session = Depends(get_db)) -> DispatchPacingOut:
    """Same payload as admin GET /admin/pipeline/dispatch-pacing — M2M token auth."""
    return DispatchPacingOut(**_dispatch_pacing_payload(db))


@router.get("/pipeline/intake-funnel")
def integration_intake_funnel(
    hours: float = 4.0,
    sample_limit: int = 15,
    db: Session = Depends(get_db),
) -> dict:
    """RSS→rewrite drop funnel for the last N hours (titles + counts per reason)."""
    from common.intake_funnel import build_intake_funnel

    if hours < 1 or hours > 168:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="hours must be 1..168")
    if sample_limit < 1 or sample_limit > 50:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="sample_limit must be 1..50")
    return build_intake_funnel(db, hours=hours, sample_limit=sample_limit)


@router.put("/pipeline/dispatch-pacing", response_model=DispatchPacingOut)
def integration_upsert_dispatch_pacing(
    body: DispatchPacingIn,
    db: Session = Depends(get_db),
) -> DispatchPacingOut:
    """Update hourly pace + freshness window via THEUNUM_INTEGRATION_TOKEN."""
    from db.app_settings import set_setting

    previous = _dispatch_pacing_payload(db)
    set_setting(
        db,
        "dispatch.target_per_hour",
        int(body.target_per_hour),
        description="Soft hourly draft cap across the generation window.",
        updated_by=None,
    )
    set_setting(
        db,
        "ingestion.max_item_age_hours",
        int(body.max_item_age_hours),
        description="Editorial freshness window (hours) for rewrite selection.",
        updated_by=None,
    )
    db.add(
        AuditLog(
            action="theunum_dispatch_pacing_update",
            entity_type="AppSetting",
            entity_id="dispatch.pacing",
            details={
                "before": previous,
                "after": body.model_dump(),
                "source": "integration_api",
            },
            trace_id=get_trace_id(),
        )
    )
    db.commit()
    return DispatchPacingOut(**_dispatch_pacing_payload(db))


class DispatchModeOut(BaseModel):
    mode: str
    allowed_modes: list[str] = Field(default_factory=lambda: ["auto", "manual"])
    updated_at: datetime | None = None
    side_effects: dict = Field(default_factory=dict)


class DispatchModeIn(BaseModel):
    mode: str


class ActiveTopicSourceOut(BaseModel):
    name: str
    url: str | None = None
    title: str | None = None
    source_id: str | None = None


class ActiveTopicItemOut(BaseModel):
    id: str
    title: str
    material_count: int
    source_count: int
    score: float
    headlines: list[str] = Field(default_factory=list)
    # Unique outlets from member_refs (name + article URL) for Trends UI.
    sources: list[ActiveTopicSourceOut] = Field(default_factory=list)
    # Newest material timestamp (fetched/published) for editor freshness.
    newest_at: datetime | None = None
    # When this snapshot card was built (may match list built_at after rebuild).
    built_at: datetime | None = None


class ActiveTopicsOut(BaseModel):
    built_at: datetime | None
    window_hours: int
    mode: str
    items: list[ActiveTopicItemOut]


class ThemeRewriteIn(BaseModel):
    active_topic_id: uuid.UUID
    angle: str | None = None
    queued_by: str | None = None
    llm_model: str | None = None
    reasoning_effort: str | None = None


class ActiveTopicReturnIn(BaseModel):
    active_topic_id: uuid.UUID


class ActiveTopicReturnOut(BaseModel):
    active_topic_id: str
    status: str


class ActiveTopicDismissIn(BaseModel):
    active_topic_ids: list[uuid.UUID] = Field(default_factory=list)


class ActiveTopicDismissItemOut(BaseModel):
    active_topic_id: str
    status: str


class ActiveTopicDismissOut(BaseModel):
    dismissed: list[ActiveTopicDismissItemOut] = Field(default_factory=list)
    failed: list[dict] = Field(default_factory=list)


class ThemeRewriteOut(BaseModel):
    job_id: str
    status: str
    generation_mode: str = "manual"
    title: str = ""
    draft_id: str | None = None
    error: str | None = None
    llm_model: str | None = None
    reasoning_effort: str | None = None
    result_preview: dict | None = None
    meta: dict = Field(default_factory=dict)


class ThemeRewriteSkipIn(BaseModel):
    job_id: uuid.UUID | None = None
    active_topic_id: uuid.UUID | None = None


class ThemeRewriteSkipOut(BaseModel):
    job_id: str
    status: str
    error: str | None = None


class ThemeRewriteListOut(BaseModel):
    items: list[ThemeRewriteOut]


class ThemeRewriteCancelIn(BaseModel):
    job_ids: list[uuid.UUID] = Field(default_factory=list)


@router.get("/pipeline/dispatch-mode", response_model=DispatchModeOut)
def integration_get_dispatch_mode(db: Session = Depends(get_db)) -> DispatchModeOut:
    from common.dispatch_mode import get_dispatch_mode
    from db.models import AppSetting

    mode = get_dispatch_mode(db)
    row = db.get(AppSetting, "dispatch.mode")
    return DispatchModeOut(
        mode=mode.value,
        updated_at=row.updated_at if row else None,
        side_effects={},
    )


@router.put("/pipeline/dispatch-mode", response_model=DispatchModeOut)
def integration_put_dispatch_mode(
    body: DispatchModeIn,
    db: Session = Depends(get_db),
) -> DispatchModeOut:
    from datetime import UTC

    from common.dispatch_mode import get_dispatch_mode, set_dispatch_mode
    from db.enums import DispatchMode, ThemeRewriteJobStatus
    from db.models import ThemeRewriteJob

    try:
        new_mode = DispatchMode(body.mode.strip().lower())
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "mode must be auto|manual",
        ) from exc

    previous = get_dispatch_mode(db)
    set_dispatch_mode(db, new_mode)
    cancelled = 0
    if previous == DispatchMode.MANUAL and new_mode == DispatchMode.AUTO:
        jobs = list(
            db.scalars(
                select(ThemeRewriteJob).where(
                    ThemeRewriteJob.status == ThemeRewriteJobStatus.QUEUED
                )
            )
        )
        now = datetime.now(UTC)
        for job in jobs:
            job.status = ThemeRewriteJobStatus.CANCELLED
            job.finished_at = now
            job.error = "cancelled: dispatch.mode switched to auto"
        cancelled = len(jobs)

    db.add(
        AuditLog(
            action="theunum_dispatch_mode_update",
            entity_type="AppSetting",
            entity_id="dispatch.mode",
            details={
                "before": previous.value,
                "after": new_mode.value,
                "cancelled_theme_queued": cancelled,
                "source": "integration_api",
            },
            trace_id=get_trace_id(),
        )
    )
    db.commit()
    return DispatchModeOut(
        mode=new_mode.value,
        side_effects={"cancelled_theme_queued": cancelled},
    )


@router.get("/pipeline/active-topics", response_model=ActiveTopicsOut)
def integration_list_active_topics(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> ActiveTopicsOut:
    from common.active_topics import (
        list_active_topics,
        mark_auto_rebuild_started,
        should_auto_rebuild_empty_trends,
    )
    from common.dispatch_mode import get_dispatch_mode

    built_at, window_hours, rows = list_active_topics(db)
    # Empty Trends: kick a background rebuild (throttled) so editors are not
    # stuck until the hourly tick — starvation fill runs inside rebuild.
    if not rows and should_auto_rebuild_empty_trends(db):
        mark_auto_rebuild_started(db)
        db.commit()
        background_tasks.add_task(_run_active_topics_rebuild_job)
    from common.active_topics import snapshot_newest_at, snapshot_sources

    return ActiveTopicsOut(
        built_at=built_at,
        window_hours=window_hours,
        mode=get_dispatch_mode(db).value,
        items=[
            ActiveTopicItemOut(
                id=str(row.id),
                title=row.title,
                material_count=row.material_count,
                source_count=row.source_count,
                score=float(row.score),
                headlines=list(row.headlines or []),
                sources=[
                    ActiveTopicSourceOut(**src) for src in snapshot_sources(row)
                ],
                newest_at=snapshot_newest_at(row),
                built_at=row.built_at,
            )
            for row in rows
        ],
    )


class ActiveTopicsRebuildStartedOut(BaseModel):
    status: str = "started"
    mode: str
    message: str = "active_topics_rebuild_started"


def _run_active_topics_rebuild_job() -> None:
    from api_app.db import new_session
    from common.active_topics_rebuild import run_active_topics_rebuild

    session = new_session()
    try:
        run_active_topics_rebuild(session)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@router.post(
    "/pipeline/active-topics/rebuild",
    response_model=ActiveTopicsRebuildStartedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def integration_rebuild_active_topics(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> ActiveTopicsRebuildStartedOut:
    """Manual Trends refresh: worker polls RSS + clusters, then rebuilds.

    Does not depend on generation hours — weekends still refresh when clicked.
    """
    from common.active_topics_rebuild import request_manual_active_topics_refresh
    from common.dispatch_mode import get_dispatch_mode

    mode = get_dispatch_mode(db).value
    request_manual_active_topics_refresh(db)
    db.commit()
    # Fallback snapshot-only rebuild if worker is slow; worker path supersedes.
    background_tasks.add_task(_run_active_topics_rebuild_job)
    return ActiveTopicsRebuildStartedOut(
        status="started",
        mode=mode,
        message="active_topics_manual_refresh_queued",
    )


@router.post(
    "/pipeline/active-topics/return",
    response_model=ActiveTopicReturnOut,
)
def integration_return_active_topic(
    body: ActiveTopicReturnIn,
    db: Session = Depends(get_db),
) -> ActiveTopicReturnOut:
    """PICKED → ACTIVE after failed generation so the card is pickable again."""
    from common.active_topics import restore_active_topic_to_list
    from common.dispatch_mode import is_manual_dispatch
    from db.models import ActiveTopicSnapshot

    if not is_manual_dispatch(db):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="mode_is_auto")
    topic = db.get(ActiveTopicSnapshot, body.active_topic_id)
    if topic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="active_topic_not_found")
    try:
        restore_active_topic_to_list(db, topic)
    except ValueError as exc:
        code = str(exc)
        if code in {"active_topic_not_picked", "active_topic_already_queued"}:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=code) from exc
        raise
    db.commit()
    return ActiveTopicReturnOut(active_topic_id=str(topic.id), status=topic.status)


@router.post(
    "/pipeline/active-topics/dismiss",
    response_model=ActiveTopicDismissOut,
)
def integration_dismiss_active_topics(
    body: ActiveTopicDismissIn,
    db: Session = Depends(get_db),
) -> ActiveTopicDismissOut:
    """Mark selected Trends as not relevant — PICKED, no rewrite job."""
    from common.active_topics import dismiss_active_topic
    from common.dispatch_mode import is_manual_dispatch
    from db.models import ActiveTopicSnapshot

    if not is_manual_dispatch(db):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="mode_is_auto")
    if not body.active_topic_ids:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="active_topic_ids_required",
        )

    dismissed: list[ActiveTopicDismissItemOut] = []
    failed: list[dict] = []
    for topic_id in body.active_topic_ids:
        topic = db.get(ActiveTopicSnapshot, topic_id)
        if topic is None:
            failed.append(
                {"active_topic_id": str(topic_id), "error": "active_topic_not_found"}
            )
            continue
        try:
            dismiss_active_topic(db, topic)
            dismissed.append(
                ActiveTopicDismissItemOut(
                    active_topic_id=str(topic.id),
                    status=topic.status,
                )
            )
        except ValueError as exc:
            failed.append({"active_topic_id": str(topic_id), "error": str(exc)})
    db.commit()
    return ActiveTopicDismissOut(dismissed=dismissed, failed=failed)


@router.get("/pipeline/manual-models")
def integration_list_manual_models() -> dict:
    """Allowlist for Актуальная тема model picker (manual mode only in UI)."""
    from common.manual_llm_catalog import catalog_payload

    return catalog_payload()


@router.post(
    "/pipeline/theme-rewrite",
    response_model=ThemeRewriteOut,
    status_code=status.HTTP_201_CREATED,
)
def integration_enqueue_theme_rewrite(
    body: ThemeRewriteIn,
    db: Session = Depends(get_db),
) -> ThemeRewriteOut:
    from common.active_topics import claim_active_topic
    from common.dispatch_mode import get_dispatch_mode, is_manual_dispatch
    from common.generation_hours import effective_daily_limit
    from common.manual_llm_catalog import resolve_manual_model, resolve_reasoning_effort
    from db.enums import ThemeRewriteJobStatus
    from db.models import ActiveTopicSnapshot, ThemeRewriteJob
    from sqlalchemy import func

    if not is_manual_dispatch(db):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="mode_is_auto")
    topic = db.get(ActiveTopicSnapshot, body.active_topic_id)
    if topic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="active_topic_not_found")
    if not topic.member_refs:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="active_topic_empty")

    from common.rewrite_body_limits import (
        THEME_MIN_SOURCE_CHARS,
        theme_member_source_chars,
        theme_sources_too_thin,
    )

    # Do not claim/queue headline-only RSS — nothing to rewrite from.
    if theme_sources_too_thin(topic.member_refs):
        got = theme_member_source_chars(topic.member_refs)
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"theme_sources_too_thin:{got}<{THEME_MIN_SOURCE_CHARS}",
        )

    try:
        manual_model = resolve_manual_model(body.llm_model)
        effort = resolve_reasoning_effort(manual_model, body.reasoning_effort)
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    try:
        # PICKED → drops out of GET active-topics; rebuild skips overlapping clusters.
        claim_active_topic(db, topic)
    except ValueError as exc:
        code = str(exc)
        if code in {
            "active_topic_already_picked",
            "active_topic_already_queued",
            "active_topic_not_pickable",
            "active_topic_same_story_already_taken",
        }:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=code) from exc
        raise

    job = ThemeRewriteJob(
        id=uuid.uuid4(),
        active_topic_id=topic.id,
        status=ThemeRewriteJobStatus.QUEUED,
        title=topic.title,
        angle=body.angle,
        llm_model=manual_model.id,
        reasoning_effort=effort,
        queued_by=body.queued_by,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    from datetime import UTC
    from zoneinfo import ZoneInfo

    start = (
        datetime.now(ZoneInfo("Europe/Minsk"))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .astimezone(UTC)
    )
    drafts_today = int(
        db.scalar(select(func.count()).select_from(Draft).where(Draft.created_at >= start)) or 0
    )
    queued_waiting = int(
        db.scalar(
            select(func.count())
            .select_from(ThemeRewriteJob)
            .where(ThemeRewriteJob.status == ThemeRewriteJobStatus.QUEUED)
        )
        or 0
    )
    return ThemeRewriteOut(
        job_id=str(job.id),
        status=job.status,
        title=job.title,
        llm_model=job.llm_model,
        reasoning_effort=job.reasoning_effort,
        meta={
            "drafts_today": drafts_today,
            "daily_limit": effective_daily_limit(db),
            "queued_waiting": queued_waiting,
            "mode": get_dispatch_mode(db).value,
        },
    )


@router.post(
    "/pipeline/theme-rewrite/retry",
    response_model=ThemeRewriteOut,
    status_code=status.HTTP_201_CREATED,
)
def integration_retry_theme_rewrite(
    body: ThemeRewriteIn,
    db: Session = Depends(get_db),
) -> ThemeRewriteOut:
    """Re-queue after failed/cancelled/expired without re-claiming the topic."""
    from common.active_topics import (
        RETRYABLE_JOB_STATUSES,
        clear_stale_in_flight_theme_jobs,
        get_live_theme_job,
    )
    from common.dispatch_mode import get_dispatch_mode, is_manual_dispatch
    from common.generation_hours import effective_daily_limit
    from common.manual_llm_catalog import resolve_manual_model, resolve_reasoning_effort
    from db.enums import ActiveTopicSnapshotStatus, ThemeRewriteJobStatus
    from db.models import ActiveTopicSnapshot, ThemeRewriteJob
    from sqlalchemy import func

    if not is_manual_dispatch(db):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="mode_is_auto")
    topic = db.get(ActiveTopicSnapshot, body.active_topic_id)
    if topic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="active_topic_not_found")
    if not topic.member_refs:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="active_topic_empty")
    if topic.status != ActiveTopicSnapshotStatus.PICKED:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="active_topic_not_picked")

    from common.rewrite_body_limits import (
        THEME_MIN_SOURCE_CHARS,
        theme_member_source_chars,
        theme_sources_too_thin,
    )

    if theme_sources_too_thin(topic.member_refs):
        got = theme_member_source_chars(topic.member_refs)
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"theme_sources_too_thin:{got}<{THEME_MIN_SOURCE_CHARS}",
        )

    clear_stale_in_flight_theme_jobs(db, topic.id)
    live = get_live_theme_job(db, topic.id)
    if live is not None and live.status == ThemeRewriteJobStatus.QUEUED:
        # Idempotent: second Повторить returns the already-queued job.
        db.commit()
        job = live
    elif live is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="active_topic_already_queued")
    else:
        latest = db.scalar(
            select(ThemeRewriteJob)
            .where(ThemeRewriteJob.active_topic_id == topic.id)
            .order_by(ThemeRewriteJob.queued_at.desc())
            .limit(1)
        )
        if latest is None or latest.status not in RETRYABLE_JOB_STATUSES:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="active_topic_not_retryable")

        try:
            manual_model = resolve_manual_model(body.llm_model or latest.llm_model)
            effort = resolve_reasoning_effort(
                manual_model,
                body.reasoning_effort
                if body.reasoning_effort is not None
                else latest.reasoning_effort,
            )
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        from common.theme_chrome_fp import supersede_older_terminal_theme_jobs

        job = ThemeRewriteJob(
            id=uuid.uuid4(),
            active_topic_id=topic.id,
            status=ThemeRewriteJobStatus.QUEUED,
            title=topic.title,
            angle=body.angle if body.angle is not None else latest.angle,
            llm_model=manual_model.id,
            reasoning_effort=effort,
            queued_by=body.queued_by,
        )
        db.add(job)
        db.flush()
        supersede_older_terminal_theme_jobs(db, topic_id=topic.id, keep_job_id=job.id)
        db.commit()
        db.refresh(job)
    from datetime import UTC
    from zoneinfo import ZoneInfo

    start = (
        datetime.now(ZoneInfo("Europe/Minsk"))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .astimezone(UTC)
    )
    drafts_today = int(
        db.scalar(select(func.count()).select_from(Draft).where(Draft.created_at >= start)) or 0
    )
    queued_waiting = int(
        db.scalar(
            select(func.count())
            .select_from(ThemeRewriteJob)
            .where(ThemeRewriteJob.status == ThemeRewriteJobStatus.QUEUED)
        )
        or 0
    )
    return ThemeRewriteOut(
        job_id=str(job.id),
        status=job.status,
        title=job.title,
        llm_model=job.llm_model,
        reasoning_effort=job.reasoning_effort,
        meta={
            "drafts_today": drafts_today,
            "daily_limit": effective_daily_limit(db),
            "queued_waiting": queued_waiting,
            "mode": get_dispatch_mode(db).value,
        },
    )


@router.get("/pipeline/theme-rewrite", response_model=ThemeRewriteListOut)
def integration_list_theme_rewrite(
    status_filter: list[str] | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
) -> ThemeRewriteListOut:
    from datetime import UTC
    from zoneinfo import ZoneInfo

    from common.dispatch_mode import get_dispatch_mode
    from common.generation_hours import effective_daily_limit
    from common.rewrite_body_limits import THEME_MIN_SOURCE_CHARS
    from common.theme_chrome_fp import (
        is_dismissed_theme_job_error,
        sweep_theme_queue_noise,
    )
    from db.enums import ThemeRewriteJobStatus
    from db.models import Draft, ThemeRewriteJob
    from sqlalchemy import and_, func, or_

    # Chrome FP → Trends; sponsored/thin → hide; integrity/gRPC/thin≥min → requeue.
    swept = sweep_theme_queue_noise(db, min_source_chars=THEME_MIN_SOURCE_CHARS)
    if any(swept.values()):
        db.commit()

    # Live jobs always; today's FAILED for retry — not done/cancelled/expired clutter.
    _LIVE = {
        ThemeRewriteJobStatus.QUEUED,
        ThemeRewriteJobStatus.IN_FLIGHT,
        "running",
    }
    start = (
        datetime.now(ZoneInfo("Europe/Minsk"))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .astimezone(UTC)
    )
    stmt = select(ThemeRewriteJob).order_by(ThemeRewriteJob.queued_at.desc()).limit(100)
    if status_filter:
        live_statuses = [s for s in status_filter if s in _LIVE]
        terminal_statuses = [s for s in status_filter if s not in _LIVE]
        clauses = []
        if live_statuses:
            clauses.append(ThemeRewriteJob.status.in_(live_statuses))
        if terminal_statuses:
            clauses.append(
                and_(
                    ThemeRewriteJob.status.in_(terminal_statuses),
                    ThemeRewriteJob.queued_at >= start,
                )
            )
        if clauses:
            stmt = stmt.where(or_(*clauses))
        else:
            stmt = stmt.where(ThemeRewriteJob.id.is_(None))
    else:
        stmt = stmt.where(
            or_(
                ThemeRewriteJob.status.in_(
                    [ThemeRewriteJobStatus.QUEUED, ThemeRewriteJobStatus.IN_FLIGHT]
                ),
                and_(
                    ThemeRewriteJob.status == ThemeRewriteJobStatus.FAILED,
                    ThemeRewriteJob.queued_at >= start,
                ),
            )
        )
    # Newest first (queued_at desc): keep one row per topic so Retry spam
    # does not fill the Queue with duplicate FAILED titles.
    seen_topics: set = set()
    rows: list = []
    for row in db.scalars(stmt):
        if is_dismissed_theme_job_error(row.error):
            continue
        topic_key = row.active_topic_id
        if topic_key in seen_topics:
            continue
        seen_topics.add(topic_key)
        rows.append(row)
    drafts_today = int(
        db.scalar(select(func.count()).select_from(Draft).where(Draft.created_at >= start)) or 0
    )
    queued_waiting = int(
        db.scalar(
            select(func.count())
            .select_from(ThemeRewriteJob)
            .where(ThemeRewriteJob.status == ThemeRewriteJobStatus.QUEUED)
        )
        or 0
    )
    list_meta = {
        "drafts_today": drafts_today,
        "daily_limit": effective_daily_limit(db),
        "queued_waiting": queued_waiting,
        "mode": get_dispatch_mode(db).value,
    }
    from common.integration_reasons import (
        resolve_theme_job_reason,
        theme_editor_error_message,
    )
    from common.theme_accept import theme_job_can_accept
    from common.theunum_theme_webhook import theme_generation_attempt

    topic_ids = {row.active_topic_id for row in rows if row.active_topic_id}
    attempt_by_topic: dict = {}
    if topic_ids:
        from sqlalchemy import func as sa_func

        for topic_id, n in db.execute(
            select(ThemeRewriteJob.active_topic_id, sa_func.count())
            .where(ThemeRewriteJob.active_topic_id.in_(topic_ids))
            .group_by(ThemeRewriteJob.active_topic_id)
        ):
            attempt_by_topic[topic_id] = int(n or 1)

    return ThemeRewriteListOut(
        items=[
            ThemeRewriteOut(
                job_id=str(row.id),
                status=row.status,
                title=row.title or "",
                draft_id=str(row.draft_id) if row.draft_id else None,
                error=(
                    theme_editor_error_message(row.error)
                    if row.status == ThemeRewriteJobStatus.FAILED and row.error
                    else row.error
                ),
                llm_model=row.llm_model,
                reasoning_effort=row.reasoning_effort,
                result_preview=(
                    row.result_preview
                    if row.status == ThemeRewriteJobStatus.FAILED and row.result_preview
                    else None
                ),
                meta={
                    **list_meta,
                    "active_topic_id": str(row.active_topic_id),
                    "angle": row.angle,
                    "queued_at": row.queued_at.isoformat() if row.queued_at else None,
                    "reason_code": (
                        resolve_theme_job_reason(row.error)
                        if row.status == ThemeRewriteJobStatus.FAILED
                        else None
                    ),
                    "can_retry": row.status == ThemeRewriteJobStatus.FAILED,
                    "can_skip": row.status == ThemeRewriteJobStatus.FAILED,
                    "can_accept": theme_job_can_accept(row),
                    "has_result_preview": bool(
                        row.status == ThemeRewriteJobStatus.FAILED and row.result_preview
                    ),
                    "generation_attempt": attempt_by_topic.get(
                        row.active_topic_id,
                        theme_generation_attempt(row, db),
                    ),
                },
            )
            for row in rows
        ]
    )


@router.post(
    "/pipeline/theme-rewrite/accept",
    response_model=ThemeRewriteOut,
)
def integration_accept_theme_rewrite(
    body: ThemeRewriteSkipIn,
    db: Session = Depends(get_db),
) -> ThemeRewriteOut:
    """Promote failed result_preview into a Draft — topic stays PICKED."""
    from common.dispatch_mode import is_manual_dispatch
    from common.theme_accept import accept_failed_theme_preview
    from common.theunum_draft_webhook import notify_draft_ready
    from common.theunum_theme_webhook import notify_theme_rewrite, theme_generation_attempt
    from db.enums import ThemeRewriteJobStatus
    from db.models import Draft, ThemeRewriteJob

    if not is_manual_dispatch(db):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="mode_is_auto")
    job: ThemeRewriteJob | None = None
    if body.job_id is not None:
        job = db.get(ThemeRewriteJob, body.job_id)
    elif body.active_topic_id is not None:
        job = db.scalar(
            select(ThemeRewriteJob)
            .where(
                ThemeRewriteJob.active_topic_id == body.active_topic_id,
                ThemeRewriteJob.status == ThemeRewriteJobStatus.FAILED,
            )
            .order_by(ThemeRewriteJob.queued_at.desc())
            .limit(1)
        )
    else:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id_or_active_topic_id_required",
        )
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="theme_job_not_found")
    try:
        accept_failed_theme_preview(db, job)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    db.refresh(job)
    draft = db.get(Draft, job.draft_id) if job.draft_id else None
    notify_theme_rewrite(job, db=db)
    if draft is not None:
        notify_draft_ready(draft)
    preview = job.result_preview if isinstance(job.result_preview, dict) else None
    return ThemeRewriteOut(
        job_id=str(job.id),
        status=job.status,
        title=job.title or "",
        draft_id=str(job.draft_id) if job.draft_id else None,
        error=job.error,
        llm_model=job.llm_model,
        reasoning_effort=job.reasoning_effort,
        result_preview=None,
        meta={
            "active_topic_id": str(job.active_topic_id) if job.active_topic_id else None,
            "can_retry": False,
            "can_skip": False,
            "can_accept": False,
            "has_result_preview": bool(preview),
            "accepted_from_preview": True,
            "generation_attempt": theme_generation_attempt(job, db),
        },
    )


@router.post(
    "/pipeline/theme-rewrite/skip",
    response_model=ThemeRewriteSkipOut,
)
def integration_skip_theme_rewrite(
    body: ThemeRewriteSkipIn,
    db: Session = Depends(get_db),
) -> ThemeRewriteSkipOut:
    """Hide a failed Queue card (editor skip) — topic stays PICKED, not in Trends."""
    from common.dispatch_mode import is_manual_dispatch
    from common.theme_chrome_fp import skip_failed_theme_job
    from common.theunum_theme_webhook import notify_theme_rewrite
    from db.enums import ThemeRewriteJobStatus
    from db.models import ThemeRewriteJob

    if not is_manual_dispatch(db):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="mode_is_auto")
    job: ThemeRewriteJob | None = None
    if body.job_id is not None:
        job = db.get(ThemeRewriteJob, body.job_id)
    elif body.active_topic_id is not None:
        job = db.scalar(
            select(ThemeRewriteJob)
            .where(
                ThemeRewriteJob.active_topic_id == body.active_topic_id,
                ThemeRewriteJob.status == ThemeRewriteJobStatus.FAILED,
            )
            .order_by(ThemeRewriteJob.queued_at.desc())
            .limit(1)
        )
    else:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="job_id_or_active_topic_id_required",
        )
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="theme_job_not_found")
    try:
        skip_failed_theme_job(db, job)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    notify_theme_rewrite(job, db=db)
    return ThemeRewriteSkipOut(job_id=str(job.id), status=job.status, error=job.error)


@router.delete("/pipeline/theme-rewrite")
def integration_cancel_theme_rewrite(
    body: ThemeRewriteCancelIn,
    db: Session = Depends(get_db),
) -> dict:
    from datetime import UTC

    from common.theunum_theme_webhook import notify_theme_rewrite
    from db.enums import ThemeRewriteJobStatus
    from db.models import ThemeRewriteJob

    cancellable = {
        ThemeRewriteJobStatus.QUEUED,
        ThemeRewriteJobStatus.IN_FLIGHT,
    }
    cancelled = 0
    now = datetime.now(UTC)
    notified: list[ThemeRewriteJob] = []
    for job_id in body.job_ids:
        job = db.get(ThemeRewriteJob, job_id)
        if job is None or job.status not in cancellable:
            continue
        job.status = ThemeRewriteJobStatus.CANCELLED
        job.finished_at = now
        job.error = "cancelled_by_api"
        cancelled += 1
        notified.append(job)
    db.commit()
    for job in notified:
        notify_theme_rewrite(job, db=db)
    return {"cancelled": cancelled}
