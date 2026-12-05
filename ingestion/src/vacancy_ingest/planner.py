from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from .query import SearchQuery

SCHEDULE_TOLERANCE = timedelta(minutes=5)
MAX_FAILURE_COOLDOWN = timedelta(hours=1)


@dataclass(frozen=True)
class PipelineConfig:
    scheduler_enabled: bool = True
    daily_request_budget: int = 240
    max_requests_per_run: int = 80
    initial_lookback_days: int = 7
    overlap_minutes: int = 60


@dataclass(frozen=True)
class Profile:
    id: int
    name: str
    country: str
    what: str | None = None
    what_exclude: str | None = None
    where: str | None = None
    category: str | None = None
    interval_hours: int = 1
    max_pages: int = 5
    enabled: bool = True

    def query(self) -> SearchQuery:
        return SearchQuery(
            country=self.country,
            what=self.what,
            what_exclude=self.what_exclude,
            where=self.where,
            category=self.category,
            max_pages=self.max_pages,
        )


@dataclass(frozen=True)
class ProfileState:
    last_success_end: datetime | None = None  # конец окна последней успешной загрузки
    last_complete_end: datetime | None = None  # то же, но окно покрыто целиком
    last_failure_at: datetime | None = None  # падение после последнего успеха


@dataclass(frozen=True)
class RunRequest:
    id: int
    kind: str  # scrape | rescore
    scope: str = "profile"  # profile | all
    profile_id: int | None = None
    lookback_hours: int | None = None


@dataclass
class Job:
    profile_id: int
    profile_name: str
    query: dict
    window_start: str  # ISO 8601: план уходит в XCom как JSON
    window_end: str
    max_requests: int
    reason: str  # schedule | request
    run_request_ids: list[int] = field(default_factory=list)


@dataclass
class Plan:
    jobs: list[Job] = field(default_factory=list)
    rescore: bool = False
    skipped: list[dict] = field(default_factory=list)  # {profile_id, reason, run_request_ids}
    failed_requests: dict[int, str] = field(default_factory=dict)
    budget_remaining: int = 0

    @property
    def run_dbt(self) -> bool:
        return self.rescore or bool(self.jobs)

    def as_dict(self) -> dict:
        data = asdict(self)
        data["run_dbt"] = self.run_dbt
        data["failed_requests"] = {str(k): v for k, v in self.failed_requests.items()}
        return data


def is_due(profile: Profile, state: ProfileState, now: datetime) -> bool:
    interval = timedelta(hours=profile.interval_hours)
    if state.last_success_end is not None and state.last_success_end + interval > (
        now + SCHEDULE_TOLERANCE
    ):
        return False
    if state.last_failure_at is not None:
        cooldown = min(interval, MAX_FAILURE_COOLDOWN)
        if state.last_failure_at + cooldown > now + SCHEDULE_TOLERANCE:
            return False
    return True


def window_start_for(
    state: ProfileState,
    config: PipelineConfig,
    now: datetime,
    max_days_old_cap: int,
    lookback_hours: int | None = None,
) -> datetime:
    if lookback_hours:
        start = now - timedelta(hours=lookback_hours)
    elif state.last_complete_end is not None:
        start = state.last_complete_end - timedelta(minutes=config.overlap_minutes)
    else:
        start = now - timedelta(days=config.initial_lookback_days)
    floor = now - timedelta(days=max_days_old_cap)
    start = max(start, floor)
    return min(start, now - timedelta(minutes=1)).replace(microsecond=0)


def build_plan(
    *,
    now: datetime,
    config: PipelineConfig,
    profiles: list[Profile],
    states: dict[int, ProfileState],
    requests: list[RunRequest],
    requests_used_24h: int,
    max_days_old_cap: int = 30,
) -> Plan:
    plan = Plan()
    by_id = {p.id: p for p in profiles}
    wanted: dict[int, dict] = {}  # profile_id → {reason, lookback, request_ids}

    for req in requests:
        if req.kind == "rescore":
            plan.rescore = True
            continue
        if req.scope == "all":
            targets = [p for p in profiles if p.enabled]
            if not targets:
                plan.failed_requests[req.id] = "нет включённых поисковых заданий"
                continue
        else:
            profile = by_id.get(req.profile_id) if req.profile_id is not None else None
            if profile is None:
                plan.failed_requests[req.id] = "поисковое задание удалено"
                continue
            targets = [profile]
        for profile in targets:
            item = wanted.setdefault(
                profile.id, {"reason": "request", "lookback": None, "request_ids": []}
            )
            item["reason"] = "request"
            item["request_ids"].append(req.id)
            if req.lookback_hours:
                item["lookback"] = max(item["lookback"] or 0, req.lookback_hours)

    if config.scheduler_enabled:
        for profile in profiles:
            if not profile.enabled or profile.id in wanted:
                continue
            if is_due(profile, states.get(profile.id, ProfileState()), now):
                wanted[profile.id] = {"reason": "schedule", "lookback": None, "request_ids": []}

    if not wanted:
        return plan

    def priority(profile_id: int) -> tuple:
        state = states.get(profile_id, ProfileState())
        last = state.last_success_end.timestamp() if state.last_success_end else 0.0
        return (wanted[profile_id]["reason"] != "request", last, profile_id)

    ordered = sorted(wanted, key=priority)

    remaining = max(0, config.daily_request_budget - requests_used_24h)
    plan.budget_remaining = remaining
    if remaining <= 0:
        for profile_id in ordered:
            plan.skipped.append(
                {
                    "profile_id": profile_id,
                    "reason": "daily_budget_exhausted",
                    "run_request_ids": sorted(wanted[profile_id]["request_ids"]),
                }
            )
            for req_id in wanted[profile_id]["request_ids"]:
                plan.failed_requests[req_id] = (
                    f"исчерпан дневной бюджет запросов к API ({config.daily_request_budget})"
                )
        return plan

    runnable = ordered[:remaining]  # каждому заданию нужен хотя бы один запрос
    for profile_id in ordered[remaining:]:
        plan.skipped.append(
            {
                "profile_id": profile_id,
                "reason": "daily_budget_exhausted",
                "run_request_ids": sorted(wanted[profile_id]["request_ids"]),
            }
        )
    # Заявка проваливается здесь, только если в план не попало ни одно её задание;
    # частично выполненную закрывает finalize со списком пропущенных.
    runnable_requests = {r for pid in runnable for r in wanted[pid]["request_ids"]}
    for skipped in plan.skipped:
        for req_id in skipped["run_request_ids"]:
            if req_id not in runnable_requests:
                plan.failed_requests[req_id] = "не хватило дневного бюджета запросов к API"

    share = max(1, remaining // len(runnable))
    for profile_id in runnable:
        profile = by_id[profile_id]
        item = wanted[profile_id]
        start = window_start_for(
            states.get(profile_id, ProfileState()),
            config,
            now,
            max_days_old_cap,
            lookback_hours=item["lookback"],
        )
        plan.jobs.append(
            Job(
                profile_id=profile_id,
                profile_name=profile.name,
                query=profile.query().as_dict(),
                window_start=start.isoformat(),
                window_end=now.replace(microsecond=0).isoformat(),
                max_requests=min(config.max_requests_per_run, share),
                reason=item["reason"],
                run_request_ids=sorted(item["request_ids"]),
            )
        )
    return plan
