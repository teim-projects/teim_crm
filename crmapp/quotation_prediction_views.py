"""Historical-data quotation conversion modelling for Seva/TEIM CRM.

Only real CRM outcomes are used. Closed examples train the model; unresolved,
latest quotations are scored. A quotation is not scored against its own label.
"""
from collections import defaultdict
import csv
from datetime import date
import math
import re

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import render
from django.http import HttpResponse

from .models import (
    quotation_management,
    lead_management,
    main_followup,
    TaxInvoice,
)

try:
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import accuracy_score, balanced_accuracy_score
    from sklearn.model_selection import GroupShuffleSplit, GroupKFold
    from sklearn.pipeline import Pipeline
    SKLEARN_AVAILABLE = True
except ImportError:
    GroupKFold = None
    SKLEARN_AVAILABLE = False


def _digits(value):
    return re.sub(r"\D", "", str(value or ""))


def _normal_name(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _lead_index(leads):
    phone_index, name_index = defaultdict(list), defaultdict(list)
    for lead in leads:
        for value in (lead.primarycontact, lead.secondarycontact, lead.or_contact):
            phone = _digits(value)
            if len(phone) >= 8:
                phone_index[phone].append(lead)
        for value in (lead.customername, lead.or_name):
            name = _normal_name(value)
            if len(name) >= 5:
                name_index[name].append(lead)
    return phone_index, name_index


def _match_lead(quote, phone_index, name_index):
    customer = quote.customer
    if not customer:
        return None
    quote_date = quote.quotation_date or date.today()
    phone_candidates = {}
    for value in (customer.primarycontact, customer.secondarycontact, customer.or_contact):
        phone = _digits(value)
        if len(phone) >= 8:
            for lead in phone_index.get(phone, []):
                if not lead.enquirydate or lead.enquirydate <= quote_date:
                    phone_candidates[lead.pk] = lead
    candidates = phone_candidates
    if not candidates:
        name_candidates = {}
        for value in (customer.fullname, customer.or_name):
            name = _normal_name(value)
            if len(name) >= 5:
                for lead in name_index.get(name, []):
                    if not lead.enquirydate or lead.enquirydate <= quote_date:
                        name_candidates[lead.pk] = lead
        candidates = name_candidates
    if not candidates:
        return None
    ranked = sorted(
        (
            ((quote_date - lead.enquirydate).days if lead.enquirydate else 10**9, lead)
            for lead in candidates.values()
        ),
        key=lambda item: item[0],
    )
    if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
        return None
    return ranked[0][1]


def _safe_text(value, fallback="Unknown"):
    value = str(value or "").strip()
    return value[:60] if value else fallback


def _quote_features(quote, lead, followups_by_lead):
    amount = float(quote.total_price_with_gst or quote.total_price or quote.total_charges or 0)
    if not math.isfinite(amount) or amount < 0:
        amount = 0.0
    quote_date = quote.quotation_date or date.today()
    enquiry_date = lead.enquirydate if lead and lead.enquirydate else quote_date
    days_to_quote = max(0, (quote_date - enquiry_date).days)

    # Strictly earlier calendar dates only. Same-day follow-ups are excluded
    # because the CRM stores a date for quotations, not a creation timestamp.
    prior_followups = 0
    if lead:
        prior_followups = sum(
            1 for item in followups_by_lead.get(lead.pk, [])
            if item.created_at and item.created_at.date() < quote_date
        )
    return {
        "log_quote_amount": math.log1p(amount),
        "version_number": max(1, int(quote.version or 1)),
        "days_to_quote": min(days_to_quote, 3650),
        "prior_followups": prior_followups,
        "gst_applied": int(bool(quote.apply_gst)),
        # Use relatively low-cardinality CRM fields. Branch/city IDs/names are
        # intentionally omitted to reduce memorisation on a small data set.
        "lead_source": _safe_text(lead.sourceoflead if lead else None),
        "customer_segment": _safe_text(lead.customersegment if lead else None),
        "lead_type": _safe_text(lead.typeoflead if lead else None),
    }


def _build_records():
    quotes = list(
        quotation_management.objects.select_related("customer", "branch")
        .all().order_by("quotation_date", "id")
    )
    leads = list(lead_management.objects.all())
    phone_index, name_index = _lead_index(leads)

    followups_by_lead = defaultdict(list)
    for item in main_followup.objects.all().order_by("created_at"):
        followups_by_lead[item.lead_id].append(item)

    invoice_dates = defaultdict(list)
    for invoice in TaxInvoice.objects.exclude(quotation_id__isnull=True).only(
        "quotation_id", "created_at"
    ):
        if invoice.created_at:
            invoice_dates[invoice.quotation_id].append(invoice.created_at.date())

    mapped_lead_by_quote = {}
    quotes_by_lead = defaultdict(list)
    for quote in quotes:
        lead = _match_lead(quote, phone_index, name_index)
        mapped_lead_by_quote[quote.pk] = lead
        if lead:
            quotes_by_lead[lead.pk].append(quote)

    # Determine the next DISTINCT quotation cycle for each lead. A later
    # follow-up is attributed only to the quote before the next quotation cycle,
    # not retroactively to every older quote belonging to that lead.
    next_quote_date = {}
    for lead_id, lead_quotes in quotes_by_lead.items():
        cycles = {}
        for q in lead_quotes:
            cycle_key = q.quotation_no or f"quote-{q.pk}"
            qdate = q.quotation_date or date.today()
            cycles[cycle_key] = min(cycles.get(cycle_key, qdate), qdate)
        ordered_dates = sorted(set(cycles.values()))
        for q in lead_quotes:
            qdate = q.quotation_date or date.today()
            later_dates = [d for d in ordered_dates if d > qdate]
            next_quote_date[q.pk] = min(later_dates) if later_dates else None

    training_features, labels, groups = [], [], []
    latest_pending = []
    mapped_count = 0
    closed_latest_count = 0

    for quote in quotes:
        qdate = quote.quotation_date or date.today()
        lead = mapped_lead_by_quote[quote.pk]
        if lead:
            mapped_count += 1
        feature_row = _quote_features(quote, lead, followups_by_lead)

        # Keep follow-ups inside this quotation cycle. A follow-up after a
        # newer quotation must not be attributed to an older quotation.
        end_date = next_quote_date.get(quote.pk)
        cycle_followups = []
        if lead:
            cycle_followups = [
                f for f in followups_by_lead.get(lead.pk, [])
                if f.created_at
                and f.created_at.date() > qdate
                and (end_date is None or f.created_at.date() < end_date)
            ]
        latest_followup = max(cycle_followups, key=lambda f: f.created_at) if cycle_followups else None

        # A directly linked invoice is the clearest conversion signal, but it
        # must have been created on/after this quotation date.
        invoice_win = any(d >= qdate for d in invoice_dates.get(quote.pk, []))
        outcome = 1 if invoice_win else None

        if outcome is None and latest_followup:
            if latest_followup.order_status == "Close Win":
                outcome = 1
            elif latest_followup.order_status == "Close Loss":
                outcome = 0
            # Not Closed remains unresolved/censored.

        if outcome is not None:
            training_features.append(feature_row)
            labels.append(outcome)
            groups.append(str(quote.customer_id or f"quote-{quote.pk}"))

        if quote.is_latest:
            if outcome is None:
                today = date.today()
                age_days = max(0, (today - qdate).days)
                last_followup_date = latest_followup.created_at.date() if latest_followup else None
                days_since_followup = (
                    max(0, (today - last_followup_date).days)
                    if last_followup_date else None
                )
                followup_count = len(cycle_followups)

                # Only the CRM's explicit next_followup_date can make a task
                # overdue. Missing activity/schedule is classified separately.
                next_followup_date = latest_followup.next_followup_date if latest_followup else None
                if next_followup_date and next_followup_date < today:
                    followup_status = "Overdue"
                elif next_followup_date and next_followup_date == today:
                    followup_status = "Due today"
                elif next_followup_date and next_followup_date > today:
                    followup_status = "Scheduled"
                elif latest_followup:
                    followup_status = "Needs scheduling"
                else:
                    followup_status = "No follow-up"

                latest_pending.append({
                    "quote": quote, "features": feature_row, "lead": lead,
                    "age_days": age_days, "last_followup_date": last_followup_date,
                    "next_followup_date": next_followup_date,
                    "days_since_followup": days_since_followup,
                    "followup_count": followup_count, "followup_status": followup_status,
                })
            else:
                closed_latest_count += 1

    return (
        quotes, latest_pending, training_features, labels, groups,
        mapped_count, closed_latest_count,
    )


def _make_base_model():
    return Pipeline([
        ("vectorizer", DictVectorizer(sparse=True)),
        # Do not standardise one-hot features: rare categories can otherwise
        # be amplified and create overly extreme scores on small datasets.
        ("classifier", LogisticRegression(C=0.02, max_iter=2000, random_state=42)),
    ])


def _train_model(features, labels, groups):
    if not SKLEARN_AVAILABLE:
        return None, None, None, "scikit-learn is not installed. Run: python -m pip install scikit-learn"
    if len(labels) < 30 or len(set(labels)) < 2:
        return None, None, None, (
            "Not enough closed historical quotations to train a useful model. "
            "At least 30 labelled quotations and both outcomes are required."
        )

    validation = {"accuracy": None, "balanced_accuracy": None, "calibrated": False}
    if len(set(groups)) >= 8:
        splitter = GroupShuffleSplit(n_splits=5, test_size=0.25, random_state=42)
        scores, balanced_scores = [], []
        for train_idx, test_idx in splitter.split(features, labels, groups):
            y_train = [labels[i] for i in train_idx]
            y_test = [labels[i] for i in test_idx]
            if len(set(y_train)) < 2 or len(set(y_test)) < 2:
                continue
            evaluation_model = _make_base_model()
            evaluation_model.fit([features[i] for i in train_idx], y_train)
            predicted = evaluation_model.predict([features[i] for i in test_idx])
            scores.append(accuracy_score(y_test, predicted) * 100)
            balanced_scores.append(balanced_accuracy_score(y_test, predicted) * 100)
        if scores:
            validation["accuracy"] = round(sum(scores) / len(scores), 1)
            validation["balanced_accuracy"] = round(sum(balanced_scores) / len(balanced_scores), 1)

    # Sigmoid calibration from customer-separated out-of-fold decision scores.
    calibrator = None
    unique_groups = len(set(groups))
    if unique_groups >= 6:
        oof_scores, oof_labels = [], []
        for train_idx, test_idx in GroupKFold(n_splits=min(3, unique_groups)).split(features, labels, groups):
            y_train = [labels[i] for i in train_idx]
            if len(set(y_train)) < 2:
                continue
            fold_model = _make_base_model()
            fold_model.fit([features[i] for i in train_idx], y_train)
            fold_scores = fold_model.decision_function([features[i] for i in test_idx])
            oof_scores.extend(float(v) for v in fold_scores)
            oof_labels.extend(labels[i] for i in test_idx)
        if len(oof_labels) >= 20 and len(set(oof_labels)) == 2:
            calibrator = LogisticRegression(C=0.1, max_iter=1000, random_state=42)
            calibrator.fit([[v] for v in oof_scores], oof_labels)
            validation["calibrated"] = True

    model = _make_base_model()
    model.fit(features, labels)
    return model, calibrator, validation, None


@login_required
def quotation_prediction_dashboard(request):
    (
        quotes, pending_rows, features, labels, groups,
        mapped_count, closed_latest_count,
    ) = _build_records()
    model, calibration_model, validation, model_error = _train_model(features, labels, groups)

    results = []
    if model and pending_rows:
        pending_features = [row["features"] for row in pending_rows]
        if calibration_model is not None:
            decision_scores = model.decision_function(pending_features)
            probabilities = calibration_model.predict_proba([[float(v)] for v in decision_scores])
            classes = list(calibration_model.classes_)
        else:
            probabilities = model.predict_proba(pending_features)
            classes = list(model.named_steps["classifier"].classes_)
        win_index = classes.index(1)
        for item, probability_row in zip(pending_rows, probabilities):
            probability = float(probability_row[win_index])
            priority = "High" if probability >= 0.70 else "Medium" if probability >= 0.40 else "Low"
            quote = item["quote"]
            customer = quote.customer
            probability_pct = round(probability * 100, 1)
            age_days = item["age_days"]
            days_since = item["days_since_followup"]
            followup_count = item["followup_count"]
            followup_status = item["followup_status"]

            # Plain-language signals mirror fields actually used by the model
            # and the CRM activity log; they are context, not causal claims.
            signals = []
            signals.append("Lead matched" if item["lead"] else "No unambiguous lead match")
            signals.append(f"{followup_count} follow-up(s) recorded in this quotation cycle")
            signals.append(f"quotation age: {age_days} day(s)")
            if days_since is None:
                signals.append("no post-quotation follow-up recorded")
            else:
                signals.append(f"last follow-up: {days_since} day(s) ago")

            if followup_status == "Overdue":
                recommendation = "Complete the missed follow-up and record the outcome."
            elif followup_status == "Due today":
                recommendation = "Contact the customer today and record the outcome."
            elif followup_status == "Needs scheduling":
                recommendation = "Set a next follow-up date with the customer."
            elif followup_status == "No follow-up":
                recommendation = "Create the first follow-up and agree on a date."
            elif followup_status == "Scheduled":
                recommendation = "Follow up on the date already agreed with the customer."
            elif probability_pct >= 70:
                recommendation = "Prioritise a decision-stage call and confirm approval or purchase steps."
            elif probability_pct >= 40:
                recommendation = "Send a tailored reminder and resolve the customer's open questions."
            else:
                recommendation = "Review pricing and scope, then qualify customer interest before the next follow-up."

            results.append({
                "quotation_no": quote.quotation_no or f"Q-{quote.pk}",
                "customer": customer.fullname if customer else (quote.or_name or "Unknown customer"),
                "amount": quote.total_price_with_gst or quote.total_price or quote.total_charges or 0,
                "quotation_date": quote.quotation_date,
                "probability": probability_pct,
                "priority": priority,
                "lead_matched": bool(item["lead"]),
                "age_days": age_days,
                "last_followup_date": item["last_followup_date"],
                "next_followup_date": item["next_followup_date"],
                "days_since_followup": days_since,
                "followup_count": followup_count,
                "followup_status": followup_status,
                "explanation": "; ".join(signals) + ".",
                "recommendation": recommendation,
            })
        # Bring operationally overdue records to the top, then rank by model
        # likelihood within each follow-up state.
        status_order = {"Overdue": 0, "Due today": 1, "Needs scheduling": 2, "No follow-up": 3, "Scheduled": 4}
        results.sort(
            key=lambda row: (status_order.get(row["followup_status"], 3), -row["probability"], row["quotation_date"] or date.min)
        )

    # Search and status filters apply to the visible follow-up list only.
    allowed_statuses = {"Overdue", "Due today", "Scheduled", "Needs scheduling", "No follow-up"}
    selected_status = request.GET.get("status", "").strip()
    search_query = request.GET.get("q", "").strip()
    filtered_results = results
    if selected_status in allowed_statuses:
        filtered_results = [
            row for row in filtered_results
            if row["followup_status"] == selected_status
        ]
    if search_query:
        needle = search_query.casefold()
        filtered_results = [
            row for row in filtered_results
            if needle in str(row["quotation_no"]).casefold()
            or needle in str(row["customer"]).casefold()
        ]

    if request.GET.get("export") == "csv":
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="seva_quotation_followups.csv"'
        response.write("\ufeff")
        writer = csv.writer(response)
        writer.writerow([
            "Quotation No", "Customer", "Quotation Date", "Age (days)",
            "Follow-up Status", "Last Follow-up", "Next Follow-up",
            "Amount", "Conversion Likelihood (%)", "Priority", "Recommended Action",
        ])
        for row in filtered_results:
            if row["followup_status"] == "Overdue":
                action = "Complete missed follow-up"
            elif row["followup_status"] == "Due today":
                action = "Contact customer today"
            elif row["followup_status"] in ("Needs scheduling", "No follow-up"):
                action = "Set follow-up date"
            else:
                action = "Follow scheduled date"
            writer.writerow([
                row["quotation_no"], row["customer"],
                row["quotation_date"].isoformat() if row["quotation_date"] else "",
                row["age_days"], row["followup_status"],
                row["last_followup_date"].isoformat() if row["last_followup_date"] else "",
                row["next_followup_date"].isoformat() if row["next_followup_date"] else "",
                row["amount"], row["probability"], row["priority"], action,
            ])
        return response

    page_obj = Paginator(filtered_results, 25).get_page(request.GET.get("page"))
    wins = sum(labels)
    losses = len(labels) - wins
    context = {
        "page_obj": page_obj,
        "selected_status": selected_status,
        "search_query": search_query,
        "filtered_count": len(filtered_results),
        "total_quotations": len(quotes),
        "latest_quotations": len(pending_rows) + closed_latest_count,
        "pending_quotations": len(pending_rows),
        "closed_latest_count": closed_latest_count,
        "overdue_count": sum(1 for r in results if r["followup_status"] == "Overdue"),
        "followup_due_count": sum(1 for r in results if r["followup_status"] == "Due today"),
        "needs_schedule_count": sum(1 for r in results if r["followup_status"] in ("Needs scheduling", "No follow-up")),
        "scheduled_count": sum(1 for r in results if r["followup_status"] == "Scheduled"),
        "training_count": len(labels),
        "training_wins": wins,
        "training_losses": losses,
        "mapped_count": mapped_count,
        "average_probability": round(sum(r["probability"] for r in results) / len(results), 1) if results else None,
        "validation": validation,
        "model_error": model_error,
        "model_ready": bool(model),
    }
    return render(request, "quotation_prediction.html", context)
