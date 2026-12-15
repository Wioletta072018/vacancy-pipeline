from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .config import SUPPORTED_COUNTRIES, Settings


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = " ".join(value.split())
    return value or None


@dataclass(frozen=True)
class SearchQuery:
    country: str
    what: str | None = None  # все слова
    what_exclude: str | None = None  # ни одного из слов
    where: str | None = None
    category: str | None = None  # тег категории Adzuna, например it-jobs
    max_pages: int | None = None  # None — Settings.max_pages_per_country

    def __post_init__(self) -> None:
        object.__setattr__(self, "country", self.country.strip().lower())
        for name in ("what", "what_exclude", "where", "category"):
            object.__setattr__(self, name, _clean(getattr(self, name)))
        if self.country not in SUPPORTED_COUNTRIES:
            raise ValueError(f"Страна {self.country!r} не поддерживается Adzuna")
        if self.max_pages is not None and self.max_pages < 1:
            raise ValueError("max_pages должен быть >= 1")

    def api_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self.what:
            params["what"] = self.what
        if self.what_exclude:
            params["what_exclude"] = self.what_exclude
        if self.where:
            params["where"] = self.where
        if self.category:
            params["category"] = self.category
        return params

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SearchQuery:
        fields = {"country", "what", "what_exclude", "where", "category", "max_pages"}
        return cls(**{k: v for k, v in data.items() if k in fields})

    @classmethod
    def from_settings(cls, settings: Settings) -> list[SearchQuery]:
        return [
            cls(country=c, what=settings.what, category=settings.category)
            for c in settings.countries
        ]
