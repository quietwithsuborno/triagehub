"""Numbers for the staff dashboard, GET /api/v1/stats/ (step 6E)."""

from datetime import timedelta
from statistics import mean, median

from django.db.models import Count, OuterRef, Q, Subquery
from django.utils import timezone

from .models import AILog, Category, Ticket, TicketChange

DONE = [Ticket.Status.RESOLVED, Ticket.Status.CLOSED]
WORKING = [Ticket.Status.OPEN, Ticket.Status.IN_PROGRESS]


def build_stats(now=None):
    now = now or timezone.now()
    return {
        "tickets": ticket_numbers(now),
        "resolution": resolution_numbers(),
        "ai_triage": count_by(
            AILog.objects.filter(purpose=AILog.Purpose.TRIAGE),
            "status",
            AILog.Status.values,
        ),
    }


def count_by(queryset, field, values):
    rows = queryset.order_by().values(field).annotate(n=Count("id"))
    found = {row[field]: row["n"] for row in rows}
    return {value: found.get(value, 0) for value in values}


def ticket_numbers(now):
    numbers = Ticket.objects.aggregate(
        total=Count("id"),
        uncategorized=Count("id", filter=Q(category__isnull=True)),
        unassigned=Count("id", filter=Q(status__in=WORKING, assigned_to__isnull=True)),
        new_last_7_days=Count("id", filter=Q(created_at__gte=now - timedelta(days=7))),
    )
    numbers["by_status"] = count_by(
        Ticket.objects.all(), "status", Ticket.Status.values
    )
    numbers["by_priority"] = count_by(
        Ticket.objects.all(), "priority", Ticket.Priority.values
    )
    # Counted from Category back to Ticket, a path where Ticket.objects does not
    # apply, so deleted tickets are left out by hand (T5).
    visible = Q(tickets__deleted_at__isnull=True)
    numbers["by_category"] = [
        {"id": category.id, "name": category.name, "count": category.n}
        for category in Category.objects.annotate(
            n=Count("tickets", filter=visible)
        ).order_by("name")
    ]
    return numbers


def done_at(newest):
    """When a ticket was marked resolved or closed, from its history.

    newest=True: the last time (6E-4); newest=False: the first time (8I).
    For use inside a query (OuterRef is the ticket of the outer query).
    """
    order = ("-created_at", "-id") if newest else ("created_at", "id")
    return (
        TicketChange.objects.filter(
            ticket=OuterRef("pk"),
            field_name=TicketChange.Field.STATUS,
            new_value__in=DONE,
        )
        .order_by(*order)
        .values("created_at")[:1]
    )


def hours(seconds):
    """Seconds as hours with one decimal, or None when there is nothing."""
    return round(seconds / 3600, 1) if seconds is not None else None


def resolution_numbers():
    """How fast tickets that are resolved or closed now got there.

    Three times (8I): to the last resolve, average and median (6E-4: the time
    the customer really waited), and to the first resolve, median (how fast
    the team gives a first answer; with "reopened" it shows whether quick
    answers hold). The median is the middle value, so one very slow ticket
    does not pull it up the way it pulls up the average (W8). Django has no
    median, so the times come into Python; a few thousand tickets take no
    time at all.
    """
    rows = list(
        Ticket.objects.filter(status__in=DONE)
        .annotate(first_done=Subquery(done_at(newest=False)))
        .annotate(last_done=Subquery(done_at(newest=True)))
        .values_list("created_at", "first_done", "last_done")
    )
    # Tickets without history (resolved before 6B) have no times; they are
    # counted, but left out of the times.
    to_last = [(last - made).total_seconds() for made, _, last in rows if last]
    to_first = [(first - made).total_seconds() for made, first, _ in rows if first]
    numbers = {
        "resolved": len(rows),
        "without_history": len(rows) - len(to_last),
        "avg_hours": hours(mean(to_last)) if to_last else None,
        "median_hours": hours(median(to_last)) if to_last else None,
        "first_median_hours": hours(median(to_first)) if to_first else None,
    }
    # The history keeps rows of deleted tickets too; leave those out (T5).
    numbers["reopened"] = TicketChange.objects.filter(
        ticket__deleted_at__isnull=True,
        field_name=TicketChange.Field.STATUS,
        old_value__in=DONE,
        new_value__in=WORKING,
    ).aggregate(n=Count("ticket", distinct=True))["n"]
    return numbers
