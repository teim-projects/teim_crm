from collections import defaultdict

from django.db import transaction
from django.db.models import Q
from django.contrib.auth.models import User

from crmapp.models import UserProfile, lead_management
from new_inventory.models import Notification


def get_notification_recipients(lead, admin_recipients=None):
    """
    Notify active admins and branch managers, the lead's assigned admin,
    and active sales accounts mapped to the assigned salesperson.
    """
    if admin_recipients is None:
        admin_ids = UserProfile.objects.filter(
            role__in=["admin", "branch_manager"],
            user__is_active=True,
        ).values_list("user_id", flat=True)

        admin_recipients = list(
            User.objects.filter(
                Q(is_superuser=True) | Q(id__in=admin_ids),
                is_active=True,
            ).distinct()
        )

    recipients = {user.id: user for user in admin_recipients}

    if lead.admin_id:
        assigned_admin = getattr(lead, "admin", None)
        if assigned_admin and assigned_admin.is_active:
            recipients[assigned_admin.id] = assigned_admin

    if lead.salesperson_id:
        salesperson = getattr(lead, "salesperson", None)

        if salesperson and salesperson.is_active and salesperson.email:
            assigned_users = User.objects.filter(
                email__iexact=salesperson.email,
                is_active=True,
                userprofile__role="sales",
            ).order_by("id")

            for assigned_user in assigned_users:
                recipients[assigned_user.id] = assigned_user

    return list(recipients.values())


def sync_recommendation_notifications(recommendations):
    """
    Create or update one grouped Sales Intelligence notification
    per recipient and recommendation category.
    """
    recommendations = list(recommendations)

    lead_ids = {
        item.get("lead_id")
        for item in recommendations
        if item.get("lead_id") is not None
    }

    leads_by_id = {
        str(lead.id): lead
        for lead in lead_management.objects.select_related(
            "admin", "salesperson"
        ).filter(id__in=lead_ids)
    }

    admin_ids = UserProfile.objects.filter(
        role__in=["admin", "branch_manager"],
        user__is_active=True,
    ).values_list("user_id", flat=True)

    admin_recipients = list(
        User.objects.filter(
            Q(is_superuser=True) | Q(id__in=admin_ids),
            is_active=True,
        ).distinct()
    )

    groups = defaultdict(list)
    recipient_map = {}

    for item in recommendations:
        lead = leads_by_id.get(str(item.get("lead_id")))
        if lead is None:
            continue

        bucket = item.get("bucket") or "Other Recommendations"

        lead_entry = {
            "lead_id": lead.id,
            "customer": (
                item.get("customer")
                or getattr(lead, "customername", None)
                or f"Lead #{lead.id}"
            ),
            "priority": item.get("priority", ""),
            "recommended_action": item.get("recommended_action") or "",
        }

        for recipient in get_notification_recipients(
            lead, admin_recipients=admin_recipients
        ):
            recipient_map[recipient.id] = recipient
            groups[(recipient.id, bucket)].append(lead_entry)

    created_count = 0

    with transaction.atomic():
        for (user_id, bucket), entries in groups.items():
            user = recipient_map[user_id]

            unique_entries = {
                entry["lead_id"]: entry for entry in entries
            }
            entries = sorted(
                unique_entries.values(),
                key=lambda entry: entry["lead_id"],
            )

            title = f"⚠️ {bucket}"
            old_title = f"Sales Intelligence: {bucket}"

            lines = [
                f"{len(entries)} leads need attention.",
                "",
                "Customers:",
            ]

            for entry in entries:
                lines.append(
                    f"- {entry['customer']} (Lead #{entry['lead_id']})"
                )

            actions = list(dict.fromkeys(
                str(entry["recommended_action"]).strip()
                for entry in entries
                if str(entry["recommended_action"]).strip()
            ))

            if len(actions) == 1:
                lines.extend([
                    "",
                    "Recommended action:",
                    actions[0],
                ])
            elif len(actions) > 1:
                lines.extend(["", "Recommended actions:"])
                lines.extend(f"- {action}" for action in actions)

            message = "\n".join(lines)

            # Reuse existing SEVA notifications and migrate the old title.
            previous = Notification.objects.filter(
                user=user,
                title__in=[title, old_title],
            ).order_by("-created_at", "-id").first()

            if previous:
                update_fields = []

                if previous.title != title:
                    previous.title = title
                    update_fields.append("title")

                if previous.message != message:
                    previous.message = message
                    update_fields.append("message")

                if update_fields:
                    previous.is_read = False
                    update_fields.append("is_read")

                if previous.related_request_id:
                    previous.related_request = None
                    update_fields.append("related_request")

                if update_fields:
                    previous.save(update_fields=update_fields)

                continue

            Notification.objects.create(
                user=user,
                title=title,
                message=message,
                is_read=False,
                related_request=None,
            )
            created_count += 1

    return created_count
