from datetime import timedelta, time
from decimal import Decimal
import random
import time as pytime

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models.signals import m2m_changed
from django.utils import timezone

from amc.models import AMCContract, AMCServiceSchedule, AMCServiceVisit
from crmapp.models import (
    BankAccounts,
    Branch,
    BranchManager,
    InvoiceTerm,
    MessageTemplates,
    OperationPerson,
    PaymentsRecord,
    Product,
    QuotationTerm,
    Reschedule,
    SalesPerson,
    ServiceFeedback,
    ServiceProduct,
    ServiceProductFrequency,
    TaxInvoice,
    TaxInvoiceItem,
    TechWorkList,
    TechnicianProfile,
    UserProfile,
    WorkAllocation,
    customer_details,
    finalfollowup,
    firstfollowup,
    lead_management,
    main_followup,
    quotation_management,
    secondfollowup,
    service_management,
    thirdfollowup,
)
from crmapp.signals import workallocation_technicians_changed
from new_inventory.models import Site, Vendor
from schedule_meetings.models import Meeting


FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan", "Krishna", "Ishaan",
    "Ananya", "Diya", "Saanvi", "Aadhya", "Pari", "Myra", "Kavya", "Riya", "Sneha", "Pooja",
    "Rohan", "Siddharth", "Karan", "Nikhil", "Pranav", "Varun", "Harsh", "Manish", "Deepak", "Suresh",
    "Neha", "Priya", "Shruti", "Nandini", "Tanvi", "Komal", "Swati", "Meera", "Pallavi", "Shilpa",
    "Rajesh", "Mahesh", "Ramesh", "Ganesh", "Vikram", "Sameer", "Tushar", "Omkar", "Akash", "Gaurav",
]

LAST_NAMES = [
    "Sharma", "Patel", "Deshmukh", "Kulkarni", "Joshi", "Verma", "Gupta", "Mehta", "Nair", "Iyer",
    "Patil", "Pawar", "Shinde", "Jadhav", "Chavan", "More", "Kadam", "Sawant", "Gokhale", "Apte",
    "Reddy", "Rao", "Bhat", "Shetty", "Menon", "Pillai", "Agarwal", "Bansal", "Mittal", "Kapoor",
    "Malhotra", "Khanna", "Choudhary", "Thakur", "Mishra", "Pandey", "Tiwari", "Dubey", "Saxena", "Sinha",
    "Kulkarni", "Bhosale", "Gadkari", "Desai", "Parekh", "Shah", "Modi", "Trivedi", "Vyas", "Solanki",
]

COMPANY_SUFFIXES = [
    "Enterprises", "Industries", "Tech Park", "Hospitality", "Foods Pvt Ltd",
    "Residency", "Healthcare", "Logistics", "Solutions", "Builders",
]

CITIES = [
    ("Mumbai", "Maharashtra", "400001", "27"),
    ("Pune", "Maharashtra", "411001", "27"),
    ("Thane", "Maharashtra", "400601", "27"),
    ("Nashik", "Maharashtra", "422001", "27"),
    ("Nagpur", "Maharashtra", "440001", "27"),
    ("Kolhapur", "Maharashtra", "416001", "27"),
    ("Amravati", "Maharashtra", "444601", "27"),
    ("Aurangabad", "Maharashtra", "431001", "27"),
    ("Indore", "Madhya Pradesh", "452001", "23"),
    ("Hyderabad", "Telangana", "500001", "36"),
]

LEAD_SOURCES = [
    "Google", "Justdial", "Indiamart", "TradeIndia", "Renewal",
    "Customer Reference", "BNI", "Lionsclub", "Employee Reference", "Landing Page",
]

SEGMENTS = ["Residential", "Industrial / Commercial", "Institutional"]
LEAD_TYPES = ["Hot", "Warm", "Cold", "Not Interested", "Loss of Order"]
CUSTOMER_TYPES = ["Residential", "Commercial", "Industrial", "Institutional"]
FOLLOWUP_REMARKS = [
    "Call not received",
    "Give next Follow up date",
    "Call Out of Coverage Area",
]
AMC_TYPES = ["Comprehensive", "Non-Comprehensive", "Warranty"]
PAYMENT_MODES = ["upi", "cash", "bank_transfer", "neft", "cheque", "credit_card"]


def _unique_phone(start_num):
    candidate = start_num
    while (
        customer_details.objects.filter(primarycontact=candidate).exists()
        or TechnicianProfile.objects.filter(contact_number=str(candidate)).exists()
    ):
        candidate += 1
    return candidate


def _unique_customer_id(prefix, idx):
    code = f"{prefix}{idx:04d}"
    counter = idx
    while customer_details.objects.filter(customerid=code).exists():
        counter += 1
        code = f"{prefix}{counter:04d}"
    return code


def _get_or_create_user_with_role(username, first_name, last_name, email, role):
    user, created = User.objects.get_or_create(
        username=username,
        defaults={
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
        },
    )
    if created:
        user.set_password("Demo@1234")
        user.save()
    profile, _ = UserProfile.objects.get_or_create(user=user)
    if profile.role != role:
        profile.role = role
        profile.save(update_fields=["role"])
    return user


class Command(BaseCommand):
    help = "Seed 50 realistic sample records across CRM, Lead, Customer, Quotation, Service, Invoice, Payment, AMC, Meeting, and Feedback models."

    def add_arguments(self, parser):
        parser.add_argument(
            "--count",
            type=int,
            default=50,
            help="Number of new entries to create per core module (default: 50).",
        )

    def handle(self, *args, **options):
        count = max(1, options["count"])
        rng = random.Random(42)
        today = timezone.localdate()
        run_tag = str(int(pytime.time()))[-4:]

        # Prevent WorkAllocation M2M signal from attempting external email/Celery calls during seeding
        m2m_changed.disconnect(
            workallocation_technicians_changed,
            sender=WorkAllocation.technician.through,
        )

        try:
            with transaction.atomic():
                branches, products, banks, q_terms, i_terms, sales_persons, branch_managers, technicians, admin_user = self._ensure_master_data(rng, today)

                self._seed_sites_and_vendors(count, run_tag, rng)
                self._seed_message_templates()

                customers = self._seed_customers(count, run_tag, branches, rng)
                leads = self._seed_leads_and_followups(
                    count, customers, branches, sales_persons, branch_managers, today, rng
                )
                quotations = self._seed_quotations(
                    count, customers, branches, products, q_terms, sales_persons, today, rng
                )
                invoices = self._seed_invoices_and_payments(
                    count, quotations, customers, branches, banks, products, today, rng
                )
                amc_services, all_services = self._seed_services(
                    count, customers, branches, products, technicians, sales_persons, today, rng
                )
                allocations = self._seed_work_allocations_and_tech_work(
                    count, all_services, technicians, today, rng
                )
                amcs = self._seed_amcs(
                    count, amc_services, branches, technicians, admin_user, today, rng
                )
                self._seed_reschedules(count, all_services, today, rng)
                self._seed_meetings(count, customers, sales_persons, today, rng)
                self._seed_feedback(count, customers, branches, amcs, amc_services, rng)

                self.stdout.write(
                    self.style.SUCCESS(
                        f"Successfully seeded {count} sample entries across all core modules "
                        f"(customers={len(customers)}, leads={len(leads)}, quotations={len(quotations)}, "
                        f"invoices={len(invoices)}, services={len(all_services)}, amcs={len(amcs)}, "
                        f"allocations={len(allocations)})."
                    )
                )
        finally:
            m2m_changed.connect(
                workallocation_technicians_changed,
                sender=WorkAllocation.technician.through,
            )

    def _ensure_master_data(self, rng, today):
        branches = list(Branch.objects.all())
        if not branches:
            branches.append(
                Branch.objects.create(
                    branch_name="Seva Facility Services HO",
                    contact_1="9820000100",
                    email_1="ho@sevafacility.local",
                    gst_number="27AABCS1429B1Z5",
                    pan_number="AABCS1429B",
                    full_address="Andheri East, Mumbai",
                    state="Maharashtra",
                    code=27,
                    shortcut="HO",
                    is_head_office=True,
                )
            )

        # Ensure at least 50 products
        existing_products = list(Product.objects.all())
        extra_product_names = [
            "Cockroach Gel Treatment", "Termite Barrier Treatment", "Rodent Bait Station",
            "Mosquito Fogging Service", "Bed Bug Heat Treatment", "General Disinfection Spray",
            "Wood Borer Injection", "Ant Control Gel", "Fly Trap UV Unit", "Bird Netting Mesh",
            "Sanitization Mist Service", "Weed Control Spray", "Snake Repellent Granules",
            "Warehouse Fumigation", "Carpet & Sofa Deep Clean",
        ]
        idx = 0
        while Product.objects.count() < 50 and idx < len(extra_product_names):
            name = extra_product_names[idx]
            idx += 1
            if not Product.objects.filter(product_name=name).exists():
                Product.objects.create(
                    product_name=name,
                    hsn_code=str(998530 + idx),
                    description=f"Standard {name} service/material",
                    standard_unit="Nos",
                    category="Pest Control" if idx % 3 else "Fumigation",
                    rate=Decimal(str(rng.choice([1200, 1800, 2500, 3500, 4500, 6000]))),
                )
        products = list(Product.objects.all())

        # Ensure BankAccounts
        if BankAccounts.objects.count() < 3:
            bank_defs = [
                ("HDFC Bank", "50200012345601", "HDFC0000123", "Mumbai Main"),
                ("ICICI Bank", "00040500987602", "ICIC0000004", "Pune FC Road"),
                ("State Bank of India", "30123456789003", "SBIN0000300", "Thane West"),
            ]
            for b_name, acc, ifsc, br in bank_defs:
                BankAccounts.objects.get_or_create(
                    account_number=acc,
                    defaults={"bank_name": b_name, "ifs_code": ifsc, "branch": br},
                )
        banks = list(BankAccounts.objects.all())

        # Ensure QuotationTerms and InvoiceTerms
        if QuotationTerm.objects.count() < 6:
            for term_text in [
                "Quotation valid for 30 days from the date of issue.",
                "50% advance payment upon work order confirmation.",
                "Taxes (GST @ 18%) will be charged extra as applicable.",
                "Service warranty applies only for the specified treatment period.",
                "Client shall provide safe access to all treatment areas.",
                "Rescheduling requires at least 24 hours prior notice.",
            ]:
                QuotationTerm.objects.get_or_create(description=term_text)
        q_terms = list(QuotationTerm.objects.all())

        if InvoiceTerm.objects.count() < 6:
            for term_text in [
                "Payment due within 15 days from invoice date.",
                "Interest @ 18% p.a. applicable on overdue payments.",
                "All cheques to be drawn in favour of Seva Facility Services Pvt Ltd.",
                "Subject to Mumbai/Pune jurisdiction only.",
                "Goods/Services once delivered will not be taken back.",
                "Please quote Invoice Number on all remittance communications.",
            ]:
                InvoiceTerm.objects.get_or_create(description=term_text)
        i_terms = list(InvoiceTerm.objects.all())

        # Ensure SalesPersons (>= 6)
        sp_idx = 1
        while SalesPerson.objects.count() < 6:
            email = f"sales.demo{sp_idx}@sevafacility.local"
            if not SalesPerson.objects.filter(email=email).exists():
                SalesPerson.objects.create(
                    full_name=f"{FIRST_NAMES[(sp_idx * 3) % 50]} {LAST_NAMES[(sp_idx * 5) % 50]}",
                    date_of_joining=today - timedelta(days=365 + sp_idx * 30),
                    mobile_no=f"98110000{sp_idx:02d}",
                    email=email,
                    date_of_birth=today - timedelta(days=9500 + sp_idx * 100),
                    branch=rng.choice(branches),
                    co_ordinator=(sp_idx == 1),
                    is_active=True,
                )
            sp_idx += 1
        sales_persons = list(SalesPerson.objects.filter(is_active=True))

        # Ensure BranchManagers (>= 5)
        bm_idx = 1
        while BranchManager.objects.count() < 5:
            email = f"manager.demo{bm_idx}@sevafacility.local"
            if not BranchManager.objects.filter(email=email).exists():
                BranchManager.objects.create(
                    full_name=f"{FIRST_NAMES[(bm_idx * 7) % 50]} {LAST_NAMES[(bm_idx * 2) % 50]}",
                    date_of_joining=today - timedelta(days=500 + bm_idx * 40),
                    mobile_no=f"98120000{bm_idx:02d}",
                    email=email,
                    date_of_birth=today - timedelta(days=11000 + bm_idx * 120),
                    branch=branches[bm_idx % len(branches)],
                    is_active=True,
                )
            bm_idx += 1
        branch_managers = list(BranchManager.objects.filter(is_active=True))

        # Ensure OperationPersons (>= 3)
        op_idx = 1
        while OperationPerson.objects.count() < 3:
            email = f"ops.demo{op_idx}@sevafacility.local"
            if not OperationPerson.objects.filter(email=email).exists():
                fname = FIRST_NAMES[(op_idx * 4) % 50]
                lname = LAST_NAMES[(op_idx * 6) % 50]
                user = _get_or_create_user_with_role(
                    f"ops_demo_{op_idx}", fname, lname, email, "operation_person"
                )
                OperationPerson.objects.create(
                    user=user,
                    full_name=f"{fname} {lname}",
                    date_of_joining=today - timedelta(days=400 + op_idx * 20),
                    mobile_no=f"98130000{op_idx:02d}",
                    email=email,
                    date_of_birth=today - timedelta(days=10000 + op_idx * 100),
                    branch=branches[op_idx % len(branches)],
                    is_active=True,
                )
            op_idx += 1

        # Ensure Technicians (>= 6)
        tech_idx = 1
        while TechnicianProfile.objects.count() < 6:
            email = f"tech.demo{tech_idx}@sevafacility.local"
            contact = str(_unique_phone(9814000000 + tech_idx))
            if not TechnicianProfile.objects.filter(email=email).exists():
                fname = FIRST_NAMES[(tech_idx * 9) % 50]
                lname = LAST_NAMES[(tech_idx * 4) % 50]
                user = _get_or_create_user_with_role(
                    f"tech_demo_{tech_idx}", fname, lname, email, "technician"
                )
                city, state, pin, _ = CITIES[tech_idx % len(CITIES)]
                TechnicianProfile.objects.create(
                    user=user,
                    first_name=fname,
                    last_name=lname,
                    email=email,
                    contact_number=contact,
                    address=f"Sector {tech_idx + 5}, {city}",
                    city=city,
                    state=state,
                    postal_code=pin,
                    date_of_joining=today - timedelta(days=300 + tech_idx * 25),
                    branch=branches[tech_idx % len(branches)],
                    is_active=True,
                )
            tech_idx += 1
        technicians = list(TechnicianProfile.objects.filter(is_active=True))

        admin_user = User.objects.filter(is_superuser=True).first() or User.objects.first()
        return branches, products, banks, q_terms, i_terms, sales_persons, branch_managers, technicians, admin_user

    def _seed_sites_and_vendors(self, count, run_tag, rng):
        existing_sites = Site.objects.count()
        for i in range(max(0, count - existing_sites)):
            city, _, _, _ = CITIES[i % len(CITIES)]
            Site.objects.create(
                name=f"Site {city} Block {i + 1}-{run_tag}",
                address=f"Plot {10 + i}, Industrial Estate, {city}",
                contact_person=f"{FIRST_NAMES[i % 50]} {LAST_NAMES[i % 50]}",
                phone=f"983000{i:04d}",
            )

        existing_vendors = Vendor.objects.count()
        for i in range(max(0, count - existing_vendors)):
            city, state, _, code = CITIES[i % len(CITIES)]
            Vendor.objects.create(
                name=f"{LAST_NAMES[i % 50]} Chemicals & Supply {i + 1}",
                email=f"vendor{i + 1}.{run_tag}@supply.local",
                mobile=f"984000{i:04d}",
                vendor_type="product",
                office_address=f"MIDC Phase {(i % 3) + 1}, {city}",
                store_address=f"Godown {i + 1}, {city}",
                company_type="Private Limited",
                supplier_category="Pest Control Chemicals",
                gst_details=f"{code}AABCV{1000 + i}Z1",
                state=state,
                code=code,
                office_poc_name=f"{FIRST_NAMES[i % 50]} {LAST_NAMES[(i + 5) % 50]}",
                office_poc_phone=f"984100{i:04d}",
            )

    def _seed_message_templates(self):
        defaults = [
            ("Lead Follow-up Email", "email", "lead", "hot", "Follow-up on your enquiry", "Hello {customer_name}, thank you for contacting Seva Facility Services."),
            ("Quotation Email", "email", "quotation", None, "Your Pest Control Quotation", "Dear {customer_name}, please find your quotation attached."),
            ("Invoice Email", "email", "invoice", None, "Tax Invoice from Seva Facility Services", "Dear {customer_name}, please find your invoice attached."),
            ("Payment Reminder Email", "email", "payment", None, "Payment Reminder", "Dear {customer_name}, this is a gentle reminder for your pending invoice payment."),
            ("Lead WhatsApp Warm", "whatsapp", "lead", "warm", None, "Hi {customer_name}, following up on your pest control enquiry."),
            ("Service WhatsApp Reminder", "whatsapp", "service", None, None, "Hi {customer_name}, your service is scheduled on {service_date}."),
            ("Quotation WhatsApp", "whatsapp", "quotation", None, None, "Hi {customer_name}, your quotation is ready."),
            ("Payment WhatsApp", "whatsapp", "payment", None, None, "Hi {customer_name}, kindly clear your due balance."),
        ]
        for name, m_type, cat, l_status, subj, body in defaults:
            MessageTemplates.objects.get_or_create(
                name=name,
                defaults={
                    "message_type": m_type,
                    "category": cat,
                    "lead_status": l_status,
                    "subject": subj,
                    "body": body,
                    "is_active": True,
                },
            )

    def _seed_customers(self, count, run_tag, branches, rng):
        customers = []
        base_phone = 9850000000 + (int(run_tag) * 100)
        for i in range(count):
            fname = FIRST_NAMES[i % len(FIRST_NAMES)]
            lname = LAST_NAMES[(i * 3) % len(LAST_NAMES)]
            suffix = COMPANY_SUFFIXES[i % len(COMPANY_SUFFIXES)]
            is_company = (i % 3 != 0)
            fullname = f"{fname} {lname} {suffix}" if is_company else f"{fname} {lname}"
            city, state, pin, _ = CITIES[i % len(CITIES)]
            phone = _unique_phone(base_phone + i)
            email = f"cust.{run_tag}.{i + 1}@example.local"
            cust_id = _unique_customer_id(f"SEVA{run_tag}", i + 1)
            address = f"{100 + i}, MG Road, {city}, {state} - {pin}"

            cust = customer_details.objects.create(
                branch=branches[i % len(branches)],
                fullname=fullname,
                primaryemail=email,
                secondaryemail=f"alt.{run_tag}.{i + 1}@example.local" if i % 2 == 0 else None,
                primarycontact=phone,
                secondarycontact=phone + 1000000 if i % 4 == 0 else None,
                contactperson=f"{fname} {lname}",
                designation="Facility Manager" if is_company else "Owner",
                shifttopartyaddress=address,
                shifttopartycity=city,
                shifttopartystate=state,
                shifttopartypostal=pin,
                soldtopartyaddress=address,
                soldtopartycity=city,
                soldtopartystate=state,
                soldtopartypostal=pin,
                customerid=cust_id,
                customer_type=CUSTOMER_TYPES[i % len(CUSTOMER_TYPES)],
                or_name=f"{fname} {lname}",
                or_contact=str(phone),
                or_email=email,
            )
            customers.append(cust)
        return customers

    def _seed_leads_and_followups(self, count, customers, branches, sales_persons, branch_managers, today, rng):
        leads = []
        for i in range(count):
            cust = customers[i % len(customers)]
            l_type = LEAD_TYPES[i % len(LEAD_TYPES)]
            # Mix follow-up dates across past (overdue), today, and upcoming
            if i % 5 == 0:
                fup_date = today
            elif i % 5 in (1, 2):
                fup_date = today - timedelta(days=rng.randint(1, 20))
            else:
                fup_date = today + timedelta(days=rng.randint(1, 21))

            enq_date = today - timedelta(days=rng.randint(10, 180))
            lead = lead_management.objects.create(
                state=cust.shifttopartystate,
                branch=cust.branch or branches[i % len(branches)],
                sourceoflead=LEAD_SOURCES[i % len(LEAD_SOURCES)],
                salesperson=sales_persons[i % len(sales_persons)],
                branch_manager=branch_managers[i % len(branch_managers)],
                customername=cust.fullname,
                customer_type=cust.customer_type,
                customersegment=SEGMENTS[i % len(SEGMENTS)],
                enquirydate=enq_date,
                contactedby=sales_persons[i % len(sales_persons)].full_name,
                maincategory="Pest Control" if i % 2 == 0 else "Fumigation",
                subcategory="AMC Service" if i % 3 == 0 else "One-Time Treatment",
                primarycontact=cust.primarycontact,
                secondarycontact=cust.secondarycontact,
                customeremail=cust.primaryemail,
                or_name=cust.or_name,
                or_contact=cust.or_contact,
                or_email=cust.or_email,
                customeraddress=cust.shifttopartyaddress,
                city=cust.shifttopartycity,
                typeoflead=l_type,
                firstfollowupdate=fup_date,
                stage=(i % 4) + 1,
            )
            leads.append(lead)

            if i % 4 == 0:
                order_status = "Close Win"
            elif l_type in ("Not Interested", "Loss of Order"):
                order_status = "Close Loss"
            else:
                order_status = "Not Closed"

            main_followup.objects.create(
                lead=lead,
                done_pest_control="Yes" if i % 2 == 0 else "No",
                agency_name="Local Agency" if i % 2 == 0 else None,
                onsite_infestation="Yes" if i % 3 != 0 else "No",
                infestation_level=["Low", "Medium", "High"][i % 3],
                typeoflead=l_type,
                followup_remark=FOLLOWUP_REMARKS[i % len(FOLLOWUP_REMARKS)],
                followup_comment=f"Follow-up discussion #{i + 1}: shared quotation and inspection plan.",
                next_followup_date=fup_date,
                order_status=order_status,
            )

            firstfollowup.objects.create(
                lead=lead,
                havedonepestcontrolearlier="Yes" if i % 2 == 0 else "No",
                agency="Prior Vendor" if i % 2 == 0 else "NA",
                inspectiononsite="Yes",
                levelofinspection=["Low", "Middle", "High"][i % 3],
                quotationgiven="Yes",
                quotationamount=float(rng.choice([4500, 8500, 12500, 18000, 25000])),
                mailsent="Yes",
                customermeeting="Yes" if i % 2 == 0 else "No",
                firstremark="Site inspected and requirement captured",
                secondfollowupdate=fup_date + timedelta(days=2),
            )
            secondfollowup.objects.create(
                lead=lead,
                negotiationstage=["Decision Pending", "Delay in Business Decision", "Rates Finalized"][i % 3],
                mailsent2="Yes",
                secondremark="Commercial terms discussed with client",
                thirdfollowupdate=fup_date + timedelta(days=4),
            )
            thirdfollowup.objects.create(
                lead=lead,
                thirdremark="Revised quotation and schedule shared",
                fourthfollowupdate=fup_date + timedelta(days=6),
            )
            finalfollowup.objects.create(
                lead=lead,
                fourthremark="Final decision recorded",
                finalstatus="Deal Done" if order_status == "Close Win" else "Decision Pending",
                contracttype="AMC" if i % 3 == 0 else "Single",
                bookingamount=float(rng.choice([2500, 5000, 10000])) if order_status == "Close Win" else 0.0,
            )

        return leads

    def _seed_quotations(self, count, customers, branches, products, q_terms, sales_persons, today, rng):
        quotations = []
        for i in range(count):
            cust = customers[i % len(customers)]
            branch = cust.branch or branches[i % len(branches)]
            chosen_products = rng.sample(products, k=min(len(products), (i % 3) + 1))

            items_json = []
            subtotal = Decimal("0.00")
            for idx_p, prod in enumerate(chosen_products):
                qty = (i % 4) + 1
                unit_price = prod.rate if prod.rate and prod.rate > 0 else Decimal(str(rng.choice([1500, 2500, 3500, 5000])))
                subtotal += unit_price * qty
                items_json.append({
                    "id": prod.product_id,
                    "p_id": prod.product_id,
                    "name": prod.product_name,
                    "price": float(unit_price),
                    "quantity": qty,
                    "unit": prod.standard_unit or "Nos",
                    "description": prod.description or f"{prod.product_name} service",
                    "gst": 18,
                    "hsn_code": prod.hsn_code or "998531",
                    "uniqueKey": float(f"{1700000000 + i}.{idx_p + 1}"),
                })

            apply_gst = (i % 4 != 0)
            if apply_gst:
                gst_total = (subtotal * Decimal("0.18")).quantize(Decimal("0.01"))
                cgst = (gst_total / Decimal("2")).quantize(Decimal("0.01"))
                sgst = gst_total - cgst
                igst = Decimal("0.00")
                gst_status = "GST"
                total_with_gst = subtotal + gst_total
            else:
                gst_total = cgst = sgst = igst = Decimal("0.00")
                gst_status = "NON-GST"
                total_with_gst = subtotal

            sp = sales_persons[i % len(sales_persons)]
            q = quotation_management.objects.create(
                customer=cust,
                version=1,
                is_latest=True,
                contact_by=sp.full_name,
                contact_by_no=str(sp.mobile_no)[:10],
                address=cust.shifttopartyaddress,
                branch=branch,
                product_details_json=items_json,
                apply_gst=apply_gst,
                gst_status=gst_status,
                cgst=cgst,
                sgst=sgst,
                igst=igst,
                gst_total=gst_total,
                total_charges=subtotal,
                total_price=subtotal,
                total_price_with_gst=total_with_gst,
                subject=f"Quotation for {chosen_products[0].product_name}",
                thank_u_note="Thank you for considering Seva Facility Services.",
                quotation_date=today - timedelta(days=rng.randint(1, 300)),
                or_name=cust.or_name[:100] if cust.or_name else None,
                or_contact=str(cust.primarycontact)[:10],
                or_email=cust.primaryemail,
            )
            q.selected_services.set(chosen_products)
            if q_terms:
                q.terms_and_conditions.set(q_terms[:3])
            quotations.append(q)
        return quotations

    def _seed_invoices_and_payments(self, count, quotations, customers, branches, banks, products, today, rng):
        invoices = []
        for i in range(count):
            q = quotations[i % len(quotations)]
            cust = q.customer or customers[i % len(customers)]
            branch = q.branch or branches[i % len(branches)]
            bank = banks[i % len(banks)]
            inv_date = max(q.quotation_date, today - timedelta(days=rng.randint(0, 270)))
            grand_total = q.total_price_with_gst or Decimal("5900.00")

            inv = TaxInvoice.objects.create(
                quotation=q,
                customer=cust,
                branch=branch,
                bank=bank,
                grand_total=grand_total,
                dated=inv_date,
                modern_terms_of_payment="15 Days",
                buyers_order_no=f"PO-{2026}-{i + 1:03d}",
                delivery_note_date=inv_date,
                destination=cust.shifttopartycity,
                service_titel=q.subject or "Pest Control Service",
                shifttopartystate=cust.shifttopartystate,
                shifttopartystatecode="27",
                soldtopartystate=cust.soldtopartystate,
                soldtopartystatecode="27",
                gst_type="CGST_SGST" if q.apply_gst else "IGST",
                remarks="Generated for pest control service contract",
                terms_of_delivery="On-site service delivery",
                ship_to_address=cust.shifttopartyaddress,
                bill_to_address=cust.soldtopartyaddress,
            )

            for item in (q.product_details_json or []):
                qty = Decimal(str(item.get("quantity", 1)))
                price = Decimal(str(item.get("price", 1000)))
                gst_pct = Decimal("18.00") if q.apply_gst else Decimal("0.00")
                base = qty * price
                gst_amt = (base * gst_pct / Decimal("100")).quantize(Decimal("0.01"))
                TaxInvoiceItem.objects.create(
                    tax_invoice=inv,
                    product_name=item.get("name", products[0].product_name),
                    hsn_code=item.get("hsn_code", "998531"),
                    quantity=qty,
                    description=item.get("description", ""),
                    unit=item.get("unit", "Nos"),
                    price=price,
                    gst_percent=gst_pct,
                    gst_amount=gst_amt,
                    total=base + gst_amt,
                )

            # Payment record (mix of full and partial payments)
            if i % 3 == 0:
                paid_amount = (grand_total * Decimal("0.60")).quantize(Decimal("0.01"))
                next_due = today + timedelta(days=rng.randint(5, 30))
            else:
                paid_amount = grand_total
                next_due = None

            if paid_amount <= Decimal("0.00"):
                paid_amount = grand_total

            pay_date = min(today, inv_date + timedelta(days=rng.randint(0, 15)))
            PaymentsRecord.objects.create(
                main_invoice=inv,
                amount_paid=paid_amount,
                payment_date=pay_date,
                next_due_date=next_due,
                work_type="Pest Control",
                payment_details=f"Ref TXN{100000 + i}",
                payment_mode=PAYMENT_MODES[i % len(PAYMENT_MODES)],
                payment_rating=rng.choice([3, 4, 5]),
                remarks="Payment received against invoice",
            )
            invoices.append(inv)
        return invoices

    def _seed_services(self, count, customers, branches, products, technicians, sales_persons, today, rng):
        amc_services = []
        all_services = []

        # Create `count` AMC services (for 50 AMCContracts) + 15 One-Time/Warranty services
        total_services = count + 15
        for i in range(total_services):
            cust = customers[i % len(customers)]
            branch = cust.branch or branches[i % len(branches)]
            sp = sales_persons[i % len(sales_persons)]
            if i < count:
                c_type = "AMC"
            else:
                c_type = "One Time" if i % 2 == 0 else "Warranty"

            chosen_products = rng.sample(products, k=min(len(products), (i % 2) + 1))
            subtotal = Decimal("0.00")
            for prod in chosen_products:
                unit_price = prod.rate if prod.rate and prod.rate > 0 else Decimal(str(rng.choice([2000, 3000, 4500, 6000])))
                subtotal += unit_price
            total_with_gst = (subtotal * Decimal("1.18")).quantize(Decimal("0.01"))

            freq = rng.choice([2, 4, 6]) if c_type == "AMC" else 1
            srv_date = today + timedelta(days=rng.randint(-60, 45))

            srv = service_management.objects.create(
                is_approved=(i % 7 != 0),
                customer=cust,
                branch=branch,
                service_subject=f"{c_type} - {chosen_products[0].product_name}",
                segment=SEGMENTS[i % len(SEGMENTS)],
                total_charges=subtotal,
                total_price=subtotal,
                total_price_with_gst=total_with_gst,
                contract_type=c_type,
                contract_status="Yes",
                property_type=cust.customer_type,
                warranty_period="12 Months" if c_type in ("AMC", "Warranty") else "3 Months",
                state=cust.shifttopartystate,
                city=cust.shifttopartycity,
                pincode=str(cust.shifttopartypostal)[:6],
                address=cust.shifttopartyaddress,
                frequency_count=str(freq),
                sales_person_name=sp.full_name,
                sales_person_contact_no=str(sp.mobile_no)[:15],
                sales_person_email=sp.email,
                delivery_time=time(10 + (i % 7), 0),
                lead_date=srv_date - timedelta(days=5),
                service_date=srv_date,
                gst_status="GST",
            )
            srv.technicians.set([technicians[i % len(technicians)]])

            for prod in chosen_products:
                unit_price = prod.rate if prod.rate and prod.rate > 0 else Decimal("2500.00")
                ServiceProduct.objects.create(
                    service=srv,
                    product=prod,
                    price=unit_price,
                    quantity=Decimal("1.00"),
                    gst_percentage=Decimal("18.00"),
                    total_with_gst=(unit_price * Decimal("1.18")).quantize(Decimal("0.01")),
                    description=prod.description or prod.product_name,
                )
                ServiceProductFrequency.objects.create(
                    service=srv,
                    product=prod,
                    frequency=freq,
                    duration_months=12,
                )

            if c_type == "AMC":
                amc_services.append(srv)
            all_services.append(srv)

        return amc_services, all_services

    def _seed_work_allocations_and_tech_work(self, count, all_services, technicians, today, rng):
        allocations = []
        for i in range(count):
            srv = all_services[i % len(all_services)]
            tech = technicians[i % len(technicians)]
            is_done = (i % 2 == 0)
            status = "Completed" if is_done else "Pending"
            pay_status = rng.choice(["Online", "Cash"]) if is_done else "Pending"
            alloc_dt = timezone.now() - timedelta(days=rng.randint(0, 45))

            alloc = WorkAllocation.objects.create(
                service=srv,
                fullname=srv.customer.fullname if srv.customer else "Customer",
                customer_contact=str(srv.customer.primarycontact if srv.customer else "9800000000")[:15],
                customer_address=srv.address or "Mumbai",
                work_description=srv.service_subject or "Pest control treatment",
                customer_payment_status=pay_status,
                payment_amount=srv.total_price_with_gst or Decimal("2500.00"),
                allocated_datetime=alloc_dt,
                status=status,
            )
            alloc.technician.set([tech])
            allocations.append(alloc)

            tw = TechWorkList.objects.create(
                technician=tech.user,
                service=srv,
                status=status,
                completion_datetime=alloc_dt + timedelta(hours=2),
                payment_mode="UPI" if pay_status == "Online" else "Cash",
                payment_type="Full Payment",
                remaining_amount=Decimal("0.00") if is_done else (srv.total_price_with_gst or Decimal("2500.00")),
                next_due_date=None if is_done else today + timedelta(days=7),
            )
            tw.work.set([alloc])

        return allocations

    def _seed_amcs(self, count, amc_services, branches, technicians, admin_user, today, rng):
        amcs = []
        renewal_choices = ["PENDING", "REQUESTED", "APPROVED", "NOT_RENEWED"]
        for i in range(count):
            srv = amc_services[i % len(amc_services)]
            cust = srv.customer
            start_date = today - timedelta(days=rng.randint(15, 320))
            renewal_status = renewal_choices[i % len(renewal_choices)]

            amc = AMCContract.objects.create(
                customer=cust,
                service=srv,
                branch=srv.branch or branches[i % len(branches)],
                amc_type=AMC_TYPES[i % len(AMC_TYPES)],
                start_date=start_date,
                service_description=srv.service_subject or "Annual Maintenance Contract",
                notes=f"AMC Contract #{i + 1} seeded for operational tracking",
                default_payment_status=rng.choice(["Pending", "Cash", "Online"]),
                default_work_description="Scheduled AMC pest control visit",
                status="Active",
                is_active=True,
                renewal_status=renewal_status,
                renewal_requested_at=timezone.now() if renewal_status == "REQUESTED" else None,
                created_by=admin_user,
            )
            if not amc.technicians.exists():
                tech = technicians[i % len(technicians)]
                amc.technicians.set([tech])
                for visit in amc.visits.all():
                    visit.technicians.set([tech])

            # Mark past schedules/visits as completed or allocated for realistic AMC dashboard data
            past_schedules = list(AMCServiceSchedule.objects.filter(amc=amc, service_date__lt=today))
            for sched in past_schedules:
                sched.is_approved = True
                sched.is_completed = True
                sched.save(update_fields=["is_approved", "is_completed"])
            AMCServiceVisit.objects.filter(amc=amc, service_date__lt=today).update(
                allocation_status="ALLOCATED",
                auto_allocation_done=True,
            )

            amcs.append(amc)
        return amcs

    def _seed_reschedules(self, count, all_services, today, rng):
        reasons = [
            "Customer requested weekend slot",
            "Site renovation in progress",
            "Heavy rain – outdoor fogging postponed",
            "Premises locked on scheduled time",
            "Client requested morning timing",
        ]
        for i in range(count):
            srv = all_services[i % len(all_services)]
            Reschedule.objects.create(
                service=srv,
                old_service_date=today - timedelta(days=rng.randint(1, 30)),
                old_delivery_time=time(10 + (i % 6), 30),
                reason=reasons[i % len(reasons)],
            )

    def _seed_meetings(self, count, customers, sales_persons, today, rng):
        agendas = [
            "Annual Pest Control AMC Proposal Discussion",
            "Site Inspection Findings & Treatment Plan",
            "Quarterly Service Quality Review",
            "Contract Renewal & Pricing Alignment",
            "Commercial Facility Hygiene Audit",
        ]
        for i in range(count):
            cust = customers[i % len(customers)]
            sp = sales_persons[i % len(sales_persons)]
            Meeting.objects.create(
                customer=cust,
                meeting_date=today + timedelta(days=rng.randint(-30, 15)),
                meeting_time=time(10 + (i % 8), (i % 2) * 30),
                minutes_of_meeting=f"Met with {cust.contactperson or cust.fullname}. Agreed on service scope and schedule.",
                participants=f"{cust.contactperson or cust.fullname}, {sp.full_name}",
                meeting_agenda=agendas[i % len(agendas)],
            )

    def _seed_feedback(self, count, customers, branches, amcs, amc_services, rng):
        stages = [
            "post_visit_day1", "post_visit", "in_use_midterm", "pre_renewal", "post_revisit"
        ]
        effectiveness = ["worked_completely", "mostly_worked", "partially_worked", "did_not_work"]
        schedules = ["on_time", "minor_delay", "late", "rescheduled"]
        plan_fits = ["just_right", "too_light", "too_heavy"]

        for i in range(count):
            cust = customers[i % len(customers)]
            amc = amcs[i % len(amcs)]
            srv = amc_services[i % len(amc_services)]
            visit = amc.visits.first()
            ServiceFeedback.objects.create(
                crm_source="seva",
                feedback_stage=stages[i % len(stages)],
                customer=cust,
                branch=cust.branch or branches[i % len(branches)],
                amc_contract=amc,
                service_visit=visit,
                service=srv,
                q1_service_effectiveness=effectiveness[i % len(effectiveness) if i % 6 == 0 else i % 2],
                q2_arrival_schedule=schedules[i % len(schedules) if i % 5 == 0 else 0],
                q3_technician_conduct=rng.choice([4, 5, 5, 3]),
                q4_site_usage_changed=(i % 5 == 0),
                q5_plan_frequency_fit=plan_fits[i % len(plan_fits) if i % 4 == 0 else 0],
                q6_overall_satisfaction=rng.choice([4, 5, 5, 3]),
                q7_renewal_recommendation=rng.choice([7, 8, 9, 10]),
                q8_other_pests=["Ants"] if i % 3 == 0 else [],
                q9_uncovered_areas=["Pantry"] if i % 4 == 0 else [],
            )
