from __future__ import annotations

from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils import timezone

from .models import RunRequest, SearchProfile

GROUPS = {
    "Операторы пайплайна": {
        "searchprofile": ("add", "change", "delete", "view"),
        "scoringmodel": ("add", "change", "delete", "view"),
        "scoringrule": ("add", "change", "delete", "view"),
        "runrequest": ("add", "change", "view"),
        "hiddenvacancy": ("add", "change", "delete", "view"),
        "pipelinesettings": ("change", "view"),
        "loadrun": ("view",),
        "scoredvacancy": ("view",),
    },
    "Наблюдатели": {
        model: ("view",)
        for model in (
            "searchprofile",
            "scoringmodel",
            "scoringrule",
            "runrequest",
            "hiddenvacancy",
            "pipelinesettings",
            "loadrun",
            "scoredvacancy",
        )
    },
}


def ensure_groups(sender=None, **kwargs) -> None:
    from django.contrib.auth.management import create_permissions
    from django.contrib.auth.models import Group, Permission

    create_permissions(sender, verbosity=0)
    for group_name, models in GROUPS.items():
        group, _ = Group.objects.get_or_create(name=group_name)
        codenames = [f"{action}_{model}" for model, actions in models.items() for action in actions]
        perms = Permission.objects.filter(content_type__app_label="control", codename__in=codenames)
        group.permissions.set(perms)


@receiver(pre_delete, sender=SearchProfile)
def cancel_requests_of_deleted_profile(sender, instance: SearchProfile, **kwargs) -> None:
    RunRequest.objects.filter(profile=instance, status__in=("queued", "triggered")).update(
        status="cancelled",
        finished_at=timezone.now(),
        message="поисковое задание удалено",
    )
