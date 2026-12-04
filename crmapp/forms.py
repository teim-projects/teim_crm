from django import forms
from .models import Product, customer_details, Inventory_add, ServiceFeedback, Branch, service_management
from amc.models import AMCContract



class InventoryServiceForm(forms.Form):
    customer_id = forms.ModelChoiceField(
        queryset=customer_details.objects.all(),
        label="Customer ID",
        to_field_name='customerid',  # Ensure the field name is correct
        widget=forms.Select(attrs={'onchange': 'fetchCustomerName(this)'})
    )
    customer_name = forms.CharField(max_length=100, widget=forms.TextInput(attrs={'readonly': 'readonly'}))
    sales_person_name = forms.CharField(max_length=255)
    p1 = forms.ModelChoiceField(queryset=Product.objects.all(), label="Product 1")
    p1_quantity = forms.IntegerField(min_value=0, label="Quantity")
    p2 = forms.ModelChoiceField(queryset=Product.objects.all(), label="Product 2", required=False)
    p2_quantity = forms.IntegerField(min_value=0, label="Quantity", required=False)
    p3 = forms.ModelChoiceField(queryset=Product.objects.all(), label="Product 3", required=False)
    p3_quantity = forms.IntegerField(min_value=0, label="Quantity", required=False)
    p4 = forms.ModelChoiceField(queryset=Product.objects.all(), label="Product 4", required=False)
    p4_quantity = forms.IntegerField(min_value=0, label="Quantity", required=False)




class InventoryAddForm(forms.ModelForm):
    class Meta:
        model = Inventory_add
        fields = ['product', 'quantity']


class AddProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            'product_name',
            'hsn_code',
            'description',
            'standard_unit',
            'category',
            'rate'
        ]

        labels = {
            'product_name': 'Product Name',
            'hsn_code': 'HSN Code',
            'description': 'Product Description',
            'standard_unit': 'Standard Unit',
            'category': 'Select Category',
            'rate': 'Rate (₹)'
        }

        widgets = {
            'product_name': forms.TextInput(attrs={'class': 'form-control'}),
            'hsn_code': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Enter product description'
            }),
            'standard_unit': forms.TextInput(attrs={
                'class': 'form-control standard-unit-select',
                'placeholder': 'Type unit (Kg, Litre, Box, etc)'
            }),
            'category': forms.Select(attrs={'class': 'form-control'}),
            'rate': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'placeholder': 'Rate per unit'}),
        }

class UpdateProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            'product_name',
            'hsn_code',
            'description',
            'standard_unit',
            'category',
            'rate'
        ]

        labels = {
            'product_name': 'Product Name',
            'hsn_code': 'HSN Code',
            'description': 'Product Description',
            'standard_unit': 'Standard Unit',
            'category': 'Select Category',
            'rate': 'Rate (₹)'
        }

        widgets = {
            'product_name': forms.TextInput(attrs={'class': 'form-control'}),
            'hsn_code': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3
            }),
            'standard_unit': forms.TextInput(attrs={
                'class': 'form-control standard-unit-select',
                'placeholder': 'Type unit (Kg, Litre, Box, etc)'
            }),
            'category': forms.Select(attrs={'class': 'form-control'}),
            'rate': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'placeholder': 'Rate per unit'}),
        }




from django import forms
from .models import WorkAllocation


class WorkAllocationForm(forms.ModelForm):
    class Meta:
        model = WorkAllocation
        fields = [
            'technician', 'fullname', 'customer_contact',
            'customer_address', 'gps_location', 'work_description',
            'customer_payment_status', 'payment_amount'
        ]



# class WorkAcceptRejectForm(forms.ModelForm):
#     class Meta:
#         model = WorkAllocation
#         fields = ['status']
#         widgets = {
#             'status': forms.RadioSelect(choices=[('Accepted', 'Accept'), ('Rejected', 'Reject')])
#         }






class LeadImportForm(forms.Form):
    file = forms.FileField()


class CustomerImportForm(forms.Form):
    file = forms.FileField()

PEST_CHOICES = [
    ("none", "None"),
    ("cockroaches", "Cockroaches"),
    ("rodents_rats", "Rodents / Rats"),
    ("termites", "Termites"),
    ("bedbugs", "BedBugs"),
    ("mosquitoes_flies", "Mosquitoes / Flies"),
    ("stored_grain_pests", "Stored Grain Pests"),
]

AREA_CHOICES = [
    ("none", "None"),
    ("kitchen_pantry", "Kitchen / Pantry"),
    ("warehouse_godown", "Warehouse / Godown"),
    ("society_common_area", "Society Common Area"),
    ("doors_entry_seals", "Doors / Entry Seals"),
]

RATING_1_5_CHOICES = [(i, str(i)) for i in range(1, 6)]
RATING_0_10_CHOICES = [(i, str(i)) for i in range(0, 11)]
USAGE_CHANGED_CHOICES = [
    ("", "-- Select --"),
    ("0", "No (0)"),
    ("1", "Yes (1)"),
]


class CustomerLabelChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        parts = [obj.fullname]
        if obj.customerid:
            parts.append(f"ID: {obj.customerid}")
        if obj.primarycontact:
            parts.append(f"Ph: {obj.primarycontact}")
        return " | ".join(parts)


class ContractLabelChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        parts = [obj.contract_number or f"Contract #{obj.pk}"]
        if obj.customer_id and getattr(obj, "customer", None):
            parts.append(obj.customer.fullname)
        if obj.amc_type:
            parts.append(obj.amc_type)
        return " | ".join(parts)


class ServiceLabelChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        parts = [f"Service #{obj.pk}"]
        if obj.service_subject:
            parts.append(obj.service_subject[:60])
        if obj.contract_type and obj.contract_type != "NOT SELECTED":
            parts.append(obj.contract_type)
        if obj.customer_id and getattr(obj, "customer", None):
            parts.append(obj.customer.fullname)
        return " | ".join(parts)


class ServiceFeedbackForm(forms.ModelForm):
    customer = CustomerLabelChoiceField(
        queryset=customer_details.objects.select_related("branch").order_by("fullname"),
        required=True,
        empty_label="-- Select Customer --",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    branch = forms.ModelChoiceField(
        queryset=Branch.objects.order_by("branch_name"),
        required=False,
        empty_label="-- Select Branch (Optional) --",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    amc_contract = ContractLabelChoiceField(
        queryset=AMCContract.objects.select_related("customer", "service").order_by("-id"),
        required=False,
        empty_label="-- Select AMC Contract (Optional) --",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    service = ServiceLabelChoiceField(
        queryset=service_management.objects.select_related("customer").order_by("-id"),
        required=False,
        empty_label="-- Select Service (Optional) --",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    q1_service_effectiveness = forms.ChoiceField(
        choices=[("", "-- Select --")] + list(ServiceFeedback.EFFECTIVENESS_CHOICES),
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    q2_arrival_schedule = forms.ChoiceField(
        choices=[("", "-- Select --")] + list(ServiceFeedback.SCHEDULE_CHOICES),
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    q3_technician_conduct = forms.TypedChoiceField(
        choices=RATING_1_5_CHOICES,
        coerce=int,
        required=False,
        widget=forms.RadioSelect(attrs={"class": "rating-radio"}),
    )
    q4_site_usage_changed = forms.ChoiceField(
        choices=USAGE_CHANGED_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    q5_plan_frequency_fit = forms.ChoiceField(
        choices=[("", "-- Select --")] + list(ServiceFeedback.PLAN_FIT_CHOICES),
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    q6_overall_satisfaction = forms.TypedChoiceField(
        choices=RATING_1_5_CHOICES,
        coerce=int,
        required=False,
        widget=forms.RadioSelect(attrs={"class": "rating-radio"}),
    )
    q7_renewal_recommendation = forms.TypedChoiceField(
        choices=RATING_0_10_CHOICES,
        coerce=int,
        required=False,
        widget=forms.RadioSelect(attrs={"class": "nps-radio"}),
    )
    q8_other_pests = forms.MultipleChoiceField(
        choices=PEST_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "chip-checkbox"}),
    )
    q9_uncovered_areas = forms.MultipleChoiceField(
        choices=AREA_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "chip-checkbox"}),
    )

    class Meta:
        model = ServiceFeedback
        fields = [
            "customer",
            "branch",
            "amc_contract",
            "service",
            "q1_service_effectiveness",
            "q2_arrival_schedule",
            "q3_technician_conduct",
            "q4_site_usage_changed",
            "q5_plan_frequency_fit",
            "q6_overall_satisfaction",
            "q7_renewal_recommendation",
            "q8_other_pests",
            "q9_uncovered_areas",
        ]

    def clean_q4_site_usage_changed(self):
        val = self.cleaned_data.get("q4_site_usage_changed")
        if val == "" or val is None:
            return None
        return val == "1"

    def _clean_exclusive_list(self, field_name):
        vals = list(self.cleaned_data.get(field_name) or [])
        if "none" in vals and len(vals) > 1:
            raise forms.ValidationError(
                "Select 'None' by itself or choose specific options."
            )
        return vals

    def clean_q8_other_pests(self):
        return self._clean_exclusive_list("q8_other_pests")

    def clean_q9_uncovered_areas(self):
        return self._clean_exclusive_list("q9_uncovered_areas")
    
# from django import forms
# from .models import followup

# class FollowUpForm(forms.ModelForm):
#     class Meta:
#         model = followup
#         fields = '__all__'

#     def __init__(self, *args, **kwargs):
#         stage = kwargs.pop('stage', 1)
#         super().__init__(*args, **kwargs)
#         # Enable only fields for the current stage
#         if stage == 1:
#             self.fields_to_show = ['havedonepestcontrolearlier', 'firstremark', 'secondfollowupdate']
#         elif stage == 2:
#             self.fields_to_show = ['secondremark', 'thirdfollowupdate']
#         elif stage == 3:
#             self.fields_to_show = ['thirdremark', 'fourthfollowupdate']
#         elif stage == 4:
#             self.fields_to_show = ['fourthremark']
        
#         for field in self.fields:
#             if field not in self.fields_to_show:
#                 self.fields[field].widget = forms.HiddenInput()





