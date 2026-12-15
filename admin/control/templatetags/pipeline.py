from django import template

from ..views import pipeline_status

register = template.Library()


@register.inclusion_tag("control/status_panel.html")
def pipeline_status_panel():
    return {"s": pipeline_status()}
