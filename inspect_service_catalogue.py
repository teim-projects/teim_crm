from crmapp.models import ServiceProduct
from collections import defaultdict

ids = [32,84,168,113,64,349,225,4,34,97,148,149,150,151,236,311,324,71,102,300]

qs = ServiceProduct.objects.filter(
    product_id__in=ids
).select_related("product", "service").order_by("product_id", "service_id")

seen = defaultdict(int)

print("PRODUCT | DESCRIPTION | UNIT | TRANSACTION DESCRIPTION | SUBJECT | CONTRACT | SEGMENT | PRICE")

for x in qs:
    p = x.product
    if seen[p.product_id] >= 2:
        continue
    seen[p.product_id] += 1
    print(
        p.product_id, "|", p.product_name, "|", p.description, "|",
        p.standard_unit, "|", x.description, "|",
        x.service.service_subject, "|", x.service.contract_type, "|",
        x.service.segment, "|", x.price
    )
