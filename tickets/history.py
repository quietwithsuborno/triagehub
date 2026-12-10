"""Writing a ticket's history: what changed, from what, to what, and by whom."""

from .models import Ticket, TicketChange

# Customers see changes to what they can already see on their ticket.
# Priority, category and assignee are internal (6B-3, 6F-3).
CUSTOMER_VISIBLE_FIELDS = [
    TicketChange.Field.STATUS,
    TicketChange.Field.TITLE,
    TicketChange.Field.DESCRIPTION,
]


def snapshot(ticket):
    """The values we keep history of, as plain text, right now.

    Taken before and after an update; the difference is the history. Names are
    saved, not ids, so the history still reads correctly if a category is
    renamed or a user is deleted later.
    """
    return {
        TicketChange.Field.STATUS: ticket.status,
        TicketChange.Field.PRIORITY: ticket.priority,
        TicketChange.Field.CATEGORY: ticket.category.name if ticket.category else "",
        TicketChange.Field.ASSIGNED_TO: (
            ticket.assigned_to.username if ticket.assigned_to else ""
        ),
        TicketChange.Field.TITLE: ticket.title,
        TicketChange.Field.DESCRIPTION: ticket.description,
        TicketChange.Field.DELETED: "yes" if ticket.deleted_at else "",
    }


def record_changes(ticket, before, changed_by):
    """Save one TicketChange for every value that differs from `before`.

    `before` is a snapshot taken before the change. `changed_by` is the user,
    or None when the AI or the system made the change. Returns the saved rows.
    """
    after = snapshot(ticket)
    rows = [
        TicketChange(
            ticket=ticket,
            field_name=field_name,
            old_value=before[field_name],
            new_value=new_value,
            changed_by=changed_by,
        )
        for field_name, new_value in after.items()
        if before[field_name] != new_value
    ]
    # One INSERT for all rows, not one per row.
    return TicketChange.objects.bulk_create(rows)


def last_resolved_at(ticket):
    """When the ticket was last marked resolved (8H, W5).

    Read from the history: the newest status change to "resolved". Tickets
    resolved before the history existed (6B) have no such line; for them the
    ticket's last change (updated_at) is the best guess.
    """
    change = (
        ticket.changes.filter(
            field_name=TicketChange.Field.STATUS,
            new_value=Ticket.Status.RESOLVED,
        )
        .order_by("-created_at", "-id")
        .first()
    )
    return change.created_at if change else ticket.updated_at
